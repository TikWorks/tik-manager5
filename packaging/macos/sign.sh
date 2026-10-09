#!/bin/sh
# Sign "TikManager.app" inside out: every Mach-O file of the bundled Python and the hub,
# then the bundle. IDENTITY "-" signs ad hoc (no certificate: the app runs after the user
# allows it once in System Settings > Privacy & Security); a "Developer ID Application"
# identity signs for notarization (hardened runtime, secure timestamp).
#
#   packaging/macos/sign.sh "build/TikManager.app" [IDENTITY]
set -eu
APP="$1"
IDENTITY="${2:--}"
HERE=$(cd "$(dirname "$0")" && pwd -P)
ENTITLEMENTS="$HERE/entitlements.plist"

sign() {
    if [ "$IDENTITY" = "-" ]; then
        codesign --force --sign - "$1"
    else
        codesign --force --timestamp --options runtime --entitlements "$ENTITLEMENTS" \
            --sign "$IDENTITY" "$1"
    fi
}

# Mach-O files anywhere in the bundle (Python's .so/.dylib and executables, the hub's dylibs).
find "$APP/Contents" -type f | while IFS= read -r file; do
    if file -b "$file" | grep -q "Mach-O"; then
        sign "$file"
    fi
done
sign "$APP"
if [ "$IDENTITY" = "-" ]; then
    codesign --verify --verbose=2 "$APP" || echo "note: ad-hoc signature did not verify strictly"
else
    codesign --verify --deep --strict --verbose=2 "$APP"
fi
