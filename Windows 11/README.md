# SVITLO DASHA для Windows 11 (окрема версія)

Electron-застосунок: дашборд графіків відключень.
Працює автономно: всередині бандлу — вбудований Python 3.11 (embeddable)
і копія того самого FastAPI-сервера, що й у macOS-версії.

## Що всередині

- **Головне вікно** — той самий ретро-дашборд (`http://127.0.0.1:5678/`),
  закриття вікна ховає застосунок у трей.
- **Сповіщення Windows** про події **усіх областей і черг** — зміну графіка,
  новий/змінений графік на завтра, аварійне відключення та нагадування:
  головний процес сам слухає стрім подій сервера (`/api/events`, SSE)
  і показує тости (клік по тосту відкриває дашборд); у заголовку тосту
  видно область події.
- Меню трея: дашборд, «Оновлення з GitHub…», автозапуск із Windows,
  «Відкрити папку з файлами застосунку…», «Перезапустити застосунок», вихід.
  Клік по іконці трея відкриває дашборд.

## Перший запуск

1. Запустіть `SVITLO DASHA Setup 1.0.5.exe` (інсталятор) або `SVITLO DASHA 1.0.5.exe` (portable) — один раз.
2. Застосунок не підписано цифровим підписом — Windows покаже попередження
   SmartScreen («Докладніше» → «Запустити у будь-якому разі»).
3. **Перший старт потребує інтернету**: вбудований Python один раз
   встановить залежності сервера (FastAPI/uvicorn/APScheduler) у свою папку
   в `%APPDATA%\svitlo-win\server\vendor`. Процес видно у вікні завантаження.
4. Сервер, дані (БД) і логи лежать у `%APPDATA%\svitlo-win\` (`server.log`).

## Оновлення з GitHub (у застосунку)

Меню трея → **«Оновлення з GitHub…»**: застосунок перевіряє останній реліз на
GitHub (<https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/latest>),
завантажує новий інсталятор у `%APPDATA%\svitlo-win\updates\` (прогрес —
у підказці іконки трея) і пропонує встановити: застосунок закривається,
інсталятор запускається вже після його виходу. При старті застосунок тихо
перевіряє наявність новішої версії й показує тільки сповіщення — нічого не
качає без вашої згоди. Дані користувача (`%APPDATA%\svitlo-win\`: БД, кеш,
налаштування) при оновленні зберігаються.

## Автопублікація нової версії з Windows (один запуск)

Щоб нова версія сама дійшла до встановлених Windows-застосунків, її треба
опублікувати релізом на GitHub (`releases/tag/v<версія>` з інсталятором —
саме його шукає перевірка оновлень у `main.js`). Це робить один запуск
(`scripts/release-all.mjs`) із клону репозиторію:

```powershell
# 1) release notes для НОВОЇ версії (копія попереднього файлу зі своїм текстом)
#    winget\release-notes-<нова_версія>.md
# 2) токен GitHub зі скоупом repo
$env:GH_TOKEN = 'ghp_...'
# 3) одним викликом: bump -> збірка -> winget-маніфести -> git commit/push/tag -> GitHub-реліз -> PR у winget
npm run release:all -- --bump patch
```

За кроками: піднімає `version` у `package.json`/`package-lock.json`
(і fallback у `main.js`), якщо бракує папки `winget\SvitloDash.Svitlo\<версія>\` —
створює її копією попередньої, збирає інсталятор (`npm run dist`), вписує
SHA256/URL у маніфести (`winget validate`), комітить у git лише файли цього
релізу (`package.json`, `package-lock.json`, `main.js`, `winget\`), пушить
гілку і тег `v<версія>` в `origin`, публікує GitHub-реліз та відкриває/
оновлює PR у `microsoft/winget-pkgs`. Після цього встановлені застосунки
самі побачать нову версію при черговій перевірці GitHub.

Опції: `--bump minor|major` (замість `patch`), без `--bump` — версія з
`package.json` як є; `--version X.Y.Z`; `--skip-build` (перевикористати
готовий інсталятор), `--skip-git`, `--skip-publish`, `--skip-winget`,
`--update-pr <номер>` (оновити наявний PR у winget-pkgs), `--dry-run`
(показати план, нічого не змінюючи). Запуск ідемпотентний: уже створені
тег/реліз повторно не дублюються. Без `GH_TOKEN` скрипт зупиняється на
перевірках, ще до збірки; брудне дерево git — теж (закомітьте зміни або
`--skip-git`).

## Редагування без переустановлення exe

Exe встановлюється **один раз** — далі жодна правка не потребує
ні перезбірки, ні інсталятора. Як саме правка потрапляє у встановлений
застосунок, залежить від режиму запуску оболонки:

- **Loose-режим** (звичайний для вже встановленої машини): exe запускає
  розпаковану папку `resources\app\` поруч із собою замість `app.asar`.
  Джерело правди — файли проєкту; після правки їх переносить на місце
  скрипт (див. нижче). Сам бінарний exe при цьому не змінюється.
- **Asar-режим** (свіжий інсталятор): при першому запуску застосунок
  копіює оболонку з `app.asar` у `%APPDATA%\svitlo-win\app-content\`
  (лише відсутні файли) і далі запускає саме її; правки вносяться там.

Python-сервер в обох режимах працює з `%APPDATA%\svitlo-win\server\`
(`app\`, `static\` (дашборд), `*.py`, `data\` із БД користувача).

### Застосувати правки з проєкту (loose-режим)

```powershell
npm run live   # або: powershell -ExecutionPolicy Bypass -File scripts\apply-live.ps1 -Restart
```

Скрипт: зупиняє застосунок і його Python, копіює оболонку проєкту в
`resources\app\` (при першому застосуванні старий `app.asar` переходить
у страховий `app.asar.bak-<дата-час>` — повернути можна перейменуванням
назад), копіює `server\` (крім `vendor\ data\ cache\`) у
`%APPDATA%\svitlo-win\server\`, запускає exe знову і чекає
`http://127.0.0.1:5678/api/health`. Без `-Restart` скрипт лише
синхронізує файли — тоді застосунок треба перезапустити вручну
(трей → «Перезапустити застосунок»).

