#!/bin/sh
# Build CanvasGetter.dmg on macOS (#132), after PyInstaller made dist/pyinstaller/CanvasGetter.app:
#   sh packaging/macos/build_dmg.sh
# The disk image holds CanvasGetter.app and a link to Applications, so the user drags one onto the
# other. Unsigned and not notarized: Gatekeeper blocks the first open; README.md explains how
# to allow it (System Settings -> Privacy & Security -> Open Anyway).
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
STAGE=$ROOT/build/dmg
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$ROOT/dist/pyinstaller/CanvasGetter.app" "$STAGE/CanvasGetter.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$ROOT/dist/CanvasGetter.dmg"
hdiutil create -volname "Canvas Getter" -srcfolder "$STAGE" -ov -format UDZO "$ROOT/dist/CanvasGetter.dmg"
echo "Built $ROOT/dist/CanvasGetter.dmg"
