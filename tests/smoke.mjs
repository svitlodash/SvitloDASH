// Smoke-тести репозиторію SVITLO DASHA (без зовнішніх залежностей).
// Запуск із кореня репозиторію: node tests/smoke.mjs
// Перевіряє: узгодженість версій, ключові маркери функцій дашборда/сервера/
// застосунків і відсутність секретів у трекованих файлах git.
import fs from 'node:fs';
import path from 'node:path';
import { execSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const results = [];
function check(name, ok, detail = '') {
  results.push({ name, ok: !!ok, detail });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? ' — ' + detail : ''}`);
}
const read = (rel) => {
  try { return fs.readFileSync(path.join(root, rel), 'utf8'); } catch { return ''; }
};

// --- Версії узгоджені між Windows і Swift ------------------------------------
const winPkg = JSON.parse(read('Windows 11/package.json') || '{}');
const plist = read('macOS-swift/MAC/Info.plist');
const plistShort = (plist.match(/CFBundleShortVersionString<\/key>\s*<string>([^<]+)<\/string>/) || [])[1] || '';
const swiftMain = read('macOS-swift/MAC/main.swift');
const swiftFallback = (swiftMain.match(/\?\? "(\d+\.\d+\.\d+)"/) || [])[1] || '';
check('версії Windows/Swift збігаються', winPkg.version && winPkg.version === plistShort && winPkg.version === swiftFallback,
  `windows=${winPkg.version} plist=${plistShort} swift=${swiftFallback}`);

// --- Дашборд: ключові функції --------------------------------------------------
const dash = read('update/static/dashboard.html');
for (const marker of ['id="updateBtn"', 'id="updChangelog"', 'id="clearHistoryBtn"', 'bestByKey', "kind:'history_cleared'", 'scheduleHistoryEntryRemoval']) {
  const shouldAbsent = marker === 'scheduleHistoryEntryRemoval';
  check(`дашборд ${shouldAbsent ? 'без' : 'містить'}: ${marker}`, shouldAbsent ? !dash.includes(marker) : dash.includes(marker));
}

// --- Сервер: readstate sync + tombstone ---------------------------------------
const readstate = read('update/app/readstate.py');
check('readstate: history_cleared у KINDS', /KINDS\s*=.*history_cleared/.test(readstate));
const serverMain = read('update/app/main.py');
check('сервер: маршрут /api/readstate', serverMain.includes('/api/readstate'));

// --- Windows-застосунок: оновлення без перевстановлення ------------------------
const mainJs = read('Windows 11/main.js');
for (const marker of ['fetchGithubJson', 'If-None-Match', 'Win32_Process', 'applyUpdateAndRestart', "spawn('tar'"]) {
  check(`main.js містить: ${marker}`, mainJs.includes(marker));
}

// --- Секрети не трекаються ------------------------------------------------------
// Патерни зібрано частинами, щоб цей файл сам себе не тригерив.
const secretRes = [
  new RegExp('gh' + 'p_' + '[A-Za-z0-9]{20,}'),
  new RegExp('[0-9]{8,10}:' + '[A-Za-z0-9_-]{30,}'),
  new RegExp('BEGIN ' + '(RSA |OPENSSH )?PRIVATE KEY'),
];
let tracked = [];
try { tracked = execSync('git ls-files', { cwd: root, encoding: 'utf8' }).split('\n').filter(Boolean); } catch {}
const textExt = /\.(py|js|mjs|html|json|md|sh|ps1|plist|swift|txt|css|yml|yaml)$/i;
const hits = [];
for (const rel of tracked) {
  if (rel === 'tests/smoke.mjs') continue;
  if (!textExt.test(rel)) continue;
  const abs = path.join(root, rel);
  let text = '';
  try {
    if (fs.statSync(abs).size > 512 * 1024) continue;
    text = fs.readFileSync(abs, 'utf8');
  } catch { continue; }
  if (secretRes.some((re) => re.test(text))) hits.push(rel);
}
check('секрети не трекаються в git', hits.length === 0, hits.slice(0, 5).join(', '));

// --- iOS-папки немає -------------------------------------------------------------
let topNames = [];
try { topNames = fs.readdirSync(root); } catch {}
check('папки iOS у корені немає', !topNames.some((n) => n.toLowerCase() === 'ios'), topNames.join(', '));

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} перевірок пройдено`);
process.exit(failed.length ? 1 : 0);
