#!/bin/sh
# Install the Canvas Getter app for this user only (#132). No sudo, nothing outside your home folder.
#
#   ./install.sh            install (or update) from the CanvasGetter folder next to this script
#   ./install.sh --remove   uninstall the app, its shortcuts and automatic sync (your archive is kept)
#
# Puts the app in ~/.local/share/canvas-getter-app, a menu entry in ~/.local/share/applications and a
# shortcut on the Desktop. Your saved coursework (~/Canvas Getter) and settings are never touched.
# For tests: CANVAS_GETTER_APP_DIR, XDG_DATA_HOME and CANVAS_GETTER_DESKTOP_DIR move those places.
set -eu

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DATA=${XDG_DATA_HOME:-$HOME/.local/share}
APP_DIR=${CANVAS_GETTER_APP_DIR:-$DATA/canvas-getter-app}
MENU_DIR=$DATA/applications
if [ -n "${CANVAS_GETTER_DESKTOP_DIR:-}" ]; then
    DESKTOP_DIR=$CANVAS_GETTER_DESKTOP_DIR
elif command -v xdg-user-dir >/dev/null 2>&1; then
    DESKTOP_DIR=$(xdg-user-dir DESKTOP)
else
    DESKTOP_DIR=$HOME/Desktop
fi
ENTRY=canvas-getter.desktop

# Changing the program's files under a running page or sync could break it: stop first.
refuse_if_running() {
    program=$(readlink -f "$APP_DIR/CanvasGetter/CanvasGetter" 2>/dev/null) || return 0
    # the MCP connector, which an AI app keeps running
    connector=$(readlink -f "$APP_DIR/CanvasGetter/canvas-getter-mcp" 2>/dev/null) || connector=$program
    for exe in /proc/[0-9]*/exe; do
        case "$(readlink "$exe" 2>/dev/null || true)" in
            "$program" | "$program (deleted)")
                echo "Canvas Getter is running, so nothing was changed. Close its browser tab, wait five minutes (or log out and back in), then run this again." >&2
                exit 1 ;;
            "$connector" | "$connector (deleted)")
                echo "An AI app is using Canvas Getter, so nothing was changed. Quit that app completely (such as Claude), then run this again." >&2
                exit 1 ;;
        esac
    done
}

if [ "${1:-}" = "--remove" ]; then
    case "$APP_DIR" in
        */canvas-getter-app) ;;
        *) echo "Not removing $APP_DIR: it does not end in canvas-getter-app." >&2; exit 1 ;;
    esac
    refuse_if_running
    # the program knows how it set up automatic sync; ask it while it is still here
    if [ -x "$APP_DIR/CanvasGetter/CanvasGetter" ] && ! "$APP_DIR/CanvasGetter/CanvasGetter" schedule off >/dev/null 2>&1; then
        echo "Automatic sync could not be turned off. If you had turned it on, remove canvas-getter-sync from your timers or crontab." >&2
    fi
    rm -f "${MENU_DIR:?}/${ENTRY:?}" "${DESKTOP_DIR:?}/${ENTRY:?}"
    rm -rf "${APP_DIR:?}"
    echo "Canvas Getter was removed. Your saved coursework and settings were kept."
    exit 0
fi

if [ ! -x "$HERE/CanvasGetter/CanvasGetter" ]; then
    echo "The CanvasGetter folder is missing next to this script. Unpack the whole download first." >&2
    exit 1
fi

refuse_if_running
mkdir -p "$APP_DIR" "$MENU_DIR"
# replace the old program whole, so no file of an older version is left behind
rm -rf "$APP_DIR/CanvasGetter.new"
cp -R "$HERE/CanvasGetter" "$APP_DIR/CanvasGetter.new"
rm -rf "$APP_DIR/CanvasGetter"
mv "$APP_DIR/CanvasGetter.new" "$APP_DIR/CanvasGetter"
cp "$HERE/canvas-getter.png" "$APP_DIR/canvas-getter.png"

write_entry() {
    cat > "$1" <<EOF
[Desktop Entry]
Type=Application
Name=Canvas Getter
Comment=Your Canvas coursework, saved on this computer
Exec="$APP_DIR/CanvasGetter/CanvasGetter"
Icon=$APP_DIR/canvas-getter.png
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
echo "Canvas Getter is installed. Open it from your app menu or the Canvas Getter shortcut on your Desktop."
