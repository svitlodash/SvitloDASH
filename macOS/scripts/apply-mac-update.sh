#!/usr/bin/env bash
# Live-оновлення ВЖЕ ВСТАНОВЛЕНОГО SVITLO DASHA на macOS — аналог Windows
# scripts/apply-live.ps1: без перезбірки .app і без інсталятора.
#
#   ./scripts/apply-mac-update.sh [--no-restart] [ПАПКА_ОНОВЛЕННЯ]
#
# ПАПКА_ОНОВЛЕННЯ — розпакований пакет із ПК (SVITLO-DASHA-mac-v<версія>/);
# за замовчуванням — папка цього проєкту (батьківська для scripts/).
# Застосунок шукається у /Applications/SVITLO DASHA.app (або $SVITLO_APP).
#
# Що робить:
#   1) Зупиняє застосунок і його Python-сервер (порт 5678).
#   2) Копіює оболонку (main.js, loading.html, package.json, іконки) у
#      Contents/Resources/app/ («loose»-режим; старий app.asar — у страхувальний
#      app.asar.bak-<дата-час>) — сам .app при цьому НЕ перезбирається.
#   3) Копіює server/ (крім vendor/ data/ cache/) у
#      ~/Library/Application Support/svitlo-win/server/ — дані користувача
#      (БД, кеш, vendor) не чіпаються. У server/.version пишеться версія
#      пакета, щоб при старті main.js НЕ перезатер живий сервер кодом
#      із (старого) бандлу .app.
#   4) Перезапускає застосунок і чекає http://127.0.0.1:5678/api/health
#      (--no-restart — лише синхронізувати файли).
#
# Вбудований Python (.app/Contents/Resources/python) live-оновлення НЕ чіпає:
# його зміни, як і на ПК, потребують повної перезбірки (build-mac.sh).
set -euo pipefail

RESTART=1
UPDATE_DIR=""
for arg in "$@"; do
  case "$arg" in
    --no-restart) RESTART=0 ;;
    *) UPDATE_DIR="$arg" ;;
  esac
done
[ -n "$UPDATE_DIR" ] || UPDATE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UPDATE_DIR="$(cd "$UPDATE_DIR" && pwd)"

APP_PATH="${SVITLO_APP:-/Applications/SVITLO DASHA.app}"
[ -d "$APP_PATH" ] || APP_PATH="$HOME/Applications/SVITLO DASHA.app"
[ -d "$APP_PATH" ] || { echo "Помилка: не знайдено застосунок /Applications/SVITLO DASHA.app"; echo "Спочатку зберіть його: ./scripts/build-mac.sh  (або задайте SVITLO_APP=...)"; exit 1; }
[ -f "$UPDATE_DIR/main.js" ] || { echo "Помилка: у $UPDATE_DIR немає main.js — вкажіть розпаковану папку пакета (SVITLO-DASHA-mac-v<версія>)."; exit 1; }

RESOURCES="$APP_PATH/Contents/Resources"
EXEC_BIN="$APP_PATH/Contents/MacOS/SVITLO DASHA"

# userData на Mac: ~/Library/Application Support/svitlo-win (ім'я з package.json "name")
SUPPORT_DIR="$HOME/Library/Application Support"
USER_DATA="$SUPPORT_DIR/svitlo-win"
if [ ! -d "$USER_DATA" ] && [ -d "$SUPPORT_DIR/SVITLO DASHA" ]; then
  USER_DATA="$SUPPORT_DIR/SVITLO DASHA"
fi
LIVE_SERVER_DIR="$USER_DATA/server"

VERSION="$(node -p "require('$UPDATE_DIR/package.json').version" 2>/dev/null || echo '')"
echo "Оновлення до версії ${VERSION:-невідома} → $APP_PATH"

