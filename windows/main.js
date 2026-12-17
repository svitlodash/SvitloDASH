// Svitlo 2.3 для Windows 11: Electron-оболонка, вбудований Python-сервер,
// дашборд у вікні та віджет стану нашої черги (трей + маленьке вікно поверх).
const { app, BrowserWindow, Tray, Menu, nativeImage, ipcMain, screen, shell, dialog } = require('electron');
const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const VERSION = '1.0.0';
const PORT = 5678;
const HEALTH_URL = `http://127.0.0.1:${PORT}/api/health`;

let serverProc = null;
let mainWin = null;
let widgetWin = null;
let tray = null;
let quitting = false;
let serverReady = false;

// --- Шляхи ---------------------------------------------------------------
const isPackaged = app.isPackaged;
const resourcesDir = isPackaged ? process.resourcesPath : path.join(__dirname, '..', '..');
// У dev-режимі (electron .) ресурси лежать поруч із проєктом; у зібраному — у resources/.
const serverSrc = isPackaged
  ? path.join(resourcesDir, 'server')
  : path.join(__dirname, '..');
const pythonDir = isPackaged
  ? path.join(resourcesDir, 'python')
  : path.join(__dirname, 'resources', 'python');
const bundledPython = path.join(pythonDir, process.platform === 'win32' ? 'python.exe' : 'python');
function resolvePython() {
  if (fs.existsSync(bundledPython)) return bundledPython;
  for (const cmd of process.platform === 'win32' ? ['python', 'python3', 'py'] : ['python3', 'python']) {
    try {
      const r = spawnSync(cmd, ['--version'], { windowsHide: true, timeout: 10000 });
      if (r.status === 0 || (r.stdout && String(r.stdout).trim())) return cmd;
    } catch {}
  }
  return bundledPython; // поверне зрозумілу помилку ENOENT
}
const pythonExe = resolvePython();

const userData = app.getPath('userData');
const userServer = path.join(userData, 'server');
const vendorDir = path.join(userServer, 'vendor');
const logFile = path.join(userData, 'server.log');
const prefsFile = path.join(userData, 'prefs.json');

function loadPrefs() {
  try { return JSON.parse(fs.readFileSync(prefsFile, 'utf8')); } catch { return {}; }
}
function savePrefs(p) {
  try { fs.writeFileSync(prefsFile, JSON.stringify(p, null, 2)); } catch {}
}
let prefs = { alwaysOnTop: true, autostart: false, ...loadPrefs() };

function logStartup(msg) {
  try {
    fs.mkdirSync(userData, { recursive: true });
    fs.appendFileSync(path.join(userData, 'startup.log'), `[${new Date().toISOString()}] ${msg}\n`);
  } catch {}
  try { console.log('[svitlo]', msg); } catch {}
}

// --- Сервер ----------------------------------------------------------------
function copyServerIfNeeded() {
  const marker = path.join(userServer, '.version');
  try {
    if (fs.readFileSync(marker, 'utf8').trim() === VERSION && fs.existsSync(path.join(userServer, 'app', 'main.py'))) {
      return;
    }
  } catch {}
  fs.mkdirSync(userServer, { recursive: true });
  const copy = (from, to) => {
    if (!from || !fs.existsSync(from)) return;
    fs.mkdirSync(path.dirname(to), { recursive: true });
    fs.cpSync(from, to, { recursive: true, force: true });
  };
  if (isPackaged) {
    // serverSrc уже зібраний electron-builder'ом у resources/server.
    for (const item of fs.readdirSync(serverSrc)) {
      if (item === 'data') continue; // дані/БД не затираємо при оновленні
      copy(path.join(serverSrc, item), path.join(userServer, item));
    }
    // seed + мітки черг — у data/, яку сервер очікує поруч із app/.
    copy(path.join(serverSrc, 'data'), path.join(userServer, 'data'));
  } else {
    // Dev: сервер береться з кореня монорепо напряму (без копіювання).
    for (const item of ['app', 'static', 'bezsvitla_api.py', 'emergency_api.py', 'telegram_gpv.py', 'telegram_bot.py', 'lan_update.py', 'requirements.txt']) {
      copy(path.join(serverSrc, item), path.join(userServer, item));
    }
    copy(path.join(serverSrc, 'data'), path.join(userServer, 'data'));
  }
  fs.mkdirSync(path.join(userServer, 'data'), { recursive: true });
  fs.writeFileSync(marker, VERSION);
}

function pyEnv() {
  return {
    ...process.env,
    PYTHONPATH: [vendorDir, userServer].join(path.delimiter),
    PYTHONUNBUFFERED: '1',
    HOST: '127.0.0.1',
  };
}

