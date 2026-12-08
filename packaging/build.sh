#!/bin/bash
# Build the Mac app and a disk image:  packaging/build.sh
# Result: dist/<Name>.app and dist/<Name>-<version>.dmg
#
# To give it to other people without macOS warning them, it must also be signed with an
# Apple "Developer ID Application" certificate and notarised. Set these and run again:
#   SIGN_ID="Developer ID Application: Your Name (TEAMID)"
#   NOTARY_PROFILE=<name you gave `xcrun notarytool store-credentials`>
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PY:-.venv/bin/python}
NAME=$($PY -c 'import json;print(json.load(open("tvkit/brand.json"))["name"])')
VERSION=$($PY -c 'import json;print(json.load(open("tvkit/brand.json"))["version"])')

rm -rf build dist
$PY -m PyInstaller --noconfirm --distpath dist --workpath build packaging/app.spec
rm -rf "dist/$NAME"
# Sign and package from a temporary folder. In a folder synced by iCloud or another file
# provider, macOS keeps re-adding Finder attributes to the app, and signing then fails
# strict verification ("resource fork, Finder information, or similar detritus").
STAGE=$(mktemp -d)
ditto --norsrc --noextattr --noacl "dist/$NAME.app" "$STAGE/$NAME.app"
APP="$STAGE/$NAME.app"

if [ -n "${SIGN_ID:-}" ]; then
  codesign --force --deep --options runtime --timestamp --entitlements packaging/entitlements.plist --sign "$SIGN_ID" "$APP"
else
  codesign --force --deep --sign - "$APP"     # ad-hoc: runs on this Mac; others must right-click > Open
fi

DMG="dist/$NAME-$VERSION.dmg"
codesign --verify --deep --strict "$APP"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "$NAME" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"

if [ -n "${SIGN_ID:-}" ] && [ -n "${NOTARY_PROFILE:-}" ]; then
  codesign --force --timestamp --sign "$SIGN_ID" "$DMG"
  xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$DMG"
fi
echo "Built $DMG"
