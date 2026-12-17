import { existsSync } from 'node:fs';
// Local schedule watcher. Checks the sources on its own, turns their data into
// our JSON and shows it on http://localhost:5680 with a "Copy JSON" button.
// The JSON is pasted into the admin by hand, or, for regions where
// "Автопублікація" is on, published by the program itself (see autoPublish).
//
// Start: node watcher/server.mjs   (or double-click watcher/Запустити.command)

import { createServer } from 'node:http';
import { readFile, writeFile } from 'node:fs/promises';
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { REGIONS, fetchRegion, buildJson, kyivHour, kyivDays, aboutSource, sourcePauses, restorePauses, readTimes, restoreReadTimes, restingUntil } from './sources.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
// Our queue lists: next to the program in a packed copy, else the backend's data folder.
const TEMPLATES = existsSync(path.join(HERE, 'regions')) ? path.join(HERE, 'regions') : path.join(HERE, '..', 'data', 'v1', 'regions');
const STATE_FILE = path.join(HERE, 'state.json');
const PORT = Number(process.env.PORT || 5680);

// Key for the admin (a Cloudflare Access service token, one per person).
// It lives in this Mac's Keychain (service "svitlo-watcher"), put there by
// "Ключ для автопублікації.command", so a copied folder carries no key.
// watcher/robot.env (ADMIN_URL, CF_ACCESS_CLIENT_ID, CF_ACCESS_CLIENT_SECRET)
// still works if it is there. Without a key auto-publishing is off.
const ROBOT = { ADMIN_URL: 'https://admin.svitloapp.com' };
const keychain = (account) => new Promise((resolve) => execFile('security', ['find-generic-password', '-s', process.env.KEYCHAIN_SERVICE || 'svitlo-watcher', '-a', account, '-w'], (e, out) => resolve(e ? '' : String(out).trim())));
ROBOT.CF_ACCESS_CLIENT_ID = await keychain('client-id');
ROBOT.CF_ACCESS_CLIENT_SECRET = await keychain('client-secret');
ROBOT.from = ROBOT.CF_ACCESS_CLIENT_SECRET ? 'keychain' : '';
try {
  for (const line of (await readFile(path.join(HERE, 'robot.env'), 'utf8')).split('\n')) {
    const m = line.match(/^\s*([A-Z_]+)\s*=\s*(.*?)\s*$/);
    if (m && m[2] && !(ROBOT.from && m[1].startsWith('CF_'))) { ROBOT[m[1]] = m[2]; if (m[1] === 'CF_ACCESS_CLIENT_SECRET') ROBOT.from = 'file'; }
  }
} catch {}
for (const k of ['ADMIN_URL', 'CF_ACCESS_CLIENT_ID', 'CF_ACCESS_CLIENT_SECRET']) if (process.env[k]) ROBOT[k] = process.env[k];
const robotReady = () => Boolean(ROBOT.CF_ACCESS_CLIENT_ID && ROBOT.CF_ACCESS_CLIENT_SECRET);
// Every region may publish itself, GitHub ones too (our own decision).
const official = (region) => region.sources[0].kind !== 'gh';
const RETRY = 15 * 60e3;

// How often to look:
// - in the day (06:00–24:00): every minute;
// - at night (00:00–06:00): every 5 minutes.
function intervalFor() {
  return kyivHour() < 6 ? 5 * 60e3 : 60e3;
}
// After a refusal (403/429) the source is left alone for an hour.
const BACKOFF = 60 * 60e3;

const state = { regions: {}, events: [], autoOn: {}, forceSource: {} };
try {
  Object.assign(state, JSON.parse(await readFile(STATE_FILE, 'utf8')));
} catch {}
for (const r of REGIONS) state.regions[r.key] ??= {};
state.autoOn ??= {};
state.forceSource ??= {};
state.check ??= {};
restorePauses(state.pauses);
restoreReadTimes(state.readTimes);
// The source picked by hand in the info panel, or the usual order (main, then fallback).
function effective(region) {
  const label = state.forceSource[region.key];
  const only = label && region.sources.filter((x) => x.label === label);
  return only?.length ? { ...region, sources: only } : region;
}