function runPy(args, onLine) {
  return new Promise((resolve) => {
    let child;
    try { child = spawn(pythonExe, args, { env: pyEnv(), windowsHide: true }); }
    catch { resolve(-1); return; }
    // ВАЖЛИВО: вивід pip треба читати, інакше переповнений пайп
    // (прогрес завантажень >64 КБ) вішає встановлення назавжди.
    let buf = '';
    const onData = (d) => {
      buf += d.toString();
      if (buf.length > 200000) buf = buf.slice(-100000);
      try { fs.appendFileSync(logFile, d); } catch {}
      if (onLine) {
        const lines = buf.split(/\r?\n/).filter(Boolean);
        if (lines.length) onLine(lines[lines.length - 1].slice(0, 140));
      }
    };
    if (child.stdout) child.stdout.on('data', onData);
    if (child.stderr) child.stderr.on('data', onData);
    child.on('error', (e) => { logStartup(`runPy error [${args.join(' ')}]: ${e && e.message}`); resolve(-1); });
    child.on('close', (code) => resolve(code == null ? -1 : code));
  });
}

async function ensureDeps(setStatus) {
  logStartup(`ensureDeps: python=${pythonExe} exists=${fs.existsSync(pythonExe)} resolvedAsCmd=${!path.isAbsolute(pythonExe)}`);
  const test = spawnSync(pythonExe, ['-c', 'import fastapi, uvicorn, apscheduler'], { env: pyEnv(), windowsHide: true, timeout: 60000 });
  if (test.status === 0) { logStartup('ensureDeps: deps OK'); return true; }
  logStartup(`ensureDeps: deps missing (status=${test.status} error=${test.error ? test.error.message : ''})`);
  setStatus('Перший запуск: встановлюю залежності сервера… (потрібен інтернет)');
  const getPip = path.join(pythonDir, 'get-pip.py');
  if (!fs.existsSync(path.join(vendorDir, 'pip'))) {
    if (fs.existsSync(getPip)) {
      const code = await runPy([getPip, '--target', vendorDir, '--no-warn-script-location'], setStatus);
      if (code !== 0) { logStartup(`get-pip failed code=${code}`); return false; }
    } else {
      // Немає bundled get-pip.py — пробуємо системний pip.
      const pipCheck = spawnSync(pythonExe, ['-m', 'pip', '--version'], { env: pyEnv(), windowsHide: true, timeout: 30000 });
      logStartup(`system pip check status=${pipCheck.status}`);
      if (pipCheck.status !== 0) {
        logStartup('pip unavailable and get-pip.py missing');
        return false;
      }
    }
  }
  setStatus('Встановлюю FastAPI, uvicorn, APScheduler…');
  const code = await runPy(['-m', 'pip', 'install', '-r', path.join(userServer, 'requirements.txt'), '--target', vendorDir, '--no-warn-script-location'], setStatus);
  logStartup(`pip install finished code=${code}`);
  return code === 0;
}

async function startServer(setStatus) {
  copyServerIfNeeded();
  if (!(await ensureDeps(setStatus))) {
    setStatus('Не вдалося встановити залежності сервера. Дивіться server.log у папці застосунку.');
    return false;
  }
  const logFd = fs.openSync(logFile, 'a');
  serverProc = spawn(pythonExe, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(PORT), '--log-level', 'warning'],
    { cwd: userServer, env: pyEnv(), windowsHide: true, stdio: ['ignore', logFd, logFd] });
  logStartup(`server spawned pid=${serverProc.pid} python=${pythonExe}`);
  serverProc.on('error', (err) => logStartup(`server spawn error: ${err && err.message}`));
  serverProc.on('exit', (code) => {
    logStartup(`server exited code=${code} ready=${serverReady}`);
    try { fs.closeSync(logFd); } catch {}
    if (!quitting && serverReady) {
      serverReady = false;
      setStatus(`Сервер зупинився (код ${code}). Перезапустіть застосунок.`);
    }
  });
  setStatus('Запускаю сервер графіків…');
  for (let i = 0; i < 240; i++) {
    if (serverProc.exitCode != null) return false;
    try {
      const r = await fetch(HEALTH_URL, { signal: AbortSignal.timeout(2000) });
      if (r.ok) { serverReady = true; return true; }
    } catch {}
    await new Promise((r) => setTimeout(r, 1000));
  }
  return false;
}

function stopServer() {
  if (!serverProc || serverProc.exitCode != null) return;
  try {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/pid', String(serverProc.pid), '/T', '/F'], { windowsHide: true });
    } else {
      serverProc.kill();
    }
  } catch {}
  serverProc = null;
}

// --- Вікна -------------------------------------------------------------------
function iconPath() {
  return isPackaged
    ? path.join(__dirname, 'build', 'icon.png')
    : path.join(__dirname, 'build', 'icon.png');
}

function createMainWindow() {
  mainWin = new BrowserWindow({
    width: 1320, height: 860, minWidth: 900, minHeight: 600,
    icon: nativeImage.createFromPath(iconPath()),
    backgroundColor: '#07070f',
    autoHideMenuBar: true,
    webPreferences: { contextIsolation: true, sandbox: true },
  });
  mainWin.loadFile(path.join(__dirname, 'loading.html'));
  mainWin.on('close', (e) => {
    if (!quitting) { e.preventDefault(); mainWin.hide(); }
  });
}

function setLoadingStatus(text) {
  if (mainWin && !mainWin.webContents.isDestroyed()) {
    mainWin.webContents.executeJavaScript(
      `document.getElementById('status') && (document.getElementById('status').textContent = ${JSON.stringify(text)})`
    ).catch(() => {});
  }
}