Наживо не редагуються лише вбудований Python (`resources\python\` біля
exe) і сам exe — їхні зміни, як і раніше, потребують перезбірки.
Якщо відредагований `app-content\main.js` (asar-режим) аварійно падає
при старті, застосунок сам повертається до вбудованої логіки, а помилка
пишеться в `%APPDATA%\svitlo-win\app-content-error.log`.

## Оновлення для macOS (той самий код, та сама версія)

Windows і macOS-версії — один проєкт: `main.js`, `loading.html` і `server/`
(дашборд, API, графіки) спільні, а версія береться лише з `package.json`
(`main.js` читає її через `app.getVersion()`), тож bump версії на ПК
автоматично дає ту саму версію і на Mac.

### 1) На ПК: експорт Mac-пакета

```powershell
npm run mac:export -- --with-python
# → dist-mac\Svitlo-2.3-mac-v<версія>.zip  (без --with-python — лише код, ~1.3 МБ;
#   з --with-python — ще й готовий Python 3.11 під arm64+x64, Mac офлайн)
```

ZIP містить `main.js`, `loading.html`, `package.json` (з Mac-конфігом
electron-builder), `server/` без Windows-`vendor/` і без runtime-даних,
`build/icon.icns`, скрипти для Mac і `MAC-UPDATE.json` (версія + SHA256
кожного файлу — звірити, що Mac отримав саме цю версію ПК).

### 2) На Mac: перше збирання або оновлення

```bash
unzip Svitlo-2.3-mac-v<версія>.zip && cd Svitlo-2.3-mac-v<версія>

./scripts/build-mac.sh          # перший раз: Python для Mac + vendor під macOS
                                # + electron-builder --mac → dist/*.dmg (arm64+x64)
./scripts/apply-mac-update.sh   # далі: live-оновлення встановленого .app
                                # (аналог npm run live на ПК, без перезбірки)
```

`build-mac.sh` сам поставить залежності сервера саме під macOS у
`server/vendor/`, збере `.app`/`.dmg` і підпише ad-hoc; застосунок не
нотарізовано, тому перший запуск — правий клік → «Відкрити» (або
`xattr -dr com.apple.quarantine`). Дані на Mac живуть, як на ПК, окремо
від коду: `~/Library/Application Support/svitlo-win/` (БД там, не в бандлі).
Зміни вбудованого Python, як і на Windows, потребують повної перезбірки.

## Збірка (із Windows або крос-збірка з macOS/Linux)

Потрібен Node.js 20+:

```powershell
cd "Windows 11"
npm install
npm run dist        # → dist\SVITLO DASHA Setup 1.0.5.exe та portable .exe
```

`resources/python/` — embeddable Python 3.11.9 amd64 (з python.org) +
`get-pip.py`; сервер лежить прямо в цьому проєкті в папці `server/`
(зібрано з SvitloDash: `app/`, `static/`, `bezsvitla_api.py`,
`emergency_api.py`, `telegram_gpv.py`, `requirements.txt`,
`data/seed/` + `data/queue_labels.json`, плюс готовий `vendor/`
із залежностями під cp311/win-amd64 для офлайн першого запуску)
і потрапляє в застосунок через `extraResources` у `package.json`.
Runtime-БД (`data/svitlo.db`, `telegram_bot.sqlite3`,
`telegram_config.json` з токеном бота) у бандл НЕ кладуться —
сервер створює їх сам у `%APPDATA%\svitlo-win\server\data`.

Щоб оновити сервер із нової копії SvitloDash: скопіювати в `server/`
перелічені файли з кореня SvitloDash (і не забути mount `/gerby`
у `server/app/main.py` та папку `static/gerby/`).

Розробка: `npm start` (Electron наживо; інтерфейс і сервер беруться прямо
з файлів проєкту — `./server` тощо, правки підхоплюються
після перезапуску без перекопіювання; БД/кеш лишаються в `%APPDATA%`).

Збірка кладе редаговані файли в `app.asar` (electron-builder не дає
покласти той самий файл одночасно в asar і в `extraResources`). При
першому запуску завантажувач у `main.js` копіює їх із asar у
`%APPDATA%\svitlo-win\app-content\` (лише відсутні файли) і звідти далі
запускає застосунок; сам asar лишається страховим fallback'ом, якщо
жива копія `main.js` пошкоджена.
