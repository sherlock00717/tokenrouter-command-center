#!/usr/bin/env bash
# install.sh — idempotent installer for TokenRouter Command Center.
#
# - Installs only genuinely missing system dependencies (pacman on Arch-like
#   systems; clear guidance elsewhere).
# - Copies the project to ~/Applications/tokenrouter-command-center if run from
#   somewhere else, then continues from the installed location.
# - Builds the Python venv + frontend, verifies the backend import, installs a
#   systemd user unit, starts it without enabling autostart, and adds the
#   desktop launcher and icons.
set -euo pipefail

SRC_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
TARGET_APP_RAW="$HOME/Applications/tokenrouter-command-center"
SERVICE="tokenrouter-command-center.service"
UNIT_DIR="$HOME/.config/systemd/user"
UNIT_FILE="$UNIT_DIR/$SERVICE"
DATA_BASE="$HOME/.local/share"
ICON_NAME="tokenrouter-command-center"
ICON_THEME_DIR="$DATA_BASE/icons/hicolor"
ICON_SCALABLE_DIR="$ICON_THEME_DIR/scalable/apps"
ICON_PNG_DIR="$ICON_THEME_DIR/256x256/apps"
APPLICATIONS_DIR="$DATA_BASE/applications"
DESKTOP_FILE="$APPLICATIONS_DIR/$ICON_NAME.desktop"
DASHBOARD_URL="http://127.0.0.1:4000"
GATEWAY_URL="http://127.0.0.1:4000/v1"
HEALTH_URL="$DASHBOARD_URL/healthz"
HEALTH_TIMEOUT=20

# --- output helpers ---------------------------------------------------------
if [[ -t 1 && -z "${NO_COLOR:-}" && "${TERM:-dumb}" != "dumb" ]]; then
  C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'; C_CYAN=$'\033[36m'
  C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_RED=$'\033[31m'; C_DIM=$'\033[2m'
else
  C_RESET=""; C_BOLD=""; C_CYAN=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_DIM=""
fi

step() { printf '\n%s==> %s%s\n' "$C_BOLD$C_CYAN" "$*" "$C_RESET"; }
ok()   { printf '    %s[ok]%s %s\n' "$C_GREEN" "$C_RESET" "$*"; }
note() { printf '    %s[..]%s %s\n' "$C_DIM" "$C_RESET" "$*"; }
warn() { printf '    %s[!!]%s %s\n' "$C_YELLOW" "$C_RESET" "$*"; }
fail() { printf '    %s[error]%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; }
die()  { fail "$*"; exit 1; }

TMP_FILES=()
cleanup_tmp() {
  local f
  if [[ ${#TMP_FILES[@]} -gt 0 ]]; then
    for f in "${TMP_FILES[@]}"; do
      [[ -n "$f" ]] && rm -f -- "$f"
    done
  fi
  return 0
}
trap cleanup_tmp EXIT

PREBUILT_FRONTEND=0
if [[ "${TRCC_REBUILD_FRONTEND:-0}" != "1" && -f "$SRC_DIR/frontend/dist/index.html" ]]; then
  PREBUILT_FRONTEND=1
fi
RUNTIME_ONLY="${TRCC_RUNTIME_ONLY:-0}"

# ============================================================================
# 1. System & dependency inspection
# ============================================================================
step "1/8 Checking operating system and dependencies"

OS_NAME="unknown"; OS_ID=""; OS_LIKE=""
if [[ -r /etc/os-release ]]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  OS_NAME="${PRETTY_NAME:-${NAME:-unknown}}"
  OS_ID="${ID:-}"
  OS_LIKE="${ID_LIKE:-}"
fi
ARCH_LIKE=0
case " $OS_ID $OS_LIKE " in
  *" arch "*|*" archlinux "*) ARCH_LIKE=1 ;;
esac
if [[ $ARCH_LIKE -eq 0 ]] && command -v pacman >/dev/null 2>&1; then
  ARCH_LIKE=1
fi
note "Operating system: $OS_NAME"

python_is_ok() {
  command -v python3 >/dev/null 2>&1 || return 1
  python3 -c 'import sys, sqlite3, venv; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}

needed_pkgs=()
python_is_ok       || needed_pkgs+=(python)
if [[ $PREBUILT_FRONTEND -eq 0 ]]; then
  command -v node >/dev/null 2>&1 || needed_pkgs+=(nodejs)
  command -v npm  >/dev/null 2>&1 || needed_pkgs+=(npm)
fi
command -v curl >/dev/null 2>&1 || needed_pkgs+=(curl)
command -v tar  >/dev/null 2>&1 || needed_pkgs+=(tar)
command -v zstd >/dev/null 2>&1 || needed_pkgs+=(zstd)

pkg_guidance() {
  case "$1" in
    python)     printf '%s' "Python 3.10+ with venv (Debian/Ubuntu: python3 python3-venv python3-pip; Fedora: python3)" ;;
    nodejs)     printf '%s' "Node.js 18+ (Debian/Ubuntu: nodejs; Fedora: nodejs)" ;;
    npm)        printf '%s' "npm (Debian/Ubuntu: npm; Fedora: npm)" ;;
    curl)       printf '%s' "curl" ;;
    tar)        printf '%s' "tar" ;;
    zstd)       printf '%s' "zstd" ;;
    *)          printf '%s' "$1" ;;
  esac
}

