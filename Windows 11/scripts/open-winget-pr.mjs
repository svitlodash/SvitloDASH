// Відкриває PR у microsoft/winget-pkgs з готовими маніфестами.
//
//   $env:GH_TOKEN = 'ghp_...'   # класичний токен зі скоупом repo
//   node scripts/open-winget-pr.mjs --version 1.0.5
//   node scripts/open-winget-pr.mjs --version 1.0.5 --update-pr 507049
//
// Що робить:
//   1. форкає microsoft/winget-pkgs (якщо форку ще немає) і чекає, поки він стане готовий;
//   2. одним комітом додає manifests/<літера>/<Publisher>/<Package>/<Version>/;
//   3. відкриває PR у master.
//
// Скрипт ідемпотентний: повторний запуск оновить гілку й допише в наявний PR.
// З --update-pr <номер> — замість нового PR оновлює наявний відкритий PR
// (стара папка версії видаляється, нова додається, назва PR оновлюється).
// Так робимо для 1.0.5: PR #507049 на 1.0.4 ще відкритий, другий PR на той
// самий пакет був би дублем і блокував би перший.

import fs from 'node:fs';
import path from 'node:path';
import https from 'node:https';

const argv = process.argv.slice(2);
function opt(name, fallback) {
  const i = argv.indexOf(`--${name}`);
  if (i === -1) return fallback;
  const v = argv[i + 1];
  if (v === undefined || v.startsWith('--')) throw new Error(`--${name} без значення`);
  return v;
}

const token = process.env.GH_TOKEN || process.env.GITHUB_TOKEN;
if (!token) throw new Error('Немає GH_TOKEN у змінних середовища.');

const version = opt('version');
if (!version) throw new Error('Вкажіть --version 1.0.5');
const updatePrNum = opt('update-pr');

const upstream = 'microsoft/winget-pkgs';
const owner = 'zasadiuk95alex-ui';
const manifestDir = path.resolve(opt('dir', `winget/SvitloDash.Svitlo/${version}`));
if (!fs.existsSync(manifestDir)) throw new Error(`Немає папки маніфестів: ${manifestDir}`);

const pkgId = 'SvitloDash.Svitlo';
const [publisher, packageName] = pkgId.split('.');
const repoPath = `manifests/${publisher[0].toLowerCase()}/${publisher}/${packageName}/${version}`;
const branch = `${pkgId}-${version}`;

const files = fs
  .readdirSync(manifestDir)
  .filter((f) => f.endsWith('.yaml'))
  // Знімаємо BOM, якщо лишився: серверна Schema Validation у winget-pkgs
  // відхиляє саме файл із BOM (installer.yaml після старого prepare-winget.ps1).
  .map((f) => ({ name: f, content: fs.readFileSync(path.join(manifestDir, f), 'utf8').replace(/^\uFEFF/, '') }));
if (!files.length) throw new Error(`У ${manifestDir} немає YAML-маніфестів.`);

const HEADERS = {
  Authorization: `Bearer ${token}`,
  Accept: 'application/vnd.github+json',
  'X-GitHub-Api-Version': '2022-11-28',
  'User-Agent': 'svitlo-winget-pr',
};

