<p align="center">
  <img src="Windows%2011/build/icon.png" width="110" alt="SVITLO DASHA">
</p>

<h1 align="center">SVITLO DASHA</h1>

<p align="center">
  <strong>Дашборд графіків відключень світла для Windows 11 і macOS</strong><br>
  Графіки на сьогодні й завтра по областях України — просто у вікні застосунку,
  який живе в треї та сам оновлюється з GitHub.
</p>

<p align="center">
  <a href="https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/latest"><img src="https://img.shields.io/github/v/release/zasadiuk95alex-ui/SvitloDASH?color=e91e63&amp;style=for-the-badge" alt="Остання версія"></a>
  <a href="https://github.com/zasadiuk95alex-ui/SvitloDASH/releases"><img src="https://img.shields.io/github/downloads/zasadiuk95alex-ui/SvitloDASH/total?color=00bcd4&amp;style=for-the-badge" alt="Завантаження"></a>
  <img src="https://img.shields.io/badge/Windows-11-0078D6?style=for-the-badge&amp;logo=windows11" alt="Windows 11">
  <img src="https://img.shields.io/badge/macOS-Apple-555555?style=for-the-badge&amp;logo=apple" alt="macOS">
  <img src="https://img.shields.io/badge/Electron-33-47848F?style=for-the-badge&amp;logo=electron" alt="Electron">
</p>

---

## Можливості

- 📊 **Графіки відключень на сьогодні та завтра** по всіх областях України, із чергами й підчергами для кожної області.
- 🕘 **Історія змін** — коли й що оновилося; клік по запису вибирає область (її JSON автокопіюється в буфер) і позначає запис прочитаним — запис лишається в історії.
- 📋 **JSON для Google Console** — готовий JSON для черг одним кліком (кнопка JSON у рядку області або кнопка копіювання в панелі керування).
- ✈️ **Звіт для Telegram** — одним повідомленням: стан енергосистеми, графіки на сьогодні та завтра.
- 🔔 **Сповіщення про зміни** — звук і підказки, коли області публікують або оновлюють графіки.
- 🔄 **Автооновлення з GitHub** — застосунок сам перевіряє релізи (через хвилину після старту і далі кожні 4 години), показує банер у дашборді, пункт у треї та іконку оновлення в шапці; встановити можна в один клік.
- 🗕 **Трей і автозапуск** — закриття вікна ховає застосунок у трей; автозапуск із Windows вмикається в меню трея.
- ⚙️ **Повна автономність** — у бандлі вбудований Python 3.11 і сервер дашборду; дані користувача лежать окремо й зберігаються при оновленні.

## Завантажити

Найпростіше — готовий інсталятор із релізів:

### 👉 [Завантажити останню версію](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/latest)

1. Завантажте **`SVITLO DASHA Setup <версія>.exe`** зі сторінки релізу.
2. Запустіть інсталятор (Windows покаже попередження SmartScreen, бо застосунок не підписано: «Докладніше» → «Запустити у будь-якому разі»).
3. Застосунок встановиться й одразу запуститься. Перший старт може вимагати інтернету для встановлення залежностей сервера — процес видно у вікні завантаження.

> Також у кожному релізі є portable-версія — один exe без встановлення.

### 🍎 macOS

Той самий код і версія, що й на Windows (Mac-пакет синхронізується автоматично при кожному релізі):

1. Завантажте **`SVITLO-DASHA-mac-v<версія>.zip`** зі сторінки [останнього релізу](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/latest) і розпакуйте.
2. У розпакованій папці запустіть `./scripts/build-mac.sh` — скрипт підготує Python, залежності сервера саме під macOS, збере `.app` і `.dmg` (arm64 + x64) та підпише застосунок ad-hoc.
3. Застосунок не нотарізовано: перший запуск — правий клік по застосунку → «Відкрити» (або `xattr -dr com.apple.quarantine "/Applications/SVITLO DASHA.app"`).
4. Дані користувача живуть окремо — у `~/Library/Application Support/svitlo-win/`.

Детальна інструкція: [`macOS/README.md`](macOS/README.md).

### 🍎 SvitloDash для macOS (Swift, нативний застосунок)

Готовий файл застосунку — DMG у тому самому релізі (asset **`SvitloDash.dmg`**):

1. Завантажте **`SvitloDash.dmg`** зі сторінки [останнього релізу](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/latest).
2. Відкрийте DMG і перетягніть **SvitloDash** у «Програми» (Applications).
3. Перший запуск: правий клік по застосунку → «Відкрити» (або `xattr -dr com.apple.quarantine /Applications/SvitloDash.app`).
4. Перший старт ставить залежності сервера в `~/Library/Application Support/BezSvitla/` (потрібен інтернет); далі застосунок живе в меню-барі.

Повна інструкція та збірка з коду: [`macOS-swift/README.md`](macOS-swift/README.md).

## Оновлення

Оновлення приходять автоматично з GitHub:

