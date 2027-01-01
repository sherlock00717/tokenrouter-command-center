#!/bin/sh
# AppRun for the TokenRouter Command Center AppImage.
# First run installs the app into ~/Applications, sets up dependencies, writes
# the desktop launcher and systemd user service, and starts the app.
set -eu

APPDIR="${APPDIR:-$(cd "$(dirname "$0")" && pwd)}"
SRC="$APPDIR/usr/share/tokenrouter-command-center"
export PATH="$APPDIR/usr/bin:$PATH"
export TRCC_RUNTIME_ONLY=1
export TRCC_PREBUILT_FRONTEND=1
export TRCC_REBUILD_FRONTEND=0

case "${1:-}" in
  --version)
    printf 'TokenRouter Command Center %s\n' "$(sed -n '1p' "$SRC/VERSION" 2>/dev/null | tr -d '[:space:]' || echo unknown)"
    exit 0
    ;;
  --help|-h)
    cat <<'EOF'
TokenRouter Command Center AppImage

Run with no options to install (first run) and open the app.
The app is installed to ~/Applications/tokenrouter-command-center.
Data stays in ~/.local/share/tokenrouter-command-center.

Options:
  --version   Show the app version
  --help      Show this help
EOF
    exit 0
    ;;
esac

DATA_DIR="${TRCC_HOME:-$HOME/.local/share/tokenrouter-command-center}"
mkdir -p "$DATA_DIR" "$DATA_DIR/backups"
LOG="$DATA_DIR/appimage-setup.log"
APP_DIR="$HOME/Applications/tokenrouter-command-center"
CTL="$APP_DIR/scripts/tokenrouter-ctl"

needs_setup=1
if [ -x "$APP_DIR/.venv/bin/python" ] && [ -f "$APP_DIR/frontend/dist/index.html" ] && [ -x "$CTL" ]; then
  if "$APP_DIR/.venv/bin/python" -c 'import fastapi, uvicorn, httpx, cryptography, pydantic, socksio' >/dev/null 2>&1; then
    needs_setup=0
  fi
fi

if [ "$needs_setup" -eq 1 ]; then
  if command -v notify-send >/dev/null 2>&1; then
    notify-send "TokenRouter Command Center" "Installing dependencies and setting up the app. This can take a minute." || true
  fi
  if ! "$SRC/install.sh" >"$LOG" 2>&1; then
    msg="Setup failed. See $LOG"
    if command -v notify-send >/dev/null 2>&1; then
      notify-send "TokenRouter Command Center" "$msg" || true
    fi
    if command -v xdg-open >/dev/null 2>&1; then
      xdg-open "$LOG" >/dev/null 2>&1 || true
    fi
    printf '%s\n' "$msg" >&2
    tail -n 40 "$LOG" >&2 || true
    exit 1
  fi
fi

# Try to bring up a local Ollama user service when it is installed. This is
# best effort; the app still starts when Ollama is absent.
if command -v systemctl >/dev/null 2>&1; then
  systemctl --user start ollama >/dev/null 2>&1 || true
fi

if [ "${TRCC_APPIMAGE_NO_OPEN:-0}" = "1" ]; then
  exit 0
fi

trigger_local_setup() {
  command -v curl >/dev/null 2>&1 || return 0
  [ -r "$DATA_DIR/gateway.key" ] || return 0
  key="$(tr -d '[:space:]' < "$DATA_DIR/gateway.key")"
  [ -n "$key" ] || return 0
  status="$(printf 'header = "Authorization: Bearer %s"\n' "$key" | \
    curl -fsS --noproxy '*' --max-time 15 --config - "http://127.0.0.1:4000/api/local-llm/setup" 2>/dev/null)" || return 0
  case "$status" in
    *'"ready":true'*) return 0 ;;
  esac
  printf 'header = "Authorization: Bearer %s"\n' "$key" | \
    curl -fsS --noproxy '*' --max-time 15 --config - -X POST \
    "http://127.0.0.1:4000/api/local-llm/setup" >/dev/null 2>&1 || true
}

if [ -x "$CTL" ]; then
  "$CTL" start >/dev/null 2>&1 || true
  trigger_local_setup
  exec "$CTL" app
fi
printf 'App installed, but the launcher was not found at %s\n' "$CTL" >&2
exit 1
