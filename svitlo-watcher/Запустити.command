#!/bin/bash
# Подвійний клік: запускає «Графіки» і відкриває сторінку.
cd "$(dirname "$0")"
NODE=""
for n in "./node/node" "$HOME/development/node/bin/node" "$(command -v node)" /opt/homebrew/bin/node /usr/local/bin/node; do
  [ -n "$n" ] && [ -x "$n" ] && { NODE="$n"; break; }
done
if [ -z "$NODE" ]; then
  echo "Не знайдено Node.js. Встановіть його з https://nodejs.org і запустіть знову."
  read -r -p "Enter — закрити"; exit 1
fi
if curl -s -o /dev/null --max-time 1 http://localhost:5680/api/state; then
  echo "Програма вже працює, відкриваю сторінку."; open "http://localhost:5680"; exit 0
fi
(sleep 2; open "http://localhost:5680") &
echo "Графіки працює. Не закривайте це вікно, поки потрібна програма."
exec "$NODE" server.mjs
