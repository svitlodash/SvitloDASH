// Один запуск із Windows: bump версії -> збірка -> git commit/push/tag ->
// реліз на GitHub. Після цього встановлені застосунки самі побачать нову
// версію (перевірка GitHub у main.js при старті та кожні 4 год).
//
//   $env:GH_TOKEN = 'ghp_...'                     # токен зі скоупом repo
//   npm run release:all -- --bump patch           # підняти патч і опублікувати все
//   npm run release:all                           # опублікувати версію з package.json
//   npm run release:all -- --bump minor --skip-publish
//
// Що робить по кроках:
//   0. Перевірки ДО дорогих кроків: токен, docs\release-notes-<версія>.md,
//      чисте дерево git (крім самого цього notes-файлу) і гілка
//      (інакше — помилка одразу, без збірки).
//   1. Bump (--bump patch|minor|major або --version X.Y.Z): package.json +
//      package-lock.json + fallback-версія в main.js.
//   2. Збірка інсталятора (npm run dist), якщо не задано --skip-build.
//   3. Git (якщо це репозиторій і не задано --skip-git): комітить ТІЛЬКИ файли
//      цього релізу (package.json, package-lock.json, main.js, docs\),
//      пушить гілку й тег v<версія> в origin.
//   4. scripts/publish-release.mjs — GitHub-реліз v<версія> з інсталятором.
//
// Опції: --bump patch|minor|major, --version X.Y.Z, --skip-build, --skip-git, --with-mac (Electron-пакет macOS, вимкнено за замовчуванням),
//        --skip-publish, --dry-run.
//
// --dry-run нічого не пише й не виконує мутаційних команд — лише показує план.
// Повторний запуск безпечний: уже створені тег/реліз/маніфести не дублюються.
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const argv = process.argv.slice(2);
const hasFlag = (n) => argv.includes(`--${n}`);
function opt(name) {
  const i = argv.indexOf(`--${name}`);
  if (i === -1) return undefined;
  const v = argv[i + 1];
  if (v === undefined || v.startsWith('--')) throw new Error(`--${name} без значення`);
  return v;
}

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const dryRun = hasFlag('dry-run');
const skipBuild = hasFlag('skip-build');
const skipGit = hasFlag('skip-git');
const skipPublish = hasFlag('skip-publish');
const skipMac = !hasFlag('with-mac'); // Electron-пакет macOS прибрано: для Mac лишається нативний Swift (macOS-swift/)
const SEMVER_RE = /^\d+\.\d+\.\d+$/;

function parseVer(v) { return String(v).split('.').map((n) => parseInt(n, 10) || 0); }
function cmpVer(a, b) {
  const pa = parseVer(a), pb = parseVer(b);
  for (let i = 0; i < 3; i++) { if ((pa[i] || 0) !== (pb[i] || 0)) return (pa[i] || 0) - (pb[i] || 0); }
  return 0;
}
function bumpVer(v, level) {
  const [maj, min, pat] = parseVer(v);
  if (level === 'major') return `${maj + 1}.0.0`;
  if (level === 'minor') return `${maj}.${min + 1}.0`;
  return `${maj}.${min}.${pat + 1}`; // patch
}

const pkgPath = path.join(root, 'package.json');
const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf8'));
const current = pkg.version;
if (!SEMVER_RE.test(current)) throw new Error(`Дивна версія в package.json: ${current}`);

const versionOpt = opt('version');
const bumpOpt = opt('bump');
if (versionOpt && bumpOpt) throw new Error('--version і --bump разом не можна: оберіть одне.');
let target = current;
if (versionOpt) {
  if (!SEMVER_RE.test(versionOpt)) throw new Error(`--version має бути X.Y.Z, отримано: ${versionOpt}`);
  target = versionOpt;
} else if (bumpOpt) {
  target = SEMVER_RE.test(bumpOpt) ? bumpOpt : bumpVer(current, bumpOpt);
  if (!SEMVER_RE.test(target)) throw new Error(`--bump: очікується patch|minor|major або X.Y.Z, отримано: ${bumpOpt}`);
}
const bumped = target !== current;
if (bumped && cmpVer(target, current) < 0) throw new Error(`Цільова версія ${target} менша за поточну ${current} — релізи назад не публікуємо.`);