const save = () => (state.pauses = sourcePauses(), state.readTimes = readTimes(), writeFile(STATE_FILE, JSON.stringify(state, null, 1)).catch(() => {}));

function notify(text) {
  execFile('osascript', ['-e', `display notification ${JSON.stringify(text)} with title "Графіки" sound name "Glass"`], () => {});
}

function addEvent(region, text, kind = '') {
  const ev = { at: Date.now(), key: region.key, name: region.name, text, kind };
  state.events.unshift(ev);
  state.events.length = Math.min(state.events.length, 100);
  return ev;
}

// One signature per date, so that midnight (tomorrow becoming today) is not a change.
function signatures(groups, days) {
  const sig = {};
  for (const [ymd, idx] of [[days.today, days.todayIdx], [days.tomorrow, days.tomorrowIdx]]) {
    if (!groups.some((g) => Array.isArray(g.d[idx]))) continue;
    sig[ymd] = JSON.stringify(groups.map((g) => [g.id, g.d[idx] ?? null]));
  }
  return sig;
}

// The main source (the first in the list) stopped giving a schedule: the site
// changed, moved or refuses. Two failed checks in a row count, so one network
// hiccup does not raise an alarm. The row turns red and an event is written;
// when the main source works again, that is written too.
function trackBroken(region, s, parsed) {
  const main = region.sources[0].label;
  const failed = parsed.error || parsed.errors.length;
  if (!failed) {
    if (s.broken) {
      addEvent(region, `Джерело «${main}» знову працює`, 'ok');
      notify(`${region.name}: джерело «${main}» знову працює`);
    }
    s.fails = 0;
    s.broken = null;
    return;
  }
  s.fails = (s.fails || 0) + 1;
  if (s.fails < 2 || s.broken) return;
  const reason = String(parsed.errors[0] || '').replace(`${main}: `, '');
  const result = parsed.error ? 'Графіка немає з жодного джерела' : `Графік беру з запасного джерела «${parsed.source}»`;
  s.broken = { at: Date.now(), text: `Зламалось джерело «${main}»: ${reason}. ${result}` };
  addEvent(region, s.broken.text, 'err');
  notify(`${region.name}: зламалось джерело «${main}»`);
}

// Our queue list for a region: the admin's current one when there is a key (so a queue
// removed or added there is followed here at once; asked at most every 10 min), else the
// file that came with the program.
const adminLists = new Map();
async function queueList(key) {
  if (robotReady()) {
    const hit = adminLists.get(key);
    if (hit && Date.now() - hit.at < 10 * 60e3) return hit.list;
    try {
      const { text } = await admin(`/api/region/${key}`);
      if (text) {
        const list = JSON.parse(text);
        adminLists.set(key, { list, at: Date.now() });
        return list;
      }
    } catch {
      if (hit) return hit.list;
    }
  }
  return JSON.parse(await readFile(path.join(TEMPLATES, key + '.json'), 'utf8'));
}

