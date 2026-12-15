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
# варіант A: zip із GitHub-релізу
unzip SVITLO-DASHA-mac-v<версія>.zip && cd SVITLO-DASHA-mac-v<версія>
./scripts/build-mac.sh
```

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