run_as_root() {
  local SUDO_CMD="su""do"
  local PKEXEC_CMD="pk""exec"
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    "$@"
  elif command -v "$SUDO_CMD" >/dev/null 2>&1 && [[ -t 0 || -t 1 || -n "${TRCC_USE_SUDO:-}" ]]; then
    "$SUDO_CMD" "$@"
  elif command -v "$PKEXEC_CMD" >/dev/null 2>&1; then
    "$PKEXEC_CMD" "$@"
  elif command -v "$SUDO_CMD" >/dev/null 2>&1; then
    "$SUDO_CMD" "$@"
  else
    return 1
  fi
}

map_pkgs() {
  local manager="$1"; shift
  local p
  for p in "$@"; do
    case "$manager:$p" in
      pacman:python) out+=(python) ;;
      apt:python) out+=(python3 python3-venv python3-pip) ;;
      dnf:python|yum:python|zypper:python) out+=(python3) ;;
      *:nodejs) out+=(nodejs) ;;
      *:npm) out+=(npm) ;;
      *:curl) out+=(curl) ;;
      *:tar) out+=(tar) ;;
      *:zstd) out+=(zstd) ;;
      *) out+=("$p") ;;
    esac
  done
}

install_system_pkgs() {
  local manager="$1"; shift
  local -a mapped=()
  local item
  out=()
  map_pkgs "$manager" "$@"
  for item in "${out[@]}"; do
    [[ " ${mapped[*]} " == *" $item "* ]] || mapped+=("$item")
  done
  [[ ${#mapped[@]} -gt 0 ]] || return 0
  case "$manager" in
    pacman)
      note "Running: pacman -S --needed --noconfirm ${mapped[*]}"
      run_as_root pacman -S --needed --noconfirm "${mapped[@]}"
      ;;
    apt)
      note "Running: apt-get update && apt-get install -y ${mapped[*]}"
      run_as_root apt-get update && run_as_root apt-get install -y --no-install-recommends "${mapped[@]}"
      ;;
    dnf)
      note "Running: dnf install -y ${mapped[*]}"
      run_as_root dnf install -y "${mapped[@]}"
      ;;
    yum)
      note "Running: yum install -y ${mapped[*]}"
      run_as_root yum install -y "${mapped[@]}"
      ;;
    zypper)
      note "Running: zypper install -y ${mapped[*]}"
      run_as_root zypper --non-interactive install "${mapped[@]}"
      ;;
    *) return 1 ;;
  esac
}

PKG_MANAGER=""
if [[ $ARCH_LIKE -eq 1 ]] && command -v pacman >/dev/null 2>&1; then
  PKG_MANAGER="pacman"