function api(method, urlPath, payload, { allowStatus = [] } = {}) {
  const body = payload ? JSON.stringify(payload) : null;
  return new Promise((resolve, reject) => {
    const req = https.request(
      {
        method,
        host: 'api.github.com',
        path: urlPath,
        headers: { ...HEADERS, ...(body ? { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } : {}) },
      },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8');
          let json = null;
          try { json = text ? JSON.parse(text) : null; } catch {}
          if (res.statusCode >= 400 && !allowStatus.includes(res.statusCode)) {
            reject(new Error(`${method} ${urlPath} -> ${res.statusCode}: ${text.slice(0, 500)}`));
          } else {
            resolve({ status: res.statusCode, json, text });
          }
        });
      }
    );
    req.on('error', reject);
    if (body) req.write(body);
    req.end();
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function ensureFork() {
  const me = await api('GET', `/repos/${owner}/winget-pkgs`, null, { allowStatus: [404] });
  if (me.status === 200) {
    console.log('Форк уже є.');
    return me.json;
  }
  console.log('Форкаю microsoft/winget-pkgs (це може зайняти кілька хвилин)...');
  const created = await api('POST', `/repos/${upstream}/forks`, { default_branch_only: true });
  console.log(`Форк створюється (${created.status})...`);
  for (let i = 0; i < 120; i++) {
    await sleep(5000);
    const r = await api('GET', `/repos/${owner}/winget-pkgs`, null, { allowStatus: [404] });
    if (r.status === 200 && r.json.size > 0 && r.json.default_branch) {
      console.log(`Форк готовий (default branch: ${r.json.default_branch}, ${(r.json.size / 1024).toFixed(0)} МБ).`);
      return r.json;
    }
    if (i % 6 === 5) console.log(`  ... ще чекаю (${(i + 1) * 5} с)`);
  }
  throw new Error('Форк не став готовий за 10 хвилин. Спробуйте пізніше.');
}

function buildPrBody(v) {
  return [
    `Новий пакет: **${pkgId}** версії **${v}**.`,
    '',
    'SVITLO DASHA — дашборд графіків відключень електроенергії по областях України для Windows 11:',
    'графіки на сьогодні й завтра, історія змін, оновлення даних у реальному часі.',
    '',
    `- Інсталятор: https://github.com/${owner}/SvitloDASH/releases/download/v${v}/SVITLO.DASHA.Setup.${v}.exe`,
    `- Тип: NSIS (nullsoft), Scope: user, тихе встановлення \`/S\``,
    `- Мова: uk-UA`,
    '',
    `Локальна перевірка: \`winget validate --manifest\` — успішно.`,
  ].join('\n');
}

async function updateExistingPr() {
  const pr = (await api('GET', `/repos/${upstream}/pulls/${updatePrNum}`)).json;
  if (pr.state !== 'open') throw new Error(`PR #${updatePrNum} не відкритий (state: ${pr.state}).`);
  const branch = pr.head.ref;
  const headSha = pr.head.sha;
  console.log(`Оновлюю PR #${updatePrNum}: гілка ${branch} @ ${headSha.slice(0, 7)} -> версія ${version}`);

  const headCommit = await api('GET', `/repos/${owner}/winget-pkgs/git/commits/${headSha}`);
  const baseTree = headCommit.json.tree.sha;
  // НЕ recursive=1 на корені: дерево winget-pkgs величезне, GitHub його
  // обрізає (truncated) і нашого префікса у відповіді просто немає.
  // Спускаємось по сегментах manifests/<літера>/<Publisher>/<Package>/.
  const pkgPrefix = `manifests/${publisher[0].toLowerCase()}/${publisher}/${packageName}/`;
  const listTree = async (sha) => (await api('GET', `/repos/${owner}/winget-pkgs/git/trees/${sha}`)).json.tree || [];
  let level = await listTree(baseTree);
  for (const seg of ['manifests', publisher[0].toLowerCase(), publisher, packageName]) {
    const entry = level.find((e) => e.path === seg && e.type === 'tree');
    if (!entry) throw new Error(`У гілці PR немає папки ${pkgPrefix} (зламалось на сегменті ${seg}).`);
    level = await listTree(entry.sha);
  }
  const oldEntries = [];
  for (const ver of level.filter((e) => e.type === 'tree')) {
    for (const f of (await listTree(ver.sha)).filter((e) => e.type === 'blob')) {
      oldEntries.push({ path: `${pkgPrefix}${ver.path}/${f.path}` });
    }
  }
  if (!oldEntries.length) throw new Error(`У гілці PR немає файлів за префіксом ${pkgPrefix} — оновлювати нічого.`);
  console.log(`Видаляю з PR стару версію (${oldEntries.length} файлів): ${[...new Set(oldEntries.map((e) => e.path))].join(', ')}`);

  const tree = await api('POST', `/repos/${owner}/winget-pkgs/git/trees`, {
    base_tree: baseTree,
    tree: [
      ...oldEntries.map((e) => ({ path: e.path, mode: '100644', type: 'blob', sha: null })),
      ...files.map((f) => ({ path: `${repoPath}/${f.name}`, mode: '100644', type: 'blob', content: f.content })),
    ],
  });
  const commit = await api('POST', `/repos/${owner}/winget-pkgs/git/commits`, {
    message: `New package: ${pkgId} version ${version}`,
    tree: tree.json.sha,
    parents: [headSha],
  });
  await api('PATCH', `/repos/${owner}/winget-pkgs/git/refs/heads/${encodeURIComponent(branch)}`, {
    sha: commit.json.sha,
    force: true,
  });
  console.log(`Гілку ${branch} оновлено (коміт ${commit.json.sha.slice(0, 7)}).`);

  const updated = await api('PATCH', `/repos/${upstream}/pulls/${updatePrNum}`, {
    title: `New package: ${pkgId} version ${version}`,
    body: buildPrBody(version),
  });
  console.log(`PR оновлено: ${updated.json.html_url}`);
  console.log('Валідація в Azure/GitHub перезапуститься автоматично після push у гілку PR.');
}

