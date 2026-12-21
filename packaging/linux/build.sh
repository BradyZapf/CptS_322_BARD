#!/bin/sh
# Build the Linux download (#132): dist/CanvasGetter-linux.tar.gz, holding the app folder, install.sh
# and the icon. Run from anywhere, with the repo's venv (or any Python 3.11+ that has Canvas Getter
# installed with the [build] extra):
#
#   .venv/bin/pip install -e ".[build]"
#   sh packaging/linux/build.sh
#
# PYTHON picks the interpreter (default: the repo's .venv). The output is unsigned.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
PYTHON=${PYTHON:-$ROOT/.venv/bin/python}

"$PYTHON" -m PyInstaller --noconfirm --clean \
    --distpath "$ROOT/dist/pyinstaller" --workpath "$ROOT/build/pyinstaller" \
    "$ROOT/packaging/canvas-getter.spec"

STAGE=$ROOT/dist/CanvasGetter-linux
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$ROOT/dist/pyinstaller/CanvasGetter" "$STAGE/CanvasGetter"
cp "$ROOT/packaging/linux/install.sh" "$STAGE/install.sh"
chmod 755 "$STAGE/install.sh"
cp "$ROOT/packaging/canvas-getter.png" "$STAGE/canvas-getter.png"
tar -C "$ROOT/dist" -czf "$ROOT/dist/CanvasGetter-linux.tar.gz" CanvasGetter-linux
echo "Built $ROOT/dist/CanvasGetter-linux.tar.gz"
