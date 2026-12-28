#!/usr/bin/env bash
set -euo pipefail

SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
STATE_HOME="${XDG_STATE_HOME:-$HOME/.local/state}"
PACKAGE_DIR="$DATA_HOME/serpantinum-thai"
SERVICE_DIR="$CONFIG_HOME/systemd/user"
PYTHON_BIN="$(command -v python3)"

for required in tools/install-thai.py tools/validate-th.py locales/th.json upstream; do
    if [[ ! -e "$SOURCE_DIR/$required" ]]; then
        echo "Missing package file: $required" >&2
        exit 1
    fi
done

mkdir -p "$DATA_HOME" "$SERVICE_DIR"
if [[ -L "$PACKAGE_DIR" ]]; then
    echo "Refusing to install through a symlink: $PACKAGE_DIR" >&2
    exit 1
fi
mkdir -p "$PACKAGE_DIR"
if [[ "$SOURCE_DIR" != "$PACKAGE_DIR" ]]; then
    cp -a "$SOURCE_DIR/tools" "$SOURCE_DIR/locales" "$SOURCE_DIR/upstream" "$SOURCE_DIR/patches" "$PACKAGE_DIR/"
    cp -f "$SOURCE_DIR/README.md" "$PACKAGE_DIR/README.md"
    cp -f "$SOURCE_DIR/NOTICE.txt" "$PACKAGE_DIR/NOTICE.txt"
fi

echo "Installing Thai translation for the current Serpantinum version..."
"$PYTHON_BIN" "$PACKAGE_DIR/tools/install-thai.py"

"$PYTHON_BIN" - "$SERVICE_DIR" "$PACKAGE_DIR" "$DATA_HOME" "$STATE_HOME" "$PYTHON_BIN" <<'PY'
from pathlib import Path
import sys

service_dir, package_dir, data_home, state_home = map(Path, sys.argv[1:5])
python_bin = sys.argv[5]

def quote_systemd(value: str) -> str:
    value = value.replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{value}"'

service = "\n".join([
    "[Unit]",
    "Description=Keep Serpantinum Thai translation in sync with updates",
    "After=default.target",
    "",
    "[Service]",
    "Type=oneshot",
    f"Environment={quote_systemd('XDG_DATA_HOME=' + str(data_home))}",
    f"Environment={quote_systemd('XDG_STATE_HOME=' + str(state_home))}",
    f"ExecStart={quote_systemd(python_bin)} {quote_systemd(str(package_dir / 'tools/install-thai.py'))}",
    "",
])
timer = "\n".join([
    "[Unit]",
    "Description=Check Serpantinum for Thai translation updates",
    "",
    "[Timer]",
    "OnBootSec=2min",
    "OnUnitActiveSec=10min",
    "Unit=serpantinum-thai.service",
    "",
    "[Install]",
    "WantedBy=timers.target",
    "",
])
(service_dir / "serpantinum-thai.service").write_text(service, encoding="utf-8")
(service_dir / "serpantinum-thai.timer").write_text(timer, encoding="utf-8")
PY

if command -v systemctl >/dev/null 2>&1 && systemctl --user daemon-reload >/dev/null 2>&1; then
    if systemctl --user enable --now serpantinum-thai.timer; then
        echo "Automatic updates enabled (systemd user timer, every 10 minutes)."
    else
        echo "Translation installed. Could not start the user timer in this session."
        echo "Run: systemctl --user enable --now serpantinum-thai.timer"
    fi
else
    echo "Translation installed. No usable systemd user manager was found."
    echo "Run this periodically to sync translations:"
    echo "  python3 '$PACKAGE_DIR/tools/install-thai.py'"
fi

echo "Choose ไทย in Serpantinum Settings → General → Language."
