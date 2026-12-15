# Публікація SVITLO DASHA у winget

Тут лежать готові маніфести для `SvitloDash.Svitlo` версії `1.0.5`.

## Статус (1.0.5)

- ✅ Реліз `v1.0.5` опубліковано: <https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/tag/v1.0.5>
  (asset `Svitlo.2.3.Setup.1.0.5.exe`, 100 966 822 байт, публічно віддається — HTTP 200)
- ✅ Інсталятор: `dist\Svitlo 2.3 Setup 1.0.5.exe`, SHA256 — нижче
- ✅ Маніфести `1.0.5` провалідовані локально, запис — UTF-8 **без BOM**
- 🔄 PR у winget-pkgs: <https://github.com/microsoft/winget-pkgs/pull/507049> —
  оновлено на місці до 1.0.5 (`--update-pr 507049`, коміт `0366e6d` у гілці
  `SvitloDash.Svitlo-1.0.4`; папка `1.0.4` видалена, додана `1.0.5`)
- ✅ Серверна валідація 1.0.5: етапи 01–07 **Succeeded** (Pull Request,
  Manifest, URLs, URL Domain, Manifest Policy, Catalog, Installers Scan).
  Для 1.0.4 Manifest Validation падала саме на `installer.yaml`: старий
  `prepare-winget.ps1` писав через `Set-Content -Encoding UTF8`, що у
  Windows PowerShell 5.1 додає BOM, — локальна `winget validate` його
  пробачає, серверна Schema Validation — ні. У 1.0.5 скрипт пише без BOM.
- 🔄 Етап 08 Installation Validation: перший запуск упав
  (`Validation-Shell-Execute`, ~2 хв): ProductCode у маніфесті
  був `{42468F3C-…}` з фігурними дужками, а NSIS записує ARP-ключ без дужок.
  Виправлено на голий GUID + додано `Upgrade: --updated` (як у
  Doist.Todoist), запушено коміт `3f5e1c5`; локальний
  `winget install --manifest ...\1.0.5` проходить (87 с, без елевації,
  інсталятор `asInvoker`, режим PerUser). Повторна валідація на етапі 08
  триває незвично довго (>20 хв станом на останню перевірку; попередня
  невдала спроба падала за ~2 хв) — якщо фінал буде failure, коментар
  `@wingetbot run` на PR перезапустить перевірку.
- ⏳ **CLA** — автор має сам прокоментувати на PR:
  `@microsoft-github-policy-service agree` (без компанії — якщо sole ownership).

Поки PR не замерджено, пакета немає в джерелі `winget`, тому UniGetUI його
не покаже і оновлень через UniGetUI не буде. Після мержу:

```powershell
winget install --id SvitloDash.Svitlo -e    # або знайти «SVITLO DASHA» в UniGetUI (джерело Winget)
winget upgrade --id SvitloDash.Svitlo
```

### Швидкий шлях (реліз + PR одним викликом)

```powershell
npm run dist                                   # інсталятор для версії з package.json
$env:GH_TOKEN = 'ghp_...'                      # скоуп repo
npm run release -- --update-pr 507049          # prepare -> GitHub release -> оновити PR #507049 до 1.0.5
```

`scripts/release.mjs` сам підставить версію з `package.json`, проголить
хеш/URL у маніфести, опублікує реліз і оновить PR (стара папка `1.0.4` у гілці
PR видалиться, додасться `1.0.5`, назва PR оновиться). `--dry-run` показує
команди без виконання.

## Що вже підготовлено

- Інсталятор: `dist\Svitlo 2.3 Setup 1.0.5.exe`
- SHA256: `691B8FC4A0A3900BB7665D69E2138D9623D680EF8F331FDC3EBBE4B6850BDA9B`
- Маніфести: `winget\SvitloDash.Svitlo\1.0.5\`
  - `SvitloDash.Svitlo.yaml` — версія
  - `SvitloDash.Svitlo.installer.yaml` — інсталятор, URL, хеш
  - `SvitloDash.Svitlo.locale.uk-UA.yaml` — назва/опис
- `winget validate --manifest winget\SvitloDash.Svitlo\1.0.5` — проходить.
- У застосунку виправлено оновлення: при зміні версії перезаписується код
  (`app-content\main.js`, сервер у `%APPDATA%\svitlo-win\server`), а `data\`,
  `cache\` і `prefs.json` зберігаються.

## Крок 1. Викласти інсталятор у GitHub Releases

Варіант через веб-інтерфейс:

1. Відкрийте <https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/new>.
2. Tag: `v1.0.5`, назва: `Svitlo 2.3 1.0.5`.
3. Прикріпіть `dist\Svitlo 2.3 Setup 1.0.5.exe`.
4. Опублікуйте.

Варіант через GitHub CLI (потрібен `gh` і `gh auth login`):

```powershell
winget install --id GitHub.cli -e
gh auth login
gh release create v1.0.5 "dist\Svitlo 2.3 Setup 1.0.5.exe" `
  --repo zasadiuk95alex-ui/SvitloDASH `
  --title "Svitlo 2.3 1.0.5" --notes "Svitlo 2.3 1.0.5"
