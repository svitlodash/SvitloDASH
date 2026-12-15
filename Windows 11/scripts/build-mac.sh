#!/usr/bin/env bash
# Повне збирання SVITLO DASHA для macOS із пакету, експортованого з ПК
# (scripts/export-mac-update.mjs). Аналог `npm run dist` на Windows, але
# electron-builder збирає .app/.dmg ТІЛЬКИ на самому Mac (потрібен Xcode CLT).
#
#   ./scripts/build-mac.sh
#
# Що робить:
#   1) Готує Python 3.11 під Mac двома шляхами: (а) розпаковує tarball із
#      пакета (resources/python-downloads/, якщо ПК експортував із
#      --with-python) або завантажує python-build-standalone; (б) якщо не
#      вдалося — бере системний python3 >= 3.10 і НЕ кладе Python у бандл.
#   2) Ставить залежності сервера (requirements.txt) у server/vendor/ саме
#      ПІД macOS (Windows-vendor із ПК навмисно не постачається).
#   3) Генерує build/icon.icns (iconutil, якщо є; інакше — node make-icns.mjs).
#   4) npm install + electron-builder --mac (dmg+zip, arm64+x64 — конфіг у
#      package.json -> build.mac), ad-hoc підпис і зняття quarantine.
#
# Результат: dist/SVITLO DASHA-<версія>-arm64.dmg та -x64.dmg.
# Застосунок НЕ нотарізовано (немає Apple Developer) — перший запуск:
# правий клік → «Відкрити», або xattr -dr com.apple.quarantine на .app.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"
QUARANTINE_HINT='xattr -dr com.apple.quarantine "/Applications/SVITLO DASHA.app"'

command -v node >/dev/null || { echo "Помилка: немає Node.js. Поставте Node 20+: https://nodejs.org"; exit 1; }
command -v npm  >/dev/null || { echo "Помилка: немає npm."; exit 1; }

ARCH_MAP="$(uname -m)" # arm64 | x86_64
case "$ARCH_MAP" in
  arm64)  PY_ARCH="aarch64" ;;
  x86_64) PY_ARCH="x86_64" ;;
  *) echo "Помилка: невідома архітектура $ARCH_MAP"; exit 1 ;;
esac

py_version_ok() { # $1 = шлях до python; успіх, якщо >= 3.10
  local v
  v="$("$1" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null)" || return 1
  [ "${v%%.*}" -ge 3 ] && [ "${v##*.}" -ge 10 ]
}

find_bundled_python() {
  local cand
  for cand in "$PROJECT_DIR"/resources/python/bin/python3 "$PROJECT_DIR"/resources/python/bin/python3.* "$PROJECT_DIR"/resources/python/python; do
    [ -x "$cand" ] && [ -f "$cand" ] && { printf '%s\n' "$cand"; return 0; }
  done
  return 1
}

extract_python_tarball() { # $1 = tar.gz із python-build-standalone (install_only: корінь ./python/)
  local tarball="$1" tmp
  tmp="$(mktemp -d)"
  echo "Розпаковую $(basename "$tarball")…"
  tar -xzf "$tarball" -C "$tmp"
  rm -rf "$PROJECT_DIR/resources/python"
  mkdir -p "$PROJECT_DIR/resources"
  mv "$tmp/python" "$PROJECT_DIR/resources/python"
  rm -rf "$tmp"
}

# --- 1) Python під Mac -------------------------------------------------------
BUNDLED_PYTHON=""
if PY="$(find_bundled_python)"; then
  if py_version_ok "$PY"; then BUNDLED_PYTHON="$PY"; fi
fi

