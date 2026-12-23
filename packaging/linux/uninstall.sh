#!/usr/bin/env bash
# Remove Zazen from this account. Your data (chats, settings, models) stays unless you pass --data.
set -euo pipefail
ROOT="${ZAZEN_HOME:-$HOME/.local/share/zazen}"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}"
[ -f "$ROOT/app/backend/zazen_cli.py" ] || { echo "Zazen isn't installed in $ROOT" >&2; exit 1; }
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
systemctl --user disable --now zazen.service 2>/dev/null || true
rm -f "$CONF/systemd/user/zazen.service" "$HOME/.local/bin/zazen"
systemctl --user daemon-reload 2>/dev/null || true
rm -rf "$ROOT/app" "$ROOT/venv" "$ROOT/uv" "$ROOT/python" "$ROOT/node"
if [ "${1:-}" = --data ]; then
  read -r -p "Delete all chats, settings and models in $ROOT/data for good? Type yes: " a
  [ "$a" = yes ] && rm -rf "$ROOT/data" "$CONF/zazen" && echo "Data deleted."
else
  echo "Your data is still in $ROOT/data (and $CONF/zazen/env)."
fi
echo "Zazen is removed. The files the agent made for you in ~/zazen were not touched."
