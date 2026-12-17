#!/bin/bash
# Збирає SvitloDash.dmg з dist/SvitloDash.app
set -euo pipefail

cd "$(dirname "$0")"
APP_NAME="SvitloDash"
BUNDLE="dist/${APP_NAME}.app"
DMG="dist/${APP_NAME}.dmg"

if [ ! -d "$BUNDLE" ]; then
  echo "Спочатку запустіть ./build_app.sh"
  exit 1
fi

echo "==> Створюю DMG"
rm -rf "$DMG" "dist/dmg_tmp"
mkdir -p "dist/dmg_tmp"
cp -R "$BUNDLE" "dist/dmg_tmp/"
ln -s /Applications "dist/dmg_tmp/Applications"

hdiutil create -volname "$APP_NAME" \
  -srcfolder "dist/dmg_tmp" \
  -ov -format UDZO "$DMG"

rm -rf "dist/dmg_tmp"
echo "==> Готово: $DMG"
