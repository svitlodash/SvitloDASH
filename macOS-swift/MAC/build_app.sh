#!/bin/bash
# Збирає Svitlo\ 2.3.app у dist/
#
#   ./build_app.sh              # universal (arm64 + x86_64)
#   ARCHS=arm64 ./build_app.sh  # швидше, лише для Apple Silicon
#
# Джерела (dashboard.html, serve.py, app/) беруться з кореня проєкту,
# щоб не тримати копії в MAC/.
set -euo pipefail

cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"
APP_NAME="SvitloDash"
BUNDLE="dist/${APP_NAME}.app"
RESOURCES_DIR="$BUNDLE/Contents/Resources"
ARCHS="${ARCHS:-arm64 x86_64}"

echo "==> Прибираю стару збірку"
rm -rf "$BUNDLE"
mkdir -p "$BUNDLE/Contents/MacOS" "$RESOURCES_DIR" build

echo "==> Компілюю бінарник ($ARCHS)"
BINARIES=()
AGENT_BINARIES=()
for arch in $ARCHS; do
  out="build/Svitlo-${arch}"
  echo "    - ${arch}-apple-macosx13.0 (застосунок)"
  swiftc -O -parse-as-library \
    -target "${arch}-apple-macosx13.0" \
    -o "$out" main.swift
  BINARIES+=("$out")
  outAgent="build/SvitloAgent-${arch}"
  echo "    - ${arch}-apple-macosx13.0 (фоновий віджет)"
  swiftc -O -parse-as-library -D AGENT_MODE \
    -target "${arch}-apple-macosx13.0" \
    -o "$outAgent" main.swift agent.swift
  AGENT_BINARIES+=("$outAgent")
done
if [ "${#BINARIES[@]}" -gt 1 ]; then
  lipo -create -output "$BUNDLE/Contents/MacOS/${APP_NAME}" "${BINARIES[@]}"
  lipo -create -output "$BUNDLE/Contents/MacOS/SvitloAgent" "${AGENT_BINARIES[@]}"
else
  cp "${BINARIES[0]}" "$BUNDLE/Contents/MacOS/${APP_NAME}"
  cp "${AGENT_BINARIES[0]}" "$BUNDLE/Contents/MacOS/SvitloAgent"
fi
chmod +x "$BUNDLE/Contents/MacOS/${APP_NAME}" "$BUNDLE/Contents/MacOS/SvitloAgent"

echo "==> Копіюю Info.plist та ресурси"
cp Info.plist "$BUNDLE/Contents/Info.plist"

copy_res() {
  local src="$1"
  local dst="${2:-$(basename "$1")}"
  if [ -f "$src" ]; then
    cp "$src" "$RESOURCES_DIR/$dst"
  else
    echo "    ! немає $src"
  fi
}

copy_res "$ROOT/static/dashboard.html" dashboard.html
copy_res "$ROOT/serve.py"
copy_res "$ROOT/bezsvitla_api.py"
copy_res "$ROOT/emergency_api.py"
copy_res "$ROOT/telegram_gpv.py"
copy_res "$ROOT/telegram_bot.py"
copy_res "$ROOT/static/sw.js"
copy_res "$ROOT/static/manifest.webmanifest"
copy_res "$ROOT/static/icon.svg"
copy_res "$ROOT/requirements.txt"

# Локальні шрифти e-Ukraine
rm -rf "$RESOURCES_DIR/fonts"
if [ -d "$ROOT/static/fonts" ]; then
  cp -R "$ROOT/static/fonts" "$RESOURCES_DIR/fonts"
fi

# Python-пакет бекенду та стартові дані для першого запуску
rm -rf "$RESOURCES_DIR/app" "$RESOURCES_DIR/data"
find "$ROOT/app" -name __pycache__ -type d -prune -exec rm -rf {} +
cp -R "$ROOT/app" "$RESOURCES_DIR/app"
if [ -d "$ROOT/data/seed" ]; then
  mkdir -p "$RESOURCES_DIR/data"
  cp -R "$ROOT/data/seed" "$RESOURCES_DIR/data/seed"
fi

# React-фронтенд (Vite build), якщо він зібраний
rm -rf "$RESOURCES_DIR/static"
if [ -d "$ROOT/static" ]; then
  cp -R "$ROOT/static" "$RESOURCES_DIR/static"
fi

echo "==> Генерую іконку AppIcon.icns"
if [ -f "$ROOT/static/icon.svg" ] && command -v rsvg-convert >/dev/null 2>&1; then
  ICONSET="build/AppIcon.iconset"
  rm -rf "$ICONSET" && mkdir -p "$ICONSET"
  rsvg-convert -w 1024 -h 1024 "$ROOT/static/icon.svg" -o "build/icon-1024.png"
  for size in 16 32 128 256 512; do
    sips -z $size $size          "build/icon-1024.png" --out "$ICONSET/icon_${size}x${size}.png"    >/dev/null
    sips -z $((size*2)) $((size*2)) "build/icon-1024.png" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$RESOURCES_DIR/AppIcon.icns"
  rm -rf "$ICONSET" build/icon-1024.png
else
  echo "    ! rsvg-convert недоступний — іконка за замовчуванням"
fi

echo "==> Підписую (ad-hoc)"
xattr -cr "$BUNDLE"
# Агент підписуємо ПЕРШИМ тим самим identifier, що й головний бінарник,
# а бандл — останнім і БЕЗ --deep: --deep скидає identifier вкладеного
# бінарника на ім'я файлу, а підпис агента після підпису бандла ламає
# цілісність бандла (codesign verify: nested code is modified).
# Інакше macOS вважає агента окремим застосунком без дозволу на сповіщення.
codesign --force --sign - --identifier ua.svitlo.dashboard "$BUNDLE/Contents/MacOS/SvitloAgent"
codesign --force --sign - "$BUNDLE"
codesign --verify --verbose=1 "$BUNDLE" 2>&1 | sed 's/^/    /'

touch "$BUNDLE"
echo "==> Готово: $BUNDLE"