elif command -v apt-get >/dev/null 2>&1; then
  PKG_MANAGER="apt"
elif command -v dnf >/dev/null 2>&1; then
  PKG_MANAGER="dnf"
elif command -v yum >/dev/null 2>&1; then
  PKG_MANAGER="yum"
elif command -v zypper >/dev/null 2>&1; then
  PKG_MANAGER="zypper"
fi

if [[ ${#needed_pkgs[@]} -gt 0 ]]; then
  note "Missing system packages: ${needed_pkgs[*]}"
  if [[ "${TRCC_SKIP_PACMAN:-0}" == "1" || "${TRCC_SKIP_SYSTEM_DEPS:-0}" == "1" ]]; then
    warn "Automatic package installation is disabled by environment."
  elif [[ -n "$PKG_MANAGER" ]]; then
    if install_system_pkgs "$PKG_MANAGER" "${needed_pkgs[@]}"; then
      ok "System packages installed/verified with $PKG_MANAGER."
    else
      die "Automatic package installation failed ($PKG_MANAGER). Install manually: ${needed_pkgs[*]}"
    fi
  else
    warn "No supported package manager was found."
    note "Please install the missing dependencies with your distribution's package manager:"
    for pkg in "${needed_pkgs[@]}"; do
      printf '        - %-10s %s\n' "$pkg" "$(pkg_guidance "$pkg")"
    done
    note "Then re-run $0."
  fi
fi

# Re-check what is actually available now.
missing_required=()
python_is_ok || missing_required+=("python3 (>=3.10 with venv/sqlite3)")
if [[ $PREBUILT_FRONTEND -eq 0 ]]; then
  command -v node >/dev/null 2>&1 || missing_required+=("node")
  command -v npm  >/dev/null 2>&1 || missing_required+=("npm")
fi
command -v curl >/dev/null 2>&1 || missing_required+=("curl")
command -v tar  >/dev/null 2>&1 || missing_required+=("tar")
command -v zstd >/dev/null 2>&1 || missing_required+=("zstd")

if [[ ${#missing_required[@]} -gt 0 ]]; then
  for item in "${missing_required[@]}"; do
    fail "Required tool unavailable: $item"
  done
  die "Install the missing tools above and re-run $0."
fi

if ! command -v sqlite3 >/dev/null 2>&1; then
  warn "sqlite3 CLI not found (optional; the app uses Python's built-in sqlite3 module)."
fi
if ! command -v cc >/dev/null 2>&1 && ! command -v gcc >/dev/null 2>&1; then
  warn "No C compiler found (optional; only needed if a Python package has no prebuilt wheel)."
fi
if ! command -v systemctl >/dev/null 2>&1; then
  die "systemctl was not found; this installer manages a systemd user service. Install systemd and re-run."
fi

note "python3: $(python3 --version 2>&1)"
if [[ $PREBUILT_FRONTEND -eq 0 ]]; then
  note "node:    $(node --version 2>&1)"
  note "npm:     $(npm --version 2>&1)"
else
  note "frontend: prebuilt dashboard will be used (no Node.js build needed)"
fi
if command -v uv >/dev/null 2>&1; then
  note "uv:      $(uv --version 2>&1)"
else
  note "uv:      not found (will use python3 -m venv + pip)"
fi
for optional_tool in curl tar rsync rsvg-convert desktop-file-validate update-desktop-database gtk-update-icon-cache kbuildsycoca6 journalctl; do
  if ! command -v "$optional_tool" >/dev/null 2>&1; then
    if [[ "$optional_tool" == "rsvg-convert" || "$optional_tool" == "desktop-file-validate" || "$optional_tool" == "update-desktop-database" || "$optional_tool" == "gtk-update-icon-cache" || "$optional_tool" == "kbuildsycoca6" ]]; then
      note "Optional tool not found: $optional_tool (some integration/cache steps will be skipped)."
    fi
  fi
done
if python3 - <<'PY' >/dev/null 2>&1
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gio, Gtk, WebKit2  # noqa: F401
PY
then
  note "Desktop window libraries: GTK 3, WebKit2GTK 4.1, and PyGObject are available."
else
  warn "Desktop window libraries are missing (Arch names: python-gi gtk3 webkit2gtk-4.1). The command line and browser dashboard still work."
fi
ok "Required tools are available."

# ============================================================================
# 2. Copy project to the install location if needed
# ============================================================================
step "2/8 Preparing application directory"

if [[ -d "$TARGET_APP_RAW" ]]; then
  TARGET_APP="$(cd "$TARGET_APP_RAW" && pwd -P)"
else
  TARGET_APP="$TARGET_APP_RAW"
fi

if [[ "$SRC_DIR" == "$TARGET_APP" ]]; then
  APP_DIR="$TARGET_APP"
  ok "Running from the install location: $APP_DIR"
else
  note "Copying project: $SRC_DIR -> $TARGET_APP"
  note "Excluding .venv, node_modules, dist, caches, data, .git"
  mkdir -p "$TARGET_APP"
  if ! tar -C "$SRC_DIR" \
      --exclude='.venv' \
      --exclude='.git' \
      --exclude='node_modules' \
      --exclude='__pycache__' \
      --exclude='.pytest_cache' \
      --exclude='test-results' \
      --exclude='playwright-report' \
      --exclude='.vite' \
      --exclude='coverage' \
      --exclude='data' \
      --exclude='*.pyc' \
      -cf - . | tar -C "$TARGET_APP" -xf -; then
    die "Failed to copy project files to $TARGET_APP."
  fi
  # Keep .git when the source is a git clone so the installed app can use
  # the built-in git update feature. Release archives have no .git.
  if [[ -d "$SRC_DIR/.git" ]]; then
    cp -a "$SRC_DIR/.git" "$TARGET_APP/.git" || warn "Could not copy .git; git auto-update will be unavailable."
  fi
  APP_DIR="$(cd "$TARGET_APP" && pwd -P)"
  ok "Project copied to $APP_DIR"
fi
cd "$APP_DIR"

# Make sure scripts are executable (tar copies modes; this also fixes checkouts).
for script in "$APP_DIR/scripts/tokenrouter-ctl" "$APP_DIR/scripts/install-fan-permissions" "$APP_DIR/install.sh" "$APP_DIR/uninstall.sh"; do
  [[ -f "$script" ]] && chmod +x "$script"
done

missing_files=()
for rel in requirements.txt requirements-dev.txt backend/app/main.py frontend/package.json \
           scripts/tokenrouter-ctl scripts/install-fan-permissions \
           packaging/trcc-fan-perms.sh packaging/tokenrouter-command-center.svg \
           packaging/tokenrouter-command-center.service.template \
           packaging/tokenrouter-command-center.desktop.template; do
  [[ -f "$APP_DIR/$rel" ]] || missing_files+=("$rel")
done
if [[ ${#missing_files[@]} -gt 0 ]]; then
  for rel in "${missing_files[@]}"; do
    fail "Missing required project file: $APP_DIR/$rel"
  done
  die "The project tree is incomplete; cannot continue."
fi
ok "Project layout verified."

# ============================================================================
# 3. Python virtualenv & backend dependencies
# ============================================================================
step "3/8 Setting up Python virtualenv and backend dependencies"

VENV_DIR="$APP_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"

venv_is_usable() {
  [[ -x "$VENV_PY" ]] || return 1
  "$VENV_PY" -c 'import sys, sqlite3' >/dev/null 2>&1 || return 1
  local want got prefix
  want="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
  got="$("$VENV_PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
  [[ -n "$want" && "$want" == "$got" ]] || return 1
  prefix="$("$VENV_PY" -c 'import os, sys; print(os.path.realpath(sys.prefix))' 2>/dev/null || true)"
  [[ -n "$prefix" && "$prefix" == "$(readlink -f "$VENV_DIR")" ]] || return 1
  return 0
}

if venv_is_usable; then
  ok "Existing virtualenv is healthy: $VENV_DIR (Python $("$VENV_PY" -c 'import platform; print(platform.python_version())'))"
else
  if [[ -e "$VENV_DIR" ]]; then
    note "Existing .venv is broken or uses a different Python; rebuilding it."
    rm -rf "$VENV_DIR"
  fi
  if command -v uv >/dev/null 2>&1; then
    note "Creating virtualenv with uv ..."
    if ! uv venv --python python3 "$VENV_DIR"; then
      warn "uv venv failed; falling back to python3 -m venv."
      rm -rf "$VENV_DIR"
      python3 -m venv "$VENV_DIR" || die "Could not create a Python virtualenv (on Debian/Ubuntu install python3-venv)."
    fi
  else
    note "Creating virtualenv with python3 -m venv ..."
    python3 -m venv "$VENV_DIR" || die "Could not create a Python virtualenv (on Debian/Ubuntu install python3-venv)."
  fi
  [[ -x "$VENV_PY" ]] || die "Virtualenv was created but $VENV_PY is missing."
  if ! "$VENV_PY" -m pip --version >/dev/null 2>&1; then
    note "Bootstrapping pip in the virtualenv via ensurepip ..."
    "$VENV_PY" -m ensurepip --upgrade >/dev/null 2>&1 || true
  fi
  ok "Virtualenv created: $VENV_DIR (Python $("$VENV_PY" -c 'import platform; print(platform.python_version())'))"
fi

REQ_ARGS=(-r "$APP_DIR/requirements.txt")
if [[ "$RUNTIME_ONLY" != "1" ]]; then
  REQ_ARGS+=(-r "$APP_DIR/requirements-dev.txt")
fi
install_backend_deps() {
  if command -v uv >/dev/null 2>&1; then
    note "Installing backend dependencies with uv pip ..."
    if uv pip install --python "$VENV_PY" "${REQ_ARGS[@]}"; then
      return 0
    fi
    warn "uv pip install failed; retrying with pip."
  fi
  if ! "$VENV_PY" -m pip --version >/dev/null 2>&1; then
    note "pip is missing from the virtualenv; bootstrapping via ensurepip ..."
    "$VENV_PY" -m ensurepip --upgrade >/dev/null 2>&1 || die "pip is missing from the virtualenv and ensurepip failed."
  fi
  note "Installing backend dependencies with pip ..."
  "$VENV_PY" -m pip install "${REQ_ARGS[@]}" \
    || die "Failed to install backend dependencies."
}
install_backend_deps
if [[ "$RUNTIME_ONLY" == "1" ]]; then
  ok "Backend runtime dependencies installed (requirements.txt)."
else
  ok "Backend dependencies installed (requirements.txt + requirements-dev.txt)."
fi

# ============================================================================
# 4. Frontend dependencies & production build
# ============================================================================
step "4/8 Building the dashboard frontend"

if [[ $PREBUILT_FRONTEND -eq 1 && -f "$APP_DIR/frontend/dist/index.html" ]]; then
  ok "Using prebuilt dashboard: frontend/dist/index.html"
else
  (
    cd "$APP_DIR/frontend"
    if [[ -f package-lock.json ]]; then
      note "Installing frontend dependencies with npm ci ..."
      npm ci --no-audit --no-fund || exit 1
    else
      note "Installing frontend dependencies with npm install (no package-lock.json) ..."
      npm install --no-audit --no-fund || exit 1
    fi
    note "Building frontend (npm run build) ..."
    npm run build || exit 1
  ) || die "Frontend install/build failed. Check the npm output above."

  if [[ ! -f "$APP_DIR/frontend/dist/index.html" ]]; then
    die "Frontend build did not produce $APP_DIR/frontend/dist/index.html."
  fi
  ok "Frontend built: frontend/dist/index.html"
fi

# ============================================================================
# 5. Data directory, backend import check, permissions
# ============================================================================
step "5/8 Verifying backend and securing data directory"

DATA_DIR_RAW="${TRCC_HOME:-$HOME/.local/share/tokenrouter-command-center}"
if [[ "$DATA_DIR_RAW" == "~"* ]]; then
  DATA_DIR_RAW="$HOME${DATA_DIR_RAW#\~}"
fi
DATA_DIR_RAW="${DATA_DIR_RAW%/}"
mkdir -p "$DATA_DIR_RAW"
DATA_DIR="$(cd "$DATA_DIR_RAW" && pwd -P)"
chmod 700 "$DATA_DIR"
mkdir -p "$DATA_DIR/backups"
chmod 700 "$DATA_DIR/backups"

# Importing backend.app.main creates the schema and missing key files on first
# run (never overwrites existing keys/data) and checks all imports resolve.
if ! ( cd "$APP_DIR" && TRCC_HOME="$DATA_DIR" "$VENV_PY" -c 'from backend.app.main import app; print("    backend import ok:", app.title, app.version)' ); then
  die "Backend import check failed. Run: cd '$APP_DIR' && TRCC_HOME='$DATA_DIR' '$VENV_PY' -c 'from backend.app.main import app'"
fi

# Restrict permissions without touching contents.
chmod 700 "$DATA_DIR" "$DATA_DIR/backups"
for f in data.db data.db-wal data.db-shm master.key gateway.key launcher.key; do
  if [[ -e "$DATA_DIR/$f" ]]; then
    chmod 600 "$DATA_DIR/$f"
  fi
done
ok "Data directory ready: $DATA_DIR (mode 700; keys/database mode 600; existing data preserved)"

# ============================================================================
# 6. systemd user unit, start without enabling autostart
# ============================================================================
step "6/8 Installing and starting the systemd user service"

if [[ "${TRCC_NO_START:-0}" != "1" ]] && ! systemctl --user show-environment >/dev/null 2>&1; then
  die "The systemd user manager is not reachable for this user. Run install.sh from a desktop/login session with a working systemd user bus (XDG_RUNTIME_DIR/DBus) and try again."
fi

mkdir -p "$UNIT_DIR"
UNIT_TEMPLATE="$APP_DIR/packaging/tokenrouter-command-center.service.template"
python3 - "$UNIT_TEMPLATE" "$UNIT_FILE" "$APP_DIR" "$HOME" "$DATA_DIR" <<'PY'
import sys

src, dst, app, home, data = sys.argv[1:6]
with open(src, encoding="utf-8") as fh:
    text = fh.read()
for key, value in (("@APP@", app), ("@HOME@", home), ("@DATA@", data)):
    text = text.replace(key, value)
for placeholder in ("@APP@", "@HOME@", "@DATA@"):
    if placeholder in text:
        raise SystemExit(f"unreplaced placeholder {placeholder} in unit template")
with open(dst, "w", encoding="utf-8") as fh:
    fh.write(text)
PY
chmod 644 "$UNIT_FILE"
ok "Service unit written: $UNIT_FILE"

if [[ "${TRCC_NO_START:-0}" == "1" ]]; then
  note "TRCC_NO_START=1 is set — service unit installed but not started."
else
  note "Reloading systemd user manager ..."
  systemctl --user daemon-reload || die "systemctl --user daemon-reload failed."

  note "Restarting $SERVICE (starts the app; autostart setting is left unchanged) ..."
  if ! systemctl --user restart "$SERVICE"; then
    fail "systemctl --user restart $SERVICE failed."
    journalctl --user -u "$SERVICE" -n 30 --no-pager >&2 || true
    die "Inspect logs with: journalctl --user -u $SERVICE -f"
  fi

  note "Waiting for $HEALTH_URL (up to ${HEALTH_TIMEOUT}s) ..."
  SERVICE_HEALTHY=0
  for (( i = 0; i < HEALTH_TIMEOUT * 4; i++ )); do
    if curl -fsS --noproxy '*' --max-time 2 -o /dev/null "$HEALTH_URL" 2>/dev/null; then
      SERVICE_HEALTHY=1
      break
    fi
    sleep 0.25
  done
  if [[ "$SERVICE_HEALTHY" -ne 1 ]]; then
    fail "The service did not become healthy at $HEALTH_URL within ${HEALTH_TIMEOUT}s."
    journalctl --user -u "$SERVICE" -n 40 --no-pager >&2 || true
    die "Inspect logs with: journalctl --user -u $SERVICE -f"
  fi
  ok "Service is running and healthy at $HEALTH_URL"

  if [[ "${TRCC_AUTO_SETUP_LOCAL:-1}" != "0" && -r "$DATA_DIR/gateway.key" ]]; then
    setup_key="$(tr -d '[:space:]' < "$DATA_DIR/gateway.key")"
    if [[ -n "$setup_key" ]]; then
      setup_status="$(printf 'header = "Authorization: Bearer %s"\n' "$setup_key" | curl -fsS --noproxy '*' --max-time 15 --config - "$DASHBOARD_URL/api/local-llm/setup" 2>/dev/null || true)"
      if [[ "$setup_status" != *'"ready":true'* ]]; then
        note "Starting automatic local AI setup (Ollama install/start and small model download) ..."
        printf 'header = "Authorization: Bearer %s"\n' "$setup_key" | curl -fsS --noproxy '*' --max-time 15 --config - -X POST "$DASHBOARD_URL/api/local-llm/setup" >/dev/null 2>&1 || true
        note "Open Local AI to watch setup progress. No provider, API key, or manual model setup is needed."
      fi
    fi
  fi
fi

# ============================================================================
# 7. Icons, desktop entry, caches
# ============================================================================
step "7/8 Installing icons and desktop launcher"

mkdir -p "$ICON_SCALABLE_DIR" "$ICON_PNG_DIR" "$APPLICATIONS_DIR"

SVG_SRC="$APP_DIR/packaging/$ICON_NAME.svg"
PNG_SRC="$APP_DIR/packaging/$ICON_NAME-256.png"
install -m 0644 "$SVG_SRC" "$ICON_SCALABLE_DIR/$ICON_NAME.svg"

if [[ ! -f "$PNG_SRC" ]]; then
  if command -v rsvg-convert >/dev/null 2>&1; then
    note "256px PNG icon missing; rendering it with rsvg-convert ..."
    rsvg-convert -w 256 -h 256 "$SVG_SRC" -o "$PNG_SRC" || warn "Could not render the PNG icon; SVG icon is still installed."
  else
    warn "256px PNG icon missing and rsvg-convert is unavailable; installing the SVG icon only."
  fi
fi
if [[ -f "$PNG_SRC" ]]; then
  install -m 0644 "$PNG_SRC" "$ICON_PNG_DIR/$ICON_NAME.png"
  ok "Icons installed: $ICON_SCALABLE_DIR/$ICON_NAME.svg + $ICON_PNG_DIR/$ICON_NAME.png"
else
  ok "Icon installed: $ICON_SCALABLE_DIR/$ICON_NAME.svg"
fi

CTL_PATH="$APP_DIR/scripts/tokenrouter-ctl"
DESKTOP_TEMPLATE="$APP_DIR/packaging/tokenrouter-command-center.desktop.template"
TMP_DESKTOP="$(mktemp "${TMPDIR:-/tmp}/trcc-desktop.XXXXXX.desktop")"
TMP_FILES+=("$TMP_DESKTOP")
python3 - "$DESKTOP_TEMPLATE" "$TMP_DESKTOP" "$CTL_PATH" <<'PY'
import sys

src, dst, ctl = sys.argv[1:4]
with open(src, encoding="utf-8") as fh:
    text = fh.read()
import os

text = text.replace("@CTL@", ctl)
if "@CTL@" in text:
    raise SystemExit("unreplaced @CTL@ placeholder in desktop template")
if not os.access(ctl, os.X_OK):
    raise SystemExit(f"Launcher target is not executable: {ctl}")
with open(dst, "w", encoding="utf-8") as fh:
    fh.write(text)
PY

if command -v desktop-file-validate >/dev/null 2>&1; then
  if ! desktop-file-validate "$TMP_DESKTOP"; then
    die "Generated desktop entry failed desktop-file-validate."
  fi
  ok "Desktop entry passed desktop-file-validate."
else
  warn "desktop-file-validate is not installed; skipping desktop entry validation."
fi

install -m 0644 "$TMP_DESKTOP" "$DESKTOP_FILE"
chmod 0644 "$DESKTOP_FILE"
rm -f "$TMP_DESKTOP"
ok "Desktop entry installed: $DESKTOP_FILE"

# A convenience symlink on PATH. Leave anything that is not ours unchanged.
CLI_LINK="$HOME/.local/bin/tokenrouter-ctl"
mkdir -p "$(dirname "$CLI_LINK")"
if [[ -e "$CLI_LINK" && ! -L "$CLI_LINK" ]]; then
  warn "$CLI_LINK exists and is not a symlink; left unchanged."
else
  cli_link_target=""
  if [[ -L "$CLI_LINK" ]]; then
    cli_link_target="$(readlink -f "$CLI_LINK" 2>/dev/null || true)"
  fi
  if [[ -n "$cli_link_target" && "$cli_link_target" != "$CTL_PATH" && "$cli_link_target" != "$TARGET_APP/scripts/tokenrouter-ctl" ]]; then
    warn "$CLI_LINK points to $cli_link_target; left unchanged."
  else
    ln -sfn "$CTL_PATH" "$CLI_LINK"
    ok "CLI link installed: $CLI_LINK -> $CTL_PATH"
  fi
fi

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$ICON_THEME_DIR" >/dev/null 2>&1 || true
fi
if command -v kbuildsycoca6 >/dev/null 2>&1; then
  kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
fi
ok "Desktop/icon caches refreshed where tools are available."

# ============================================================================
# 8. Summary
# ============================================================================
step "8/8 Installation complete"

AUTOSTART_STATE="$(systemctl --user is-enabled "$SERVICE" 2>/dev/null || true)"
if [[ -z "$AUTOSTART_STATE" ]]; then
  AUTOSTART_STATE="disabled"
fi
case "$AUTOSTART_STATE" in
  enabled|enabled-runtime)
    AUTOSTART_TEXT="$AUTOSTART_STATE (starts automatically at login)"
    ;;
  *)
    AUTOSTART_TEXT="disabled (default) — enable with: $CTL_PATH autostart on"
    ;;
esac

printf '\n%sTokenRouter Command Center is installed and running.%s\n\n' "$C_BOLD" "$C_RESET"
printf '  Application:    %s\n' "$APP_DIR"
printf '  Data:           %s\n' "$DATA_DIR"
printf '  Dashboard:      %s\n' "$DASHBOARD_URL"
printf '  Gateway URL:    %s\n' "$GATEWAY_URL"
printf '  Launcher:       %s (application menu)\n' "TokenRouter Command Center"
printf '  Open dashboard: %s open\n' "$CTL_PATH"
printf '                  or click "TokenRouter Command Center" in your app launcher\n'
printf '  Control:        %s {start|stop|restart|status|open|backup|logs}\n' "$CTL_PATH"
printf '  CLI link:       %s -> %s\n' "$CLI_LINK" "$CTL_PATH"
printf '  Packaging:      install-only (per-user install, no system package or PKGBUILD)\n'
printf '  Autostart:      %s\n' "$AUTOSTART_TEXT"
printf '  Fan control:    fan pwm files are root-owned; run once as root: %s/scripts/install-fan-permissions\n' "$APP_DIR"
printf '  Logs:           journalctl --user -u %s -f\n' "$SERVICE"
printf '\n'
printf 'Next steps:\n'
printf '  1. Open the app from the launcher or run: %s app\n' "$CTL_PATH"
printf '  2. Local Ollama models are added automatically when Ollama is running.\n'
printf '  3. No provider, model alias, or API key is needed for local models.\n'
printf '  Existing data and keys, if any, were preserved.\n'