if [ -z "$BUNDLED_PYTHON" ]; then
  # (а) tarball, що приїхав із ПК у пакеті
  for tarball in "$PROJECT_DIR"/resources/python-downloads/*"${PY_ARCH}"*-apple-darwin-install_only.tar.gz; do
    [ -f "$tarball" ] || continue
    extract_python_tarball "$tarball"
    break
  done
fi
if [ -z "$BUNDLED_PYTHON" ] && PY="$(find_bundled_python)" && py_version_ok "$PY"; then
  BUNDLED_PYTHON="$PY"
fi

if [ -z "$BUNDLED_PYTHON" ]; then
  # (б) завантажити python-build-standalone під цю архітектуру
  for relver in "20241016 3.11.10" "20241206 3.11.11" "20240415 3.11.9"; do
    set -- $relver; rel="$1"; pyver="$2"
    fname="cpython-${pyver}+${rel}-${PY_ARCH}-apple-darwin-install_only.tar.gz"
    url="https://github.com/astral-sh/python-build-standalone/releases/download/${rel}/${fname}"
    echo "Качаю $url …"
    if curl -fL --progress-bar -o "/tmp/$fname" "$url"; then
      extract_python_tarball "/tmp/$fname"
      rm -f "/tmp/$fname"
      break
    fi
  done
fi
if [ -z "$BUNDLED_PYTHON" ] && PY="$(find_bundled_python)" && py_version_ok "$PY"; then
  BUNDLED_PYTHON="$PY"
fi

USE_SYSTEM_PYTHON=0
PYTHON_BIN="$BUNDLED_PYTHON"
if [ -z "$PYTHON_BIN" ]; then
  # (в) запасний шлях: системний python3 >= 3.10 (без бандленого Python)
  for cand in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3 python3; do
    if command -v "$cand" >/dev/null 2>&1 || [ -x "$cand" ]; then
      p="$(command -v "$cand" 2>/dev/null || printf '%s' "$cand")"
      if py_version_ok "$p"; then PYTHON_BIN="$p"; USE_SYSTEM_PYTHON=1; break; fi
    fi
  done
fi
[ -n "$PYTHON_BIN" ] || { echo "Помилка: не знайдено Python >= 3.10 і не вдалося завантажити standalone."; echo "Поставте: brew install python@3.11 (або python.org) і повторіть."; exit 1; }
"$PYTHON_BIN" --version
echo "Python для збірки: $PYTHON_BIN (system=$USE_SYSTEM_PYTHON)"

if [ "$USE_SYSTEM_PYTHON" = "1" ]; then
  # Без бандленого Python прибираємо його з mac.extraResources, щоб
  # electron-builder не падав на відсутній папці resources/python.
  node -e '
    const fs = require("fs");
    const p = JSON.parse(fs.readFileSync("package.json", "utf8"));
    if (p.build && p.build.mac && Array.isArray(p.build.mac.extraResources)) {
      p.build.mac.extraResources = p.build.mac.extraResources.filter((e) => e.from !== "resources/python");
      fs.writeFileSync("package.json", JSON.stringify(p, null, 2) + "\n");
      console.log("package.json: прибрано resources/python із mac.extraResources (системний Python)");
    }'
fi

# --- 2) Залежності сервера саме під macOS у server/vendor -------------------
if ! "$PYTHON_BIN" -m pip --version >/dev/null 2>&1; then
  echo "pip відсутній у Python — ставлю через ensurepip…"
  "$PYTHON_BIN" -m ensurepip --upgrade || true
fi
if ! "$PYTHON_BIN" -m pip --version >/dev/null 2>&1; then
  echo "pip досі відсутній — качаю get-pip.py…"
  curl -fL -o /tmp/get-pip.py https://bootstrap.pypa.io/get-pip.py
  "$PYTHON_BIN" /tmp/get-pip.py --no-warn-script-location
fi
rm -rf server/vendor
mkdir -p server/vendor
"$PYTHON_BIN" -m pip install -r server/requirements.txt --target server/vendor --no-warn-script-location --break-system-packages
echo "server/vendor готовий під macOS ($("$PYTHON_BIN" -c 'import sys; print(sys.version.split()[0])'))"

# --- 3) Іконка .icns ------------------------------------------------------------
if command -v iconutil >/dev/null 2>&1 && command -v sips >/dev/null 2>&1 && [ -f build/icon.png ]; then
  ICONSET="$(mktemp -d)/Svitlo.iconset"
  mkdir -p "$ICONSET"
  sips -z 16 16   build/icon.png --out "$ICONSET/icon_16x16.png"     >/dev/null
  sips -z 32 32   build/icon.png --out "$ICONSET/icon_16x16@2x.png"  >/dev/null
  sips -z 32 32   build/icon.png --out "$ICONSET/icon_32x32.png"     >/dev/null
  sips -z 64 64   build/icon.png --out "$ICONSET/icon_32x32@2x.png"  >/dev/null
  sips -z 128 128 build/icon.png --out "$ICONSET/icon_128x128.png"   >/dev/null
  sips -z 256 256 build/icon.png --out "$ICONSET/icon_128x128@2x.png" >/dev/null
  sips -z 256 256 build/icon.png --out "$ICONSET/icon_256x256.png"   >/dev/null
  sips -z 512 512 build/icon.png --out "$ICONSET/icon_256x256@2x.png" >/dev/null
  sips -z 512 512 build/icon.png --out "$ICONSET/icon_512x512.png"   >/dev/null
  iconutil -c icns "$ICONSET" -o build/icon.icns
  echo "build/icon.icns зібрано через iconutil"
else
  node scripts/make-icns.mjs
fi

# --- 4) electron-builder ---------------------------------------------------------
npm install
export CSC_IDENTITY_AUTO_DISCOVERY=false
npx electron-builder --mac

for app in dist/*/Svitlo\ 2.3.app dist/Svitlo\ 2.3.app; do
  [ -d "$app" ] || continue
  codesign --force --deep --sign - "$app" >/dev/null 2>&1 || true
  xattr -dr com.apple.quarantine "$app" 2>/dev/null || true
  echo "Ad-hoc підписано: $app"
done

VERSION="$(node -p "require('./package.json').version")"
echo ""
echo "Готово: dist/SVITLO DASHA-${VERSION}-arm64.dmg і -x64.dmg (версія ${VERSION} — та сама, що на ПК)."
echo "Перший запуск (без нотарізації): правий клік по застосунку → «Відкрити», або: ${QUARANTINE_HINT}"
