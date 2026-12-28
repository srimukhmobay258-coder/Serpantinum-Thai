#!/usr/bin/env python3
"""Self-updating & self-translating Thai language installer for Serpantinum.

Features:
- Automatically detects new Serpantinum versions under ~/.local/share/serpantinum/current.
- Reuses approved Thai translations from bundle/translations/th.json whenever the English
  source text has not changed, plus cached auto-translations across updates.
- Automatically translates only newly added or changed English strings via HTTPS
  (Google Translate endpoint, with translate-shell `trans` fallback).
- Protects {placeholders}, $ENV vars, HTML-like tags, and newlines, and verifies that
  every placeholder survives translation before accepting it.
- Gracefully falls back to English for untranslated keys when offline, retries later
  with a cooldown, and exits 0 so systemd does not spam errors.
- Always validates generated JSON with validate-th.py and writes atomically to break
  hardlinks cleanly (preserving backups of original I18n.qml per version tree).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOME = Path.home()
DATA_HOME = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share")).expanduser()
STATE_HOME = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")).expanduser()
BASE = DATA_HOME / "serpantinum"
CURRENT_LINK = BASE / "current"

PACKAGE = Path(__file__).resolve().parent.parent
TRANSLATION = PACKAGE / "locales/th.json"
UPSTREAM_DIR = PACKAGE / "upstream"
VALIDATOR = PACKAGE / "tools/validate-th.py"

STATE = STATE_HOME / "serpantinum-thai"
BACKUPS = STATE / "backups"
STATE_FILE = STATE / "installed.json"
AUTO_CACHE_FILE = STATE / "auto_translations.json"

RETRY_COOLDOWN_SECONDS = 1800  # 30 minutes before retrying failed online translations
MAX_KEYS_PER_RUN = 120         # Polite cap per run to avoid rate-limiting
BATCH_CHAR_LIMIT = 2400        # Max characters per batched translate request

# Tokens we protect during machine translation so placeholders & syntax never break.
PLACEHOLDER_TOKEN = re.compile(r"\{[^{}]+\}")
PROTECT_RE = re.compile(
    r"\{[^{}]+\}"                 # {name}, {VALUE}, {pct}, etc.
    r"|https?://[^\s)]+"          # URLs
    r"|\$[A-Z_][A-Z0-9_]*"        # $VISUAL, $EDITOR
    r"|<[^<>]+>"                  # <command>, <num>
    r"|(?<!\w)--[a-zA-Z0-9-]+"    # --help, --purge, --yes
    r"|\bserpantinum(?:-[a-z]+)?\b"  # brand / CLI binary names
    r"|\bMatugen\b"               # product name
)


def log(message: str) -> None:
    print(f"[Thai installer] {message}")


def fail(message: str) -> None:
    print(f"[Thai installer] ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_write(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.thai-", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def backup_once(path: Path, backup_dir: Path) -> None:
    if not path.exists():
        return
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / path.name
    if not backup.exists():
        shutil.copy2(path, backup)


def flatten(obj, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else key
            out.update(flatten(value, path))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            out.update(flatten(value, f"{prefix}[{index}]"))
    elif isinstance(obj, str):
        out[prefix] = obj
    return out


def parse_version_tuple(path: Path) -> tuple[int, ...]:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", path.name)
    if not m:
        return (0, 0, 0)
    return tuple(int(g) for g in m.groups())


def find_latest_snapshot() -> Path | None:
    if not UPSTREAM_DIR.is_dir():
        return None
    snaps = sorted(UPSTREAM_DIR.glob("en-*.json"), key=parse_version_tuple)
    return snaps[-1] if snaps else None


def find_matching_snapshot(source_hash: str) -> Path | None:
    """Prefer an exact English snapshot so older supported releases reuse translations."""
    if not UPSTREAM_DIR.is_dir():
        return None
    for snapshot in UPSTREAM_DIR.glob("en-*.json"):
        if sha256_file(snapshot) == source_hash:
            return snapshot
    return None


def load_json_safe(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json_atomic(path: Path, data) -> None:
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    atomic_write(path, payload, 0o644)


def mask_text(text: str) -> tuple[str, list[str]]:
    tokens: list[str] = []

    def repl(match: re.Match[str]) -> str:
        idx = len(tokens)
        tokens.append(match.group(0))
        return f"XZPH{idx}ZX"

    return PROTECT_RE.sub(repl, text), tokens


def unmask_text(text: str, tokens: list[str]) -> str | None:
    result = text
    for idx, original in enumerate(tokens):
        # Allow occasional whitespace or casing tweaks introduced by MT.
        pat = re.compile(rf"X\s*Z\s*P\s*H\s*{idx}\s*Z\s*X", re.IGNORECASE)
        if not pat.search(result):
            return None
        result = pat.sub(lambda _m, val=original: val, result, count=1)
    return result.strip()


def _google_translate_text(text: str) -> str:
    params = urllib.parse.urlencode(
        {
            "client": "gtx",
            "sl": "en",
            "tl": "th",
            "dt": "t",
            "q": text,
        }
    )
    url = f"https://translate.googleapis.com/translate_a/single?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, list) or not data or not isinstance(data[0], list):
        raise ValueError("Unexpected translation API response")
    return "".join(part[0] for part in data[0] if part and isinstance(part[0], str))


def _trans_shell_text(text: str) -> str:
    res = subprocess.run(
        ["trans", "-b", "-no-ansi", "en:th", text],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(res.stderr.strip() or "translate-shell failed")
    return res.stdout.strip()


def translate_single(text: str) -> tuple[str | None, bool]:
    """Translate a single string. Returns (translated_or_None, network_ok)."""
    if not text.strip():
        return text, True

    masked, tokens = mask_text(text)
    raw = None
    network_ok = True
    try:
        raw = _google_translate_text(masked)
    except (urllib.error.URLError, TimeoutError, OSError):
        network_ok = False
        if shutil.which("trans"):
            try:
                raw = _trans_shell_text(masked)
                network_ok = True
            except Exception:
                return None, False
        else:
            return None, False
    except Exception:
        return None, True

    if raw is None:
        return None, network_ok

    unmasked = unmask_text(raw, tokens)
    if unmasked is None:
        return None, True

    # Strict placeholder validation
    if sorted(PLACEHOLDER_TOKEN.findall(text)) != sorted(PLACEHOLDER_TOKEN.findall(unmasked)):
        return None, True

    return unmasked, True


def translate_entries(items: list[tuple[str, str]]) -> tuple[dict[str, str], bool]:
    """Translate (key, english_text) pairs in small batches.

    Returns (translated_map, network_available).
    """
    if not items:
        return {}, True

    translated: dict[str, str] = {}
    network_ok = True
    delim = "\nXZSEPX\n"

    batch: list[tuple[str, str, str, list[str]]] = []
    batch_chars = 0

    def flush_batch() -> None:
        nonlocal batch, batch_chars, network_ok
        if not batch or not network_ok:
            return

        if len(batch) == 1:
            key, orig, _masked, _toks = batch[0]
            res, ok = translate_single(orig)
            if not ok:
                network_ok = False
            elif res is not None:
                translated[key] = res
            batch = []
            batch_chars = 0
            return

        joined = delim.join(entry[2] for entry in batch)
        try:
            raw_joined = _google_translate_text(joined)
            parts = re.split(r"\s*X\s*Z\s*S\s*E\s*P\s*X\s*", raw_joined, flags=re.IGNORECASE)
            if len(parts) == len(batch):
                for (key, orig, _masked, toks), part in zip(batch, parts):
                    unmasked = unmask_text(part, toks)
                    if (
                        unmasked is not None
                        and sorted(PLACEHOLDER_TOKEN.findall(orig))
                        == sorted(PLACEHOLDER_TOKEN.findall(unmasked))
                    ):
                        translated[key] = unmasked
            else:
                # Fallback to per-item translation for this batch
                for key, orig, _masked, _toks in batch:
                    res, ok = translate_single(orig)
                    if not ok:
                        network_ok = False
                        break
                    if res is not None:
                        translated[key] = res
        except (urllib.error.URLError, TimeoutError, OSError):
            # Try translate-shell one by one as fallback
            if shutil.which("trans"):
                for key, orig, _masked, _toks in batch:
                    res, ok = translate_single(orig)
                    if not ok:
                        network_ok = False
                        break
                    if res is not None:
                        translated[key] = res
            else:
                network_ok = False
        except Exception:
            for key, orig, _masked, _toks in batch:
                res, ok = translate_single(orig)
                if not ok:
                    network_ok = False
                    break
                if res is not None:
                    translated[key] = res

        batch = []
        batch_chars = 0

    for key, orig in items[:MAX_KEYS_PER_RUN]:
        if not network_ok:
            break
        # Don't waste API calls on pure placeholder/punctuation/empty strings
        stripped = PROTECT_RE.sub("", orig).strip()
        if not stripped or not re.search(r"[A-Za-z]", stripped):
            translated[key] = orig
            continue
        masked, toks = mask_text(orig)
        est_len = len(masked) + len(delim)
        if batch and batch_chars + est_len > BATCH_CHAR_LIMIT:
            flush_batch()
            if not network_ok:
                break
        batch.append((key, orig, masked, toks))
        batch_chars += est_len

    flush_batch()
    return translated, network_ok


def patch_i18n_qml(qml_text: str) -> bytes | None:
    """Ensure 'th' / 'ไทย' is present in I18n.qml. Returns new bytes or None if already present."""
    code_pattern = re.compile(r"(^\s*readonly property var languageCodes:\s*)(\[[^\n]*\])", re.M)
    name_pattern = re.compile(r"(^\s*readonly property var languageNames:\s*)(\[[^\n]*\])", re.M)

    code_match = code_pattern.search(qml_text)
    name_match = name_pattern.search(qml_text)
    if not code_match or not name_match:
        fail("language selector format is not recognized; no files were changed")

    try:
        codes = json.loads(code_match.group(2))
        names = json.loads(name_match.group(2))
    except json.JSONDecodeError as exc:
        fail(f"cannot parse language selector arrays: {exc}")

    if not isinstance(codes, list) or not isinstance(names, list) or len(codes) != len(names):
        fail("language code/name arrays are inconsistent; no files were changed")

    if ("th" in codes) != ("ไทย" in names):
        fail("Thai code/name entry is only partially present; manual review required")

    if codes.count("th") > 1 or names.count("ไทย") > 1:
        fail("duplicate Thai language entry found")

    if "th" in codes:
        return None

    codes.append("th")
    names.append("ไทย")
    new_qml = (
        qml_text[: code_match.start(2)]
        + json.dumps(codes, ensure_ascii=False)
        + qml_text[code_match.end(2) :]
    )
    new_name_match = name_pattern.search(new_qml)
    if not new_name_match:
        fail("could not locate languageNames after preparing languageCodes")
    new_qml = (
        new_qml[: new_name_match.start(2)]
        + json.dumps(names, ensure_ascii=False)
        + new_qml[new_name_match.end(2) :]
    )
    return new_qml.encode("utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Install & auto-update Serpantinum Thai translation.")
    parser.add_argument("--no-translate", action="store_true", help="Do not call online auto-translation.")
    parser.add_argument("--force-retry", action="store_true", help="Ignore retry cooldown for pending keys.")
    parser.add_argument("--dry-run", action="store_true", help="Check status without modifying any files.")
    args = parser.parse_args()

    snapshot_path = find_latest_snapshot()
    for required in (TRANSLATION, VALIDATOR):
        if not required.is_file():
            fail(f"package file missing: {required}")
    if snapshot_path is None:
        fail(f"no upstream snapshot en-*.json found in {UPSTREAM_DIR}")

    if not CURRENT_LINK.is_symlink():
        fail(f"{CURRENT_LINK} is not a symlink")

    target = CURRENT_LINK.resolve(strict=True)
    versions_dir = (BASE / "versions").resolve(strict=True)
    if target.parent != versions_dir or not target.is_dir():
        fail(f"current does not point directly to a version directory: {target}")

    version_file = target / "version.txt"
    english = target / "src/assets/languages/en.json"
    qml = target / "src/quickshell/singletons/system/I18n.qml"
    thai = target / "src/assets/languages/th.json"

    for path in (version_file, english, qml):
        if not path.is_file():
            fail(f"required Serpantinum file missing: {path}")

    version = version_file.read_text(encoding="utf-8").strip()
    tree_id = target.name
    actual_en_hash = sha256_file(english)
    snapshot_path = find_matching_snapshot(actual_en_hash) or snapshot_path
    snapshot_hash = sha256_file(snapshot_path)

    prev_state = load_json_safe(STATE_FILE, {})
    auto_cache: dict[str, dict[str, str]] = load_json_safe(AUTO_CACHE_FILE, {})
    if not isinstance(auto_cache, dict):
        auto_cache = {}

    log(f"Current version: {version} ({tree_id})")
    log(f"Approved snapshot: {snapshot_path.name}")

    # If upstream Serpantinum ever ships its own official th.json, don't overwrite it.
    if thai.exists():
        thai_disk_hash = sha256_file(thai)
        installed_tree = prev_state.get("tree")
        installed_th_hash = prev_state.get("thai_sha256")
        if installed_tree != tree_id or thai_disk_hash != installed_th_hash:
            # Check if this exact hash came from our approved package or a previous install
            pkg_hash = sha256_file(TRANSLATION)
            if thai_disk_hash != pkg_hash and thai_disk_hash != installed_th_hash:
                log("Detected an external/official th.json; leaving it untouched.")
                return

    # Fast no-op check if current tree is fully installed with 0 pending keys
    qml_raw = qml.read_bytes()
    qml_patched = patch_i18n_qml(qml_raw.decode("utf-8"))
    if (
        prev_state.get("tree") == tree_id
        and prev_state.get("english_sha256") == actual_en_hash
        and prev_state.get("pending_count", 0) == 0
        and thai.exists()
        and sha256_file(thai) == prev_state.get("thai_sha256")
        and qml_patched is None
    ):
        log("Already up to date; nothing to do.")
        return

    # Build merged translation for the current en.json
    en_snapshot_flat = flatten(json.loads(snapshot_path.read_text(encoding="utf-8")))
    th_approved_flat = flatten(json.loads(TRANSLATION.read_text(encoding="utf-8")))
    en_current_obj = json.loads(english.read_text(encoding="utf-8"))
    en_current_flat = flatten(en_current_obj)

    known_th: dict[str, str] = {}
    pending_items: list[tuple[str, str]] = []

    for key, en_text in en_current_flat.items():
        # 1. Reuse approved manual translation if English source text still matches
        if key in th_approved_flat and en_snapshot_flat.get(key) == en_text:
            known_th[key] = th_approved_flat[key]
            continue
        # 2. Reuse cached auto-translation if English source text still matches
        cached = auto_cache.get(key)
        if isinstance(cached, dict) and cached.get("en") == en_text and isinstance(cached.get("th"), str):
            known_th[key] = cached["th"]
            continue
        # 3. Otherwise mark for auto-translation (or English fallback if offline)
        pending_items.append((key, en_text))

    now_ts = int(time.time())
    last_attempt = int(prev_state.get("last_translate_attempt", 0) or 0)
    # A successful capped batch is normal progress, not a service failure.
    # Let the next timer tick continue it; only back off after a failed request.
    retry_after = int(prev_state.get("translation_retry_after", 0) or 0)
    cooldown_active = (
        not args.force_retry
        and prev_state.get("tree") == tree_id
        and prev_state.get("english_sha256") == actual_en_hash
        and now_ts < retry_after
    )

    newly_translated: dict[str, str] = {}
    network_ok = True
    attempted_translate = False

    if pending_items:
        log(f"New or changed strings detected: {len(pending_items)}")
        if args.no_translate:
            log("Skipping auto-translation (--no-translate); using English fallback for new strings.")
        elif cooldown_active:
            log("Waiting for retry cooldown before trying online auto-translation again.")
        else:
            attempted_translate = True
            newly_translated, network_ok = translate_entries(pending_items)
            for key, th_text in newly_translated.items():
                known_th[key] = th_text
                auto_cache[key] = {"en": en_current_flat[key], "th": th_text}
            if newly_translated:
                log(f"Auto-translated {len(newly_translated)} string(s).")
            if not network_ok:
                log("Translation service unreachable (offline?); remaining new strings use English fallback for now.")
    else:
        log("All strings match existing Thai translations.")

    remaining_pending = len(pending_items) - len(newly_translated)

    # Rebuild full nested JSON matching current en.json
    def rebuild(obj, prefix: str = ""):
        if isinstance(obj, dict):
            return {k: rebuild(v, f"{prefix}.{k}" if prefix else k) for k, v in obj.items()}
        if isinstance(obj, list):
            return [rebuild(v, f"{prefix}[{i}]") for i, v in enumerate(obj)]
        if isinstance(obj, str):
            return known_th.get(prefix, obj)
        return obj

    merged_obj = rebuild(en_current_obj)
    thai_data = (json.dumps(merged_obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    # Validate merged th.json against current en.json before touching live files
    with tempfile.NamedTemporaryFile(prefix="serpantinum-th-check-", suffix=".json", delete=False) as tf:
        tf.write(thai_data)
        tmp_th_path = Path(tf.name)
    try:
        val_res = subprocess.run(
            [sys.executable, str(VALIDATOR), str(english), str(tmp_th_path)],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        print(val_res.stdout, end="")
        if val_res.returncode != 0:
            fail("generated th.json failed validation; no live files were changed")
    finally:
        if tmp_th_path.exists():
            tmp_th_path.unlink()

    if args.dry_run:
        log(f"Dry run complete. Would install th.json ({len(known_th)}/{len(en_current_flat)} Thai, {remaining_pending} pending).")
        return

    # Save auto-translation cache if updated
    if newly_translated:
        save_json_atomic(AUTO_CACHE_FILE, auto_cache)

    new_th_hash = sha256_bytes(thai_data)
    th_needs_write = (not thai.exists()) or (sha256_file(thai) != new_th_hash)
    qml_needs_write = qml_patched is not None

    if qml_needs_write:
        backup_once(qml, BACKUPS / tree_id)
        qml_mode = stat.S_IMODE(qml.stat().st_mode)
        atomic_write(qml, qml_patched, qml_mode)
        log("Updated language selector (I18n.qml).")

    if th_needs_write:
        atomic_write(thai, thai_data, 0o444)
        log("Installed updated th.json.")

    # Back off only when the translator could not complete its requests.
    # If the per-run key cap was reached with a healthy service, the timer can
    # pick up the remaining work on its next run without waiting 30 minutes.
    next_retry_after = retry_after
    if not args.no_translate and pending_items and not cooldown_active:
        if attempted_translate and (not network_ok or not newly_translated):
            next_retry_after = now_ts + RETRY_COOLDOWN_SECONDS
        elif network_ok:
            next_retry_after = 0
    elif not pending_items:
        next_retry_after = 0

    state = {
        "version": version,
        "tree": tree_id,
        "english_sha256": actual_en_hash,
        "snapshot_used": snapshot_path.name,
        "snapshot_sha256": snapshot_hash,
        "thai_sha256": new_th_hash,
        "total_strings": len(en_current_flat),
        "translated_strings": len(known_th),
        "pending_count": remaining_pending,
        "last_translate_attempt": now_ts if attempted_translate else last_attempt,
        "translation_retry_after": next_retry_after,
        "translation_retry_reason": "translation_failed" if next_retry_after > now_ts else None,
        "status": "installed" if remaining_pending == 0 else "installed_with_fallback",
    }
    save_json_atomic(STATE_FILE, state)

    if remaining_pending == 0:
        log(f"SUCCESS: Thai language installed for {version} (100% synced, {len(en_current_flat)} strings).")
    else:
        log(
            f"SUCCESS: Thai language installed for {version} "
            f"({len(known_th)}/{len(en_current_flat)} translated, {remaining_pending} pending auto-translation)."
        )


if __name__ == "__main__":
    main()
