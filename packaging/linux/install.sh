#!/bin/sh
# Install Tik Manager 5 for the current user: no root, no network.
#
#   ./install.sh                 install to ~/.local/share/tik-manager5, add `tik` and
#                                `tik-hub` to ~/.local/bin, a "Tik Manager Hub" menu entry,
#                                then lists the DCCs found and asks which get the Tik
#                                Manager menu (every one found when nobody can answer)
#   ./install.sh --dcc maya,nuke only these DCCs, without asking
#   ./install.sh --no-dcc        the same without touching the DCCs
#   ./install.sh --uninstall     remove all of it (DCC integrations included)
#   --prefix DIR, --bin-dir DIR  install somewhere else (also TIK_PREFIX, TIK_BIN_DIR); the
#                                prefix is the folder Tik Manager 5 itself lives in, and is
#                                replaced on upgrade and removed on --uninstall
#   --studio DIR                 the studio folder this install starts with (TM5-172)
set -eu

PREFIX="${TIK_PREFIX:-$HOME/.local/share/tik-manager5}"
BIN_DIR="${TIK_BIN_DIR:-$HOME/.local/bin}"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DCC=1
DCC_NAMES=""
UNINSTALL=0
STUDIO=""

while [ $# -gt 0 ]; do
    case "$1" in
        --prefix) PREFIX="$2"; shift 2 ;;
        --bin-dir) BIN_DIR="$2"; shift 2 ;;
        --no-dcc) DCC=0; shift ;;
        --dcc) DCC_NAMES=$(printf '%s' "$2" | tr ',' ' '); shift 2 ;;
        --studio) STUDIO="$2"; shift 2 ;;
        --uninstall) UNINSTALL=1; shift ;;
        -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
        *) echo "install.sh: unknown option $1" >&2; exit 2 ;;
    esac
done

DESKTOP="$APPS_DIR/tik-manager5-hub.desktop"

# The folders this script deletes must be Tik Manager installs (or missing, or empty):
# --prefix ~/.local or --prefix /opt names a folder that holds much more than Tik Manager.
is_tik_install() {
    [ -d "$1/src/tik_manager5" ] && [ -x "$1/bin/tik" ]
}
# $PREFIX.new may be a copy an earlier run left half done.
is_tik_copy() {
    is_tik_install "$1" || [ -f "$1/install.sh" ] || [ -d "$1/python" ] || [ -d "$1/src/tik_manager5" ]
}
# A folder as the file system sees it (links followed), or the path as given when missing.
physical() {
    if [ -n "$1" ] && [ -d "$1" ]; then (cd "$1" && pwd -P); else printf '%s' "$1"; fi
}
check_prefix() {
    real=$(physical "$PREFIX")
    # Also ~/. or /home/me when HOME is /var/home/me (Silverblue): the same folder.
    case "$PREFIX" in
        ""|/|"$HOME"|"$HOME"/) real=/ ;;
    esac
    if [ "$real" = / ] || { [ -n "$HOME" ] && [ "$real" = "$(physical "$HOME")" ]; }; then
        echo "install.sh: refusing to use '$PREFIX' as the install folder" >&2
        exit 1
    fi
    for check in "is_tik_install $PREFIX" "is_tik_copy $PREFIX.new"; do
        dir=${check#* }
        if [ -e "$dir" ] && [ -n "$(ls -A "$dir" 2>/dev/null)" ] && ! ${check%% *} "$dir"; then
            echo "install.sh: $dir exists and is not a Tik Manager 5 install; give --prefix" \
                "the folder Tik Manager 5 should live in (e.g. $PREFIX/tik-manager5)" >&2
            exit 1
        fi
    done
}

if [ "$UNINSTALL" = 1 ]; then
    check_prefix
    if [ -x "$PREFIX/bin/tik" ]; then
        "$PREFIX/bin/tik" dcc install --all --uninstall || true
    fi
    rm -f "$BIN_DIR/tik" "$BIN_DIR/tik-hub" "$DESKTOP"
    rm -rf "$PREFIX"
    echo "Tik Manager 5 removed."
    exit 0
fi

SRC=$(cd "$(dirname "$0")" && pwd -P)
if [ ! -x "$SRC/python/bin/python3" ] || [ ! -d "$SRC/src/tik_manager5" ]; then
    echo "install.sh: run it from the unpacked Tik Manager 5 folder" >&2
    exit 1
fi

mkdir -p "$(dirname "$PREFIX")"
# Absolute, so the wrappers and the menu entry run from any folder. Logical (pwd, not
# pwd -P): a path the user gave stays as given, e.g. /home on Silverblue links to /var/home.
case "$PREFIX" in
    /*) ;;
    *) PREFIX="$(cd "$(dirname "$PREFIX")" && pwd)/$(basename "$PREFIX")" ;;
esac
check_prefix
if [ "$SRC" != "$(cd "$(dirname "$PREFIX")" && pwd -P)/$(basename "$PREFIX")" ]; then
    rm -rf "$PREFIX.new"
    # -p keeps the source mtimes the shipped .pyc record: the launchers run python -B, so
    # a .pyc gone stale here would never be rewritten and every launch would recompile.
    cp -Rp "$SRC" "$PREFIX.new"
    # An upgrade keeps the install defaults (the default studio).
    if [ -f "$PREFIX/defaults.json" ] && [ ! -f "$PREFIX.new/defaults.json" ]; then
        cp "$PREFIX/defaults.json" "$PREFIX.new/defaults.json"
    fi
    rm -rf "$PREFIX"
    mv "$PREFIX.new" "$PREFIX"
fi

mkdir -p "$BIN_DIR"
# Logical too, so the PATH check below matches the PATH entries.
case "$BIN_DIR" in
    /*) ;;
    *) BIN_DIR="$(cd "$BIN_DIR" && pwd)" ;;
esac
printf '#!/bin/sh\nexec "%s/bin/tik" "$@"\n' "$PREFIX" > "$BIN_DIR/tik"
printf '#!/bin/sh\nexec "%s/bin/tik-hub" "$@"\n' "$PREFIX" > "$BIN_DIR/tik-hub"
chmod 755 "$BIN_DIR/tik" "$BIN_DIR/tik-hub"

# A menu entry on Linux desktops; macOS has no .desktop files (start the hub with tik-hub).
if [ "$(uname -s)" != Darwin ]; then
mkdir -p "$APPS_DIR"
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Tik Manager Hub
Comment=Tik Manager 5 project hub
Exec="$PREFIX/bin/tik-hub"
Terminal=false
Categories=Graphics;
EOF
fi

"$PREFIX/bin/tik" --version
if [ -n "$STUDIO" ]; then
    "$PREFIX/bin/tik" defaults set --studio "$STUDIO"
fi
if [ "$DCC" = 1 ]; then
    if [ -n "$DCC_NAMES" ]; then
        # shellcheck disable=SC2086
        "$PREFIX/bin/tik" dcc install $DCC_NAMES || echo "Some DCCs could not be set up; see above."
    elif [ -t 0 ]; then
        "$PREFIX/bin/tik" dcc install --pick || echo "Some DCCs could not be set up; see above."
    else
        "$PREFIX/bin/tik" dcc install --all || echo "Some DCCs could not be set up; see above."
    fi
fi

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "Add $BIN_DIR to your PATH to run tik from any terminal." ;;
esac
if [ "$(uname -s)" = Darwin ]; then
    echo "Tik Manager 5 installed in $PREFIX. Start the hub with tik-hub."
else
    echo "Tik Manager 5 installed in $PREFIX. Start it from your applications menu (Tik Manager Hub) or with tik-hub."
fi