async function check(base, force = false) {
  const region = effective(base);
  const s = state.regions[region.key];
  if (!force && s.nextAt && Date.now() < s.nextAt) return;
  // Hard limit: an official site read less than 5 min ago is not asked again, whatever asked
  // (a restart, a source switch, "Авто"): the last result stays on screen.
  const rest = restingUntil(region);
  if (rest) { s.nextAt = rest; s.nextReadAt = rest; return; }
  s.checking = true;
  const parsed = await fetchRegion(region);
  s.checking = false;
  s.checkedAt = Date.now();
  trackBroken(region, s, parsed);
  if (parsed.error) {
    s.error = parsed.error;
    const refused = /HTTP (403|429)/.test(parsed.error);
    s.nextAt = Date.now() + (refused ? BACKOFF : intervalFor(s));
    if (refused && !s.refusedNotified) { notify(`${region.name}: джерело відмовило, пауза на годину`); s.refusedNotified = true; }
    return save();
  }
  s.error = null;
  s.refusedNotified = false;
  s.warning = parsed.errors.length ? `Основне джерело не відповіло, взято з запасного (${parsed.errors.join('; ')})` : null;

  let template;
  try {
    template = await queueList(region.key);
  } catch (e) {
    s.error = `Немає нашого файла черг ${region.key}.json`;
    return save();
  }
  const built = buildJson(template, parsed);
  const sig = signatures(built.groups, parsed.days);
  const first = !s.sig;
  const prev = s.sig || {};
  let changeEv = null;
  if (!first) {
    if (sig[parsed.days.tomorrow] && !prev[parsed.days.tomorrow]) {
      changeEv = addEvent(region, 'З\'явився графік на завтра');
      notify(`${region.name}: з'явився графік на завтра`);
      s.changedAt = Date.now();
    } else if (Object.keys(sig).some((d) => prev[d] && prev[d] !== sig[d])) {
      const which = sig[parsed.days.today] !== prev[parsed.days.today] ? 'сьогодні' : 'завтра';
      changeEv = addEvent(region, `Змінився графік на ${which}`);
      notify(`${region.name}: змінився графік на ${which}`);
      s.changedAt = Date.now();
    }
  }
  // New queues in the source: written once, when the list changes.
  const extraNow = built.extra.join(', ');
  if (extraNow && extraNow !== (s.extra || []).join(', ')) {
    addEvent(region, `У джерелі з'явилися нові черги: ${extraNow}. Їх немає в адмінці, тому в JSON їх немає`, 'err');
    notify(`${region.name}: нові черги в джерелі`);
  }
  // Keep only today and tomorrow.
  s.sig = Object.fromEntries(Object.entries({ ...prev, ...sig }).filter(([d]) => d >= parsed.days.today));
  Object.assign(s, {
    source: parsed.source,
    // Pages found while reading (e.g. today's news post), shown in the source info.
    sourceLinks: parsed.links || null,
    sourceUpdated: parsed.updated || null,
    readAt: parsed.readAt || Date.now(),
    nextReadAt: parsed.nextReadAt || null,
    today: built.today,
    tomorrow: built.tomorrow,
    missing: built.missing,
    extra: built.extra,
    json: JSON.stringify(built.groups, null, 1),
  });
  s.nextAt = Date.now() + intervalFor(s);
  await autoPublish(region, s, parsed, built, changeEv).catch((e) => { s.auto = { ...s.auto, error: e.message, errorAt: Date.now() }; });
  return save();
}

// --- Auto-publishing ------------------------------------------------------------------

async function admin(pathname, body) {
  const res = await fetch(ROBOT.ADMIN_URL.replace(/\/$/, '') + pathname, {
    method: body ? 'POST' : 'GET',
    redirect: 'manual',
    headers: {
      'CF-Access-Client-Id': ROBOT.CF_ACCESS_CLIENT_ID,
      'CF-Access-Client-Secret': ROBOT.CF_ACCESS_CLIENT_SECRET,
      'Content-Type': 'application/json',
    },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(30000),
  });
  const text = await res.text();
  if (res.status >= 300 && res.status < 400) throw new Error('Cloudflare не пустив програму: перевірте ключ у robot.env і правило в Cloudflare Access');
  let data;
  try { data = JSON.parse(text); } catch { throw new Error(`адмінка відповіла не так, як треба (HTTP ${res.status}): ${text.slice(0, 100)}`); }
  if (!res.ok && !('ok' in data)) throw new Error(`адмінка: ${data.error || 'HTTP ' + res.status}`);
  return data;
}

// The admin keeps one JSON for the whole week. Only today and tomorrow are
// replaced, and only the days the source has; other days stay as they are.
function mergeDays(currentText, built, days) {
  const current = JSON.parse(currentText);
  const byN = new Map(built.groups.map((g) => [String(g.n).trim(), g]));
  return current.map((g) => {
    const src = byN.get(String(g.n).trim());
    if (!src) return g;
    const d = { ...g.d };
    for (const idx of [days.todayIdx, days.tomorrowIdx]) if (Array.isArray(src.d[idx])) d[idx] = src.d[idx];
    return { ...g, d };
  });
}

