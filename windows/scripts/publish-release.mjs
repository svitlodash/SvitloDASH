// Публікація релізу на GitHub разом з інсталятором.
//
//   $env:GH_TOKEN = 'ghp_...'
//   node scripts/publish-release.mjs --tag v1.0.5 --title "Svitlo 2.3 1.0.5" \
//        --notes winget\release-notes-1.0.5.md \
//        --asset "dist\Svitlo 2.3 Setup 1.0.5.exe" \
//
// Простіше: npm run release -- --update-pr 507049  (scripts/release.mjs
// сам підставить версію з package.json і викличе цей скрипт).
//        --repo zasadiuk95alex-ui/SvitloDASH
//
// Скрипт ідемпотентний: якщо реліз із таким тегом уже є — використовує його,
// а старий однойменний asset видаляє перед завантаженням нового.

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

const repo = opt('repo', 'zasadiuk95alex-ui/SvitloDASH');
const tag = opt('tag');
const title = opt('title', tag);
const notesFile = opt('notes');
const assetPath = opt('asset');
if (!tag) throw new Error('Вкажіть --tag vX.Y.Z');
if (!assetPath) throw new Error('Вкажіть --asset шлях-до-інсталятора');

const assetFile = path.resolve(assetPath);
if (!fs.existsSync(assetFile)) throw new Error(`Немає файлу: ${assetFile}`);
// GitHub однаково замінює пробіли на крапки в імені asset, тож робимо це
// самі — щоб URL у маніфесті winget збігався з реальним без сюрпризів.
const assetName = path.basename(assetFile).replace(/\s+/g, '.');
const assetSize = fs.statSync(assetFile).size;
const notes = notesFile ? fs.readFileSync(path.resolve(notesFile), 'utf8') : '';

const COMMON_HEADERS = {
  Authorization: `Bearer ${token}`,
  Accept: 'application/vnd.github+json',
  'X-GitHub-Api-Version': '2022-11-28',
  'User-Agent': 'svitlo-release-script',
};

function request(method, host, urlPath, { headers = {}, body = null } = {}) {
  return new Promise((resolve, reject) => {
    const req = https.request({ method, host, path: urlPath, headers: { ...COMMON_HEADERS, ...headers } }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8');
        let json = null;
        try { json = text ? JSON.parse(text) : null; } catch {}
        resolve({ status: res.statusCode, headers: res.headers, json, text });
      });
    });
    req.on('error', reject);
    if (body) req.write(body);
    req.end();
  });
}

async function apiJson(method, urlPath, payload) {
  const body = payload ? JSON.stringify(payload) : null;
  const r = await request(method, 'api.github.com', urlPath, {
    headers: body ? { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } : {},
    body,
  });
  if (r.status >= 400) throw new Error(`${method} ${urlPath} -> ${r.status}: ${r.text.slice(0, 400)}`);
  return r.json;
}

async function main() {
  console.log(`Репозиторій: ${repo}`);
  console.log(`Тег:         ${tag}`);

  let release = null;
  const existing = await request('GET', 'api.github.com', `/repos/${repo}/releases/tags/${encodeURIComponent(tag)}`);
  if (existing.status === 200) {
    release = existing.json;
    console.log(`Реліз уже існує (id ${release.id}) — оновлюю назву й опис.`);
    release = await apiJson('PATCH', `/repos/${repo}/releases/${release.id}`, { name: title, body: notes });
  } else if (existing.status === 404) {
    release = await apiJson('POST', `/repos/${repo}/releases`, {
      tag_name: tag,
      name: title,
      body: notes,
      draft: false,
      prerelease: false,
    });
    console.log(`Створено реліз (id ${release.id}).`);
  } else {
    throw new Error(`GET releases/tags/${tag} -> ${existing.status}: ${existing.text.slice(0, 400)}`);
  }

  const assets = await apiJson('GET', `/repos/${repo}/releases/${release.id}/assets`);
  for (const a of assets.filter((x) => x.name === assetName)) {
    await apiJson('DELETE', `/repos/${repo}/releases/assets/${a.id}`);
    console.log(`Видалено старий asset ${a.name} (id ${a.id}).`);
  }

  const uploadPath = `/repos/${repo}/releases/${release.id}/assets?name=${encodeURIComponent(assetName)}`;
  console.log(`Завантажую ${assetName} (${(assetSize / 1024 / 1024).toFixed(1)} МБ)...`);

  const asset = await new Promise((resolve, reject) => {
    const req = https.request(
      {
        method: 'POST',
        host: 'uploads.github.com',
        path: uploadPath,
        headers: {
          ...COMMON_HEADERS,
          'Content-Type': 'application/octet-stream',
          'Content-Length': assetSize,
        },
      },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8');
          if (res.statusCode >= 400) return reject(new Error(`upload -> ${res.statusCode}: ${text.slice(0, 400)}`));
          resolve(JSON.parse(text));
        });
      }
    );
    req.on('error', reject);
    const stream = fs.createReadStream(assetFile);
    stream.on('error', reject);
    stream.pipe(req);
  });

  console.log(`OK: ${asset.state}, ${asset.size} байт`);
  console.log(`URL: ${asset.browser_download_url}`);
  if (asset.digest) console.log(`Digest: ${asset.digest}`);

  const head = await new Promise((resolve, reject) => {
    const follow = (url, hops) => {
      const u = new URL(url);
      https.request({ method: 'HEAD', host: u.host, path: u.pathname + u.search, headers: { 'User-Agent': 'svitlo-release-script' } }, (res) => {
        if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location && hops > 0) {
          res.resume();
          return follow(new URL(res.headers.location, url).toString(), hops - 1);
        }
        res.resume();
        resolve({ status: res.statusCode, length: res.headers['content-length'] });
      }).on('error', reject).end();
    };
    follow(asset.browser_download_url, 5);
  });

  console.log(`Перевірка без авторизації: HTTP ${head.status}, content-length ${head.length}`);
  if (head.status !== 200) throw new Error('Публічне посилання не віддає файл.');
  console.log(`\nГотово. Реліз: ${release.html_url}`);
  console.log('Тепер оновіть SHA256 у маніфесті, якщо файл перезібрано: npm run winget:prepare');
}

main().catch((e) => {
  console.error('ПОМИЛКА:', e.message);
  process.exit(1);
});