```

Після публікації посилання в маніфесті має відкриватися:

```text
https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/download/v1.0.5/Svitlo.2.3.Setup.1.0.5.exe
```

> GitHub замінює пробіли в імені asset на крапки, тому в URL стоїть
> `Svitlo.2.3.Setup.1.0.5.exe`, а не `Svitlo%202.3%20Setup%201.0.5.exe`.
> `prepare-winget.ps1` враховує це автоматично.

Варіант без `gh` — скриптом (потрібен токен зі скоупом `repo`):

```powershell
$env:GH_TOKEN = 'ghp_...'
node scripts\publish-release.mjs --tag v1.0.5 `
  --title "Svitlo 2.3 1.0.5" `
  --notes winget\release-notes-1.0.5.md `
  --asset "dist\Svitlo 2.3 Setup 1.0.5.exe" `
  --repo zasadiuk95alex-ui/SvitloDASH
```

Скрипт створює реліз (або оновлює наявний), перезаливає asset і перевіряє,
що файл віддається без авторизації.

> Якщо інсталятор перезібрано — хеш зміниться. Запустіть
> `npm run winget:prepare`
> (він перерахує SHA256, оновить маніфест і провалідує його).

## Крок 2. PR у microsoft/winget-pkgs

> Для 1.0.5 замість кроків 1–5 нижче: PR #507049 уже відкритий, тому
> `npm run release -- --update-pr 507049` оновлює його на місці (гілка
> `SvitloDash.Svitlo-1.0.4`, папка `1.0.4` → `1.0.5`, нова назва PR).
> Новий PR на той самий пакет, поки перший відкритий, не відкривати.
> Автоматично: `node scripts\open-winget-pr.mjs --version 1.0.5 --update-pr 507049`

1. Зробіть форк <https://github.com/microsoft/winget-pkgs>.
2. У форку створіть папку:

```text
manifests/s/SvitloDash/Svitlo/1.0.5/
```

3. Скопіюйте туди три YAML-файли з `winget\SvitloDash.Svitlo\1.0.5\`.
4. Перевірте локально:

```powershell
winget validate --manifest manifests\s\SvitloDash\Svitlo\1.0.5
```

5. Закомітьте й відкрийте PR у `microsoft/winget-pkgs`.
   Назва PR: `New package: SvitloDash.Svitlo version 1.0.5`.

Після мержу:

```powershell
winget install --id SvitloDash.Svitlo -e
winget upgrade --id SvitloDash.Svitlo
```

## Перевірка маніфесту й локальний тест

Валідація (працює без прав адміністратора):

```powershell
winget validate --manifest winget\SvitloDash.Svitlo\1.0.5
```

Локальне встановлення з маніфесту потребує **одноразового** дозволу
від адміністратора:

```powershell
winget settings --enable LocalManifestFiles
```

Після цього (від звичайного користувача):

```powershell
winget install --manifest winget\SvitloDash.Svitlo\1.0.5
winget upgrade --id SvitloDash.Svitlo
```

> `winget download --manifest` на цьому ПК поки що відмовляє саме через
> невимкнений `LocalManifestFiles`.

## Перезбірка інсталятора

```powershell
npm run dist
npm run winget:prepare   # перерахує SHA256, оновить маніфест, провалідує
```

Якщо після `npm ci` збірка падає з `spawn UNKNOWN` на кроці uninstaller —
це Smart App Control блокує запуск непідписаного стаба. Патч:

```powershell
npm run patch:builder
```

Він дозволяє перевикористати `dist\__uninstaller-nsis-*.exe` з попередньої
збірки. Патч безпечний, поки не змінюються `appId` / `productName`.

## Важливо

- **Smart App Control.** На цьому ПК увімкнено SAC
  (`VerifiedAndReputablePolicyState = 1`), тому непідписаний інсталятор
  блокується ще до встановлення. Для користувачів із SAC потрібен підпис
  коду (Azure Trusted Signing або OV/EV сертифікат). Для публікації в
  winget підпис не обов'язковий, але без нього частина користувачів
  отримає блокування.
- **ProductCode** для оновлення: `{42468F3C-9002-531F-B030-5E5C9B4B9C1C}`
  (генерується з `appId` і не змінюється між версіями).
- **Дані користувача** при оновленні не видаляються: БД, кеш, налаштування
  лежать у `%APPDATA%\svitlo-win\`.
- Для наступних версій: підніміть `version` у `package.json` і `VERSION`
  у `main.js`, зберіть `npm run dist`, створіть папку маніфесту нової
  версії (копія попередньої), `release-notes-<версія>.md` — і
  `npm run release` (після мержу першого PR для апдейтів версії PR у
  winget-pkgs відкривається окремо на нову версію; поки PR #507049
  відкритий — оновлюйте його через `--update-pr`).
- Маніфести писати тільки без BOM: `prepare-winget.ps1` це забезпечує,
  руками через `Set-Content -Encoding UTF8` (PowerShell 5.1) — ні.
