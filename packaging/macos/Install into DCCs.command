#!/bin/sh
# Double-click after dragging Tik Manager to Applications (or run it in Terminal):
# installs the Tik Manager menu into every Maya, Houdini, Nuke and Blender found, and puts
# `tik` in ~/.local/bin. No network, no admin rights.
HERE=$(cd "$(dirname "$0")" && pwd -P)
TIK=""
for candidate in \
    "$HERE/tik" \
    "/Applications/TikManager.app/Contents/Resources/tik/bin/tik" \
    "$HOME/Applications/TikManager.app/Contents/Resources/tik/bin/tik"; do
    if [ -x "$candidate" ]; then
        TIK="$candidate"
        break
    fi
done
if [ -z "$TIK" ]; then
    echo "Drag Tik Manager into Applications first, then run this again."
    exit 1
fi
mkdir -p "$HOME/.local/bin"
printf '#!/bin/sh\nexec "%s" "$@"\n' "$TIK" > "$HOME/.local/bin/tik"
chmod 755 "$HOME/.local/bin/tik"
"$TIK" dcc install --all
echo
echo "Done. Restart your DCCs to see the Tik Manager menu. You can close this window."
