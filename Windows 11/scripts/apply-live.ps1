<#
.SYNOPSIS
  Застосовує правки з цієї папки проєкту на ВЖЕ ВСТАНОВЛЕНИЙ застосунок —
  без перезбірки та без переустановки exe.

.DESCRIPTION
  Що робить:
  1) Оболонка Electron (main.js, preload.js, loading.html,
     package.json, build/icon.png) копіюється в папку
     <InstallDir>\resources\app\ поруч із exe («loose»-режим).
     При першому застосуванні на старих інсталяціях app.asar перейменовується
     в app.asar.bak-<дата-час> (страховка) — сам exe при цьому НЕ чіпається
     і НЕ перевстановлюється, лише resources\app.asar замінюється
     розпакованою папкою resources\app\, яку Electron запускає так само.
     У цьому режимі main.js бере файли інтерфейсу саме з resources\app\
     (див. RUNNING_LOOSE у main.js), а не з %APPDATA%\app-content\.
  2) Сервер (server\, крім vendor\ data\ cache\ __pycache__\) копіюється
     в %APPDATA%\svitlo-win\server\ — звідки його й запускає встановлений exe.
     Дані користувача (data\, БД, кеш, vendor із залежностями) не чіпаються.
  3) Із -Restart: зупиняє застосунок (Electron + його Python), робить
     копіювання на зупиненому застосунку, запускає exe знову і чекає
     відповіді http://127.0.0.1:5678/api/health.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\apply-live.ps1 -Restart

.PARAMETER Restart
  Перезапустити встановлений застосунок після синхронізації (інакше правки
  підхопляться лише після ручного перезапуску).

.PARAMETER InstallDir
  Папка встановлення. За замовчуванням шукається
  %LOCALAPPDATA%\Programs\SVITLO DASHA.
#>
[CmdletBinding()]
param(
  [switch]$Restart,
  [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\SVITLO DASHA')
)

$ErrorActionPreference = 'Stop'
$ProjectDir = Split-Path $PSScriptRoot -Parent
$ResourcesDir = Join-Path $InstallDir 'resources'
$ExePath = Join-Path $InstallDir 'SVITLO DASHA.exe'
$AppDataDir = Join-Path $env:APPDATA 'svitlo-win'
$LiveAppDir = Join-Path $ResourcesDir 'app'
$LiveServerDir = Join-Path $AppDataDir 'server'

function Stop-Svitlo {
  # Спочатку Python-сервер цього застосунку (інакше осиротіє й триматиме порт 5678).
  $pythons = Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -like "$InstallDir\resources\python\*" -and $_.CommandLine -match 'uvicorn' }
  foreach ($p in $pythons) {
    Write-Host "Зупиняю Python-сервер (PID $($p.ProcessId))..."
    & taskkill.exe /PID $p.ProcessId /T /F 2>$null | Out-Null
  }
  # Головний процес Electron — той, що без --type= у командному рядку.
  $mains = Get-CimInstance Win32_Process -Filter "Name = 'SVITLO DASHA.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -eq $ExePath -and $_.CommandLine -notmatch '--type=' }
  foreach ($p in $mains) {
    Write-Host "Зупиняю застосунок (PID $($p.ProcessId))..."
    & taskkill.exe /PID $p.ProcessId /T /F 2>$null | Out-Null
  }
  # Чекаємо, поки порт 5678 звільниться.
  for ($i = 0; $i -lt 20; $i++) {
    if (-not (Get-NetTCPConnection -LocalPort 5678 -State Listen -ErrorAction SilentlyContinue)) { break }
    Start-Sleep -Milliseconds 500
  }
}