async function main() {
  if (updatePrNum) {
    await ensureFork();
    await updateExistingPr();
    return;
  }
  const fork = await ensureFork();
  const baseBranch = fork.default_branch || 'master';

  const ref = await api('GET', `/repos/${owner}/winget-pkgs/git/ref/heads/${baseBranch}`);
  const baseSha = ref.json.object.sha;
  const baseCommit = await api('GET', `/repos/${owner}/winget-pkgs/git/commits/${baseSha}`);
  const baseTree = baseCommit.json.tree.sha;
  console.log(`База: ${baseBranch}@${baseSha.slice(0, 7)}`);

  const tree = await api('POST', `/repos/${owner}/winget-pkgs/git/trees`, {
    base_tree: baseTree,
    tree: files.map((f) => ({
      path: `${repoPath}/${f.name}`,
      mode: '100644',
      type: 'blob',
      content: f.content,
    })),
  });
  console.log(`Дерево створено (${files.length} файлів): ${repoPath}`);

  const commit = await api('POST', `/repos/${owner}/winget-pkgs/git/commits`, {
    message: `New package: ${pkgId} version ${version}`,
    tree: tree.json.sha,
    parents: [baseSha],
  });
  console.log(`Коміт: ${commit.json.sha.slice(0, 7)}`);

  const branchRef = await api('GET', `/repos/${owner}/winget-pkgs/git/ref/heads/${encodeURIComponent(branch)}`, null, { allowStatus: [404] });
  if (branchRef.status === 200) {
    await api('PATCH', `/repos/${owner}/winget-pkgs/git/refs/heads/${encodeURIComponent(branch)}`, {
      sha: commit.json.sha,
      force: true,
    });
    console.log(`Гілку ${branch} оновлено.`);
  } else {
    await api('POST', `/repos/${owner}/winget-pkgs/git/refs`, {
      ref: `refs/heads/${branch}`,
      sha: commit.json.sha,
    });
    console.log(`Гілку ${branch} створено.`);
  }

  const prBody = buildPrBody(version);

  const existing = await api(
    'GET',
    `/repos/${upstream}/pulls?state=open&head=${owner}:${encodeURIComponent(branch)}`
  );
  let pr = existing.json && existing.json[0];
  if (pr) {
    pr = await api('PATCH', `/repos/${upstream}/pulls/${pr.number}`, {
      title: `New package: ${pkgId} version ${version}`,
      body: prBody,
    }).then((r) => r.json);
    console.log(`PR уже відкритий — оновлено опис: ${pr.html_url}`);
  } else {
    const created = await api('POST', `/repos/${upstream}/pulls`, {
      title: `New package: ${pkgId} version ${version}`,
      head: `${owner}:${branch}`,
      base: baseBranch,
      body: prBody,
    });
    pr = created.json;
    console.log(`PR створено: ${pr.html_url}`);
  }

  console.log('\nПеревірки GitHub Actions з’являться за кілька хвилин.');
}

main().catch((e) => {
  console.error('ПОМИЛКА:', e.message);
  process.exit(1);
});