const installer = path.join(root, 'dist', `SVITLO DASHA Setup ${target}.exe`);
const notes = path.join(root, 'docs', `release-notes-${target}.md`);

// --- Виконання команд ---------------------------------------------------------
function fmtCmd(cmd, args) { return [cmd, ...args].join(' '); }
function run(label, cmd, args, opts = {}) {
  if (!opts.capture) {
    console.log(`\n=== ${label} ===`);
    console.log(`> ${fmtCmd(cmd, args)}`);
  }
  if (dryRun && !opts.capture) { console.log('(dry-run — не виконую)'); return { status: 0, stdout: '' }; }
  const r = spawnSync(cmd, args, { stdio: opts.capture ? 'pipe' : 'inherit', cwd: opts.cwd || root, encoding: 'utf8', shell: !!opts.shell });
  if (r.error) throw r.error;
  if (opts.capture) return r;
  if (r.status !== 0) throw new Error(`Крок «${label}» завершився з кодом ${r.status}.`);
  return r;
}
const git = (args, opts) => run('git', 'git', args, opts);

// --- 0. Перевірки наперед -------------------------------------------------------
const needToken = !skipPublish;
if (needToken && !dryRun && !(process.env.GH_TOKEN || process.env.GITHUB_TOKEN)) {
  throw new Error("Немає GH_TOKEN. Задайте: $env:GH_TOKEN = 'ghp_...' (скоуп repo), потім повторіть.");
}
if (!fs.existsSync(notes)) {
  const msg = `Немає release notes: ${notes}\nСтворіть файл (можна скопіювати попередній docs\\release-notes-*.md і замінити текст/версії) і повторіть запуск.`;
  if (dryRun) console.log(`\nУВАГА (dry-run): ${msg}`);
  else throw new Error(msg);
}

// Git: репозиторій? чисте дерево? гілка? — лише читання, безпечно і в dry-run.
let gitRoot = null, gitBranch = null;
{
  const probe = git(['rev-parse', '--show-toplevel'], { capture: true });
  if (probe.status === 0) gitRoot = (probe.stdout || '').trim() || null;
}
const useGit = !skipGit && !!gitRoot;
if (skipGit) console.log('\nGit-кроки пропущено (--skip-git).');
else if (!gitRoot) console.log('\nУВАГА: це не git-репозиторій — git commit/push/tag буде пропущено. Запустіть із клону SvitloDASH, щоб тег і коміти пішли в GitHub.');
if (useGit) {
  // Шляхи в porcelain — від кореня репозиторію (проєкт може жити в підпапці
  // windows/ клону, тож рахуємо префікс), інакше notes-виняток не спрацює.
  const st = git(['-c', 'status.relativePaths=false', 'status', '--porcelain'], { capture: true, cwd: gitRoot });
  // Свіжий release-notes саме цієї версії — очікувана частина підготовки релізу:
  // його закомітить крок git нижче, тож дерево через нього не блокуємо.
  const prefix = path.relative(gitRoot, root).replace(/\\/g, '/');
  const notesRel = `${prefix ? `${prefix}/` : ''}docs/release-notes-${target}.md`;
  const dirty = ((st.stdout || '').trim().split('\n').filter(Boolean))
    .filter((l) => l.slice(3).trim().replace(/^"(.*)"$/, '$1').replace(/\\/g, '/') !== notesRel);
  if (dirty.length && !dryRun) {
    throw new Error(`Робоче дерево git не чисте (${dirty.length} змін). Закомітьте або сховайте їх (git stash), або запустіть із --skip-git.\n${dirty.slice(0, 10).join('\n')}`);
  }
  const br = git(['rev-parse', '--abbrev-ref', 'HEAD'], { capture: true });
  gitBranch = ((br.stdout || '').trim());
  if (!gitBranch || gitBranch === 'HEAD') {
    if (!dryRun) throw new Error('Зараз detached HEAD — немає гілки для push. Перейдіть на гілку або запустіть із --skip-git.');
    gitBranch = '<гілка>';
  }
  const remote = git(['remote', 'get-url', 'origin'], { capture: true });
  if (remote.status !== 0 && !dryRun) throw new Error('Немає remote "origin" — git push неможливий. Додайте origin або запустіть із --skip-git.');
}