function createWidgetWindow() {
  widgetWin = new BrowserWindow({
    width: 360, height: 452,
    frame: false, resizable: false, maximizable: false, minimizable: false,
    skipTaskbar: true, show: false,
    alwaysOnTop: !!prefs.alwaysOnTop, transparent: false,
    backgroundColor: '#0a0e18',
    icon: nativeImage.createFromPath(iconPath()),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true, sandbox: true,
    },
  });
  widgetWin.loadFile(path.join(__dirname, 'widget.html'));
  widgetWin.on('close', (e) => { if (!quitting) { e.preventDefault(); widgetWin.hide(); } });
}

function placeWidget() {
  if (!widgetWin) return;
  const { workArea } = screen.getPrimaryDisplay();
  const [w, h] = widgetWin.getSize();
  widgetWin.setPosition(workArea.x + workArea.width - w - 16, workArea.y + workArea.height - h - 16);
}

function toggleWidget(force) {
  if (!widgetWin) createWidgetWindow();
  const show = force !== undefined ? force : !widgetWin.isVisible();
  if (show) { placeWidget(); widgetWin.show(); widgetWin.focus(); }
  else widgetWin.hide();
  buildTrayMenu();
}

// --- Трей ----------------------------------------------------------------------
function buildTrayMenu() {
  if (!tray) return;
  const menu = Menu.buildFromTemplate([
    { label: 'Відкрити дашборд', click: () => showMain() },
    { label: 'Віджет черги', type: 'checkbox', checked: !!(widgetWin && widgetWin.isVisible()), click: () => toggleWidget() },
    { label: 'Віджет завжди поверх', type: 'checkbox', checked: !!prefs.alwaysOnTop, click: (item) => {
        prefs.alwaysOnTop = item.checked; savePrefs(prefs);
        if (widgetWin) widgetWin.setAlwaysOnTop(prefs.alwaysOnTop);
      } },
    { label: 'Автозапуск із Windows', type: 'checkbox', checked: !!prefs.autostart, click: (item) => {
        prefs.autostart = item.checked; savePrefs(prefs);
        app.setLoginItemSettings({ openAtLogin: prefs.autostart });
      } },
    { type: 'separator' },
    { label: 'Вийти', click: () => { quitting = true; app.quit(); } },
  ]);
  tray.setContextMenu(menu);
}

function createTray() {
  const img = nativeImage.createFromPath(iconPath()).resize({ width: 32, height: 32 });
  tray = new Tray(img);
  tray.setToolTip('Svitlo 2.3 — Без світла');
  tray.on('click', () => toggleWidget());
  tray.on('double-click', () => showMain());
  buildTrayMenu();
}

function showMain() {
  if (!mainWin) createMainWindow();
  if (!serverReady) { mainWin.show(); return; }
  if (mainWin.webContents.getURL() !== `http://127.0.0.1:${PORT}/`) {
    mainWin.loadURL(`http://127.0.0.1:${PORT}/`);
  }
  mainWin.show();
  mainWin.focus();
}

// --- IPC від віджета -------------------------------------------------------------
ipcMain.on('open-dashboard', () => showMain());
ipcMain.on('hide-widget', () => { if (widgetWin) widgetWin.hide(); buildTrayMenu(); });
ipcMain.on('tray-title', (_e, title) => { if (tray && typeof title === 'string') tray.setToolTip(title.slice(0, 120)); });
ipcMain.on('widget-ready', () => { /* перший рендер віджета відбувся */ });

// --- Життєвий цикл -----------------------------------------------------------------
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => showMain());
  app.whenReady().then(async () => {
    logStartup('app ready');
    try {
      // Вікно й трей створюємо першими: навіть якщо сервер не стартує,
      // користувач бачить вікно з текстом помилки, а не "нічого не відбувається".
      createMainWindow();
      logStartup('main window created');
      try { createTray(); logStartup('tray created'); }
      catch (e) { logStartup(`tray failed: ${e && e.message}`); }
      try { app.setLoginItemSettings({ openAtLogin: !!prefs.autostart, path: process.execPath }); }
      catch (e) { logStartup(`login item failed: ${e && e.message}`); }

      let ok = false;
      try { ok = await startServer(setLoadingStatus); }
      catch (e) { logStartup(`startServer threw: ${e && e.stack}`); }
      logStartup(`startServer result=${ok}`);
      if (ok) {
        mainWin.loadURL(`http://127.0.0.1:${PORT}/`);
      } else {
        setLoadingStatus('Сервер не стартував. Деталі — у server.log і startup.log у папці застосунку (%APPDATA%\\Svitlo 2.3).');
      }
    } catch (e) {
      logStartup(`fatal: ${e && e.stack}`);
      try {
        dialog.showErrorBox('Svitlo 2.3 — помилка запуску',
          `${e && e.message ? e.message : e}\n\nЛог запуску: ${path.join(userData, 'startup.log')}`);
      } catch {}
    }
  });
}

app.on('before-quit', () => { quitting = true; });
app.on('quit', () => stopServer());
app.on('window-all-closed', () => { /* лишаємося в треї */ });
