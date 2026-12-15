# SVITLO DASHA для macOS

Ця папка — Mac-проєкт застосунку: **той самий код, інтерфейс і версія**, що й
Windows-проєкт у [`../Windows 11`](../Windows%2011). Окремої кодової бази немає —
при кожному Windows-релізі (`npm run release:all` у `Windows 11/`) ця папка
автоматично синхронізується експортом (`scripts/export-mac-update.mjs`),
а zip-пакет тієї самої версії кладеться assets'ом у GitHub-реліз. Тобто
оновлення на Windows = оновлення і для Mac, однією версією.

У папці лежить готовий до збирання пакет: `main.js`, `preload.js`,
`loading.html`, `package.json` (Mac-конфіг electron-builder), `server/`
(дашборд, API, графіки — без Windows-`vendor/` і runtime-даних),
`build/icon.icns`, скрипти для Mac і `MAC-UPDATE.json` (версія + SHA256 файлів —
звірити, що Mac отримав саме цю версію).

## Перше встановлення (на Mac)

```bash
# Актуальна версія визначається автоматично з останнього релізу на GitHub
VERSION=$(curl -fsSL https://api.github.com/repos/zasadiuk95alex-ui/SvitloDASH/releases/latest \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['tag_name'].lstrip('v'))")
echo "Завантажую SVITLO DASHA v$VERSION…"
curl -L -o "SVITLO-DASHA-mac-v$VERSION.zip" \
  "https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/download/v$VERSION/SVITLO-DASHA-mac-v$VERSION.zip"
unzip "SVITLO-DASHA-mac-v$VERSION.zip"
cd "SVITLO-DASHA-mac-v$VERSION"
./scripts/build-mac.sh
```

Версію в іменах `.dmg` і в застосунку скрипт прописує автоматично — він читає її
з `package.json` (та сама, що у Windows-релізі; звірити можна в `MAC-UPDATE.json`).

Або клонуйте репозиторій і беріть цю папку `macOS/` напряму. `build-mac.sh`
поставить залежності сервера саме під macOS у `server/vendor/`, збере
`.app`/`.dmg` (arm64 + x64) і підпише ad-hoc. Застосунок не нотарізовано:
перший запуск — правий клік → «Відкрити» (або `xattr -dr com.apple.quarantine`).

## Оновлення встановленого застосунку

```bash
./scripts/apply-mac-update.sh
```

Live-оновлення без перезбірки (аналог `npm run live` на ПК): копіює свіжі
`main.js`/`loading.html`/`preload.js` і `server/` у встановлений `.app`
і в дані застосунку, перезапускає його. Дані користувача не чіпаються:
вони живуть окремо — `~/Library/Application Support/svitlo-win/` (БД, кеш,
налаштування).
