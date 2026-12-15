SVITLO DASHA — оновлення для macOS, версія 1.0.13
====================================================

Цей ZIP зібрано на ПК з того самого коду, що й Windows-версія 1.0.13:
main.js, loading.html, server/ (дашборд, API, розклади) — ідентичні.
Windows-специфіка (python.exe, vendor під cp311/win) сюди НЕ входить:
Mac-Python і Mac-вендор поставить скрипт збирання.

ПЕРШЕ встановлення / повна перезбірка .app:
  1) Розпакуйте ZIP (подвійний клік або: unzip SVITLO-DASHA-mac-v1.0.13.zip)
  2) cd SVITLO-DASHA-mac-v1.0.13
  3) ./scripts/build-mac.sh
     → dist/*.dmg і dist/*.zip (arm64 + x64). Застосунок не підписано
       нотарізацією, тому перший запуск: правий клік → «Відкрити»
       (або xattr -dr com.apple.quarantine "/Applications/SVITLO DASHA.app").

ОНОВЛЕННЯ вже встановленого застосунку (без перезбірки, як на ПК):
  ./scripts/apply-mac-update.sh
  (копіює main.js/loading.html і свіжий server/ у встановлений застосунок,
   перезапускає його, дані й БД користувача не чіпає)

Перевірка версії: MAC-UPDATE.json ("version": "1.0.13") має збігатися
з версією Windows-збірки. Дані застосунку на Mac живуть, як і на Windows,
окремо від коду: ~/Library/Application Support/svitlo-win/
