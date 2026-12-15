# Патч electron-builder для ПК з увімкненим Smart App Control (SAC).
#
# Проблема: під час збірки NSIS electron-builder запускає щойно зібраний
# uninstaller-стаб, щоб той згенерував фінальний uninstaller. SAC блокує
# запуск непідписаного свіжозібраного exe -> "spawn UNKNOWN" і збірка падає.
#
# Патч: якщо запуск не вдався, але uninstaller з попередньої збірки вже є
# (dist\__uninstaller-nsis-*.exe), використовуємо його замість падіння.
# Це безпечно, поки не змінюються productName/appId/версія інсталятора.
#
# Запускати після `npm ci` / `npm install` (node_modules перезаписується),
# потім звичайний `npm run dist`.
#
#   powershell -ExecutionPolicy Bypass -File scripts\patch-builder-nsis.ps1

$ErrorActionPreference = 'Stop'
$target = Join-Path $PSScriptRoot '..\node_modules\app-builder-lib\out\targets\nsis\NsisTarget.js'
$target = [IO.Path]::GetFullPath($target)

if (-not (Test-Path $target)) {
  throw "Не знайдено $target. Спочатку виконайте npm install."
}

$text = [IO.File]::ReadAllText($target, [Text.Encoding]::UTF8)
if ($text.Contains('uninstaller rebuild blocked')) {
  Write-Host 'Патч уже застосований.'
  exit 0
}

$pattern = '(?s)else \{\s*await \(0, wine_1\.execWine\)\(installerPath, null, \[\], \{ env: \{ __COMPAT_LAYER: "RunAsInvoker" \} \}\);\s*\}'
$m = [regex]::Match($text, $pattern)
if (-not $m.Success) {
  throw 'Не знайдено місце для патчу (інша версія electron-builder?).'
}

$replacement = @'
else {
            try {
                await (0, wine_1.execWine)(installerPath, null, [], { env: { __COMPAT_LAYER: "RunAsInvoker" } });
            }
            catch (e) {
                if (!(await (0, fs_1.exists)(uninstallerPath))) {
                    throw e;
                }
                builder_util_1.log.warn("uninstaller rebuild blocked; reusing existing " + uninstallerPath);
            }
        }
'@

$patched = $text.Substring(0, $m.Index) + $replacement + $text.Substring($m.Index + $m.Length)
[IO.File]::WriteAllText($target, $patched, (New-Object Text.UTF8Encoding($false)))
Write-Host "Запатчено: $target"
