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
│   ├── build_app.sh      ← збірка .app (копіює сервер і дашборд у бандл)
│   └── build_dmg.sh      ← пакування .dmg
├── app/                  ← FastAPI-сервер (той самий, що в Electron-версіях)
├── static/               ← дашборд (dashboard.html), шрифти, герби областей
├── data/seed/            ← стартові знімки графіків для першого запуску
├── serve.py              ← запуск сервера (venv-автоналаштування при першому старті)
├── bezsvitla_api.py      ← парсинг графіків bezsvitla.com.ua
├── emergency_api.py      ← аварійні відключення (тільки відображення на карті)
├── telegram_gpv.py       ← утиліти Telegram-звітів
└── telegram_bot.py       ← Telegram-бот (токен — у telegram_config.json, не в git)
```

## Оновлення та видалення

- **Оновлення:** перезібрати (див. вище), закрити застосунок із трея,
  замінити `/Applications/SvitloDash.app` новим бандлом і запустити знову.
  Дані, черги та налаштування в `~/Library/Application Support/BezSvitla/`
  при цьому зберігаються.
- **Видалення:** вийти із застосунку (правий клік по іконці в меню-барі →
  «Вийти»), видалити `/Applications/SvitloDash.app`, запущений агент
  (`launchctl unload ~/Library/LaunchAgents/ua.svitlo.widget.plist`)
  і за бажання теку `~/Library/Application Support/BezSvitla/`.
