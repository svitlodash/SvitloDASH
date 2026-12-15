param(
  [string]$Version = '',
  [string]$Repo = 'zasadiuk95alex-ui/SvitloDASH',
  [string]$Installer = ''
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (-not $Version) {
  # Версію не дублюємо руками — джерело правди package.json.
  $Version = (Get-Content (Join-Path $root 'package.json') -Raw | ConvertFrom-Json).version
}
if (-not $Installer) {
  $Installer = Join-Path $root "dist\SVITLO DASHA Setup $Version.exe"
}
if (-not (Test-Path $Installer)) {
  throw "Не знайдено інсталятор: $Installer. Спочатку виконайте npm run dist."
}

$manifestDir = Join-Path $root "winget\SvitloDash.Svitlo\$Version"
$installerYaml = Join-Path $manifestDir 'SvitloDash.Svitlo.installer.yaml'
if (-not (Test-Path $installerYaml)) {
  throw "Немає маніфесту: $installerYaml. Створіть папку версії (копія попередньої) і повторіть."
}

$fileName = Split-Path $Installer -Leaf
# GitHub заменяет пробелы в именах asset на крапки: "SVITLO DASHA Setup 1.0.5.exe"
# превращается в "SVITLO.DASHA.Setup.1.0.5.exe". URL має збігатися саме з ним.
$assetName = $fileName -replace '\s', '.'
$url = "https://github.com/$Repo/releases/download/v$Version/$assetName"
# Не Get-FileHash: у частині середовищ (pwsh без Utility-модуля) його немає.
$sha256 = [Security.Cryptography.SHA256]::Create()
$stream = [IO.File]::OpenRead($Installer)
try { $hash = ([BitConverter]::ToString($sha256.ComputeHash($stream))).Replace('-', '') }
finally { $stream.Dispose(); $sha256.Dispose() }

# ВАЖЛИВО: писати UTF-8 БЕЗ BOM. Set-Content -Encoding UTF8 у Windows
# PowerShell 5.1 додає BOM, і серверна Schema Validation у winget-pkgs
# відхиляє саме installer.yaml (провалюється PR, локально validate проходить).
$utf8NoBom = New-Object System.Text.UTF8Encoding $false

Get-ChildItem $manifestDir -Filter '*.yaml' | ForEach-Object {
  $yaml = [IO.File]::ReadAllText($_.FullName, [Text.Encoding]::UTF8).TrimStart([char]0xFEFF)
  $yaml = [regex]::Replace($yaml, '(?m)^(\s*PackageVersion:\s*).*$', "`${1}$Version")
  $yaml = [regex]::Replace($yaml, '(?m)^(\s*- DisplayName:\s*).*$', "`${1}SVITLO DASHA $Version")
  $yaml = [regex]::Replace($yaml, '(?m)^(\s*PackageName:\s*).*$', "`${1}SVITLO DASHA")
  if ($_.Name -eq 'SvitloDash.Svitlo.installer.yaml') {
    $yaml = [regex]::Replace($yaml, '(?m)^(\s*InstallerUrl:\s*).*$', "`${1}$url")
    $yaml = [regex]::Replace($yaml, '(?m)^(\s*InstallerSha256:\s*).*$', "`${1}$hash")
  }
  # Рівно один завершальний newline, без зайвих порожніх рядків.
  $yaml = $yaml.TrimEnd() + "`n"
  [IO.File]::WriteAllText($_.FullName, $yaml, $utf8NoBom)
}

Write-Host "Інсталятор: $fileName (asset: $assetName)"
Write-Host "URL:        $url"
Write-Host "SHA256:     $hash"
Write-Host ''
winget validate --manifest $manifestDir
if ($LASTEXITCODE -ne 0) { throw 'winget validate не пройшов.' }

Write-Host ''
Write-Host 'Далі (або одним викликом: npm run release):'
Write-Host "  1) Реліз на GitHub: npm run release:publish (деталі — winget\README.md)"
Write-Host "  2) Решта — скрипт release.mjs зробить сам: оновить PR у winget-pkgs."
