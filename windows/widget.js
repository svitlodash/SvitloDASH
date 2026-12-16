// Віджет стану нашої черги: опитує локальний сервер, рахує світло/відключення
// так само, як нативний монітор macOS-версії.
'use strict';

const API = 'http://127.0.0.1:5678';
const $ = (id) => document.getElementById(id);
const els = { headline: $('headline'), subline: $('subline'), scale: $('scale'), detail: $('detail'), btnToday: $('btnToday'), btnTomorrow: $('btnTomorrow') };

let selectedDay = 'today';
let lastPower = null;
let warnedOutageKey = '';
let lastBeepAt = 0;
let audioCtx = null;

function myRegion() { try { return localStorage.getItem('bz_my_region') || null; } catch { return null; } }
function myQueue() { try { return localStorage.getItem('bz_my_queue') || null; } catch { return null; } }
function soundOn() { try { return localStorage.getItem('bz_sound') !== '0'; } catch { return true; } }

function kyivMinutes() {
  try {
    const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Kyiv', hour: '2-digit', minute: '2-digit', hour12: false }).formatToParts(new Date());
    const h = +parts.find((p) => p.type === 'hour').value;
    const m = +parts.find((p) => p.type === 'minute').value;
    return (h % 24) * 60 + m;
  } catch {
    const d = new Date();
    return d.getHours() * 60 + d.getMinutes();
  }
}

function parseHM(s) {
  if (s === '24:00') return 1440;
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(s || ''));
  return m ? (+m[1]) * 60 + (+m[2]) : null;
}

function parseSlots(raw) {
  if (!Array.isArray(raw)) return [];
  return raw.map((item) => {
    const start = parseHM(item.from);
    if (start == null) return null;
    let end = parseHM(item.to);
    if (end == null) end = start;
    if (end <= start) end += 1440;
    return { start, end, power: item.power !== false };
  }).filter(Boolean).sort((a, b) => a.start - b.start);
}

function slotAt(slots, now) {
  for (const s of slots) if (now >= s.start && now < s.end) return s;
  for (const s of slots) if (s.end > 1440 && now + 1440 >= s.start && now + 1440 < s.end) return s;
  return null;
}

function fmtHM(minutes) {
  const v = ((minutes % 1440) + 1440) % 1440;
  return `${String(Math.floor(v / 60)).padStart(2, '0')}:${String(v % 60).padStart(2, '0')}`;
}

function hourWord(h) {
  const dd = h % 100, d = h % 10;
  if (d === 1 && dd !== 11) return 'годину';
  if (d >= 2 && d <= 4 && !(dd >= 12 && dd <= 14)) return 'години';
  return 'годин';
}

function fmtDuration(minutes) {
  const h = Math.floor(minutes / 60), m = minutes % 60;
  if (h && m) return `${h} ${hourWord(h)} ${m} хв`;
  if (h) return `${h} ${hourWord(h)}`;
  return `${m} хв`;
}

function beep() {
  if (!soundOn()) return;
  const now = Date.now();
  if (now - lastBeepAt < 1500) return;
  lastBeepAt = now;
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    audioCtx = audioCtx || new AC();
    if (audioCtx.state === 'suspended') audioCtx.resume();
    const t0 = audioCtx.currentTime;
    [987.77, 1318.51, 1567.98, 2093.0].forEach((f, i) => {
      const start = t0 + i * 0.07;
      const o = audioCtx.createOscillator(), g = audioCtx.createGain();
      o.type = 'square'; o.frequency.value = f;
      g.gain.setValueAtTime(0.0001, start);
      g.gain.exponentialRampToValueAtTime(0.10, start + 0.008);
      g.gain.exponentialRampToValueAtTime(0.0001, start + 0.095);
      o.connect(g); g.connect(audioCtx.destination);
      o.start(start); o.stop(start + 0.105);
    });
  } catch {}
}

function notify(title, body) {
  try {
    const n = new Notification(title, { body });
    n.onclick = () => { try { window.svitloAPI && window.svitloAPI.openDashboard(); } catch {} n.close(); };
  } catch {}
  beep();
}

function summarizeDay(data, slug, queue) {
  if (!slug || !queue || !data) return null;
  const regions = Array.isArray(data.regions) ? data.regions : [];
  const region = regions.find((r) => r.slug === slug && r.published === true);
  if (!region) return null;
  const item = (region.queues || []).find((q) => q.queue === queue);
  if (!item) return null;
  const slots = parseSlots(item.slots);
  if (!slots.length) return null;
  const now = kyivMinutes();
  const current = slotAt(slots, now);
  const powerOn = current ? current.power : true;
  const nextOutage = (() => {
    const cand = slots.filter((s) => !s.power && s.start > now).sort((a, b) => a.start - b.start);
    return cand.length ? cand[0].start : null;
  })();
  const returnAt = !powerOn && current ? current.end % 1440 : null;
  const offMinutes = Math.min(1440, slots.filter((s) => !s.power).reduce((acc, s) => acc + (s.end - s.start), 0));
  const hours = Array.from({ length: 24 }, (_, h) => {
    const s = slotAt(slots, h * 60 + 30);
    return s ? s.power : true;
  });
  return { regionName: region.name || slug, powerOn, nextOutage, returnAt, offMinutes, hours, now };
}

