#!/usr/bin/env bash
set -euo pipefail

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
PACKAGE_DIR="$DATA_HOME/serpantinum-thai"
SERVICE_DIR="$CONFIG_HOME/systemd/user"

if command -v systemctl >/dev/null 2>&1; then
    systemctl --user disable --now serpantinum-thai.timer >/dev/null 2>&1 || true
fi
rm -f "$SERVICE_DIR/serpantinum-thai.service" "$SERVICE_DIR/serpantinum-thai.timer"
if command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload >/dev/null 2>&1 || true
fi

if [[ -L "$PACKAGE_DIR" ]]; then
    echo "Refusing to remove a symlink at $PACKAGE_DIR" >&2
    exit 1
fi
rm -rf -- "$PACKAGE_DIR"
echo "Automatic Thai update service and package removed."
echo "Existing Thai files inside Serpantinum version folders were left in place."
