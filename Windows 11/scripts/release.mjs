// Один вхід для публікації релізу версії з package.json:
//
//   npm run dist                                  # зібрати інсталятор
//   $env:GH_TOKEN = 'ghp_...'                     # токен зі скоупом repo
//   npm run release                               # GitHub release v<версія>
//
// Нотатки до релізу: docs\release-notes-<версія>.md.
//
// Опції: --dry-run (тільки показати команди), --skip-publish.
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
const notes = path.join(root, 'docs', `release-notes-${version}.md`);
const dryRun = hasFlag('dry-run');

if (!fs.existsSync(installer)) throw new Error(`Немає інсталятора: ${installer}\nСпочатку: npm run dist`);
if (!fs.existsSync(notes)) throw new Error(`Немає release notes: ${notes}`);
if (!dryRun && !hasFlag('skip-publish') && !(process.env.GH_TOKEN || process.env.GITHUB_TOKEN)) {
  throw new Error("Немає GH_TOKEN. Задайте: $env:GH_TOKEN = 'ghp_...' (скоуп repo), потім повторіть.");
}

const steps = [];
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

console.log(`Реліз ${version}: ${installer}`);
for (const s of steps) {
  console.log(`\n=== ${s.name} ===`);
  console.log(`> ${s.cmd} ${s.args.join(' ')}`);
  if (dryRun) continue;
  const r = spawnSync(s.cmd, s.args, { stdio: 'inherit', cwd: root });
  if (r.error) throw r.error;
  if (r.status !== 0) throw new Error(`Крок «${s.name}» завершився з кодом ${r.status}.`);
}
console.log(dryRun ? '\nDry-run: нічого не виконано.' : '\nГотово.');