stop_svitlo() {
  # Python-сервер застосунку (uvicorn із нашого userData/бандлу), інакше
  # осиротить і триматиме порт 5678.
  local pids pid
  pids="$(pgrep -f "uvicorn app.main:app" 2>/dev/null || true)"
  for pid in $pids; do
    local cmdline
    cmdline="$(ps -p "$pid" -o command= 2>/dev/null || true)"
    case "$cmdline" in
      *"$USER_DATA"*|*"SVITLO DASHA.app"*)
        echo "Зупиняю Python-сервер (PID $pid)…"
        kill "$pid" 2>/dev/null || true ;;
    esac
  done
  pkill -f "SVITLO DASHA.app/Contents/MacOS" 2>/dev/null || true
  osascript -e 'quit app "SVITLO DASHA"' >/dev/null 2>&1 || true
  # Чекаємо, поки порт 5678 звільниться (max ~10 с).
  for _ in $(seq 1 20); do
    lsof -iTCP:5678 -sTCP:LISTEN >/dev/null 2>&1 || break
    sleep 0.5
  done
  pkill -9 -f "uvicorn app.main:app" 2>/dev/null || true
}

start_svitlo() {
  echo "Запускаю $APP_PATH…"
  codesign --force --deep --sign - "$APP_PATH" >/dev/null 2>&1 || true
  xattr -dr com.apple.quarantine "$APP_PATH" 2>/dev/null || true
  open -a "$APP_PATH"
  for _ in $(seq 1 45); do
    sleep 2
    if curl -fs http://127.0.0.1:5678/api/health >/dev/null 2>&1; then
      echo "Сервер відповів на /api/health — застосунок живий (версія ${VERSION:-?})."
      return 0
    fi
  done
  echo "Увага: за 90 с сервер не відповів. Дивіться $USER_DATA/server.log" >&2
  return 1
}

if [ "$RESTART" = "1" ]; then stop_svitlo; fi

# --- 1) Оболонка: пакет -> Contents/Resources/app/ (loose) ---------------------
if [ -f "$RESOURCES/app.asar" ]; then
  BAK="$RESOURCES/app.asar.bak-$(date +%Y%m%d-%H%M%S)"
  echo "Перше застосування: app.asar → $(basename "$BAK") (страховий бекап)"
  mv "$RESOURCES/app.asar" "$BAK"
fi
mkdir -p "$RESOURCES/app/build"
for f in main.js loading.html package.json; do
  cp "$UPDATE_DIR/$f" "$RESOURCES/app/$f"
  echo "app/$f"
done
cp "$UPDATE_DIR/build/icon.png" "$RESOURCES/app/build/icon.png"
cp "$UPDATE_DIR/build/icon.png" "$RESOURCES/app/icon.png"
[ -f "$UPDATE_DIR/build/icon.icns" ] && cp "$UPDATE_DIR/build/icon.icns" "$RESOURCES/app/build/icon.icns" || true
echo "app/build/icon.png, app/icon.png"

# --- 2) Сервер: пакет/server -> ~/Library/Application Support/svitlo-win/server -
mkdir -p "$LIVE_SERVER_DIR"
rsync -a \
  --exclude vendor/ --exclude data/ --exclude cache/ \
  --exclude __pycache__/ --exclude '*.pyc' \
  "$UPDATE_DIR/server/" "$LIVE_SERVER_DIR/"
echo "server/ (без vendor/ data/ cache/) → $LIVE_SERVER_DIR/"
# Скидаємо кеш байт-коду, щоб Python точно перечитав свіжі .py.
find "$LIVE_SERVER_DIR" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
# Версійний маркер живого сервера = версія пакета (див. шапку скрипта, п.3).
[ -n "$VERSION" ] && printf '%s' "$VERSION" > "$LIVE_SERVER_DIR/.version"

echo "Готово: правки застосовано на встановлений застосунок, .app не перезбирався."
if [ "$RESTART" = "1" ]; then
  start_svitlo
else
  echo "Перезапустіть застосунок із Dock/меню-ряду (іконка в меню-ба), щоб підхопити правки."
fi
