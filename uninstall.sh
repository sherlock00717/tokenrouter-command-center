#!/usr/bin/env bash
# uninstall.sh — remove TokenRouter Command Center service and desktop integration.
#
# Default: stops/disables the service and removes the systemd unit, desktop
#          entry, icons, and caches. Keeps your data directory and the app.
# --purge: also deletes the installed app directory and the data directory
#          (database, keys, backups). Asks for confirmation unless --yes is given.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
APP_DIR="$SCRIPT_DIR"

SERVICE="tokenrouter-command-center.service"
UNIT_DIR="$HOME/.config/systemd/user"
UNIT_FILE="$UNIT_DIR/$SERVICE"
WANTS_LINK="$UNIT_DIR/default.target.wants/$SERVICE"
DATA_BASE="$HOME/.local/share"
ICON_NAME="tokenrouter-command-center"
ICON_THEME_DIR="$DATA_BASE/icons/hicolor"
APPLICATIONS_DIR="$DATA_BASE/applications"
DESKTOP_FILE="$APPLICATIONS_DIR/$ICON_NAME.desktop"
ICON_SVG="$ICON_THEME_DIR/scalable/apps/$ICON_NAME.svg"
ICON_PNG="$ICON_THEME_DIR/256x256/apps/$ICON_NAME.png"
TARGET_APP="$HOME/Applications/tokenrouter-command-center"
CLI_LINK="$HOME/.local/bin/tokenrouter-ctl"

DATA_DIR="${TRCC_HOME:-$HOME/.local/share/tokenrouter-command-center}"
if [[ "$DATA_DIR" == "~"* ]]; then
  DATA_DIR="$HOME${DATA_DIR#\~}"
fi
DATA_DIR="${DATA_DIR%/}"
if [[ -d "$DATA_DIR" ]]; then
  DATA_DIR="$(cd "$DATA_DIR" && pwd -P)"
fi

info() { printf '%s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
err()  { printf 'error: %s\n' "$*" >&2; }
die()  { err "$*"; exit 1; }

usage() {
  cat <<EOF
Usage: $(basename "$0") [OPTIONS]

Remove the TokenRouter Command Center systemd user service, desktop entry,
icons, and desktop/icon caches.

Options:
  --purge        Also delete the installed application directory
                 ($TARGET_APP) and the data directory ($DATA_DIR),
                 including the database, keys, and backups. Prompts for
                 confirmation unless --yes is given.
  -y, --yes      Skip the --purge confirmation prompt (non-interactive).
  -h, --help     Show this help.

Without --purge, your data (database, keys, backups) and application files
are preserved. Project source directories outside the install target are never
removed.
EOF
}

PURGE=0
ASSUME_YES=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --purge) PURGE=1 ;;
    -y|--yes|--force) ASSUME_YES=1 ;;
    -h|--help) usage; exit 0 ;;
    *)
      err "Unknown option: $1"
      usage >&2
      exit 2
      ;;
  esac
  shift
done

if [[ "$PURGE" -eq 1 ]]; then
  cat <<EOF
WARNING: --purge permanently deletes:
  - Installed application: $TARGET_APP
  - Data directory:        $DATA_DIR
    (data.db, master.key, gateway.key, launcher.key, backups/)
This cannot be undone. Create a backup first if you might need your data:
  $APP_DIR/scripts/tokenrouter-ctl backup
EOF
  if [[ "$ASSUME_YES" -ne 1 ]]; then
    if [[ ! -t 0 ]]; then
      die "--purge needs confirmation, but stdin is not a terminal. Re-run with: $0 --purge --yes"
    fi
    printf 'Type "purge" to confirm permanent deletion: '
    answer=""
    IFS= read -r answer || true
    if [[ "$answer" != "purge" && "$answer" != "yes" ]]; then
      info "Aborted. Nothing was removed."
      exit 1
    fi
  fi
fi

# --- 1. Stop and disable the user service -----------------------------------
info "Stopping and disabling $SERVICE ..."
if command -v systemctl >/dev/null 2>&1; then
  if systemctl --user show-environment >/dev/null 2>&1; then
    systemctl --user disable --now "$SERVICE" >/dev/null 2>&1 || true
    systemctl --user stop "$SERVICE" >/dev/null 2>&1 || true
  else
    warn "systemd user bus is unavailable; could not stop or disable the service via systemctl."
  fi
else
  warn "systemctl was not found; skipping service stop/disable."
fi

# --- 2. Remove unit, desktop entry, icons -----------------------------------
remove_path() {
  local path="$1"
  if [[ -e "$path" || -L "$path" ]]; then
    rm -f -- "$path"
    info "Removed: $path"
  fi
}

remove_path "$UNIT_FILE"
# Safety net for a stale enable symlink if the user bus was unavailable.
remove_path "$WANTS_LINK"

if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
  systemctl --user daemon-reload >/dev/null 2>&1 || true
  systemctl --user reset-failed "$SERVICE" >/dev/null 2>&1 || true
fi

remove_path "$DESKTOP_FILE"
remove_path "$ICON_SVG"
remove_path "$ICON_PNG"

if [[ -L "$CLI_LINK" ]]; then
  cli_link_target="$(readlink -f "$CLI_LINK" 2>/dev/null || true)"
  target_real="$(readlink -f "$TARGET_APP" 2>/dev/null || true)"
  if [[ "$cli_link_target" == "$APP_DIR/scripts/tokenrouter-ctl" || ( -n "$target_real" && "$cli_link_target" == "$target_real/scripts/tokenrouter-ctl" ) || "$cli_link_target" == "$TARGET_APP/scripts/tokenrouter-ctl" ]]; then
    remove_path "$CLI_LINK"
  else
    warn "Left CLI link unchanged: $CLI_LINK -> $cli_link_target"
  fi
fi

# --- 3. Refresh desktop/icon caches -----------------------------------------
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$ICON_THEME_DIR" >/dev/null 2>&1 || true
fi
if command -v kbuildsycoca6 >/dev/null 2>&1; then
  kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
fi

# --- 4. Optional purge ------------------------------------------------------
if [[ "$PURGE" -eq 1 ]]; then
  if [[ -e "$TARGET_APP" || -L "$TARGET_APP" ]]; then
    rm -rf -- "$TARGET_APP"
    info "Removed application: $TARGET_APP"
  else
    info "Application directory not present: $TARGET_APP"
  fi
  if [[ -e "$DATA_DIR" || -L "$DATA_DIR" ]]; then
    rm -rf -- "$DATA_DIR"
    info "Removed data directory: $DATA_DIR"
  else
    info "Data directory not present: $DATA_DIR"
  fi
  if [[ -d "$APP_DIR" && "$APP_DIR" != "$TARGET_APP" && "$APP_DIR" != "$TARGET_APP/"* ]]; then
    info "Left project source directory untouched: $APP_DIR"
  fi
  info ""
  info "Uninstall complete (--purge): service, launcher, icons, app, and data were removed."
else
  info ""
  info "Uninstall complete. Service, launcher, icons, and caches were removed."
  info "Kept application: $APP_DIR"
  info "Kept data:        $DATA_DIR"
  info "  (database, master.key, gateway.key, launcher.key, backups/)"
  info ""
  info "To remove the app and data as well, run: $0 --purge --yes"
fi
info "Hermes configuration was not touched."