console.log(`Реліз ${target}${bumped ? ` (bump із ${current})` : ''}: ${installer}`);

// --- 1. Bump версії -------------------------------------------------------------
if (bumped) {
  console.log(dryRun ? `\n(dry-run) Підняв би версію ${current} -> ${target} у package.json, package-lock.json, main.js (fallback).`
    : `\nПіднімаю версію ${current} -> ${target}...`);
  if (!dryRun) {
    const writeJson = (p, obj) => fs.writeFileSync(p, JSON.stringify(obj, null, 2) + '\n');
    pkg.version = target;
    writeJson(pkgPath, pkg);
    const lockPath = path.join(root, 'package-lock.json');
    if (fs.existsSync(lockPath)) {
      const lock = JSON.parse(fs.readFileSync(lockPath, 'utf8'));
      lock.version = target;
      if (lock.packages && lock.packages['']) lock.packages[''].version = target;
      writeJson(lockPath, lock);
    }
    const mainPath = path.join(root, 'main.js');
    const mainSrc = fs.readFileSync(mainPath, 'utf8');
    const mainNext = mainSrc.replace(/return '\d+\.\d+\.\d+';(\s*\/\/ fallback[^\n]*)/, `return '${target}';$1`);
    if (mainNext !== mainSrc) fs.writeFileSync(mainPath, mainNext);
    else console.log('УВАГА: fallback-версію в main.js не знайдено/не оновлено — перевірте вручну.');
    // Штамп версії в дашборді: сервер читає його для бейджа (Mac без нової
    // DMG інакше показує версію старого бандла з git-маркера).
    const dashPath = path.join(root, '..', 'update', 'static', 'dashboard.html');
    try {
      const dashSrc = fs.readFileSync(dashPath, 'utf8');
      const dashNext = dashSrc.replace(/app-version: \d+\.\d+\.\d+/, `app-version: ${target}`);
      if (dashNext !== dashSrc) fs.writeFileSync(dashPath, dashNext);
    } catch {}
  }
}

// --- 2. Збірка -------------------------------------------------------------------
if (skipBuild) {
  console.log('\nЗбірку пропущено (--skip-build).');
  if (!fs.existsSync(installer) && !dryRun) throw new Error(`Немає інсталятора: ${installer}\nСпочатку: npm run dist (або запустіть без --skip-build).`);
} else {
  const npmCmd = process.platform === 'win32' ? 'npm.cmd' : 'npm';
  run('Збірка інсталятора (npm run dist)', npmCmd, ['run', 'dist'], { shell: process.platform === 'win32' });
  if (!fs.existsSync(installer) && !dryRun) throw new Error(`Після збірки немає інсталятора: ${installer}`);
}

// --- 2b. Mac-пакет: експорт + синхронізація папки macOS/ ------------------------
// Windows-реліз одночасно оновлює Mac: експортуємо пакет тієї самої версії
// (scripts/export-mac-update.mjs), кладемо його в репозиторій як macOS/
// і далі в кроці публікації заливаємо zip‑пакет другим asset'ом у той самий реліз.
const macStageDir = path.join(root, 'dist-mac', `SVITLO-DASHA-mac-v${target}`);
const macZip = path.join(root, 'dist-mac', `SVITLO-DASHA-mac-v${target}.zip`);
const macRepoDir = path.join(gitRoot || path.dirname(root), 'macOS');
if (skipMac) {
  console.log('\nMac-пакет пропущено (Electron-версію macOS прибрано; для Mac — macOS-swift/).');
} else {
  run(`Експорт Mac-пакета (v${target})`, process.execPath, [
    path.join(root, 'scripts', 'export-mac-update.mjs'),
    '--version', target,
  ]);
  if (!dryRun) {
    if (!fs.existsSync(macStageDir)) throw new Error(`Немає згенерованого Mac-пакета: ${macStageDir}`);
    if (fs.existsSync(macRepoDir)) {
      for (const name of fs.readdirSync(macRepoDir)) {
        if (name === 'README.md') continue; // локальний гід папки не затираємо
        fs.rmSync(path.join(macRepoDir, name), { recursive: true, force: true });
      }
    }
    const copyTreeSync = (src, dst) => {
      fs.mkdirSync(dst, { recursive: true });
      for (const e of fs.readdirSync(src, { withFileTypes: true })) {
        const s = path.join(src, e.name), d = path.join(dst, e.name);
        if (e.isDirectory()) copyTreeSync(s, d);
        else if (e.isFile()) fs.copyFileSync(s, d);
      }
    };
    copyTreeSync(macStageDir, macRepoDir);
    console.log(`\nmacOS/ синхронізовано з Mac-пакетом v${target}.`);
  } else {
    console.log(`\n(dry-run) Експорт Mac-пакета та синхронізація ${macRepoDir} — не виконую.`);
  }
}

