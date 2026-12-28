# Serpantinum Thai

Community Thai translation and user-level installer for Serpantinum on Linux.

## วิธีติดตั้ง (ภาษาไทย)

1. ดาวน์โหลดและแตกไฟล์ `Serpantinum-Thai-2.8.0.zip`
2. เปิดเทอร์มินัลในโฟลเดอร์ที่แตกไฟล์ แล้วรัน `./install.sh`
3. ใน Serpantinum เลือก **Settings → General → Language → ไทย**

ตัวติดตั้งไม่ใช้ `sudo` และตั้ง systemd user timer ให้ตรวจรุ่นใหม่ทุก 10 นาที
ข้อความใหม่จะแปลผ่าน Google Translate; ต้องใช้อินเทอร์เน็ตและคำแปลอัตโนมัติอาจ
ต้องตรวจสำนวนอีกครั้ง วิธีถอนตัวติดตั้งคือรัน `./uninstall.sh`

The package supports Serpantinum's versioned user installation under
`$XDG_DATA_HOME/serpantinum` (default: `~/.local/share/serpantinum`). It does not
require root access and does not modify system-wide files.

## Install

Download and extract the release ZIP, open a terminal in the extracted folder,
then run:

```bash
./install.sh
```

The installer copies the package to `$XDG_DATA_HOME/serpantinum-thai`, validates
the translation against the installed English locale, installs Thai, and adds
**ไทย** to the language selector. If a systemd user manager is available, it
enables a user timer that checks for Serpantinum version changes every ten
minutes. No `sudo` is used.

Select **Settings → General → Language → ไทย** in Serpantinum. If the shell was
already running during installation, restart or reload it once.

## Automatic translation updates

When a new Serpantinum version becomes current, the updater reuses Thai strings
whose English source is unchanged. It translates new or changed English strings
to Thai, checks JSON keys and placeholders, then writes the locale atomically.
If translation is unavailable, English is used for those strings temporarily
and the timer retries later.

New strings are sent to Google's public Translate endpoint for machine
translation. The package does not need an API key. `trans` is used as a fallback
when installed. Use `--no-translate` to skip translation requests for a manual
run:

```bash
python3 "${XDG_DATA_HOME:-$HOME/.local/share}/serpantinum-thai/tools/install-thai.py" --no-translate
```

The translation service is not part of Serpantinum and machine-translated text
may need review for tone or context. Existing approved Thai strings are kept
when their English source has not changed.

## Check or retry

```bash
python3 "${XDG_DATA_HOME:-$HOME/.local/share}/serpantinum-thai/tools/install-thai.py" --dry-run --no-translate
python3 "${XDG_DATA_HOME:-$HOME/.local/share}/serpantinum-thai/tools/install-thai.py" --force-retry
```

The validator can also be run directly:

```bash
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
python3 "$DATA_HOME/serpantinum-thai/tools/validate-th.py" \
  "$DATA_HOME/serpantinum/current/src/assets/languages/en.json" \
  "$DATA_HOME/serpantinum/current/src/assets/languages/th.json"
```

## Uninstall

Run `./uninstall.sh` from the extracted release folder. This disables the
automatic update timer and removes the package copy. It leaves already-installed
Thai locale files and language-selector changes inside Serpantinum version
folders in place.

## Requirements and scope

- Python 3 and Bash
- A versioned Serpantinum user installation with a `current` symlink into
  `versions/`
- systemd user manager for automatic checking; without it, run the updater
  manually after Serpantinum updates
- Internet access for automatic translation of newly added or changed strings

The included reviewed Thai baseline is based on Serpantinum 2.8.0. The updater
checks the installed English locale and handles later versions incrementally.
This is a community package and is not an official Serpantinum release.
