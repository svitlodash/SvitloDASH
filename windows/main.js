// SVITLO DASHA (Windows 11 + macOS, один код і одна версія): Electron-оболонка,
// вбудований Python-сервер, дашборд у вікні (застосунок живе в треї після
// закриття вікна). Mac-збірка/live-оновлення: scripts/build-mac.sh,
// scripts/apply-mac-update.sh; пакет для Mac із ПК: scripts/export-mac-update.mjs.
const { app, BrowserWindow, Tray, Menu, nativeImage, shell, Notification, dialog, ipcMain } = require('electron');
const { spawn } = require('child_process');
const fs = require('fs');
const fsp = require('fs').promises;
const path = require('path');

// SVITLO_USER_DATA — ізольована папка даних для dev/тестів (інакше
// паралельний запуск писав би в дані встановленого застосунку).
if (process.env.SVITLO_USER_DATA) {
  try { app.setPath('userData', process.env.SVITLO_USER_DATA); } catch {}
}

// --- Bootstrap: «встанови exe один раз, далі редагуй файли» ------------------
// У зібраному застосунку на старті цей файл спочатку працює як завантажувач:
// 1) при першому запуску копіює редаговані файли (main.js, loading.html,
//    preload.js, icon.png) із вбудованого app.asar у
//    %APPDATA%\svitlo-win\app-content\ — і НІКОЛИ не затирає вже існуючі,
//    лише додає відсутні (джерело саме app.asar, бо electron-builder не
//    кладе один і той самий файл одночасно в asar і в extraResources);
// 2) запускає копію main.js саме з цієї папки, тож правки користувача
//    підхоплюються після звичайного перезапуску, без переустановлення exe.
// Якщо копія пошкоджена — падаємо назад на вбудовану логіку нижче
// (вона в цьому ж файлі, у app.asar, тож застосунок усе одно стартує).
// У режимі розробки (npm start) цей блок вимкнено: усе береться з проєкту.
//
// Виняток — «loose»-режим: exe запущено не з app.asar, а з розпакованої
// папки resources\app\ поруч із exe (in-place оновлення вже встановленого
// exe без інсталятора; див. scripts/apply-live.ps1). Тоді живі файли —
// саме ця папка (її синхронізують із проєкту scripts/apply-live.ps1):
// main.js виконується сам, БЕЗ завантаження копії з app-content, інакше
// застаріле дзеркало там затіняло б свіжі правки. Дзеркало в app-content
// у цьому режимі лише оновлюється (страховка), але не запускається.
// Порівняння 'resources' — без урахування регістру: на macOS папка називається
// 'Resources' (Contents/Resources/app), на Windows — 'resources\app'.
const RUNNING_LOOSE = app.isPackaged
  && !__dirname.includes(`app.asar${path.sep}`)
  && path.basename(__dirname).toLowerCase() === 'app'
  && path.basename(path.dirname(__dirname)).toLowerCase() === 'resources';
let __externalMainLoaded = false;
if (app.isPackaged) {
  const _userData = app.getPath('userData');
  const _liveDir = path.join(_userData, 'app-content');
  const _seedPairs = [
    ['main.js', 'main.js'],
    ['loading.html', 'loading.html'],
    ['preload.js', 'preload.js'],
    [path.join('build', 'icon.png'), 'icon.png'],
  ];
  const _appVer = app.getVersion();
  const _liveVerFile = path.join(_liveDir, '.version');
  let _liveVer = '';
  try { _liveVer = fs.readFileSync(_liveVerFile, 'utf8').trim(); } catch {}
  // Копії в app-content створені попередньою версією exe → перезаписуємо їх
  // із нового бандла. Інакше після оновлення інсталятором запускався б
  // старий main.js, і всі зміни нової версії просто не працювали.
  const _liveStale = !RUNNING_LOOSE && _liveVer !== _appVer;
  for (const [_srcName, _dstName] of _seedPairs) {
    const _dst = path.join(_liveDir, _dstName);
    // У loose-режимі папка resources\app — джерело правди, тож дзеркало
    // оновлюємо завжди; інакше — лише якщо файлу немає або змінилась версія.
    if (fs.existsSync(_dst) && !RUNNING_LOOSE && !_liveStale) continue;
    // Джерело: вбудований app.asar (коли запускаємось із нього — це __dirname;
    // коли запускаємось із живої копії в app-content — asar поруч із exe,
    // тож видалений користувачем файл усе одно відновиться). У loose-режимі
    // джерело — __dirname (сама папка resources\app).
    const _roots = RUNNING_LOOSE
      ? [__dirname, path.join(process.resourcesPath, 'app.asar')]
      : [path.join(process.resourcesPath, 'app.asar'), __dirname];
    for (const _root of _roots) {
      try {
        const _data = fs.readFileSync(path.join(_root, _srcName));
        fs.mkdirSync(path.dirname(_dst), { recursive: true });
        fs.writeFileSync(_dst, _data);
        break;
      } catch {}
    }
  }
  if (!RUNNING_LOOSE) {
    const _externalMain = path.join(_liveDir, 'main.js');
    try {
      fs.mkdirSync(_liveDir, { recursive: true });
      fs.writeFileSync(_liveVerFile, _appVer);
    } catch {}
    try {
      if (fs.existsSync(_externalMain) && path.resolve(_externalMain) !== path.resolve(__filename)) {
        require(_externalMain);
        __externalMainLoaded = true;
      }
    } catch (e) {
      try { fs.appendFileSync(path.join(_userData, 'app-content-error.log'), `${new Date().toISOString()} ${e && e.stack || e}\n`); } catch {}
    }
  }
}
if (__externalMainLoaded) return;

// Ідентифікатор застосунку для тостів Windows (інакше Win11 може мовчки
// не показувати Notification від неназваного процесу).
if (process.platform === 'win32') {
  try { app.setAppUserModelId('ua.svitlo.dashboard'); } catch {}
}

// Версія — ЄДИНА з package.json (app.getVersion() читає її і в dev, і в
// бандлі): bump версії робиться лише в package.json, і ПК, і Mac зберуться
// з тією самою версією автоматично (scripts/export-mac-update.mjs).
const VERSION = (() => {
  try {
    const v = app.getVersion();
    if (v && v !== '0.0.0') return v;
  } catch {}
  return '2.1.1'; // fallback, якщо package.json поруч не знайдено
})();
// SVITLO_PORT — необов'язкове перевизначення для паралельного dev-запуску/тестів.
const PORT = (() => { const p = parseInt(process.env.SVITLO_PORT || '', 10); return Number.isInteger(p) && p > 0 ? p : 5678; })();
const HEALTH_URL = `http://127.0.0.1:${PORT}/api/health`;

let serverProc = null;
let mainWin = null;
let tray = null;
let quitting = false;
let serverReady = false;
// Анти-зависання: жоден синхронний виклик у головному процесі не повинен
// блокувати цикл подій (інакше вікно/трей стають «Not responding»).
let serverStarting = false;
let serverStopped = false;
let watchdogTimer = null;
let healthFailures = 0;

// --- Шляхи ---------------------------------------------------------------
const isPackaged = app.isPackaged;
const resourcesDir = isPackaged ? process.resourcesPath : __dirname;
// Сервер (app/, static/, *.py, data/seed, vendor) лежить у ./server цього проєкту
// (зібрано з SvitloDash); у зібраному застосунку — у resources/server.
const serverSrc = isPackaged
  ? path.join(resourcesDir, 'server')
  : (fs.existsSync(path.join(__dirname, '..', 'update')) ? path.join(__dirname, '..', 'update') : path.join(__dirname, 'server'));
const pythonDir = isPackaged
  ? path.join(resourcesDir, 'python')
  : path.join(__dirname, 'resources', 'python');
