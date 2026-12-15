#!/bin/bash
# Синхронізація дашборда в усі копії проєкту.
#
# Джерело істини: оновлення/static/dashboard.html (спільна папка Mac + Windows).
# Копії: cordova www (dashboard.html, index.html з <base href>, app/assets),
#        оновлення/static/app/assets, зібраний SvitloDash.app (Resources + Resources/static).
# Наприкінці піднімає версію кешу в усіх sw.js, щоб клієнти не тримали стару сторінку.
#
#   ./sync_dashboard.sh            # синхронізувати
#   CORDOVA_BASE=./ ./sync_dashboard.sh   # без <base href> (локальний сервер)

set -euo pipefail
cd "$(dirname "$0")"

SRC="оновлення/static/dashboard.html"
CORDOVA_BASE="${CORDOVA_BASE:-http://192.168.31.91:5678/}"
CORDOVA="cordova-app/SvitloDash/www"
MAC="macOS-swift/MAC/dist/SvitloDash.app/Contents/Resources"

[ -f "$SRC" ] || { echo "Немає $SRC" >&2; exit 1; }

sum_before=$(md5 -q "$SRC")
echo "Джерело: $SRC ($(stat -f%z "$SRC") Б, md5 ${sum_before:0:8}…)"

# --- 1. Копії дашборда ------------------------------------------------------
copy_to() {
  [ -d "$(dirname "$1")" ] || { echo "  пропуск (немає теки): $1"; return 0; }
  cp "$SRC" "$1"
  echo "  ✔ $1"
}

echo "Копіюю:"
copy_to "$CORDOVA/dashboard.html"
copy_to "$CORDOVA/app/assets/dashboard.html"
copy_to "оновлення/static/app/assets/dashboard.html"
copy_to "$MAC/dashboard.html"
copy_to "$MAC/static/dashboard.html"
copy_to "$MAC/static/app/assets/dashboard.html"

# --- 2. Стартова сторінка Cordova = дашборд + <base href> -------------------
if [ -d "$CORDOVA" ]; then
  python3 - "$SRC" "$CORDOVA/index.html" "$CORDOVA_BASE" <<'PY'
import sys
from pathlib import Path

src, dst, base_url = sys.argv[1], sys.argv[2], sys.argv[3]
html = Path(src).read_text(encoding="utf-8")
title = "<title>Без світла — дашборд</title>"
if title not in html:
    sys.exit("немає <title> у джерелі")
out = html.replace(title, f'{title}\n<base href="{base_url}">', 1)
Path(dst).write_text(out, encoding="utf-8")
print(f"  ✔ {dst} (+ <base href=\"{base_url}\">)")
PY
fi

# --- 3. Версія кешу service worker -----------------------------------------
echo "Кеш service worker:"
for f in оновлення/static/sw.js "$CORDOVA/sw.js" "$MAC/sw.js" "$MAC/static/sw.js"; do
  [ -f "$f" ] || continue
  python3 - "$f" <<'PY'
import re, sys
from pathlib import Path

p = Path(sys.argv[1])
text = p.read_text(encoding="utf-8")
m = re.search(r"const CACHE = 'bezsvitla-v(\d+)';", text)
if not m:
    print(f"  ? {p}: версію не знайдено")
    sys.exit(0)
old, new = int(m.group(1)), int(m.group(1)) + 1
p.write_text(text.replace(m.group(0), f"const CACHE = 'bezsvitla-v{new}';"), encoding="utf-8")
print(f"  ✔ {p}: v{old} → v{new}")
PY
done

# --- 4. Перевірка -----------------------------------------------------------
echo "Перевірка md5:"
bad=0
while IFS= read -r f; do
  sum=$(md5 -q "$f" 2>/dev/null || echo "-")
  [ "$sum" = "$sum_before" ] && mark="✔" || { mark="✘"; bad=1; }
  printf "  %s %s\n" "$mark" "$f"
done < <(find . -name "dashboard.html" -not -path "*/node_modules/*" -not -path "./cache/*")
[ "$bad" -eq 0 ] && echo "Усі копії ідентичні." || { echo "Є розбіжності!" >&2; exit 1; }
