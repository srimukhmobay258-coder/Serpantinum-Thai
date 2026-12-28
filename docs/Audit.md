# Serpantinum Thai — release audit

The repository now contains a user-level Linux installer and an auto-update
timer package. It does not require root access.

## Package contents

- `locales/th.json` — reviewed Thai baseline for Serpantinum 2.8.0
- `upstream/en-2.7.2.json` and `upstream/en-2.8.0.json` — English snapshots used
  to recognize exact source versions and retain matching translations
- `tools/install-thai.py` — installs the current locale and syncs later versions
- `tools/validate-th.py` — checks key structure and `{placeholder}` parity
- `install.sh` and `uninstall.sh` — portable package and systemd user timer setup

## Runtime behavior

The installer follows `XDG_DATA_HOME` and `XDG_STATE_HOME`, defaulting to
`~/.local/share` and `~/.local/state`. A systemd user timer checks every ten
minutes. It keeps approved strings when the English source is unchanged and
machine-translates new or changed strings through Google's Translate endpoint.
Failed translations use English temporarily and retry later.

The updater writes a version tree only after validating the generated JSON. It
backs up `I18n.qml` before adding the Thai selector entry. Upstream or user-owned
`th.json` files with an unrecognized hash are left untouched.

## Scope and limitations

- Supports Serpantinum's versioned user installation with `current` pointing
  into `versions/`.
- Automatic checks need a systemd user manager. Other Linux setups can run the
  Python updater manually after an update.
- Translating new strings needs internet access. Source UI strings go to the
  public Google Translate endpoint; no API key is used.
- Machine-translated new text may need a Thai-language review.
- Uninstalling removes the timer and package copy but leaves locale files and
  selector changes inside Serpantinum version folders.