// Пошук виконуваного Python по платформах (пріоритет: вбудований бандл →
// системний). Обидві платформи — Python 3.13: Windows — embeddable
// python.exe у resources\python, macOS — python-build-standalone
// у resources/python/bin/python3.13|python3 (його кладе
// scripts/build-mac.sh). Запасний варіант — системний python3.13/3.12/3.11
// (Homebrew, python.org, PATH/pyenv); /usr/bin/python3 (3.9) — останній.
function findBundledPython() {
  if (process.platform === 'win32') {
    const exe = path.join(pythonDir, 'python.exe');
    try { if (fs.existsSync(exe)) return exe; } catch {}
    return exe;
  }
  const binDir = path.join(pythonDir, 'bin');
  try {
    // Сортуємо версії ЧИСЛОВО (python3.13 > python3.9): лексикографічний
    // sort() ставить "python3.9" останнім і вибрав би застарілий Python.
    const verOf = (n) => { const m = n.match(/^python3(?:\.(\d+))?(?:\.(\d+))?$/); return m ? [parseInt(m[1] || '0', 10), parseInt(m[2] || '0', 10)] : [0, 0]; };
    const names = fs.readdirSync(binDir)
      .filter((n) => /^python3(\.\d+)?$/.test(n))
      .sort((a, b) => { const va = verOf(a), vb = verOf(b); return va[0] - vb[0] || va[1] - vb[1]; });
    const preferred = names.find((n) => n === 'python3') || names[names.length - 1];
    if (preferred) return path.join(binDir, preferred);
  } catch {}
  const direct = path.join(pythonDir, 'python');
  try { if (fs.existsSync(direct)) return direct; } catch {}
  return direct;
}
function findSystemPython() {
  if (process.platform === 'darwin') {
    // Спершу версіоновані (3.13 — вбудований движок) і лише потім generic:
    // /usr/bin/python3 у macOS — 3.9, а fastapi/uvicorn вимагають >= 3.11.
    const candidates = [
      '/opt/homebrew/bin/python3.13', '/opt/homebrew/bin/python3.12', '/opt/homebrew/bin/python3.11',
      '/usr/local/bin/python3.13', '/usr/local/bin/python3.12', '/usr/local/bin/python3.11',
      '/Library/Frameworks/Python.framework/Versions/3.13/bin/python3',
      '/opt/homebrew/bin/python3', '/usr/local/bin/python3',
    ];
    for (const c of candidates) {
      try { if (fs.existsSync(c)) return c; } catch {}
    }
    // Далі PATH (pyenv/uv тощо): спершу python3.13, потім python3;
    // /usr/bin/python3 (3.9) — лише якщо нічого іншого немає.
    const pathDirs = (process.env.PATH || '').split(path.delimiter).filter(Boolean);
    for (const name of ['python3.13', 'python3.12', 'python3.11', 'python3']) {
      for (const d of pathDirs) {
        try { if (fs.existsSync(path.join(d, name))) return path.join(d, name); } catch {}
      }
    }
    try { if (fs.existsSync('/usr/bin/python3')) return '/usr/bin/python3'; } catch {}
    return 'python3';
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}
const pythonExe = (() => {
  const bundled = findBundledPython();
  try { if (fs.existsSync(bundled)) return bundled; } catch {}
  return findSystemPython();
})();

const userData = app.getPath('userData');
// Редаговані файли, які реально працюють у встановленому застосунку:
//   %APPDATA%\svitlo-win\app-content\  — main.js, loading.html, preload.js, icon.png
//   %APPDATA%\svitlo-win\server\      — Python-сервер (app/, static/, *.py, data/)
// Вони копіюються з бандлу лише один раз (і далі лише відсутні файли), тож
// правки в них не зникають ні від перезапуску, ні від переустановки exe.
// Виняток — loose-режим (resources\app\ поруч із exe, без app.asar):
// там живі файли — саме ця папка, її синхронізує scripts/apply-live.ps1.
// У dev-режимі (npm start) інтерфейс і сервер беруться прямо з папки проєкту.
const liveContentDir = path.join(userData, 'app-content');
const bundledContentDir = isPackaged ? path.join(resourcesDir, 'app.asar') : __dirname;
const userServer = isPackaged ? path.join(userData, 'server') : serverSrc;
const vendorDir = path.join(userServer, 'vendor');
// БД/кеш сервера завжди у userData, навіть коли в dev код береться з проєкту.
const runtimeDataDir = isPackaged ? path.join(userServer, 'data') : path.join(userData, 'server', 'data');
const runtimeCacheDir = isPackaged ? path.join(userServer, 'cache') : path.join(userData, 'server', 'cache');
const logFile = path.join(userData, 'server.log');
const prefsFile = path.join(userData, 'prefs.json');

// Файл інтерфейсу: жива копія > бандл у resources > файл поруч із main.js.
// У loose-режимі першою йде папка resources\app\ (вона ж __dirname) —
// саме її оновлює scripts/apply-live.ps1, інакше app-content-дзеркало
// затіняло б свіжі правки проєкту.
function contentPath(name) {
  const candidates = isPackaged
    ? (RUNNING_LOOSE
      ? [path.join(__dirname, name), path.join(liveContentDir, name), path.join(bundledContentDir, name)]
      : [path.join(liveContentDir, name), path.join(bundledContentDir, name), path.join(__dirname, name)])
    : [path.join(__dirname, name)];
  for (const c of candidates) {
    try { if (fs.existsSync(c)) return c; } catch {}
  }
  return candidates[0];
}

function loadPrefs() {
  try { return JSON.parse(fs.readFileSync(prefsFile, 'utf8')); } catch { return {}; }
}
function savePrefs(p) {
  // Fire-and-forget: запис крихітного prefs.json не повинен блокувати головний потік.
  fsp.writeFile(prefsFile, JSON.stringify(p, null, 2)).catch(() => {});
}
let prefs = {
  autostart: false,
  ...loadPrefs(),
};
// Налаштування колишнього віджета робочого стола більше не потрібні.
for (const _k of ['alwaysOnTop', 'desktopMode', 'showOnStart', 'widgetCompact', 'widgetBounds', 'myRegion', 'myQueue']) delete prefs[_k];

// --- Сервер ----------------------------------------------------------------
// Асинхронне копіювання: раніше fs.cpSync копіював ~2300 файлів vendor/
// синхронно в головному потоці — на повільному диску/з антивірусом це
// на десятки секунд вішало вікно («Not responding») і вбивало трей.
// Перший запуск: копіюємо все відсутнє. Нова версія (маркер .version
// відрізняється): перезаписуємо КОД сервера з бандла, щоб оновлення exe
// справді оновлювало дашборд. Дані/БД (data/), кеш (cache/) і prefs.json
// не чіпаємо. Правки користувача в коді сервера переживають перезапуск,
// але не зміну версії — це ціна коректного оновлення.
async function copyMissingTree(srcRoot, dstRoot) {
  let entries;
  try { entries = await fsp.readdir(srcRoot, { withFileTypes: true }); } catch { return; }
  await fsp.mkdir(dstRoot, { recursive: true }).catch(() => {});
  for (const e of entries) {
    if (e.name === '__pycache__') continue;
    const src = path.join(srcRoot, e.name), dst = path.join(dstRoot, e.name);
    if (e.isDirectory()) await copyMissingTree(src, dst);
    else if (e.isFile() && !e.name.endsWith('.pyc')) {
      try { await fsp.access(dst); } catch {
        await fsp.mkdir(path.dirname(dst), { recursive: true }).catch(() => {});
        await fsp.copyFile(src, dst).catch(() => {});
      }
    }
  }
}
async function copyTreeOverwrite(srcRoot, dstRoot, extraSkip = []) {
  const skipTop = new Set(['data', 'cache', ...extraSkip]);
  try {
    await fsp.cp(srcRoot, dstRoot, {
      recursive: true,
      force: true,
      errorOnExist: false,
      filter: (src) => {
        const rel = path.relative(srcRoot, src);
        if (!rel) return true;
        const first = rel.split(path.sep)[0];
        if (skipTop.has(first)) return false;
        const base = path.basename(src);
        if (base === '__pycache__' || base === '.version' || base.endsWith('.pyc')) return false;
        return true;
      },
    });
  } catch (e) {
    try { fs.appendFileSync(logFile, `${new Date().toISOString()} server sync failed: ${e && e.stack || e}\n`); } catch {}
  }
}

// LAN-оновлення (кнопка в дашборді, peer по локальній мережі) записує файли
// прямо в userData/server і лишає .lan-update-marker "<sha>|<версія піра>".
// Якщо версія піра не старша за версію бандла — не затирати застосовані
// файли копією з бандла при старті, інакше LAN-синхронізація губитиметься
// на кожному запуску (те саме правило — у Swift prepareDataDirectory).
function appliedLanVersionAtLeast() {
  try {
    const raw = fs.readFileSync(path.join(userServer, '.lan-update-marker'), 'utf8').trim();
    const ver = raw.split('|').pop().trim();
    return !!ver && !isNewerVersion(VERSION, ver);
  } catch { return false; }
}

async function copyServerIfNeeded() {
  await fsp.mkdir(runtimeDataDir, { recursive: true }).catch(() => {});
  await fsp.mkdir(runtimeCacheDir, { recursive: true }).catch(() => {});
  if (!isPackaged) return; // dev: сервер запускається прямо з ./server проєкту, правки підхоплюються одразу
  if (appliedLanVersionAtLeast()) {
    try { await fsp.access(path.join(userServer, 'app', 'main.py')); return; } catch {}
  }
  const marker = path.join(userServer, '.version');
  try {
    const current = (await fsp.readFile(marker, 'utf8')).trim();
    if (current === VERSION) {
      try { await fsp.access(path.join(userServer, 'app', 'main.py')); return; } catch {}
    }
  } catch {}
  // Код (app/, static/, vendor/, *.py) — перезаписуємо; data/ і cache/ — ні.
  await copyTreeOverwrite(serverSrc, userServer);
  // seed + мітки черг — у data/, яку сервер очікує поруч із app/.
  // (runtime-БД svitlo.db у бандлі немає — сервер створить її сам у userData.)
  await copyMissingTree(path.join(serverSrc, 'data'), path.join(userServer, 'data'));
  await fsp.mkdir(path.join(userServer, 'data'), { recursive: true });
  await fsp.writeFile(marker, VERSION).catch(() => {});
}

// LAN-синхронізація прочитаності (app/readstate.py на сервері): Windows
// запускає сервер напряму через uvicorn (не serve.py), тож svitlo.local.env
// сам Python не читає — розбираємо його тут і прокидаємо в env процесу.
// Пріоритет: реальні env оболонки > файл (як setdefault у serve.py).
function loadSyncConfig() {
  const fromFile = {};
  for (const dir of [userServer, serverSrc]) {
    try {
      for (const line of fs.readFileSync(path.join(dir, 'svitlo.local.env'), 'utf8').split(/\r?\n/)) {
        const m = line.trim().match(/^([A-Za-z_][A-Za-z0-9_]*)=(.*)$/);
        if (m && !(m[1] in fromFile)) fromFile[m[1]] = m[2].trim().replace(/^['"]|['"]$/g, '');
      }
    } catch {}
  }
  const pick = (k) => (process.env[k] ?? fromFile[k] ?? '').trim();
  return {
    token: pick('SVITLO_SYNC_TOKEN'),
    peerUrl: pick('SVITLO_SYNC_PEER_URL'),
    host: pick('SVITLO_HOST'),
  };
}
let _syncConfig = null;
function syncConfig() {
  if (!_syncConfig) _syncConfig = loadSyncConfig();
  return _syncConfig;
}
// Сервер слухає LAN за замовчуванням (0.0.0.0), як і serve.py на Mac:
// це дозволяє пошук пристроїв у мережі (discover-info — публічний ендпоінт).
// Захист нелокальних запитів робить middleware (X-Svitlo-Sync-Token), коли
// токен задано; без токена API лишається доступним лише у довіреній мережі.
function serverBindHost() {
  const c = syncConfig();
  return c.host || '0.0.0.0';
}

function pyEnv() {
  const sync = syncConfig();
  return {
    ...process.env,
    PYTHONPATH: [vendorDir, userServer].join(path.delimiter),
    PYTHONUNBUFFERED: '1',
    HOST: '0.0.0.0',
    SVITLO_VERSION: VERSION,
    SVITLO_DATA_DIR: runtimeDataDir,
    SVITLO_CACHE_DIR: runtimeCacheDir,
    ...(sync.host ? { SVITLO_HOST: sync.host } : {}),
    ...(sync.token ? { SVITLO_SYNC_TOKEN: sync.token } : {}),
    ...(sync.peerUrl ? { SVITLO_SYNC_PEER_URL: sync.peerUrl } : {}),
  };
}

// Вбити дерево процесів без блокування головного потоку.
function killTree(pid) {
  return new Promise((resolve) => {
    if (!pid) return resolve();
    if (process.platform !== 'win32') {
      // macOS/Linux: спершу SIGTERM (дати серверу закритись коректно),
      // через 3 с — SIGKILL, якщо процес досі живий.
      try { process.kill(pid, 'SIGTERM'); } catch { return resolve(); }
      const t = setTimeout(() => {
        try { process.kill(pid, 'SIGKILL'); } catch {}
        resolve();
      }, 3000);
      t.unref?.();
      // Процес міг завершитись на SIGTERM раніше таймера — перевіряємо періодично.
      const poll = setInterval(() => {
        let alive = true;
        try { process.kill(pid, 0); } catch { alive = false; }
        if (!alive) { clearInterval(poll); clearTimeout(t); resolve(); }
      }, 250);
      poll.unref?.();
      return;
    }
    const killer = spawn('taskkill', ['/pid', String(pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
    const timer = setTimeout(() => { try { killer.kill(); } catch {} resolve(); }, 5000);
    killer.on('error', () => { clearTimeout(timer); resolve(); });
    killer.on('close', () => { clearTimeout(timer); resolve(); });
  });
}

// Запуск Python ІЗ тайм-аутом. Раніше тест імпорту йшов через spawnSync
// без тайм-ауту: якщо Python/антивірус зависав на імпорті, головний потік
// Electron блокувався назавжди і вікно назавжди лишалось «Not responding».
function runPy(args, timeoutMs = 60000, logPath = null) {
  return new Promise((resolve) => {
    let out = 'ignore';
    if (logPath) {
      try {
        fs.mkdirSync(path.dirname(logPath), { recursive: true });
        out = fs.openSync(logPath, 'a');
        fs.writeSync(out, `\n[${new Date().toISOString()}] python ${args.join(' ')}\n`);
      } catch {
        out = 'ignore';
      }
    }
    const child = spawn(pythonExe, args, { env: pyEnv(), windowsHide: true, stdio: ['ignore', out, out] });
    let settled = false;
    const finish = (code) => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        if (logPath && out !== 'ignore') {
          try { fs.writeSync(out, `\n[exit ${code}]\n`); } catch {}
          try { fs.closeSync(out); } catch {}
        }
        resolve(code);
      }
    };
    const timer = setTimeout(() => { killTree(child.pid).finally(() => finish(-1)); }, timeoutMs);
    child.on('error', (err) => {
      if (logPath && out !== 'ignore') { try { fs.writeSync(out, `\n[spawn error] ${err && err.message ? err.message : err}\n`); } catch {} }
      finish(-1);
    });
    child.on('close', (code) => finish(code == null ? -1 : code));
  });
}

async function ensureDeps(setStatus) {
  const test = await runPy(['-c', 'import fastapi, uvicorn, apscheduler'], 20000, logFile);
  if (test === 0) return true;
  // Якщо залежності не імпортуються: vendor/ може бути від старого вшитого Python
  // (типовий випадок - оновлення білда 3.11 -> 3.13: скомпільовані колеса cp311 .pyd,
  // із cp313 не завантажаться, а pip --target поверх них не замінить такі файли).
  // Чистимо vendor/ повністю й ставимо залежності наново.
  try { await fsp.rm(vendorDir, { recursive: true, force: true }); } catch {}
  try { await fsp.mkdir(vendorDir, { recursive: true }); } catch {}
  setStatus('Перший запуск: встановлюємо залежності сервера (потрібен інтернет)...');
  try { await fsp.appendFile(logFile, `\n[${new Date().toISOString()}] ensureDeps: installing server dependencies into ${vendorDir}\n`); } catch {}
  try { await fsp.access(path.join(vendorDir, 'pip')); } catch {
    // get-pip.py є лише в Windows embeddable Python; на macOS pip уже є
    // у системному/standalone Python.
    const getPip = path.join(pythonDir, 'get-pip.py');
    let hasGetPip = false;
    try { await fsp.access(getPip); hasGetPip = true; } catch {}
    if (hasGetPip) {
      const code = await runPy([getPip, '--target', vendorDir, '--no-warn-script-location'], 300000, logFile);
      if (code !== 0) {
        try { await fsp.appendFile(logFile, `\n[${new Date().toISOString()}] ensureDeps: get-pip.py failed with code ${code}\n`); } catch {}
        return false;
      }
    }
  }
  setStatus('Встановлюємо FastAPI, uvicorn, APScheduler...');
  const pipArgs = ['-m', 'pip', 'install', '-r', path.join(userServer, 'requirements.txt'), '--target', vendorDir, '--no-warn-script-location'];
  // Системний python3 на macOS (PEP 668, externally-managed) без цього прапора
  // відмовляється ставити пакети; наш bundled python флаг ігнорує.
  if (process.platform === 'darwin') pipArgs.push('--break-system-packages');
  const code = await runPy(pipArgs, 600000, logFile);
  if (code !== 0) {
    try { await fsp.appendFile(logFile, `\n[${new Date().toISOString()}] ensureDeps: pip install failed with code ${code}\n`); } catch {}
  }
  return code === 0;
}

async function checkHealth(timeoutMs = 2000) {
  try {
    const r = await fetch(HEALTH_URL, { signal: AbortSignal.timeout(timeoutMs) });
    return r.ok;
  } catch { return false; }
}

async function startServer(setStatus) {
  if (serverStarting) return serverReady;
  serverStarting = true;
  try {
    await copyServerIfNeeded();
    if (!(await ensureDeps(setStatus))) {
      setStatus('Не вдалося встановити залежності сервера. Дивіться server.log у папці застосунку.');
      return false;
    }
    const logFd = await fsp.open(logFile, 'a');
    const proc = spawn(pythonExe, ['-m', 'uvicorn', 'app.main:app', '--host', serverBindHost(), '--port', String(PORT), '--log-level', 'warning'],
      { cwd: userServer, env: pyEnv(), windowsHide: true, stdio: ['ignore', logFd.fd, logFd.fd] });
    serverProc = proc;
    // Без обробника 'error' неспавн Python (ENOENT тощо) кидає необроблену
    // подію й кладе головний процес — дзеркалимо логіку 'exit'.
    proc.on('error', (err) => {
      logFd.close().catch(() => {});
      if (serverProc === proc) serverProc = null;
      if (!quitting && serverReady) {
        serverReady = false;
        healthFailures = 2;
        setStatus(`Не вдалося запустити сервер: ${err && err.message ? err.message : err}. Перезапускаю…`);
      }
    });
    proc.on('exit', (code) => {
      logFd.close().catch(() => {});
      if (serverProc === proc) serverProc = null;
      if (!quitting && serverReady) {
        serverReady = false;
        healthFailures = 2; // watchdog перезапустить сервер, а не лишить мертвий дашборд
        setStatus(`Сервер зупинився (код ${code}). Перезапускаю…`);
      }
    });
    setStatus('Запускаю сервер графіків…');
    // Обмежено 90 с загалом (було до ~12 хв очікування): завислий сервер
    // убиваємо й віддаємо керування watchdog'у для чистого перезапуску.
    const deadline = Date.now() + 90000;
    while (Date.now() < deadline) {
      if (proc.exitCode != null) return false;
      if (await checkHealth(2000)) { serverReady = true; healthFailures = 0; return true; }
      await new Promise((r) => setTimeout(r, 1000));
    }
    await killTree(proc.pid);
    if (serverProc === proc) serverProc = null;
    return false;
  } finally {
    serverStarting = false;
  }
}

async function stopServer() {
  const proc = serverProc;
  serverProc = null;
  serverReady = false;
  serverStopped = true;
  if (!proc || proc.exitCode != null) return;
  if (process.platform === 'win32') {
    await killTree(proc.pid);
  } else {
    // macOS: та сама ескалація SIGTERM→SIGKILL, що й у killTree для не-Windows.
    await killTree(proc.pid);
  }
}

// Watchdog: якщо сервер помер або завис (health не відповідає дві перевірки
// поспіль), перезапускаємо його замість того, щоб лишати користувача
// з вічно застиглим дашбордом.
function startWatchdog() {
  if (watchdogTimer) return;
  watchdogTimer = setInterval(async () => {
    try {
      if (quitting || serverStarting) return;
      const procAlive = serverProc && serverProc.exitCode == null;
      if (procAlive && (await checkHealth(3000))) { healthFailures = 0; return; }
      healthFailures += 1;
      if (healthFailures < 2) return;
      const ok = await restartServer();
      if (!ok) healthFailures = 1; // наступна спроба — через один інтервал
    } catch { /* watchdog ніколи не повинен вмирати від винятку в тіку */ }
  }, 15000);
  watchdogTimer.unref?.();
}

async function restartServer() {
  if (serverStarting || quitting) return serverReady;
  await stopServer();
  serverStopped = false; // stopServer для рестарту — не фінальна зупинка
  const ok = await startServer(setLoadingStatus);
  if (ok) {
    healthFailures = 0;
    // Якщо дашборд уже був відкритий і завис на мертвому сервері — перечитати.
    // Вікно на loading.html (file://) — одразу наводимо на дашборд.
    if (mainWin && !mainWin.isDestroyed()) {
      const url = mainWin.webContents.getURL();
      if (url.startsWith(`http://127.0.0.1:${PORT}`)) mainWin.webContents.reload();
      else if (url.startsWith('file:')) mainWin.loadURL(`http://127.0.0.1:${PORT}/`).catch(() => {});
    }
  }
  return ok;
}

// --- Вікна -------------------------------------------------------------------
function iconPath() {
  const live = contentPath('icon.png');
  if (live && fs.existsSync(live)) return live;
  return path.join(__dirname, 'build', 'icon.png');
}

// Якщо рендерер завис (довгий JS, GPU-збій) — мовчки перечитати вікно,
// щоб застосунок не лишався вічно «Not responding». Якщо рендерер
// помер зовсім (render-process-gone) — перечитати через секунду.
function guardRenderer(win, reload) {
  let freezeTimer = null;
  win.webContents.on('unresponsive', () => {
    if (freezeTimer || quitting) return;
    freezeTimer = setTimeout(() => {
      freezeTimer = null;
      try {
        if (win.isDestroyed()) return;
        const responsive = typeof win.webContents.isResponsive === 'function'
          ? win.webContents.isResponsive() : false;
        if (!responsive) reload();
      } catch {}
    }, 8000);
  });
  win.webContents.on('responsive', () => {
    if (freezeTimer) { clearTimeout(freezeTimer); freezeTimer = null; }
  });
  win.webContents.on('render-process-gone', () => {
    if (quitting) return;
    setTimeout(() => { try { if (!win.isDestroyed()) reload(); } catch {} }, 1000);
  });
}

function createMainWindow() {
  mainWin = new BrowserWindow({
    width: 1320, height: 860, minWidth: 900, minHeight: 600,
    icon: nativeImage.createFromPath(iconPath()),
    // Той самий колір, що й --bg дашборда (і Swift-підкладка вікна):
    // перехід із завантаження в дашборд без спалаху іншого відтінку,
    // однаково на Windows і Mac.
    backgroundColor: '#0b1220',
    autoHideMenuBar: true,
    // backgroundThrottling:false — приховане в трей вікно не «засипає»:
    // таймери/polling дашборду продовжують працювати, вікно не виглядає застиглим.
    // preload.js — вузький міст оновлень (window.svitloUpdate); якщо файлу
    // немає (старий loose-розгорнутий застосунок), вікно працює й без нього.
    webPreferences: {
      contextIsolation: true, sandbox: true, backgroundThrottling: false,
      ...(fs.existsSync(contentPath('preload.js')) ? { preload: contentPath('preload.js') } : {}),
    },
  });
  // Стан оновлення (доступна версія/прогрес) шлемо й на свіжозавантажену
  // сторінку: дашборд додатково тягне його сам через getState() при старті.
  mainWin.webContents.on('did-finish-load', () => broadcastUpdateState());
  mainWin.loadFile(contentPath('loading.html')).catch(() => {});
  guardRenderer(mainWin, () => {
    if (serverReady) mainWin.loadURL(`http://127.0.0.1:${PORT}/`).catch(() => {});
    else mainWin.loadFile(contentPath('loading.html')).catch(() => {});
  });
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

// Віджет робочого стола прибрано: десктопного вікна більше немає,
// сповіщення про події показує головний процес (eventNotifyLoop).

// --- Трей ----------------------------------------------------------------------
function buildTrayMenu() {
  if (!tray) return;
  // Оновлення через GitHub із трея прибрано: файли синхронізуються по LAN
  // через єдину кнопку оновлення в дашборді (Mac ↔ Windows).
  const menu = Menu.buildFromTemplate([
    { label: 'Відкрити дашборд', click: () => showMain() },
    { label: process.platform === 'darwin' ? 'Автозапуск при вході в систему' : 'Автозапуск із Windows', type: 'checkbox', checked: !!prefs.autostart, click: (item) => {
        prefs.autostart = item.checked; savePrefs(prefs);
        app.setLoginItemSettings({ openAtLogin: prefs.autostart });
      } },
    { label: 'Відкрити папку з файлами застосунку…', click: () => {
        try { shell.openPath(isPackaged ? userData : __dirname).catch(() => {}); } catch {}
      } },
    { label: 'Перезапустити застосунок', click: () => { app.relaunch(); app.quit(); } },
    { type: 'separator' },
    { label: 'Вийти', click: () => { quitting = true; app.quit(); } },
  ]);
  tray.setContextMenu(menu);
}

function createTray() {
  const img = nativeImage.createFromPath(iconPath()).resize({ width: 32, height: 32 });
  tray = new Tray(img);
  tray.setToolTip('SVITLO DASHA — Без світла');
  tray.on('click', () => showMain());
  tray.on('double-click', () => showMain());
  buildTrayMenu();
}

function showMain() {
  if (!mainWin || mainWin.isDestroyed()) createMainWindow();
  if (!serverReady) { mainWin.show(); return; }
  // Порівнюємо origin+pathname: hash/query у дашборда не повинні
  // провокувати повне перезавантаження при кожному кліку трея.
  let onDashboard = false;
  try {
    const u = new URL(mainWin.webContents.getURL());
    onDashboard = u.origin === `http://127.0.0.1:${PORT}` && u.pathname === '/';
  } catch {}
  if (!onDashboard) {
    mainWin.loadURL(`http://127.0.0.1:${PORT}/`).catch(() => {});
  }
  mainWin.show();
  mainWin.focus();
}

// --- Сповіщення про події (без віджета: головний процес слухає SSE) -------
// Раніше тости показував віджет; тепер головний процес сам підписаний на
// /api/events і показує Windows-сповіщення про події ВСІХ областей і черг.
const EVENT_ICON_NOTIFY = { schedule: '🔄', schedule_tomorrow: '📅', reminder: '💡' };
let eventNotifyAbort = null;
let eventNotifyStarted = false;
const seenEventIds = new Set();
// Спливаючі сповіщення Windows (тости) вимкнено за запитом: усі події й так
// осідають в «Історії змін» дашборда. Щоб повернути тости — true.
const SHOW_NOTIFY_POPUPS = false;
function notifyBodyForEvent(data) {
  const text = String(data.text || '').trim();
  if (data.kind === 'reminder') return text;
  const lines = text.split('\n').map((l) => l.trim()).filter(Boolean);
  const body = (lines.length > 1 && /^🏘/.test(lines[0]) ? lines.slice(1) : lines).join('\n');
  return body || String(data.title || '');
}
function showEventNotification(data) {
  if (!SHOW_NOTIFY_POPUPS) return;
  if (data.kind === 'emergency') return; // сповіщення про аварійні відключення прибрано
  try {
    if (!Notification.isSupported()) return;
    const icon = EVENT_ICON_NOTIFY[data.kind] || 'ℹ️';
    const n = new Notification({
      title: `${icon} ${data.title || 'Подія'}`.trim().slice(0, 120),
      body: notifyBodyForEvent(data).slice(0, 400),
    });
    n.on('click', () => { showMain(); });
    // Electron ≥42 на macOS: UNNotification без code-signing емітить 'failed'
    // замість показу — слухач прибирає шум і не дає події зависнути.
    n.on('failed', () => {});
    n.show();
  } catch {}
}
async function eventNotifyLoop() {
  let delay = 2000;
  while (!quitting) {
    try {
      const ctrl = new AbortController();
      eventNotifyAbort = ctrl;
      const res = await fetch(`http://127.0.0.1:${PORT}/api/events`, { signal: ctrl.signal });
      if (!res.ok || !res.body) throw new Error(`events ${res.status}`);
      delay = 2000;
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf('\n\n')) >= 0) {
          const chunk = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          const dataLine = chunk.split('\n').find((l) => l.startsWith('data:'));
          if (!dataLine) continue;
          let data;
          try { data = JSON.parse(dataLine.slice(5).trim()); } catch { continue; }
          if (!data || !data.kind || data.kind === 'hello') continue;
          const key = data.id != null ? String(data.id) : `${data.kind}|${data.at}|${data.title}`;
          if (seenEventIds.has(key)) continue;
          seenEventIds.add(key);
          if (seenEventIds.size > 600) {
            let evict = 0;
            for (const k of seenEventIds) { seenEventIds.delete(k); if (++evict >= 200) break; }
          }
          showEventNotification(data);
        }
      }
    } catch {}
    if (quitting) break;
    await new Promise((r) => setTimeout(r, delay));
    delay = Math.min(30000, delay * 2);
  }
  eventNotifyStarted = false;
}
function startEventNotify() {
  // Тости вимкнено — окреме SSE-з'єднання лише для них більше не потрібне.
  if (!SHOW_NOTIFY_POPUPS) return;
  if (eventNotifyStarted) return;
  eventNotifyStarted = true;
  eventNotifyLoop().catch(() => { eventNotifyStarted = false; });
}

// --- Оновлення з GitHub ------------------------------------------------------
// Застосунок сам перевіряє останній реліз на GitHub (без токена, публічний
// API). Коли з'являється новіша версія, дашборд показує ретро-банер
// «Доступна нова версія» з кнопкою «Оновити» (стан їде в рендерер через
// preload-міст window.svitloUpdate); завантаження інсталятора в
// %APPDATA%\svitlo-win\updates\ і прогрес — на повноекранному ретро-екрані
// встановлення в самому застосунку, без системних діалогів. Без кліку
// користувача нічого не встановлюється; після кліку «Оновити» і
// завантаження інсталятор ставиться тихо (/S --updated), застосунок
// закривається на час встановлення і потім запускається автоматично.
// Тиха перевірка при старті й далі кожні 4 год: лише стан/сповіщення,
// завантаження — тільки після натискання «Оновити».
const GITHUB_REPO = 'svitlodash/SvitloDASH';
// SVITLO_UPDATE_URL — необов'язкове перевизначення для локального тестування.
const GITHUB_LATEST_URL = process.env.SVITLO_UPDATE_URL || `https://api.github.com/repos/${GITHUB_REPO}/releases/latest`;
const GITHUB_RELEASES_URL = `https://github.com/${GITHUB_REPO}/releases/latest`;
// Живе git-оновлення (як на Mac/Swift): слідкуємо за HEAD гілки main —
// новий коміт (передусім правки спільної папки update/) приходить банером,
// файли замінюються в застосунку без перевстановлення exe.
const GITHUB_COMMITS_URL = `https://api.github.com/repos/${GITHUB_REPO}/commits/main`;
const gitMarkerPath = () => path.join(userData, '.git-update-marker');
const TRAY_TOOLTIP = 'SVITLO DASHA — Без світла';
const UPDATES_DIR = () => path.join(userData, 'updates');
// Єдине джерело правди про оновлення для рендерера, трея і тостів:
// status: idle | checking | available | downloading | installing |
//         ready (файли готові в застосунку, лишилось перезавантажити) |
//         manual (не-Windows: встановити вручну з папки updates) |
//         uptodate | error. progress: 0..100, -1 — розмір невідомий.
let updateState = {
  status: 'idle', current: VERSION, latest: null, name: null, notes: null, sizeMb: 0,
  progress: -1, downloaded: 0, total: 0, error: null,
  manual: false, suppressed: false,
  source: 'release', gitSha: null, // source: 'release' (тег) | 'git' (HEAD main)
};
let pendingRelease = null; // { latest, asset } останньої перевірки з новою версією
let pendingGit = null; // { sha, message } доступного живого git-оновлення
let updateCheckInFlight = false;
let _lastUpdateCheckAt = 0;
let _updateRetryTimer = null;
function scheduleUpdateRetry(atMs) {
  if (_updateRetryTimer) { clearTimeout(_updateRetryTimer); _updateRetryTimer = null; }
  const delay = Math.min(Math.max((atMs || 0) - Date.now(), 5000), 3600000);
  _updateRetryTimer = setTimeout(() => {
    _updateRetryTimer = null;
    checkForGitHubUpdate({ interactive: false }).catch(() => {});
  }, delay);
  _updateRetryTimer.unref?.();
}
// Момент повтору після ліміту GitHub API (403/429): заголовок скидання
// ліміту, інакше Retry-After, інакше +15 хв.
function rateLimitRetryAt(e) {
  return e.resetAt && e.resetAt > Date.now() ? e.resetAt
    : (e.retryAfter ? Date.now() + e.retryAfter : Date.now() + 15 * 60 * 1000);
}
let updateInstallInFlight = false;
let trayUpdateLabel = '';

function dashboardReady() {
  return !!(mainWin && !mainWin.isDestroyed() && serverReady
    && mainWin.webContents.getURL().startsWith(`http://127.0.0.1:${PORT}`));
}
function broadcastUpdateState() {
  if (mainWin && !mainWin.isDestroyed() && !mainWin.webContents.isDestroyed()) {
    mainWin.webContents.send('update:state', updateState);
  }
}
function setUpdateState(patch) {
  updateState = { ...updateState, ...patch, current: VERSION };
  broadcastUpdateState();
  // Трей перебудовуємо лише коли змінилася підписна частина пункту меню
  // (прогрес завантаження в тултіп — окремо, меню на кожен % не чіпаємо).
  const key = `${updateState.status}|${updateState.latest || ''}|${updateState.suppressed ? 1 : 0}`;
  if (tray && key !== trayUpdateLabel) {
    trayUpdateLabel = key;
    try { buildTrayMenu(); } catch {}
  }
  if (updateState.status === 'available' && updateState.latest && !updateState.suppressed) {
    try { tray && tray.setToolTip(updateState.source === 'git' ? 'SVITLO DASHA — доступне оновлення з GitHub (коміт main)' : `SVITLO DASHA — доступне оновлення ${updateState.latest}`); } catch {}
  }
}

function parseVersionParts(v) {
  return String(v || '').trim().replace(/^v/i, '').split('.')
    .map((p) => { const n = parseInt(p, 10); return Number.isFinite(n) ? n : 0; });
}
function isNewerVersion(latest, current) {
  const a = parseVersionParts(latest), b = parseVersionParts(current);
  const len = Math.max(a.length, b.length, 3);
  for (let i = 0; i < len; i++) {
    const d = (a[i] || 0) - (b[i] || 0);
    if (d !== 0) return d > 0;
  }
  return false;
}
function findUpdateAsset(release) {
  const assets = release && Array.isArray(release.assets) ? release.assets : [];
  const byName = (re) => assets.find((a) => re.test(a.name || '')) || null;
  if (process.platform === 'darwin') return byName(/\.dmg$/i) || byName(/\.zip$/i);
  // Windows: спершу Setup-інсталятор (оновлює встановлену копію), далі будь-який .exe.
  return byName(/setup.*\.exe$/i) || byName(/\.exe$/i);
}
async function downloadToFile(url, dest, onProgress) {
  const res = await fetch(url, {
    headers: { 'User-Agent': 'SvitloDash-Updater' },
    signal: AbortSignal.timeout(1800000), // 30 хв на весь файл, повільні канали
  });
  if (!res.ok || !res.body) throw new Error(`завантаження -> HTTP ${res.status}`);
  // fetch сам розпаковує gzip: content-length тоді — стиснутий розмір і з
  // отриманими байтами не збігається. Прогрес/звірку робимо лише без стиснення
  // (релізні .exe GitHub віддає як є); фінальну звірку робить caller за asset.size.
  const encoding = (res.headers.get('content-encoding') || '').toLowerCase();
  const total = (!encoding || encoding === 'identity') ? (Number(res.headers.get('content-length')) || 0) : 0;
  const ws = fs.createWriteStream(dest);
  const reader = res.body.getReader();
  let received = 0;
  let lastPct = -1;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      received += value.byteLength;
      if (!ws.write(Buffer.from(value))) await new Promise((r) => ws.once('drain', r));
      if (total && onProgress) {
        const pct = Math.min(100, Math.floor((received / total) * 100));
        if (pct !== lastPct) { lastPct = pct; onProgress(pct, received, total); }
      } else if (onProgress && received % (8 * 1048576) < value.byteLength) {
        // Розмір невідомий: рідко звітуємо байтами, щоб екран прогресу
        // узагалі рухався (псевдо-відсоток рендерер малює індетерміновано).
        onProgress(-1, received, total);
      }
    }
    await new Promise((resolve, reject) => { ws.once('error', reject); ws.end(resolve); });
  } catch (e) {
    try { ws.destroy(); } catch {}
    await fsp.unlink(dest).catch(() => {});
    throw e;
  }
  if (total && received !== total) {
    await fsp.unlink(dest).catch(() => {});
    throw new Error(`завантажено ${received} з ${total} байт`);
  }
  return received;
}
// ETag-кеш для GitHub API: умовні запити (304) не витрачають
// неавторизований ліміт 60/год — саме через його вичерпання перевірка
// падала в HTTP 403 («Не вдалося оновити»). Кеш: userData/update-cache.json.
const updateCachePath = () => path.join(userData, 'update-cache.json');
let _updateHttpCache = null;
function loadUpdateHttpCache() {
  if (_updateHttpCache) return _updateHttpCache;
  try { _updateHttpCache = JSON.parse(fs.readFileSync(updateCachePath(), 'utf8')) || {}; } catch { _updateHttpCache = {}; }
  return _updateHttpCache;
}
function saveUpdateHttpCache() {
  try { fs.writeFileSync(updateCachePath(), JSON.stringify(_updateHttpCache || {})); } catch {}
}
async function fetchGithubJson(url) {
  const cache = loadUpdateHttpCache();
  const entry = cache[url];
  const headers = { 'User-Agent': 'SvitloDash-Updater', Accept: 'application/vnd.github+json' };
  if (entry && entry.etag) headers['If-None-Match'] = entry.etag;
  const res = await fetch(url, {
    headers,
    signal: AbortSignal.timeout(20000),
  });
  if (res.status === 304 && entry) return entry.body;
  if (!res.ok) {
    const e = new Error(`GitHub -> HTTP ${res.status}`);
    e.status = res.status;
    e.resetAt = +(res.headers.get('x-ratelimit-reset') || 0) * 1000 || 0;
    e.retryAfter = +(res.headers.get('retry-after') || 0) * 1000 || 0;
    throw e;
  }
  const body = await res.json();
  const etag = res.headers.get('etag');
  if (etag) { cache[url] = { etag, body }; saveUpdateHttpCache(); }
  return body;
}
async function fetchLatestRelease() {
  return fetchGithubJson(GITHUB_LATEST_URL);
}
async function fetchMainCommit() {
  const head = await fetchGithubJson(GITHUB_COMMITS_URL);
  return {
    sha: String((head && head.sha) || ''),
    message: head && head.commit && head.commit.message ? String(head.commit.message).trim() : '',
  };
}
// Маркер застосованого git-коміту (як .git-update-marker на Mac): sha|версія.
// Відсутній маркер означає, що живе оновлення ще жодного разу не
// застосовувалося: файли пристрою можуть відставати від HEAD, тож першу
// перевірку не «приймаємо» мовчки, а пропонуємо оновлення банером.
function readAppliedGitSha() {
  try { return fs.readFileSync(gitMarkerPath(), 'utf8').trim().split('|')[0].trim(); } catch { return ''; }
}
function storeAppliedGitSha(sha) {
  try { fs.writeFileSync(gitMarkerPath(), `${sha}|${VERSION}`); } catch {}
}
// Системний тост — лише коли вікно сховане в трей: користувач перед екраном
// бачить ретро-банер у самому дашборді (broadcastUpdateState), дублювати
// двома сповіщеннями не треба.
function notifyUpdateAvailable(label) {
  try {
    if (mainWin && !mainWin.isDestroyed() && mainWin.isVisible()) return;
    if (!Notification.isSupported()) return;
    const n = new Notification({
      title: 'Доступне оновлення Svitlo',
      body: `${label}. Натисніть, щоб відкрити застосунок і встановити оновлення.`,
    });
    n.on('click', () => { showMain(); broadcastUpdateState(); });
    n.on('failed', () => {}); // Electron ≥42/macOS: без підпису тост не показується
    n.show();
  } catch {}
}
// Встановлення оновлення — у самому застосунку: завантажений zip релізу
// розпаковується в updates/, файли замінюються наживо (loose-режим +
// userData/server), а застосунок перезапускається кнопкою на банері.
// Без кліку користувача нічого не встановлюється. Хід і помилки —
// у %APPDATA%\svitlo-win\updates\install-launch.log.
// ВАЖЛИВО: worker створюємо через WMI (Win32_Process.Create), а не
// spawn із застосунку: дочірній PowerShell, заспавнений із Electron,
// гине разом із виходом головного процесу (перевірено).
let readyExtractDir = null; // папка застосунку з розпакованого пакета оновлення
let readyVersion = null;
let readyGitSha = null; // sha коміту, якщо готове живе git-оновлення (source === 'git')
function appendInstallLog(m) {
  try { fs.appendFileSync(path.join(UPDATES_DIR(), 'install-launch.log'), `${new Date().toISOString()} ${m}\n`); } catch {}
}
function findExtractedAppDir(extractRoot) {
  const candidates = [path.join(extractRoot, 'Windows 11'), extractRoot];
  try {
    for (const top of fs.readdirSync(extractRoot, { withFileTypes: true })) {
      if (!top.isDirectory()) continue;
      candidates.push(path.join(extractRoot, top.name, 'Windows 11'), path.join(extractRoot, top.name));
    }
  } catch {}
  return candidates.find((c) => {
    try { return fs.existsSync(path.join(c, 'package.json')) && fs.existsSync(path.join(c, 'main.js')); } catch { return false; }
  }) || null;
}
// Розпакування робимо системним tar.exe (Windows 11): Expand-Archive,
// заспавнений із застосунку, мовчки завершувався з кодом 0, але нічого
// не розпаковував (перевірено) — tar працює надійно через звичайний spawn.
async function extractUpdateZip(zipPath, destDir) {
  try { await fsp.rm(destDir, { recursive: true, force: true }); } catch {}
  await fsp.mkdir(destDir, { recursive: true });
  await new Promise((resolve, reject) => {
    let done = false;
    let child = null;
    const finish = (e) => { if (!done) { done = true; e ? reject(e) : resolve(); } };
    const timer = setTimeout(() => { try { child && child.kill(); } catch {} finish(new Error('розпакування перевищило час очікування')); }, 300000);
    try {
      child = spawn('tar', ['-xf', String(zipPath), '-C', String(destDir)],
        { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
    } catch (e) { clearTimeout(timer); finish(e); return; }
    let err = '';
    child.stderr.on('data', (d) => { err += d; });
    child.on('error', (e) => { clearTimeout(timer); finish(e); });
    child.on('close', (code) => {
      clearTimeout(timer);
      code === 0 ? finish(null) : finish(new Error(`tar завершився з кодом ${code}: ${String(err).slice(0, 300)}`));
    });
  });
  return findExtractedAppDir(destDir);
}
async function spawnWorkerViaWmi(workerPath) {
  const workerPs = String(workerPath).replace(/'/g, "''");
  const createScript = `$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = 'powershell -NoProfile -ExecutionPolicy Bypass -File "${workerPs}"' }; Write-Output $r.ReturnValue`;
  const encoded = Buffer.from(createScript, 'utf16le').toString('base64');
  const ok = await new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    const timer = setTimeout(() => finish(false), 8000);
    try {
      const child = spawn('powershell', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded],
        { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
      let out = '';
      child.stdout.on('data', (d) => { out += d; });
      child.on('error', () => { clearTimeout(timer); finish(false); });
      child.on('close', () => { clearTimeout(timer); finish(/(^|\D)0(\D|$)/.test(out.trim())); });
    } catch { clearTimeout(timer); finish(false); }
  });
  appendInstallLog(`worker spawn via WMI: ${ok ? 'OK' : 'FAILED'}`);
  if (!ok) {
    try {
      spawn('powershell', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', workerPath],
        { stdio: 'ignore', windowsHide: true }).unref();
      appendInstallLog('worker fallback: direct powershell -File spawn');
    } catch {}
  }
  return ok;
}
// Кнопка «Перезавантажити додаток»: воркер чекає виходу застосунку,
// замінює файли (loose app + resources/server + userData/server без
// vendor/data/cache + app-content), потім запускає застосунок знову.
async function applyUpdateAndRestart() {
  if (!readyExtractDir) return updateState;
  const srcApp = readyExtractDir;
  const isGit = updateState.source === 'git' && !!(updateState.gitSha || readyGitSha);
  const gitSha = String(updateState.gitSha || readyGitSha || '').replace(/'/g, "''");
  const newVersion = isGit ? VERSION : String(updateState.latest || readyVersion || '').replace(/'/g, "''");
  // Версія для git-маркера — з package.json застосованого пакета, а не
  // запущеного коду: інакше бейдж після коміта з піднятою версією відставав би.
  let appliedPkgVersion = '';
  try { appliedPkgVersion = String((JSON.parse(fs.readFileSync(path.join(srcApp, 'package.json'), 'utf8')) || {}).version || '').replace(/'/g, "''"); } catch {}
  const markerVersion = appliedPkgVersion || newVersion;
  // Сервер у пакеті оновлення: сучасна розкладка репозиторію — спільна папка
  // update/ поруч із Windows 11; стара — Windows 11/server. Шукаємо обидві.
  const srcServerCandidates = [
    path.join(srcApp, 'server'),
    path.join(path.dirname(srcApp), 'update'),
    path.join(srcApp, '..', 'update'),
  ];
  const srcServer = srcServerCandidates.find((c) => {
    try { return fs.existsSync(path.join(c, 'app')) || fs.existsSync(path.join(c, 'static')); } catch { return false; }
  }) || srcServerCandidates[0];
  setUpdateState({ status: 'installing', progress: 100 });
  if (process.platform === 'darwin') {
    // macOS (Electron-збірка): PowerShell/WMI-воркер нижче — лише Windows,
    // і на Mac він мовчки не працював. Застосовуємо напряму, як воркер на
    // Windows: жива копія оболонки в app-content (її запускає bootstrap),
    // resources/server і userData/server без vendor/data/cache, маркери —
    // і перезапуск самого застосунку.
    const rawGitSha = String(updateState.gitSha || readyGitSha || '');
    try {
      const liveDir = path.join(userData, 'app-content');
      await fsp.mkdir(liveDir, { recursive: true });
      for (const [srcName, dstName] of [
        ['main.js', 'main.js'],
        ['loading.html', 'loading.html'],
        ['preload.js', 'preload.js'],
        [path.join('build', 'icon.png'), 'icon.png'],
      ]) {
        try { await fsp.copyFile(path.join(srcApp, srcName), path.join(liveDir, dstName)); } catch {}
      }
      await copyTreeOverwrite(srcServer, path.join(process.resourcesPath, 'server')).catch(() => {});
      await copyTreeOverwrite(srcServer, path.join(userData, 'server'), ['vendor']);
      await copyMissingTree(path.join(srcServer, 'data'), path.join(userData, 'server', 'data'));
      await fsp.mkdir(path.join(userData, 'server', 'data'), { recursive: true }).catch(() => {});
      await fsp.writeFile(path.join(userData, 'server', '.version'), VERSION).catch(() => {});
      await fsp.writeFile(path.join(liveDir, '.version'), VERSION).catch(() => {});
      if (rawGitSha) { try { fs.writeFileSync(gitMarkerPath(), `${rawGitSha}|${markerVersion}`); } catch {} }
      appendInstallLog('darwin: update applied in place, relaunching app');
      app.relaunch();
      app.quit();
    } catch (e) {
      appendInstallLog(`darwin apply FAILED: ${e && e.stack || e}`);
      setUpdateState({ status: 'error', error: `Не вдалося застосувати оновлення: ${e && e.message || e}` });
    }
    return updateState;
  }
  const installDir = path.dirname(process.execPath);
  const resourcesDir = path.join(installDir, 'resources');
  const userServerDir = path.join(userData, 'server');
  const appContentDir = path.join(userData, 'app-content');
  const perMachine = /Program Files|\\Windows\\/i.test(process.execPath);
  const procNames = [...new Set([path.basename(process.execPath).replace(/\.exe$/i, ''), 'Svitlo 2.3', 'SVITLO DASHA'])]
    .map((n) => `'${n.replace(/'/g, "''")}'`).join(',');
  const esc = (p) => String(p).replace(/'/g, "''");
  const logPath = path.join(UPDATES_DIR(), 'install-launch.log');
  const workerLines = [
    `$log = '${esc(logPath)}'`,
    `function Log($m) { try { Add-Content -Path $log -Value "$(Get-Date -Format o) $m" } catch {} }`,
    `Log 'restart requested: worker start'`,
    `$needElev = ${perMachine ? '$true' : '$false'}`,
    `if ($needElev) {`,
    `  $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)`,
    `  if (-not $isAdmin) {`,
    `    Log 'not elevated, relaunching worker elevated...'`,
    `    try { Start-Process -FilePath 'powershell' -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File', $PSCommandPath -Verb RunAs; Log 'elevated worker started'; exit }`,
    `    catch { Log ('elevation FAILED: ' + $_.Exception.Message) }`,
    `  }`,
    `}`,
    `Log 'waiting for app exit...'`,
    `$deadline = (Get-Date).AddSeconds(30)`,
    `$procNames = @(${procNames})`,
    `while ($true) {`,
    `  $running = $false`,
    `  foreach ($n in $procNames) { if (Get-Process -Name $n -ErrorAction SilentlyContinue) { $running = $true } }`,
    `  if (-not $running) { break }`,
    `  if ((Get-Date) -ge $deadline) { break }`,
    `  Start-Sleep -Milliseconds 300`,
    `}`,
    `Log 'replacing app files in place...'`,
    `$srcApp = '${esc(srcApp)}'`,
    `$resDir = '${esc(resourcesDir)}'`,
    `$liveApp = Join-Path $resDir 'app'`,
    `New-Item -ItemType Directory -Force $liveApp | Out-Null`,
    `New-Item -ItemType Directory -Force (Join-Path $liveApp 'build') | Out-Null`,
    `foreach ($f in @('main.js','preload.js','loading.html','package.json')) { Copy-Item (Join-Path $srcApp $f) (Join-Path $liveApp $f) -Force }`,
    `Copy-Item (Join-Path $srcApp 'build\\icon.png') (Join-Path $liveApp 'build\\icon.png') -Force`,
    `Copy-Item (Join-Path $srcApp 'build\\icon.png') (Join-Path $liveApp 'icon.png') -Force`,
    `$asar = Join-Path $resDir 'app.asar'`,
    `if (Test-Path $asar) { $bak = Join-Path $resDir ('app.asar.bak-' + (Get-Date -Format 'yyyyMMdd-HHmmss')); Move-Item $asar $bak -Force; Log ('app.asar backed up: ' + $bak) }`,
    `Log ('replacing resources/server from ' + '${esc(srcServer)}')`,
    `& robocopy.exe '${esc(srcServer)}' (Join-Path $resDir 'server') /E /XD __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /R:2 /W:1 | Out-Null`,
    `if ($LASTEXITCODE -gt 7) { Log ('robocopy resources/server exit=' + $LASTEXITCODE) }`,
    `Log 'replacing user server (keeping vendor/data/cache)...'`,
    `& robocopy.exe '${esc(srcServer)}' '${esc(userServerDir)}' /E /XD vendor data cache __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /R:2 /W:1 | Out-Null`,
    `if ($LASTEXITCODE -gt 7) { Log ('robocopy userServer exit=' + $LASTEXITCODE) }`,
    `$appContent = '${esc(appContentDir)}'`,
    `New-Item -ItemType Directory -Force $appContent | Out-Null`,
    `foreach ($f in @('main.js','preload.js','loading.html')) { Copy-Item (Join-Path $srcApp $f) (Join-Path $appContent $f) -Force }`,
    `Copy-Item (Join-Path $srcApp 'build\\icon.png') (Join-Path $appContent 'icon.png') -Force`,
    `[IO.File]::WriteAllText((Join-Path $appContent '.version'), '${newVersion}')`,
    // Живе git-оновлення: маркер прийнятого коміту, щоб наступна перевірка
    // не показала той самий банер знову (версія бандла при цьому незмінна).
    `if ('${gitSha}') { try { [IO.File]::WriteAllText('${esc(gitMarkerPath())}', '${gitSha}|${markerVersion}'); Log 'git marker written' } catch { Log 'git marker write FAILED' } }`,
    `Log 'files replaced, relaunching app...'`,
    `try { Start-Process -FilePath '${esc(process.execPath)}'; Log 'app relaunched' } catch { Log ('relaunch FAILED: ' + $_.Exception.Message) }`,
  ];
  const workerPath = path.join(UPDATES_DIR(), 'install-worker.ps1');
  try { fs.writeFileSync(workerPath, workerLines.join('\n') + '\n'); } catch (e) { appendInstallLog(`worker write FAILED: ${e && e.message || e}`); }
  await spawnWorkerViaWmi(workerPath);
  quitting = true;
  app.quit();
  return updateState;
}
// Перевірка: лише оновлює стан (і, відповідно, ретро-банер у дашборді).
// Системні діалоги лишилися тільки як запасний шлях, коли дашборд іще не
// готовий показати банер (вікно на екрані завантаження) і перевірку
// запустили вручну з трея.
async function checkForGitHubUpdate({ interactive = false } = {}) {
  if (updateCheckInFlight) return updateState;
  // Ручні кліки не спалюють GitHub-ліміт: повторна ручна перевірка
  // раніше ніж за 60 с після попередньої — просто поточний стан.
  if (interactive && _lastUpdateCheckAt && Date.now() - _lastUpdateCheckAt < 60000) return updateState;
  _lastUpdateCheckAt = Date.now();
  updateCheckInFlight = true;
  const manual = interactive;
  try {
    if (manual && updateState.status !== 'downloading' && updateState.status !== 'installing') {
      setUpdateState({ status: 'checking', error: null, manual: true });
    }
    const release = await fetchLatestRelease();
    const latest = String(release.tag_name || '').replace(/^v/i, '').trim();
    if (!latest || !isNewerVersion(latest, VERSION)) {
      pendingRelease = null;
      // Реліз не новіший — перевіряємо живе git-оновлення: HEAD гілки main
      // проти прийнятого коміту в маркері (той самий механізм, що на Mac).
      // Помилка цієї перевірки — не «актуально»: при ліміті API плануємо
      // повторну перевірку, решту помилок проброшуємо в зовнішній catch.
      try {
        const head = await fetchMainCommit();
        if (head.sha && /^[0-9a-f]{7,40}$/i.test(String(head.sha))) {
          const applied = readAppliedGitSha();
          // ��થ� � �����: 䠩�� ������ ������ �?��⠢�� �?� HEAD
          // (���ਪ���, 鮩�� ��������� ५?���, 稩 �ࢥ� ���?訩 �� main) -
          // �� <�਩���> HEAD ���窨, � �ய���� ���������; �?��
          // ��⠭������� ��થ� ����� ��થ� �਩��⨬ ���?⮬.
          if (head.sha !== applied) {
            pendingGit = { sha: String(head.sha), message: head.message };
            const gitSuppressed = !manual && prefs.dismissedGitSha === head.sha;
            setUpdateState({
              status: 'available', source: 'git', gitSha: String(head.sha), latest: VERSION,
              name: `git-${String(head.sha).slice(0, 12)}`, notes: head.message || null,
              sizeMb: 0, progress: -1, error: null, manual, suppressed: gitSuppressed,
            });
            if (!gitSuppressed) notifyUpdateAvailable('����㯭� ��������� � GitHub (����� ���?� main)');
            return updateState;
          }
        } else if (head.sha) {
          appendInstallLog(`git update check: ignored invalid head sha: ${String(head.sha).slice(0, 80)}`);
        }
      } catch (gitErr) {
        // Не ковтаємо мовчки: раніше будь-яка помилка git-перевірки
        // (напр. 403 за лімітом API) падала в «актуально», і новий коміт
        // на main ставав видимим лише після наступного вдалого запуску
        // перевірки — до 4 год. Тепер ліміт обробляємо як у зовнішньому
        // catch (тихий стан + автоповтор на скидання ліміту), а решту
        // помилок проброшуємо нагору у звичайний error-стан.
        if (gitErr && (gitErr.status === 403 || gitErr.status === 429)) {
          const retryAt = rateLimitRetryAt(gitErr);
          appendInstallLog(`git update check rate-limited (HTTP ${gitErr.status}), retry at ${new Date(retryAt).toISOString()}`);
          setUpdateState({ status: updateState.status === 'available' ? 'available' : 'uptodate', error: null, manual: false });
          scheduleUpdateRetry(retryAt);
          return updateState;
        }
        throw gitErr;
      }
      setUpdateState({ status: 'uptodate', source: 'release', gitSha: null, latest: null, name: null, notes: null, error: null, manual, suppressed: false });
      if (manual && !dashboardReady()) {
        await dialog.showMessageBox((mainWin && !mainWin.isDestroyed()) ? mainWin : undefined, {
          type: 'info', title: 'Оновлення з GitHub',
          message: `Встановлено останню версію (${VERSION}).`, buttons: ['Добре'],
        }).catch(() => {});
      }
      return updateState;
    }
    const asset = findUpdateAsset(release);
    const notes = String(release.body || '').trim().replace(/\r\n/g, '\n').slice(0, 6000) || null;
    pendingRelease = { latest, asset, notes };
    // «Пізніше» на банері: тихо не нагадуємо про цю саму версію, доки
    // користувач сам не перевірить оновлення вручну.
    const suppressed = !manual && prefs.dismissedUpdateVersion === latest;
    setUpdateState({
      status: 'available', source: 'release', gitSha: null, latest, notes,
      name: asset ? asset.name : null,
      sizeMb: asset && asset.size ? asset.size / 1048576 : 0,
      progress: -1, error: null, manual, suppressed,
    });
    if (!suppressed) notifyUpdateAvailable(`Версія ${latest}`);
    return updateState;
  } catch (e) {
    // Ліміт GitHub API (403/429): тихо лишаємо попередній стан (available
    // не збиваємо), плануємо автоповтор на момент скидання ліміту.
    if (e && (e.status === 403 || e.status === 429)) {
      const retryAt = rateLimitRetryAt(e);
      appendInstallLog(`update check rate-limited (HTTP ${e.status}), retry at ${new Date(retryAt).toISOString()}`);
      setUpdateState({ status: updateState.status === 'available' ? 'available' : 'uptodate', error: null, manual: false });
      scheduleUpdateRetry(retryAt);
      return updateState;
    }
    const message = `Не вдалося перевірити оновлення: ${e && e.message || e}`;
    setUpdateState({ status: 'error', error: message, manual });
    if (manual && !dashboardReady()) {
      const { response } = await dialog.showMessageBox((mainWin && !mainWin.isDestroyed()) ? mainWin : undefined, {
        type: 'error', title: 'Оновлення з GitHub', message,
        buttons: ['Відкрити GitHub Releases', 'Закрити'], defaultId: 1, cancelId: 1,
      }).catch(() => ({ response: 1 }));
      if (response === 0) shell.openExternal(GITHUB_RELEASES_URL).catch(() => {});
    }
    return updateState;
  } finally {
    updateCheckInFlight = false;
  }
}

// За кнопкою «Оновити»: завантажує zip релізу з GitHub (стан downloading
// живить ретро-екран прогресу), розпаковує його в застосунку (installing)
// і переходить у стан ready — далі лише кнопка перезавантаження, яка
// замінює файли та перезапускає застосунок (applyUpdateAndRestart).
async function installGitHubUpdate() {
  if (updateInstallInFlight) return updateState;
  updateInstallInFlight = true;
  try {
    if (!pendingRelease && !pendingGit) await checkForGitHubUpdate({ interactive: false });
    const pending = pendingRelease || {};
    const releaseLatest = pending.latest;
    const hasRelease = !!(releaseLatest && isNewerVersion(releaseLatest, VERSION));
    // Живе git-оновлення доступне, лише якщо немає новішої релізної версії
    // (реліз несе повний exe; коміт main — файли застосунку без перевстановлення).
    const gitPending = !hasRelease
      ? (pendingGit || (updateState.source === 'git' && updateState.gitSha
          ? { sha: updateState.gitSha, message: updateState.notes || '' } : null))
      : null;
    const isGit = !!gitPending;
    const latest = hasRelease ? releaseLatest : VERSION;
    if (!hasRelease && !isGit) {
      setUpdateState({
        status: 'error', latest: releaseLatest || null,
        error: releaseLatest
          ? `Вже встановлено останню версію (${VERSION}).`
          : 'Немає доступної версії для встановлення.',
        manual: true,
      });
      return updateState;
    }
    if (hasRelease && prefs.dismissedUpdateVersion === latest) {
      delete prefs.dismissedUpdateVersion;
      savePrefs(prefs);
    }
    if (isGit && prefs.dismissedGitSha === gitPending.sha) {
      delete prefs.dismissedGitSha;
      savePrefs(prefs);
    }
    const srcFields = { source: isGit ? 'git' : 'release', gitSha: isGit ? gitPending.sha : null, latest };
    const tag = isGit ? `git-${gitPending.sha.slice(0, 12)}` : latest;
    // Тег/хеш — із мережі: лише безпечні символи, щоб шлях не виходив за updates/.
    const safeTag = String(tag).replace(/[^A-Za-z0-9._-]/g, '_');
    if (isGit && !/^[0-9a-f]{7,40}$/i.test(String(gitPending.sha))) {
      const bad = String(gitPending && gitPending.sha || '');
      pendingGit = null;
      setUpdateState({ status: 'error', source: 'git', gitSha: null, error: `�����?���� sha ���������: ${bad.slice(0, 40) || '(�����)'}`, manual: true, suppressed: false });
      return updateState;
    }
    const readyKey = isGit ? `git:${gitPending.sha}` : latest;
    const updatesDir = UPDATES_DIR();
    await fsp.mkdir(updatesDir, { recursive: true });
    const zipDest = path.join(updatesDir, `update-${safeTag}.zip`);
    const extractDir = path.join(updatesDir, `extracted-${safeTag}`);
    if (readyVersion === readyKey && readyExtractDir && fs.existsSync(path.join(readyExtractDir, 'package.json'))) {
      setUpdateState({ status: 'ready', ...srcFields, name: path.basename(zipDest), progress: 100, error: null, suppressed: false });
      return updateState;
    }
    // Встановлення — у самому застосунку: качаємо zip релізу (тег) або
    // zipball коміту main (git) з GitHub, розпаковуємо, звіряємо пакет
    // і показуємо кнопку перезавантаження.
    const zipUrl = isGit
      ? `https://codeload.github.com/${GITHUB_REPO}/zip/${gitPending.sha}`
      : `https://codeload.github.com/${GITHUB_REPO}/zip/refs/tags/v${latest}`;
    const dlLabel = isGit ? 'оновлення з GitHub' : latest;
    setUpdateState({ status: 'downloading', ...srcFields, name: path.basename(zipDest), progress: 0, downloaded: 0, total: 0, error: null, suppressed: false });
    try { tray && tray.setToolTip(`SVITLO DASHA — завантажую ${dlLabel}…`); } catch {}
    await downloadToFile(zipUrl, zipDest, (pct, received, total) => {
      setUpdateState({ status: 'downloading', ...srcFields, progress: pct, downloaded: received || 0, total: total || 0 });
      if (pct >= 0) { try { tray && tray.setToolTip(`SVITLO DASHA — завантажую ${dlLabel}: ${pct}%`); } catch {} }
      if (!dashboardReady()) setLoadingStatus(`Завантажую ${dlLabel}${pct >= 0 ? `: ${pct}%` : '…'}`);
    });
    try { tray && tray.setToolTip(TRAY_TOOLTIP); } catch {}
    setUpdateState({ status: 'installing', ...srcFields, name: path.basename(zipDest), progress: 100 });
    const appDir = await extractUpdateZip(zipDest, extractDir);
    if (!appDir) throw new Error('не вдалося розпакувати пакет оновлення');
    let pkgVer = '';
    try { pkgVer = String((JSON.parse(fs.readFileSync(path.join(appDir, 'package.json'), 'utf8')) || {}).version || ''); } catch {}
    if (!isGit && pkgVer !== latest) throw new Error(`у пакеті версія ${pkgVer || '?'} замість ${latest}`);
    if (isGit) {
      const hasServer = [path.join(appDir, 'server'), path.join(path.dirname(appDir), 'update')]
        .some((c) => { try { return fs.existsSync(path.join(c, 'app')) || fs.existsSync(path.join(c, 'static')); } catch { return false; } });
      if (!hasServer) throw new Error('у пакеті немає папки сервера (update/)');
    }
    readyExtractDir = appDir;
    readyVersion = readyKey;
    readyGitSha = isGit ? gitPending.sha : null;
    setUpdateState({ status: 'ready', ...srcFields, progress: 100, error: null, suppressed: false });
    return updateState;
  } catch (e) {
    try { tray && tray.setToolTip(TRAY_TOOLTIP); } catch {}
    setUpdateState({ status: 'error', error: `Не вдалося завантажити оновлення: ${e && e.message || e}`, manual: true });
    return updateState;
  } finally {
    updateInstallInFlight = false;
  }
}

// IPC для preload-моста window.svitloUpdate (див. preload.js).
ipcMain.handle('update:get-state', () => updateState);
ipcMain.handle('update:check', () => checkForGitHubUpdate({ interactive: true }));
ipcMain.handle('update:install', () => installGitHubUpdate());
ipcMain.handle('update:restart', () => applyUpdateAndRestart());
ipcMain.handle('update:dismiss', (_event, version) => {
  // Рендерер надсилає 'git:<sha>' для живого git-оновлення і версію — для релізу.
  if (version) {
    const v = String(version);
    if (v.startsWith('git:')) prefs.dismissedGitSha = v.slice(4);
    else prefs.dismissedUpdateVersion = v;
    savePrefs(prefs);
  }
  setUpdateState({ suppressed: true, manual: false });
  return updateState;
});
// LAN-оновлення файлів із дашборда: сервер уже перезаписав файли своєї теки,
// лишилося перезапустити Python-сервер, щоб новий код підхопився (сторінку
// дашборд перечитає сам). Той самий міст window.svitloLan є у Swift на Mac.
ipcMain.handle('lan:restart-server', async () => restartServer());
ipcMain.handle('app:relaunch', async () => {
  quitting = true;
  try { app.relaunch(); } catch {}
  try { if (serverProc && !serverProc.killed) { await killTree(serverProc.pid); serverProc = null; } } catch {}
  app.exit(0);
});
ipcMain.handle('update:open-releases', () => { shell.openExternal(`https://github.com/${GITHUB_REPO}`).catch(() => {}); });
ipcMain.handle('update:open-folder', () => { shell.openPath(UPDATES_DIR()).catch(() => {}); });

// --- Життєвий цикл -----------------------------------------------------------------
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => showMain());
  // macOS: клік по іконці в Dock має показувати вікно (стандарт платформи);
  // на Windows події activate немає — ця реєстрація там просто не спрацює.
  app.on('activate', () => showMain());
  app.whenReady().then(async () => {
    try {
      app.setLoginItemSettings({ openAtLogin: !!prefs.autostart, path: process.execPath });
      createMainWindow();
      createTray();
      // Сповіщення про події всіх областей показує головний процес (SSE);
      // цикл сам перепідключається і чекатиме сервер, доки він підніметься.
      startEventNotify();
      const ok = await startServer(setLoadingStatus);
      if (ok && mainWin && !mainWin.isDestroyed()) {
        mainWin.loadURL(`http://127.0.0.1:${PORT}/`).catch(() => {});
      } else {
        setLoadingStatus('Сервер не стартував. Деталі — у server.log. Застосунок сам спробує перезапустити сервер, або перезапустіть застосунок із трея.');
      }
      // Перевірки оновлень із GitHub прибрано: актуальність файлів тримає
      // LAN-синхронізація з другим пристроєм (кнопка в дашборді).
    } catch (e) {
      try { setLoadingStatus(`Помилка запуску: ${e && e.message ? e.message : e}`); } catch {}
    } finally {
      // Watchdog страхує будь-яку помилку старту вище: інакше вікно лишилося б
      // навічно на loading.html без жодної спроби підняти сервер.
      try { startWatchdog(); } catch {}
    }
  });
}

// Зупинка сервера — асинхронна (taskkill без блокування циклів): спочатку
// чекаємо завершення taskkill, і лише потім дозволяємо вихід застосунку,
// щоб осиротілий Python не тримав порт 5678 для наступного запуску.
app.on('before-quit', (e) => {
  quitting = true;
  if (serverStopped) return;
  e.preventDefault();
  try { eventNotifyAbort && eventNotifyAbort.abort(); } catch {}
  Promise.allSettled([stopServer()]).finally(() => app.quit());
});
app.on('quit', () => {
  if (serverProc && serverProc.exitCode == null) {
    try { serverProc.kill(); } catch {}
  }
});
app.on('window-all-closed', () => { /* лишаємося в треї */ });