// Publishes by itself only when everything is clean: the switch is on, the
// key is there (the source may be GitHub too, main or fallback), every queue
// was found (apart from queues it already lacked when switched on) and none is new. The admin checks it the usual way; anything it
// warns about (apart from "more than half changed") is left to a person.
// What happened is shown on the "schedule changed" line itself ("опубліковано",
// "чекає вас", "помилка"); a separate line only when there is no such line.
async function autoPublish(region, s, parsed, built, changeEv = null) {
  if (!state.autoOn[region.key] || !robotReady()) {
    if (changeEv) changeEv.pub = { kind: 'off', text: state.autoOn[region.key] ? 'немає ключа для адмінки' : 'Авто вимкнено, опублікуйте вручну' };
    return;
  }
  const why = built.missing.some((n) => !(s.auto?.okMissing || []).includes(n)) ? `немає в джерелі: ${built.missing.filter((n) => !(s.auto?.okMissing || []).includes(n)).join(', ')}`
    : built.extra.length ? `нові черги в джерелі: ${built.extra.join(', ')}`
    : !built.today ? 'немає графіка на сьогодні' : '';
  const sig = createHash('sha1').update(JSON.stringify([parsed.days.today, ...built.groups.map((g) => [g.n, g.d[parsed.days.todayIdx] ?? null, g.d[parsed.days.tomorrowIdx] ?? null])])).digest('hex');
  const a = (s.auto ||= {});
  if (changeEv) Object.assign(a, { evAt: changeEv.at, evSig: sig });
  const target = changeEv || (a.evSig === sig && state.events.find((e) => e.key === region.key && e.at === a.evAt)) || null;
  const report = (kind, short, long) => {
    if (target) target.pub = { kind, text: short, at: Date.now() };
    else addEvent(region, long, kind === 'ok' ? 'ok' : 'err');
  };
  if (why) {
    if (a.heldSig !== sig) {
      a.heldSig = sig;
      a.held = why;
      report('held', why, `Не опубліковано автоматично: ${why}. Перевірте й опублікуйте вручну`);
      notify(`${region.name}: не опубліковано автоматично`);
    }
    return;
  }
  a.held = null;
  if (a.doneSig === sig) return;
  if (a.errorSig === sig && Date.now() - a.errorAt < RETRY) return;

  try {
    const { text: currentText } = await admin(`/api/region/${region.key}`);
    if (!currentText) throw new Error('в адмінці ще немає графіка цієї області');
    const merged = mergeDays(currentText, built, parsed.days);
    if (JSON.stringify(merged) === JSON.stringify(JSON.parse(currentText))) {
      Object.assign(a, { doneSig: sig, error: null, errorSig: null, result: 'в адмінці вже такий графік', at: Date.now() });
      if (target) target.pub = { kind: 'ok', text: 'в адмінці вже такий', at: Date.now() };
      return;
    }
    const r = await admin(`/api/region/${region.key}/publish`, {
      text: JSON.stringify(merged, null, 1),
      touchChanged: true,
      confirmWarnings: true,
      note: `Автоматично з «${parsed.source}»${parsed.source !== region.sources[0].label ? " (запасне джерело)" : ""}`,
    });
    if (r.ok) {
      Object.assign(a, { doneSig: sig, error: null, errorSig: null, result: r.summary, at: Date.now() });
      const n = r.stats?.changed?.length || 0;
      a.result = n > 6 ? `змінено ${n} черг` : r.summary;
      report('ok', a.result, `Опубліковано в адмінці автоматично (${a.result})`);
      notify(`${region.name}: опубліковано автоматично`);
      return;
    }
    if ((r.errors || []).includes('Нічого не змінилося')) {
      Object.assign(a, { doneSig: sig, error: null, errorSig: null, result: 'в адмінці вже такий графік', at: Date.now() });
      if (target) target.pub = { kind: 'ok', text: 'в адмінці вже такий', at: Date.now() };
      return;
    }
    // The admin found a problem: a person decides, nothing is retried for this schedule.
    a.doneSig = sig;
    const list = [...(r.errors || []), ...(r.warnings || [])].join('; ');
    a.error = `адмінка не прийняла: ${list}`;
    report('held', `адмінка попереджає: ${list}`, `Не опубліковано автоматично, адмінка попереджає: ${list}. Перевірте й опублікуйте вручну`);
    notify(`${region.name}: не опубліковано автоматично`);
  } catch (e) {
    const first = a.errorSig !== sig;
    Object.assign(a, { error: e.message, errorSig: sig, errorAt: Date.now() });
    if (first) {
      report('err', `${e.message}; повторю за 15 хв`, `Не вдалося опублікувати автоматично: ${e.message}. Спробую ще раз за 15 хв`);
      notify(`${region.name}: не вдалося опублікувати автоматично`);
    }
  }
}

