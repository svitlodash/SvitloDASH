// Один вхід для всього релізного ланцюжка версії з package.json:
//
//   npm run dist                                  # зібрати інсталятор
//   $env:GH_TOKEN = 'ghp_...'                     # токен зі скоупом repo
//   npm run release -- --update-pr 507049         # GitHub release + winget PR
//
// Що робить:
//   1. scripts/prepare-winget.ps1 — SHA256/URL/версія в маніфести 1.0.5 + winget validate;
//   2. scripts/publish-release.mjs — реліз v<версія> на GitHub із інсталятором;
//   3. scripts/open-winget-pr.mjs — PR у microsoft/winget-pkgs (оновлює наявний, якщо задано --update-pr).
//
// Без --update-pr відкриється НОВИЙ PR; для 1.0.5 треба саме --update-pr 507049,
// бо PR на 1.0.4 досі відкритий. Після мержу PR пакет з'являється в джерелі
// winget — і оновлення приходять через UniGetUI та `winget upgrade`.
//
// Опції: --dry-run (тільки показати команди), --skip-publish, --skip-winget.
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
const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
const version = opt('version') || pkg.version;
const installer = path.join(root, 'dist', `SVITLO DASHA Setup ${version}.exe`);
const notes = path.join(root, 'winget', `release-notes-${version}.md`);
const dryRun = hasFlag('dry-run');
const updatePr = opt('update-pr');

if (!fs.existsSync(installer)) throw new Error(`Немає інсталятора: ${installer}\nСпочатку: npm run dist`);
if (!fs.existsSync(notes)) throw new Error(`Немає release notes: ${notes}`);
if (!dryRun && !hasFlag('skip-publish') && !(process.env.GH_TOKEN || process.env.GITHUB_TOKEN)) {
  throw new Error("Немає GH_TOKEN. Задайте: $env:GH_TOKEN = 'ghp_...' (скоуп repo), потім повторіть.");
}

const steps = [
  {
    name: 'prepare-winget (SHA256/URL у маніфести + winget validate)',
    cmd: 'powershell',
    args: ['-ExecutionPolicy', 'Bypass', '-File', path.join(root, 'scripts', 'prepare-winget.ps1'), '-Version', version],
  },
];
if (!hasFlag('skip-publish')) {
  steps.push({
    name: `GitHub release v${version}`,
    cmd: process.execPath,
    args: [
      path.join(root, 'scripts', 'publish-release.mjs'),
      '--tag', `v${version}`,
      '--title', `SVITLO DASHA ${version}`,
      '--notes', notes,
      '--asset', installer,
      '--repo', 'zasadiuk95alex-ui/SvitloDASH',
    ],
  });
}
if (!hasFlag('skip-winget')) {
  const args = [path.join(root, 'scripts', 'open-winget-pr.mjs'), '--version', version];
  if (updatePr) args.push('--update-pr', updatePr);
  steps.push({ name: updatePr ? `Оновити winget PR #${updatePr} до ${version}` : `Відкрити winget PR (версія ${version})`, cmd: process.execPath, args });
}

console.log(`Реліз ${version}: ${installer}`);
for (const s of steps) {
  console.log(`\n=== ${s.name} ===`);
  console.log(`> ${s.cmd} ${s.args.join(' ')}`);
  if (dryRun) continue;
  const r = spawnSync(s.cmd, s.args, { stdio: 'inherit', cwd: root });
  if (r.error) throw r.error;
  if (r.status !== 0) throw new Error(`Крок «${s.name}» завершився з кодом ${r.status}.`);
}
console.log(dryRun ? '\nDry-run: нічого не виконано.' : '\nГотово. Далі: дочекатись merge PR у winget-pkgs — тоді оновлення підуть через UniGetUI/winget.');
