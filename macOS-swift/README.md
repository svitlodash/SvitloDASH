# SvitloDash для macOS (Swift, нативний застосунок)

Нативна macOS-версія: Swift-агент у меню-барі + вбудований Python-сервер
(той самий FastAPI, що в Electron-версіях) + веб-дашборд у WKWebView.
Дані користувача: `~/Library/Application Support/BezSvitla/`.

## Завантажити DMG (найпростіше)

1. Відкрийте сторінку останнього релізу:
   <https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/latest>
2. У розділі **Assets** завантажте **`SvitloDash.dmg`**.
3. Відкрийте DMG і перетягніть **SvitloDash** у папку «Програми»
   (Applications) — або в Терміналі:
   ```bash
   open SvitloDash.dmg   # потім перетягнути значок у Applications
   ```
4. Перший запуск (застосунок не нотарізовано): правий клік по
   **SvitloDash** у «Програмах» → «Відкрити» → «Відкрити». Або в Терміналі:
   ```bash
   xattr -dr com.apple.quarantine /Applications/SvitloDash.app
   open /Applications/SvitloDash.app
   ```
5. Перший старт може тривати хвилину-дві: застосунок сам створить
   віртуальне середовище Python і поставить залежності сервера
   (потрібен інтернет). Далі сервер піднімається за кілька секунд.
6. Після запуску застосунок живе в меню-барі (⚡, підказка «Є світло» /
   «до HH:MM»); клік по іконці — міні-віджет черги, правий клік — меню.

## Збірка з коду

Потрібні Xcode Command Line Tools (`xcode-select --install`) і Python 3.10+:

```bash
git clone https://github.com/zasadiuk95alex-ui/SvitloDASH.git
cd SvitloDASH/macOS-swift/MAC
ARCHS=arm64 ./build_app.sh   # → dist/SvitloDash.app (лише Apple Silicon)
./build_app.sh               # → universal (arm64 + x86_64), довше
./build_dmg.sh               # → dist/SvitloDash.dmg
cp -R dist/SvitloDash.app /Applications/
xattr -dr com.apple.quarantine /Applications/SvitloDash.app
open /Applications/SvitloDash.app
```

## Структура

```text
macOS-swift/
├── MAC/                  ← Swift-код застосунку й агента (main.swift, agent.swift)
│   ├── build_app.sh      ← збірка .app (сервер і дашборд бере з ../update/)
│   └── build_dmg.sh      ← пакування .dmg
└── README.md             ← ви тут
```

Спільні сервер і дашборд — у корені репозиторію в папці **`update/`**
(`app/` — FastAPI-бекенд, `static/` — дашборд, шрифти й герби, `*.py` —
парсери та Telegram-бот, `data/seed/` — стартові знімки): ті самі файли
використовує і Windows-версія, тож правка в `update/` оновлює обидві
платформи (живе оновлення з git підхоплює її без перевстановлення сам).

## Оновлення та видалення

- **Оновлення:** перезібрати (див. вище), закрити застосунок із трея,
  замінити `/Applications/SvitloDash.app` новим бандлом і запустити знову.
  Дані, черги та налаштування в `~/Library/Application Support/BezSvitla/`
  при цьому зберігаються.
- **Видалення:** вийти із застосунку (правий клік по іконці в меню-барі →
  «Вийти»), видалити `/Applications/SvitloDash.app`, запущений агент
  (`launchctl unload ~/Library/LaunchAgents/ua.svitlo.widget.plist`)
  і за бажання теку `~/Library/Application Support/BezSvitla/`.

## Технології

- **Swift + AppKit + WKWebView** — нативна оболонка, меню-бар, міні-віджет черги.
- **Python-сервер** — спільний із Windows код у `../update/` (FastAPI/uvicorn,
  Python 3.11; залежності віртуального середовища ставляться при першому запуску).
- **Дашборд** — той самий `dashboard.html` із `../update/static/`, копіюється в бандл при збірці.

## Тестування

- Збірка: `./MAC/build_app.sh` і `./MAC/build_dmg.sh` на Mac (Xcode CLT) — перевіряється саме на Mac.
- Із кореня репозиторію: `node tests/smoke.mjs` (узгодженість версій Swift/Windows, маркери синхронізації).
- Ручний прогін: запуск → меню-бар → міні-віджет → живі оновлення з git (банер → «Що нового» → встановити файли → «Оновити»).

## Відомі обмеження

- Застосунок не підписано нотарізацією Apple — перший запуск через правий клік → «Відкрити» (або зняття quarantine).
- Перший старт потребує інтернету (віртуальне середовище Python і залежності сервера).
- Живі git-оновлення замінюють файли сервера/дашборда в даних застосунку; повна перезбірка потрібна лише при зміні Swift-коду чи залежностей.
