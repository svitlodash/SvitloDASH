// Експорт MAC-оновлення з ПК: пакує ВЕСЬ поточний проєкт (версія з
// package.json) у ZIP для macOS — той самий код, інтерфейс і версія, що
// щойно зібрано/оновлено на Windows.
//
//   npm run mac:export
//   npm run mac:export -- --with-python            # + Mac-Python у ZIP (Mac офлайн)
//   npm run mac:export -- --with-python --python-arch=arm64
//
// Результат: dist-mac\SVITLO-DASHA-mac-v<версія>.zip
// На Mac: розпакувати → ./scripts/build-mac.sh (перше збирання .app/.dmg)
//         або ./scripts/apply-mac-update.sh (live-оновлення встановленого застосунку).
//
// У ZIP НЕ кладеться server/vendor/ (це Windows cp311-бінарники, на Mac їх
// поставить scripts/build-mac.sh під macOS) і НЕ кладуться runtime-дані
// (БД, telegram_config.json, кеш) — сервер створить їх сам при першому старті.
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import zlib from 'node:zlib';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const argv = process.argv.slice(2);
const hasFlag = (n) => argv.includes(`--${n}`) || argv.some((a) => a.startsWith(`--${n}=`));
function opt(name) {
  const eq = argv.find((a) => a.startsWith(`--${name}=`));
  if (eq) return eq.split('=')[1];
  const i = argv.indexOf(`--${name}`);
  if (i === -1) return undefined;
  const v = argv[i + 1];
  if (v === undefined || v.startsWith('--')) throw new Error(`--${name} без значення`);
  return v;
}

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
const version = opt('version') || pkg.version;
const stageName = `SVITLO-DASHA-mac-v${version}`;
const distMac = path.join(root, 'dist-mac');
const stageDir = path.join(distMac, stageName);
const zipPath = path.join(distMac, `${stageName}.zip`);

const sha256File = (p) => crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');

// --- ZIP (deflate, без зовнішніх залежностей) -------------------------------
const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();
function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function dosDateTime(d) {
  const date = ((d.getFullYear() - 1980) << 9) | ((d.getMonth() + 1) << 5) | d.getDate();
  const time = (d.getHours() << 11) | (d.getMinutes() << 5) | Math.floor(d.getSeconds() / 2);
  return { date, time };
}
function writeZip(entries, outPath) {
  const locals = [];
  const centrals = [];
  let offset = 0;
  for (const e of entries) {
    const data = fs.readFileSync(e.absPath);
    const nameBuf = Buffer.from(e.name.split(path.sep).join('/'), 'utf8');
    const useStore = data.length > 20 * 1024 * 1024 || e.name.endsWith('.tar.gz') || e.name.endsWith('.zip');
    const method = useStore ? 0 : 8;
    const payload = useStore ? data : zlib.deflateRawSync(data, { level: 9 });
    const crc = crc32(data);
    const { date, time } = dosDateTime(fs.statSync(e.absPath).mtime);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0x0800, 6); // UTF-8 імена файлів
    local.writeUInt16LE(method, 8);
    local.writeUInt16LE(time, 10);
    local.writeUInt16LE(date, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(payload.length, 18);
    local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(nameBuf.length, 26);
    local.writeUInt16LE(0, 28);
    locals.push(local, nameBuf, payload);
    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    // version made by: верхній байт 3 = Unix — нижні біти external attrs
    // (зсув 38) тоді читаються unzip'ом на Mac як права доступу.
    central.writeUInt16LE(0x0314, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0x0800, 8);
    central.writeUInt16LE(method, 10);
    central.writeUInt16LE(time, 12);
    central.writeUInt16LE(date, 14);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(payload.length, 20);
    central.writeUInt32LE(data.length, 24);
    central.writeUInt16LE(nameBuf.length, 28);
    // Unix mode в external attributes: .sh — виконуваний (755), решта — 644.
    const mode = e.name.endsWith('.sh') ? 0o100755 : 0o100644;
    central.writeUInt32LE((mode << 16) >>> 0, 38);
    central.writeUInt32LE(offset, 42);
    centrals.push(Buffer.concat([central, nameBuf]));
    offset += local.length + nameBuf.length + payload.length;
  }
  const centralBuf = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(centralBuf.length, 12);
  end.writeUInt32LE(offset, 16);
  fs.writeFileSync(outPath, Buffer.concat([...locals, centralBuf, end]));
}

// --- Staging -------------------------------------------------------------------
fs.rmSync(stageDir, { recursive: true, force: true });
fs.mkdirSync(stageDir, { recursive: true });

