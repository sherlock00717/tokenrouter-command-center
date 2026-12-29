#!/usr/bin/env bash
# Build the TokenRouter Command Center AppImage and source archive.
# Output defaults to ~/Documents/TokenRouter-Command-Center/
set -euo pipefail

ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
cd "$ROOT"

VERSION="$(sed -n 's/^APP_VERSION = "\([^"]*\)"/\1/p' backend/app/config.py | head -1)"
VERSION="${VERSION:-1.0.0}"
OUT_DIR="${1:-$HOME/Documents/TokenRouter-Command-Center}"
APPIMAGE_NAME="TokenRouter-Command-Center-${VERSION}-x86_64.AppImage"
SOURCE_NAME="tokenrouter-command-center-${VERSION}-source.tar.gz"
SOURCE_ZIP="tokenrouter-command-center-${VERSION}-source.zip"

if [[ ! -f frontend/dist/index.html ]]; then
  echo "==> Building frontend first"
  (cd frontend && npm ci --no-audit --no-fund && npm run build)
fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/trcc-appimage.XXXXXX")"
trap 'rm -rf -- "$WORK"' EXIT
APPDIR="$WORK/AppDir"
APP_SRC="$APPDIR/usr/share/tokenrouter-command-center"
mkdir -p "$APP_SRC" "$APPDIR/usr/bin"

echo "==> Copying application source"
tar -C "$ROOT" \
  --exclude='.venv' \
  --exclude='.git' \
  --exclude='node_modules' \
  --exclude='__pycache__' \
  --exclude='.pytest_cache' \
  --exclude='*.pyc' \
  --exclude='data' \
  --exclude='.cloud-attachments' \
  --exclude='.freebuff' \
  -cf - . | tar -C "$APP_SRC" -xf -

if command -v uv >/dev/null 2>&1; then
  echo "==> Bundling uv"
  install -m 0755 "$(command -v uv)" "$APPDIR/usr/bin/uv"
else
  echo "!! uv not found. The AppImage will use system pip/venv." >&2
fi

echo "==> Writing AppRun and desktop metadata"
install -m 0755 packaging/appimage-apprun.sh "$APPDIR/AppRun"
install -m 0644 packaging/tokenrouter-command-center-256.png "$APPDIR/tokenrouter-command-center.png"
cp packaging/tokenrouter-command-center.svg "$APPDIR/tokenrouter-command-center.svg"

cat > "$APPDIR/tokenrouter-command-center.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=TokenRouter Command Center
Comment=Local AI gateway, account routing control, and observability dashboard
Exec=AppRun
Icon=tokenrouter-command-center
Terminal=false
Categories=Development;Network;Utility;
Keywords=AI;Gateway;OpenAI;Hermes;Ollama;
StartupNotify=true
EOF

TOOL_DIR="${TMPDIR:-/tmp}/trcc-appimagetool"
TOOL="$TOOL_DIR/appimagetool-x86_64.AppImage"
if [[ ! -x "$TOOL" ]]; then
  echo "==> Downloading appimagetool"
  mkdir -p "$TOOL_DIR"
  curl -fsSL --retry 3 -o "$TOOL" \
    "https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-x86_64.AppImage"
  chmod +x "$TOOL"
fi

mkdir -p "$OUT_DIR"
OUT_APPIMAGE="$OUT_DIR/$APPIMAGE_NAME"
echo "==> Building $OUT_APPIMAGE"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" "$APPDIR" "$OUT_APPIMAGE"
chmod +x "$OUT_APPIMAGE"

echo "==> Building source archive"
tar -C "$ROOT" \
  --exclude='.venv' \
  --exclude='.git' \
  --exclude='node_modules' \
  --exclude='__pycache__' \
  --exclude='.pytest_cache' \
  --exclude='*.pyc' \
  --exclude='data' \
  --exclude='.cloud-attachments' \
  --exclude='.freebuff' \
  -czf "$OUT_DIR/$SOURCE_NAME" .

if command -v zip >/dev/null 2>&1; then
  echo "==> Building source zip"
  rm -f "$OUT_DIR/$SOURCE_ZIP"
  (cd "$ROOT" && zip -rq "$OUT_DIR/$SOURCE_ZIP" . \
    -x '.venv/*' '.git/*' '*/node_modules/*' '*/__pycache__/*' '*.pyc' \
       '.pytest_cache/*' '*/data/*' '.cloud-attachments/*' '.freebuff/*') || rm -f "$OUT_DIR/$SOURCE_ZIP"
else
  echo "!! zip not found. Skipping source zip." >&2
fi

if [[ -f LICENSE ]]; then
  cp LICENSE "$OUT_DIR/LICENSE"
fi
if [[ -f GIT_DESCRIPTION.md ]]; then
  cp GIT_DESCRIPTION.md "$OUT_DIR/GIT_DESCRIPTION.md"
fi
if [[ -f "$OUT_DIR/$SOURCE_ZIP" ]]; then
  (cd "$OUT_DIR" && sha256sum "$APPIMAGE_NAME" "$SOURCE_NAME" "$SOURCE_ZIP" > SHA256SUMS)
else
  (cd "$OUT_DIR" && sha256sum "$APPIMAGE_NAME" "$SOURCE_NAME" > SHA256SUMS)
fi

cat <<EOF

Built packages in: $OUT_DIR
  $APPIMAGE_NAME
  $SOURCE_NAME
  $SOURCE_ZIP
  LICENSE
  GIT_DESCRIPTION.md
  SHA256SUMS
EOF