function renderScale(hours, nowHour) {
  els.scale.innerHTML = '';
  for (let h = 0; h < 24; h++) {
    const c = document.createElement('div');
    c.className = 'cell' + (hours && hours[h] === false ? ' off' : '') + (h === nowHour ? ' now' : '');
    els.scale.appendChild(c);
  }
}

function render(data) {
  const slug = myRegion(), queue = myQueue();
  const today = summarizeDay(data.core, slug, queue);
  const tomorrow = summarizeDay(data.tomorrow, slug, queue);

  els.btnTomorrow.disabled = !tomorrow;
  if (selectedDay === 'tomorrow' && !tomorrow) selectedDay = 'today';
  els.btnToday.classList.toggle('active', selectedDay === 'today');
  els.btnTomorrow.classList.toggle('active', selectedDay === 'tomorrow');

  const lines = [];
  if (today) lines.push(`${today.regionName} · черга ${queue}`);
  else if (slug && queue) lines.push('Графік для обраної черги ще не опубліковано');
  if (today) lines.push(`Сьогодні відключень: ${fmtDuration(today.offMinutes)}`);
  if (tomorrow) lines.push(`Завтра відключень: ${fmtDuration(tomorrow.offMinutes)}`);
  else lines.push('Завтра: графік ще не опубліковано');
  if (!slug || !queue) lines.push('Оберіть область і чергу в дашборді (зірочка біля черги) — тут з’явиться стан світла просто зараз.');

  let headline, subline = '', stateClass = 'state-unknown', hours = null, nowHour = -1;
  if (selectedDay === 'tomorrow' && tomorrow) {
    headline = 'Графік на завтра';
    subline = `Відключень на завтра: ${fmtDuration(tomorrow.offMinutes)}`;
    hours = tomorrow.hours;
    stateClass = 'state-unknown';
  } else if (today) {
    nowHour = Math.floor(today.now / 60);
    hours = today.hours;
    if (today.powerOn) {
      headline = '🟢 Світло є';
      stateClass = 'state-on';
      if (today.nextOutage != null) {
        const diff = today.nextOutage - today.now;
        subline = `Відключення о ${fmtHM(today.nextOutage)}${diff > 0 ? ` · через ${fmtDuration(diff)}` : ''}`;
      }
    } else {
      headline = '🔴 Зараз відключення';
      stateClass = 'state-off';
      if (today.returnAt != null) subline = `Світло повернеться о ${fmtHM(today.returnAt)}`;
    }
  } else {
    headline = 'Стан світла невідомий';
  }

  els.headline.textContent = headline;
  els.headline.className = stateClass;
  els.subline.textContent = subline;
  els.detail.textContent = lines.join('\n');
  renderScale(hours, selectedDay === 'today' ? nowHour : -1);

  // Трей-підказка + переходи стану (сповіщення та ретро-звук).
  try { window.svitloAPI && window.svitloAPI.setTrayTitle(`Svitlo 2.3 — ${headline}${subline ? ' · ' + subline : ''}`); } catch {}
  if (today) {
    if (lastPower != null && lastPower !== today.powerOn) {
      if (today.powerOn) notify('💡 Світло повернулося', `${today.regionName} · черга ${queue}`);
      else notify('🔌 Світло вимкнулось', `${today.regionName} · черга ${queue}`);
    }
    lastPower = today.powerOn;
    if (today.powerOn && today.nextOutage != null) {
      const diff = today.nextOutage - today.now;
      const key = `${slug}|${queue}|${today.nextOutage}`;
      if (diff > 0 && diff <= 15 && warnedOutageKey !== key) {
        warnedOutageKey = key;
        notify('⚡ Скоро відключать', `Черга ${queue} (${today.regionName}): відключення о ${fmtHM(today.nextOutage)}`);
      }
    }
  }
}

async function poll() {
  try {
    const [core, tomorrow] = await Promise.all([
      fetch(`${API}/api/core`, { cache: 'no-store' }).then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch(`${API}/api/tomorrow`, { cache: 'no-store' }).then((r) => (r.ok ? r.json() : null)).catch(() => null),
    ]);
    if (core) render({ core, tomorrow });
  } catch {}
}

els.btnToday.addEventListener('click', () => { selectedDay = 'today'; poll(); });
els.btnTomorrow.addEventListener('click', () => { selectedDay = 'tomorrow'; poll(); });
$('btnOpen').addEventListener('click', () => { try { window.svitloAPI && window.svitloAPI.openDashboard(); } catch {} });
$('btnHide').addEventListener('click', () => { try { window.svitloAPI && window.svitloAPI.hideWidget(); } catch {} });
document.addEventListener('click', () => { try { audioCtx && audioCtx.resume(); } catch {} });

if ('Notification' in window && Notification.permission === 'default') {
  Notification.requestPermission().catch(() => {});
}
poll();
setInterval(poll, 30000);