- застосунок тихо перевіряє останній реліз при старті (через хвилину після готовності сервера) і далі кожні 4 години;
- коли з'являється новіша версія — у дашборді з'являється банер, у треї — пункт «Оновити до …», а в шапці — рожева крапка на іконці оновлення (Windows-сповіщення, якщо вікно сховане в трей);
- завантаження відбувається з прогресом у застосунку, встановлення — тихо, без майстра встановлення; після встановлення нова версія запускається сама;
- ваші дані (БД, кеш, налаштування у `%APPDATA%\svitlo-win\`) при оновленні зберігаються.

## Історія версій

Повний опис змін кожного релізу — на сторінках релізів GitHub, а коротка стрічка версій — тут і на [HTML-сторінці історії](https://zasadiuk95alex-ui.github.io/SvitloDASH/):

| Версія | Що нового |
|---|---|
| [1.0.13](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/tag/v1.0.13) | Встановлення оновлення в самому додатку (заміна файлів + кнопка перезавантаження); липка шапка; ретро-рамка бейджа версії |
| [1.0.12](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/tag/v1.0.12) | Історію змін повернено до попередньої поведінки; клік по запису більше не видаляє його автоматично |
| [1.0.11](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/tag/v1.0.11) | Застосунок перейменовано на SVITLO DASHA; чіткіші цифри версії в шапці |
| [1.0.10](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/tag/v1.0.10) | Тиха установка оновлення після кліку й автозапуск нової версії |
| [1.0.9](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/tag/v1.0.9) | Чіткіші цифри версії (більший шрифт без нахилу й блюру) |
| [1.0.8](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/tag/v1.0.8) | Іконка оновлення в шапці; перевірка через хвилину після старту; прибрано групи 7.2/12.2 Тернопілля |
| [1.0.7](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/tag/v1.0.7) | Клік по історії копіював JSON області (поведінку скасовано в 1.0.12) |
| [1.0.6](https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/tag/v1.0.6) | Банери оновлень у дашборді, екран встановлення з прогресом, автозапуск після встановлення |

Оновлення вже встановлених застосунків не потребують перевстановлення інсталятором: додаток сам завантажує пакет релізу з GitHub, замінює файли в себе й перезавантажується кнопкою на банері.

## Для розробників

Потрібен Node.js 20+:

```powershell
git clone https://github.com/zasadiuk95alex-ui/SvitloDASH.git
cd "Windows 11"
npm install
npm start          # запуск у режимі розробки (Electron, файли з папки проєкту)
npm run dist       # зібрати інсталятор і portable для Windows x64
```

Збірка для macOS (на самому Mac, потрібен Xcode Command Line Tools):

```bash
git clone https://github.com/zasadiuk95alex-ui/SvitloDASH.git
cd SvitloDASH/macOS
./scripts/build-mac.sh   # Python + залежності під macOS, .app/.dmg (arm64 + x64)
```

> Залежності сервера (`server/vendor/`) у git не тримаються: ставляться
> автоматично при збірці Mac-версії або при першому запуску застосунку.

**Публікація нової версії одним викликом** (bump версії → збірка → winget-маніфести → git commit/push/тег → реліз на GitHub):

```powershell
$env:GH_TOKEN = 'ghp_...'   # токен GitHub зі скоупом repo
npm run release:all -- --bump patch
```

Після цього встановлені застосунки самі побачать оновлення.

## Структура репозиторію

```text
SvitloDASH/
├── README.md                  ← ви тут
├── Windows 11/                ← застосунок SVITLO DASHA для Windows
│   ├── main.js                ← Electron-оболонка, трей, оновлення з GitHub
│   ├── preload.js             ← міст оновлень для дашборду
│   ├── server/                ← вбудований Python-сервер і дашборд (static/dashboard.html)
│   ├── resources/python/      ← embeddable Python 3.11 для бандлу
│   ├── scripts/               ← збірка, live-застосування правок, реліз (release-all.mjs)
│   ├── winget/                ← маніфести winget і нотатки до релізів
│   └── README.md              ← детальна інструкція користувача й розробника
├── macOS/                     ← Mac-проєкт: той самий код і версія (синхронізується при кожному Windows-релізі)
│   ├── main.js / preload.js   ← та сама Electron-оболонка, Mac-конфіг у package.json
│   ├── server/                ← той самий сервер і дашборд (без Windows-vendor)
│   ├── scripts/               ← build-mac.sh (збірка), apply-mac-update.sh (оновлення)
│   └── MAC-UPDATE.json        ← версія + SHA256 файлів Mac-пакета
├── macOS-swift/               ← нативний Swift-застосунок SvitloDash для macOS (код + сервер + дашборд)
└── docs/                      ← HTML-сторінка історії версій (GitHub Pages)
```

## Детальна документація

Повна інструкція — встановлення, редагування без переустановлення, оновлення для macOS, збірка та релізний ланцюжок:

👉 [`Windows 11/README.md`](Windows%2011/README.md)

---

<p align="center">
  SVITLO DASHA для Windows 11 і macOS · дашборд графіків відключень · <a href="https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/latest">завантажити останню версію</a>
</p>