// --- Daily check reminder ---------------------------------------------------------
// From CHECK_HOUR (Kyiv) a task asks a person to compare what is published with the
// official schedules. "Done" or "skipped" is written to the admin with this program's
// key, so the owner sees who checked and when. Repeats every hour until closed.
const CHECK_HOUR = 20;
function checkInfo() {
  const day = kyivDays().today;
  const c = state.check;
  const done = c.done?.day === day ? c.done : null;
  const snoozed = c.snoozeDay === day || Date.now() < (c.snoozeUntil || 0);
  return { day, hour: CHECK_HOUR, done, snoozeUntil: c.snoozeDay === day ? null : (c.snoozeUntil || 0) > Date.now() ? c.snoozeUntil : null,
    snoozedToday: c.snoozeDay === day, due: kyivHour() >= CHECK_HOUR && !done && !snoozed };
}
// Someone else (another computer) may have checked already: ask the admin now and then.
async function syncCheck() {
  const { day } = checkInfo();
  if (!robotReady() || kyivHour() < CHECK_HOUR || state.check.done?.day === day) return;
  if (Date.now() - (state.check.syncedAt || 0) < 10 * 60e3) return;
  state.check.syncedAt = Date.now();
  try {
    const { checks } = await admin('/api/checks?days=1');
    const c = (checks || []).find((x) => x.day === day);
    if (c) { state.check.done = { day, status: c.status, by: c.author, note: c.note || '', at: Date.parse(c.created_at) || Date.now(), remote: true }; await save(); }
  } catch {}
}
async function remindCheck() {
  await syncCheck();
  const info = checkInfo();
  if (!info.due || Date.now() - (state.check.notifiedAt || 0) < 60 * 60e3) return;
  state.check.notifiedAt = Date.now();
  await save();
  notify('Час звірити опубліковані графіки з офіційними');
}
async function closeCheck({ action, note, minutes }) {
  const { day } = checkInfo();
  note = String(note || '').trim().slice(0, 500);
  if (action === 'snooze') {
    if (minutes === 'tomorrow') state.check.snoozeDay = day; else state.check.snoozeUntil = Date.now() + (Number(minutes) || 60) * 60e3;
    state.check.notifiedAt = Date.now();
    await save();
    return { ok: true };
  }
  if (!['done', 'skipped', 'mismatch'].includes(action)) return { ok: false, error: 'Невідома дія' };
  if (action === 'skipped' && !note) return { ok: false, error: 'Напишіть, чому пропускаєте' };
  if (action === 'mismatch' && !note) return { ok: false, error: 'Напишіть, який регіон і черга не збігаються' };
  if (action === 'mismatch' && !robotReady()) return { ok: false, error: 'Без ключа адміністратор цього не побачить: напишіть йому напряму' };
  let saved = 'admin';
  if (robotReady()) {
    const r = await admin('/api/checks', { day, status: action, note });
    if (!r.ok) return { ok: false, error: r.error || 'адмінка не прийняла' };
  } else saved = 'local';
  state.check.done = { day, status: action, note, at: Date.now(), by: saved === 'admin' ? 'цей комп\'ютер' : 'цей комп\'ютер (без ключа, в адмінці не видно)' };
  await save();
  return { ok: true, saved };
}

let running = false;
async function tick(force = false) {
  if (running) return;
  running = true;
  try {
    // A few at a time, so the sources do not get a burst of requests.
    for (let i = 0; i < REGIONS.length; i += 4) {
      await Promise.all(REGIONS.slice(i, i + 4).map((r) => check(r, force).catch((e) => { state.regions[r.key].error = e.message; })));
    }
  } finally {
    running = false;
  }
}