const copied = [];
function copyInto(srcAbs, relDest, transform) {
  fs.mkdirSync(path.dirname(path.join(stageDir, relDest)), { recursive: true });
  let data = fs.readFileSync(srcAbs);
  if (transform) data = Buffer.from(transform(data.toString('utf8')), 'utf8');
  fs.writeFileSync(path.join(stageDir, relDest), data);
  copied.push(relDest);
}

function shouldSkipServer(rel) {
  // rel тут відносний до кореня staging'у (server/...), тож перший
  // сегмент відкидаємо — далі йдуть шляхи вже всередині server/.
  let parts = rel.split(path.sep);
  if (parts[0] === 'server') parts = parts.slice(1);
  if (parts[0] === 'vendor' || parts[0] === 'cache') return true;
  if (parts.includes('__pycache__')) return true;
  const base = parts[parts.length - 1];
  if (base.endsWith('.pyc')) return true;
  if (parts[0] === 'data' && parts.length === 2 &&
      (base.endsWith('.db') || base.endsWith('.sqlite3') || base === 'telegram_config.json' || base === '.version')) return true;
  return false;
}
function copyTree(srcRoot, dstRel, skipFn) {
  for (const e of fs.readdirSync(srcRoot, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
    const rel = dstRel ? path.join(dstRel, e.name) : e.name;
    if (skipFn && skipFn(rel)) continue;
    if (e.isDirectory()) copyTree(path.join(srcRoot, e.name), rel, skipFn);
    else if (e.isFile()) copyInto(path.join(srcRoot, e.name), rel);
  }
}

// Версія в main.js: головне джерело — package.json (app.getVersion());
// fallback-літерал у коді синхронізуємо з версією експорту, щоб жодна
// копія main.js не лишилась зі старою версією.
let mainJs = fs.readFileSync(path.join(root, 'main.js'), 'utf8');
const fb = mainJs.match(/return '(\d+\.\d+\.\d+)'; \/\/ fallback/);
if (fb && fb[1] !== version) {
  console.log(`main.js: fallback-версія ${fb[1]} → ${version} (у staged-копії)`);
  mainJs = mainJs.replace(/return '\d+\.\d+\.\d+'; \/\/ fallback/, `return '${version}'; // fallback`);
}
copyInto(path.join(root, 'main.js'), 'main.js', () => mainJs);
copyInto(path.join(root, 'loading.html'), 'loading.html');
if (fs.existsSync(path.join(root, 'preload.js'))) copyInto(path.join(root, 'preload.js'), 'preload.js');
copyInto(path.join(root, 'package.json'), 'package.json');
copyInto(path.join(root, 'build', 'icon.png'), path.join('build', 'icon.png'));

// icon.icns: генеруємо, якщо нема (node scripts/make-icns.mjs)
const icnsSrc = path.join(root, 'build', 'icon.icns');
if (!fs.existsSync(icnsSrc)) {
  const r = spawnSync(process.execPath, [path.join(root, 'scripts', 'make-icns.mjs')], { encoding: 'utf8' });
  if (r.status !== 0) throw new Error(`Не вдалося згенерувати icon.icns: ${r.stderr || r.stdout}`);
}
copyInto(icnsSrc, path.join('build', 'icon.icns'));

copyTree(path.join(root, '..', 'оновлення'), 'server', shouldSkipServer);

for (const s of ['build-mac.sh', 'apply-mac-update.sh', 'make-icns.mjs']) {
  const p = path.join(root, 'scripts', s);
  if (fs.existsSync(p)) copyInto(p, path.join('scripts', s));
  else console.warn(`Увага: немає scripts/${s} — на Mac знадобиться ручна збірка`);
}

// --- Опційно: Mac Python (python-build-standalone) просто в ZIP --------------
// build-mac.sh знайде ці tarball'и у resources/python-downloads/ і НЕ ходитиме
// в інтернет. Версії релізу підбираються першою доступною.
const PY_RELEASES = [
  ['20241016', '3.11.10'],
  ['20241206', '3.11.11'],
  ['20240415', '3.11.9'],
];
const PY_ARCH = { arm64: 'aarch64', x64: 'x86_64' };
if (hasFlag('with-python')) {
  const wantArch = opt('python-arch') || 'both';
  const arches = wantArch === 'both' ? ['arm64', 'x64'] : [wantArch];
  const dlDir = path.join(stageDir, 'resources', 'python-downloads');
  fs.mkdirSync(dlDir, { recursive: true });
  for (const arch of arches) {
    let done = false;
    for (const [rel, pyVer] of PY_RELEASES) {
      const fname = `cpython-${pyVer}+${rel}-${PY_ARCH[arch]}-apple-darwin-install_only.tar.gz`;
      const url = `https://github.com/astral-sh/python-build-standalone/releases/download/${rel}/${fname}`;
      const dest = path.join(dlDir, fname);
      try {
        console.log(`Качаю Python ${pyVer} для macOS ${arch}…`);
        const res = await fetch(url, { redirect: 'follow' });
        if (!res.ok) { console.log(`  ${url} → HTTP ${res.status}, пробую далі`); continue; }
        const buf = Buffer.from(await res.arrayBuffer());
        if (buf.length < 5 * 1024 * 1024) { console.log('  файл підозріло малий, пробую далі'); continue; }
        fs.writeFileSync(dest, buf);
        copied.push(path.join('resources', 'python-downloads', fname));
        console.log(`  OK ${(buf.length / 1024 / 1024).toFixed(1)} МБ → resources/python-downloads/${fname}`);
        done = true;
        break;
      } catch (e) {
        console.log(`  помилка (${e.message}), пробую далі`);
      }
    }
    if (!done) console.warn(`Увага: не вдалося скачати Python для ${arch} — build-mac.sh завантажить його вже на Mac.`);
  }
}

// --- Маніфест + README-MAC -------------------------------------------------------
const manifest = {
  app: 'SVITLO DASHA',
  platform: 'darwin',
  version,
  exportedAt: new Date().toISOString(),
  source: 'windows-pc (scripts/export-mac-update.mjs)',
  files: copied.slice().sort().map((rel) => {
    const abs = path.join(stageDir, rel);
    return { path: rel.split(path.sep).join('/'), size: fs.statSync(abs).size, sha256: sha256File(abs) };
  }),
};
fs.writeFileSync(path.join(stageDir, 'MAC-UPDATE.json'), JSON.stringify(manifest, null, 2));

const readme = `SVITLO DASHA — оновлення для macOS, версія ${version}
====================================================

Цей ZIP зібрано на ПК з того самого коду, що й Windows-версія ${version}:
main.js, loading.html, server/ (дашборд, API, розклади) — ідентичні.
Windows-специфіка (python.exe, vendor під cp311/win) сюди НЕ входить:
Mac-Python і Mac-вендор поставить скрипт збирання.

ПЕРШЕ встановлення / повна перезбірка .app:
  1) Розпакуйте ZIP (подвійний клік або: unzip SVITLO-DASHA-mac-v${version}.zip)
  2) cd SVITLO-DASHA-mac-v${version}
  3) ./scripts/build-mac.sh
     → dist/*.dmg і dist/*.zip (arm64 + x64). Застосунок не підписано
       нотарізацією, тому перший запуск: правий клік → «Відкрити»
       (або xattr -dr com.apple.quarantine "/Applications/SVITLO DASHA.app").

ОНОВЛЕННЯ вже встановленого застосунку (без перезбірки, як на ПК):
  ./scripts/apply-mac-update.sh
  (копіює main.js/loading.html і свіжий server/ у встановлений застосунок,
   перезапускає його, дані й БД користувача не чіпає)

Перевірка версії: MAC-UPDATE.json ("version": "${version}") має збігатися
з версією Windows-збірки. Дані застосунку на Mac живуть, як і на Windows,
окремо від коду: ~/Library/Application Support/svitlo-win/
`;
fs.writeFileSync(path.join(stageDir, 'README-MAC.txt'), readme);
copied.push('README-MAC.txt', 'MAC-UPDATE.json');

// --- ZIP -------------------------------------------------------------------------
function collectFiles(dir, base, out) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
    const abs = path.join(dir, e.name);
    const rel = path.join(base, e.name);
    if (e.isDirectory()) collectFiles(abs, rel, out);
    else if (e.isFile()) out.push({ absPath: abs, name: rel });
  }
  return out;
}
const entries = collectFiles(stageDir, stageName, []);
writeZip(entries, zipPath);
const zipSize = fs.statSync(zipPath).size;
console.log(`\nГотово: ${zipPath} (${(zipSize / 1024 / 1024).toFixed(1)} МБ, файлів ${entries.length})`);
console.log(`SHA256: ${sha256File(zipPath)}`);
console.log(`Версія Mac-пакета = версія ПК: ${version}`);
console.log('Далі на Mac: розпакувати ZIP → ./scripts/build-mac.sh (перше збирання) або ./scripts/apply-mac-update.sh (оновлення встановленого).');
if (!hasFlag('with-python')) {
  console.log('Порада: щоб Mac взагалі не ходив в інтернет, переекспортуйте з Python: npm run mac:export -- --with-python');
}