// --- 3. Git: commit + push + tag --------------------------------------------------
if (useGit) {
  const tag = `v${target}`;
  const addPaths = ['package.json', 'package-lock.json', 'main.js', 'docs', path.join('..', 'update', 'static', 'dashboard.html')]
    .filter((p) => fs.existsSync(path.join(root, p)));
  run('git add (лише файли релізу)', 'git', ['add', '--', ...addPaths]);
  if (!skipMac && fs.existsSync(path.join(gitRoot, 'macOS'))) {
    run('git add macOS/', 'git', ['add', '--', 'macOS'], { cwd: gitRoot });
  }
  const staged = git(['diff', '--cached', '--quiet'], { capture: true });
  if (dryRun) {
    console.log(`\n(dry-run) git commit -m "release: ${tag}", далі push гілки ${gitBranch} і тегу ${tag}.`);
  } else if (staged.status === 1) {
    run('git commit', 'git', ['commit', '-m', `release: ${tag}`]);
  } else {
    console.log('\nДля коміту змін немає (усе вже закомічено) — пропускаю commit.');
  }
  if (!dryRun) {
    run(`git push origin ${gitBranch}`, 'git', ['push', 'origin', gitBranch]);
    const localTag = git(['rev-parse', '-q', '--verify', `refs/tags/${tag}`], { capture: true });
    const remoteTag = git(['ls-remote', '--tags', 'origin', tag], { capture: true });
    if (localTag.status === 0 || ((remoteTag.stdout || '').trim())) {
      console.log(`\nТег ${tag} уже існує — не створюю повторно.`);
    } else {
      run(`git tag ${tag}`, 'git', ['tag', tag]);
      run(`git push origin ${tag}`, 'git', ['push', 'origin', tag]);
    }
  } else {
    console.log(`(dry-run) git push origin ${gitBranch}; git tag ${tag}; git push origin ${tag} — не виконую.`);
  }
}

// --- 4. Реліз на GitHub ------------------------------------------------------------
if (skipPublish) {
  console.log('\nПублікацію на GitHub пропущено (--skip-publish).');
} else {
  run(`GitHub release v${target}`, process.execPath, [
    path.join(root, 'scripts', 'publish-release.mjs'),
    '--tag', `v${target}`,
    '--title', `SVITLO DASHA ${target}`,
    '--notes', notes,
    '--asset', installer,
    '--repo', 'zasadiuk95alex-ui/SvitloDASH',
  ]);
  if (!skipMac) {
    run(`GitHub release v${target}: Mac-пакет`, process.execPath, [
      path.join(root, 'scripts', 'publish-release.mjs'),
      '--tag', `v${target}`,
      '--title', `SVITLO DASHA ${target}`,
      '--notes', notes,
      '--asset', macZip,
      '--repo', 'zasadiuk95alex-ui/SvitloDASH',
    ]);
  }
}

if (dryRun) {
  console.log('\nDry-run: нічого не виконано і не записано.');
} else if (skipPublish) {
  console.log(`\nГотово локально для ${target}: збірка/маніфести${useGit ? ' і git (коміт, push, тег)' : ''} зроблено, але GitHub-реліз НЕ опубліковано (--skip-publish). Щоб викласти: повторіть без --skip-publish із GH_TOKEN.`);
} else {
  console.log(`\nГотово. Версія ${target} опублікована: https://github.com/zasadiuk95alex-ui/SvitloDASH/releases/tag/v${target}\nВстановлені Windows-застосунки побачать оновлення при наступній перевірці GitHub (через ~1 хвилину після старту або за таймером кожні 4 год) і запропонують встановити його в дашборді/треї.`);
}