const page = () => readFile(path.join(HERE, 'index.html'));

createServer(async (req, res) => {
  try {
    if (req.method === 'GET' && req.url === '/') {
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
      return res.end(await page());
    }
    if (req.method === 'GET' && req.url === '/api/state') {
      const days = kyivDays();
      const regions = REGIONS.map((r) => ({ key: r.key, name: r.name, sources: r.sources.map(aboutSource), note: r.note || null, ...state.regions[r.key], sig: undefined, official: official(r), autoOn: Boolean(state.autoOn[r.key]), forcedSource: state.forceSource[r.key] || null }));
      res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
      return res.end(JSON.stringify({ now: Date.now(), days, running, robotReady: robotReady(), adminUrl: ROBOT.ADMIN_URL, regions, events: state.events.slice(0, 30), check: checkInfo() }));
    }
    // Close or move the daily check (see closeCheck).
    if (req.method === 'POST' && req.url === '/api/check') {
      if (req.headers['x-svitlo-watcher'] !== '1') { res.writeHead(403); return res.end(); }
      let raw = '';
      for await (const c of req) raw += c;
      let out;
      try { out = await closeCheck(JSON.parse(raw || '{}')); } catch (e) { out = { ok: false, error: e.message }; }
      res.writeHead(out.ok ? 200 : 400, { 'Content-Type': 'application/json; charset=utf-8' });
      return res.end(JSON.stringify(out));
    }
    // Switch auto-publishing for a region. Only the page itself may: the custom
    // header makes a browser ask first, and this server never says yes to other sites.
    if (req.method === 'POST' && req.url === '/api/auto') {
      if (req.headers['x-svitlo-watcher'] !== '1') { res.writeHead(403); return res.end(); }
      let raw = '';
      for await (const c of req) raw += c;
      const { key, on } = JSON.parse(raw || '{}');
      const region = REGIONS.find((r) => r.key === key);
      if (!region) { res.writeHead(400); return res.end(); }
      state.autoOn[key] = Boolean(on);
      const s = state.regions[key];
      // Start fresh: publish the current schedule on the next check. Queues the
      // source already lacks now (old ones, like 1.2–6.2 in Kyiv) stay as they are
      // in the admin and do not stop publishing; a queue that goes missing later does.
      if (on) s.auto = { okMissing: s.missing || [] };
      addEvent(region, on ? 'Автопублікацію увімкнено' : 'Автопублікацію вимкнено');
      await save();
      if (on) check(region, true).catch(() => {});
      res.writeHead(204);
      return res.end();
    }
    // Pick the source by hand (label), or back to the usual order (null).
    if (req.method === 'POST' && req.url === '/api/source') {
      if (req.headers['x-svitlo-watcher'] !== '1') { res.writeHead(403); return res.end(); }
      let raw = '';
      for await (const c of req) raw += c;
      const { key, label } = JSON.parse(raw || '{}');
      const region = REGIONS.find((r) => r.key === key);
      if (!region || (label && !region.sources.some((x) => x.label === label))) { res.writeHead(400); return res.end(); }
      if (label) state.forceSource[key] = label; else delete state.forceSource[key];
      const s = state.regions[key];
      Object.assign(s, { fails: 0, broken: null, nextAt: 0 });
      addEvent(region, label ? `Джерело вибрано вручну: «${label}»` : 'Джерело: автоматично (основне, при збої — запасне)');
      await save();
      check(region, true).catch(() => {});
      res.writeHead(204);
      return res.end();
    }
    res.writeHead(404);
    res.end();
  } catch (e) {
    res.writeHead(500);
    res.end(String(e.message));
  }
}).listen(PORT, '127.0.0.1', () => {
  console.log(`Графіки — http://localhost:${PORT}`);
  tick(true);
  setInterval(() => tick(false), 20e3);
  remindCheck();
  setInterval(() => remindCheck().catch(() => {}), 60e3);
});
