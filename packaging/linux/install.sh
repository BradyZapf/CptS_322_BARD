#!/bin/sh
# Install the BARD app for this user only (#132). No sudo, nothing outside your home folder.
#
#   ./install.sh            install (or update) from the BARD folder next to this script
#   ./install.sh --remove   uninstall the app and its shortcuts (your archive is kept)
#
# Puts the app in ~/.local/share/bard-app, a menu entry in ~/.local/share/applications and a
# shortcut on the Desktop. Your saved coursework (~/BARD) and settings are never touched.
# For tests: BARD_APP_DIR, XDG_DATA_HOME and BARD_DESKTOP_DIR move those places.
set -eu

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DATA=${XDG_DATA_HOME:-$HOME/.local/share}
APP_DIR=${BARD_APP_DIR:-$DATA/bard-app}
MENU_DIR=$DATA/applications
if [ -n "${BARD_DESKTOP_DIR:-}" ]; then
    DESKTOP_DIR=$BARD_DESKTOP_DIR
elif command -v xdg-user-dir >/dev/null 2>&1; then
    DESKTOP_DIR=$(xdg-user-dir DESKTOP)
else
    DESKTOP_DIR=$HOME/Desktop
fi
ENTRY=bard.desktop

if [ "${1:-}" = "--remove" ]; then
    rm -f "$MENU_DIR/$ENTRY" "$DESKTOP_DIR/$ENTRY"
    case "$APP_DIR" in
        */bard-app) rm -rf "$APP_DIR" ;;
        *) echo "Not removing $APP_DIR: it does not end in bard-app." >&2; exit 1 ;;
    esac
    echo "BARD was removed. Your saved coursework and settings were kept."
    exit 0
fi

if [ ! -x "$HERE/BARD/BARD" ]; then
    echo "The BARD folder is missing next to this script. Unpack the whole download first." >&2
    exit 1
fi

mkdir -p "$APP_DIR" "$MENU_DIR"
# replace the old program whole, so no file of an older version is left behind
rm -rf "$APP_DIR/BARD.new"
cp -R "$HERE/BARD" "$APP_DIR/BARD.new"
rm -rf "$APP_DIR/BARD"
mv "$APP_DIR/BARD.new" "$APP_DIR/BARD"
cp "$HERE/bard.png" "$APP_DIR/bard.png"

write_entry() {
    cat > "$1" <<EOF
[Desktop Entry]
Type=Application
Name=BARD
Comment=Your Canvas coursework, saved on this computer
Exec="$APP_DIR/BARD/BARD"
Icon=$APP_DIR/bard.png
Terminal=false
Categories=Education;
EOF
    chmod 755 "$1"
}

write_entry "$MENU_DIR/$ENTRY"
if [ -d "$DESKTOP_DIR" ]; then
    write_entry "$DESKTOP_DIR/$ENTRY"
    # GNOME shows a desktop file as a launcher only once it is marked trusted
    if command -v gio >/dev/null 2>&1; then
        gio set "$DESKTOP_DIR/$ENTRY" metadata::trusted true 2>/dev/null || true
    fi
fi
echo "BARD is installed. Open it from your app menu or the BARD shortcut on your Desktop."
