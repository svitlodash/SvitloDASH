Дашборд графіків відключень світла для Windows 11.

**Що нового в 1.0.5**
- Технічне оновлення: піднято версію застосунку, щоб оновлення приходило через UniGetUI / winget (`SvitloDash.Svitlo`) та з GitHub Releases.
- Виправлено winget-маніфест: файли тепер записуються у UTF-8 без BOM — саме цей файл відхиляла серверна Schema Validation у PR до microsoft/winget-pkgs, хоча локальна `winget validate` проходила.
- Дані користувача (`%APPDATA%\svitlo-win\`: БД, кеш, налаштування) при оновленні зберігаються; оновлюються лише код застосунку та сервер.

**Встановлення / оновлення**
```
winget install --id SvitloDash.Svitlo -e
```
або в UniGetUI — знайти «Svitlo 2.3» (`SvitloDash.Svitlo`) у джерелі Winget.

Або завантажте `Svitlo 2.3 Setup 1.0.5.exe` нижче.

SHA256 інсталятора: `691B8FC4A0A3900BB7665D69E2138D9623D680EF8F331FDC3EBBE4B6850BDA9B`
