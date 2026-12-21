#!/bin/sh
# Build BARD.dmg on macOS (#132), after PyInstaller made dist/pyinstaller/BARD.app:
#   sh packaging/macos/build_dmg.sh
# The disk image holds BARD.app and a link to Applications, so the user drags one onto the
# other. Unsigned and not notarized: Gatekeeper blocks the first open; README.md explains how
# to allow it (System Settings -> Privacy & Security -> Open Anyway).
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
STAGE=$ROOT/build/dmg
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$ROOT/dist/pyinstaller/BARD.app" "$STAGE/BARD.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$ROOT/dist/BARD.dmg"
hdiutil create -volname BARD -srcfolder "$STAGE" -ov -format UDZO "$ROOT/dist/BARD.dmg"
echo "Built $ROOT/dist/BARD.dmg"