function Start-Svitlo {
  Write-Host "Запускаю $ExePath..."
  # Win32_Process.Create — процес повністю відв'язаний від цього скрипта.
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = "`"$ExePath`"" }
  if ($r.ReturnValue -ne 0) { Start-Process -FilePath $ExePath } # запасний шлях
  for ($i = 0; $i -lt 45; $i++) {
    Start-Sleep -Seconds 2
    try {
      $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:5678/api/health' -UseBasicParsing -TimeoutSec 3
      if ($resp.StatusCode -eq 200) { Write-Host 'Сервер відповів на /api/health — застосунок живий.'; return }
    } catch {}
  }
  Write-Warning 'За 90 с сервер так і не відповів. Дивіться %APPDATA%\svitlo-win\server.log і app-content-error.log.'
}

if (-not (Test-Path $ExePath)) {
  throw "Exe не знайдено: $ExePath. Вкажіть -InstallDir з папкою встановлення."
}
if (-not (Test-Path (Join-Path $ProjectDir 'main.js'))) {
  throw "Не схоже на папку проєкту: $ProjectDir"
}

if ($Restart) { Stop-Svitlo }

# --- 1) Оболонка: проєкт -> resources\app\ (loose), без інсталятора -----------
$asarPath = Join-Path $ResourcesDir 'app.asar'
if (Test-Path $asarPath) {
  $bakPath = Join-Path $ResourcesDir "app.asar.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
  Write-Host "Перше застосування: app.asar -> $(Split-Path $bakPath -Leaf) (страховий бекап, можна повернути перейменуванням)"
  Move-Item $asarPath $bakPath
}
New-Item -ItemType Directory -Force $LiveAppDir | Out-Null
New-Item -ItemType Directory -Force (Join-Path $LiveAppDir 'build') | Out-Null
$shellFiles = @('main.js', 'preload.js', 'loading.html', 'package.json')
foreach ($f in $shellFiles) {
  Copy-Item (Join-Path $ProjectDir $f) (Join-Path $LiveAppDir $f) -Force
  Write-Host "app\$f"
}
Copy-Item (Join-Path $ProjectDir 'build\icon.png') (Join-Path $LiveAppDir 'build\icon.png') -Force
Copy-Item (Join-Path $ProjectDir 'build\icon.png') (Join-Path $LiveAppDir 'icon.png') -Force
Write-Host 'app\build\icon.png, app\icon.png'

# --- 2) Сервер: проєкт\server -> %APPDATA%\svitlo-win\server -------------------
New-Item -ItemType Directory -Force $LiveServerDir | Out-Null
& robocopy.exe (Join-Path $ProjectDir '..\update') $LiveServerDir /E /XD vendor data cache __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /R:2 /W:1 | Out-Null
if ($LASTEXITCODE -gt 7) { throw "robocopy сервера завершився з кодом $LASTEXITCODE" }
Write-Host 'server\ (без vendor\ data\ cache\) -> %APPDATA%\svitlo-win\server\'
# Скидаємо кеш байт-коду, щоб Python точно перечитав свіжі .py за mtime.
foreach ($d in @($LiveServerDir, (Join-Path $LiveServerDir 'app'))) {
  $cache = Join-Path $d '__pycache__'
  if (Test-Path $cache) { Remove-Item $cache -Recurse -Force -ErrorAction SilentlyContinue }
}

# Маркер застосованого коміту: сервер покаже бейдж "<версія>+<short sha>",
# тож одразу видно, що саме встановлено; а головний процес не запропонує
# щойно застосований HEAD як «нове» git-оновлення.
try {
  $headSha = (& git -C $ProjectDir rev-parse HEAD 2>$null)
  if ($headSha) {
    $pkgVer = (Get-Content (Join-Path $ProjectDir 'package.json') -Raw | ConvertFrom-Json).version
    $markerText = "$headSha|$pkgVer"
    [IO.File]::WriteAllText((Join-Path $LiveServerDir '.git-update-marker'), $markerText, (New-Object Text.UTF8Encoding $false))
    Write-Host "git-marker: $markerText"
  }
} catch {
  Write-Host "git-marker: не записано ($($_.Exception.Message))"
}

Write-Host 'Готово: правки застосовано на встановлений застосунок, exe не перевстановлювався.'
if ($Restart) {
  Start-Svitlo
} else {
  Write-Host 'Перезапустіть застосунок (трей -> «Перезапустити застосунок»), щоб підхопити правки.'
}
