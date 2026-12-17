// Where each region's schedule comes from, and how it is turned into our
// format: [{ id, n, c, d: { "<0-6, 0 = Monday>": [{ s, e, t: "D"|"P" }] } }].
// Only public data is read: JSON services and plain pages of the oblenergo sites.
// No browser is faked and no bot check is bypassed.

const UA = 'schedule-sync/0.1';
const YASNO = (rid, dso) =>
  `https://app.yasno.ua/api/blackout-service/public/shutdowns/regions/${rid}/dsos/${dso}/planned-outages?regionId=${rid}&dsoId=${dso}`;
const GH1 = (f) => `https://raw.githubusercontent.com/uapowerguardkit/outage-data-ua/main/data/${f}.json`;
const GH2 = (f) => `https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/${f}.json`;
// Straight from the oblenergo sites.
const LOE = { today: 'https://api.loe.lviv.ua/api/menu_items/238', tomorrow: 'https://api.loe.lviv.ua/api/menu_items/256' };
const ZOE = 'https://www.zoe.com.ua/outage/';
const POE = 'https://www.poe.pl.ua/customs/dynamicgpv-info.php';
const COE = 'https://www.cherkasyoblenergo.com';
const HOE = 'https://hoe.com.ua/page/pogodinni-vidkljuchennja';
const ROE = 'https://www.roe.vsei.ua/disconnections';
const IFOE = 'https://be-svitlo.oe.if.ua/schedule-by-queue?queue=';
const ZTOE = 'https://www.ztoe.com.ua/unhooking-search.php';
const DTEK = (site) => `https://www.${site}.com.ua/ua/shutdowns`;

// For people: a page to open, and how the program reads the source.
const GH3 = (f) => `https://raw.githubusercontent.com/vn-progr/gpv-voe-vinnytsia/main/data/${f}.json`;
const TG = (ch) => `https://t.me/s/${ch}`;
const CVOE = 'https://oblenergo.cv.ua/shutdowns/';
const MKOE = 'https://off.energy.mk.ua';
export const ABOUT = {
  gh3: { page: 'https://github.com/vn-progr/gpv-voe-vinnytsia', how: 'Відкритий проєкт на GitHub: кожні 10 хв бере графік Вінницяобленерго з особистого кабінету e-svitlo й викладає JSON (той самий формат, що GitHub 2). Сайт Вінницяобленерго нашу програму не пускає (Cloudflare), тому лише так.' },
  tg: { pageText: 'Канал у Telegram', how: 'Офіційний Telegram-канал Кіровоградобленерго (посилання на нього є на kiroe.com.ua), відкрита веб-версія t.me/s. Беру найсвіжіший допис на кожну дату з рядками «Черга 1.1: 00-02, 04-05:30». Запасний — канал Олександрійського району: там ті самі дописи.' },
  cvoe: { page: CVOE, how: 'Таблиця на сайті Чернівціобленерго: 12 груп, клітинка на кожні пів години. «В» — відключені, «МЗ» (можливо заживлені) — можливе відключення, «З» — світло є. Читаю всі дні, які є на сторінці.' },
  mkoe: { page: MKOE, how: 'Сервіс Миколаївобленерго (сторінка «Черги відключень») віддає графік як дані: черги 1.1–6.2, кожні пів години. «Відключено» — відключення, «Ймовірно відключено» — можливе. Читаю сьогодні й завтра, коли вийде.' },
  yasno: { page: 'https://yasno.ua', how: 'Офіційний сервіс Yasno (ДТЕК) віддає графік за чергами як дані. Читаю сьогодні й завтра.' },
  gh1: { page: 'https://github.com/uapowerguardkit/outage-data-ua', how: 'Відкритий проєкт на GitHub: збирає графіки з сайтів обленерго й викладає їх файлами. Читаю готовий файл.' },
  gh2: { page: 'https://github.com/yaroslav2901/OE_OUTAGE_DATA', how: 'Відкритий проєкт на GitHub: збирає графіки з сайтів і каналів обленерго й викладає їх файлами. Точність до години, пів години округлює.' },
  loe: { page: 'https://poweron.loe.lviv.ua/', how: 'Сервіс Львівобленерго віддає текст графіка: «Група 1.1. Електроенергії немає з 09:30 до 12:00». Окремо на сьогодні й на завтра.' },
  zoe: { page: ZOE, how: 'Сторінка новин «Відключення»: беру найсвіжіший допис «ГПВ на 15 грудня» і рядки «1.1: 01:00 – 06:00». Прогнози пропускаю.' },
  poe: { page: 'https://www.poe.pl.ua/disconnection/power-outages/', how: 'Таблиця на сайті Полтаваобленерго: клітинка на кожні пів години, колір = є світло / немає / можливо.' },
  coe: { page: COE + '/media?lang=uk', pageText: 'Усі новини Черкасиобленерго', how: 'Новини Черкасиобленерго: беру найсвіжішу новину «Оновлено графік … на 15 грудня» і рядки «1.1 13:00 - 16:00».' },
  hoe: { page: HOE, how: 'Сторінка «Погодинні відключення»: найсвіжіший допис на дату і рядки «Підчерга 1.1 – 01:00-04:00».' },
  roe: { page: ROE, how: 'Таблиця на сторінці «Відключення»: рядок на дату, колонка на підчергу. «Очікується» = графіка ще немає.' },
  ifoe: { page: 'https://svitlo.oe.if.ua/', pageText: 'Сторінка з графіком (виберіть чергу)', how: 'Сервіс Прикарпаттяобленерго, з якого їхній сайт будує графік. Питаю окремо кожну з 12 черг.' },
  dtek: { how: 'Сторінка «Відключення» на сайті ДТЕК: у ній є таблиця графіка за чергами (та сама, що малює сайт). Читаю сьогодні й завтра. Сайт ДТЕК читаю не частіше ніж раз на 5 хв (частіше він показує перевірку на бота). Якщо все ж покаже перевірку, на годину беру запасне джерело.' },
  ztoe: { page: ZTOE, how: 'Таблиця на сайті Житомиробленерго: клітинка на кожні пів години, червона = світла немає.' },
};
const aboutKey = (src) => (src.kind === 'gh' ? ({ 'GitHub 1': 'gh1', 'GitHub 3': 'gh3' }[src.label] || 'gh2') : src.kind);
// Exact pages for this region: where the queues are seen at once.
function links(src) {
  const key = aboutKey(src);
  if (key === 'yasno') {
    const city = /regions\/25\//.test(src.url) ? 'kyiv' : 'dnipro';
    return [{ t: 'Графік на сайті Yasno (показує за адресою: вулиця і будинок)', u: `https://static.yasno.ua/${city}/outages` }];
  }
  if (key === 'gh1' || key === 'gh2') {
    const file = src.url.split('/').pop().replace('.json', '');
    const repo = key === 'gh1' ? 'https://github.com/uapowerguardkit/outage-data-ua' : 'https://github.com/yaroslav2901/OE_OUTAGE_DATA';
    const out = [{ t: 'Усі черги на сьогодні (картинка)', u: `${repo}/blob/main/images/${file}/gpv-all-today.png` }];
    if (key === 'gh1') out.push({ t: 'Усі черги на завтра (картинка)', u: `${repo}/blob/main/images/${file}/gpv-all-tomorrow.png` });
    out.push({ t: 'Файл з даними, який читає програма', u: `${repo}/blob/main/data/${file}.json` });
    return out;
  }
  if (key === 'dtek') return [{ t: 'Сторінка «Відключення» ДТЕК (графік за чергами нижче на сторінці)', u: src.url }];
  const page = key === 'tg' ? src.url : ABOUT[key]?.page;
  return page ? [{ t: ABOUT[key].pageText || 'Сторінка з графіком', u: page }] : [];
}
export const aboutSource = (src) => ({ label: src.label, how: ABOUT[aboutKey(src)]?.how || '', links: links(src) });

// Region key in our data → sources in order of preference.
// `note` says why a region has no direct source.
export const REGIONS = [
  { key: 'kyivGroups', name: 'Київ', sources: [{ kind: 'yasno', url: YASNO(25, 902), label: 'Yasno' }, { kind: 'gh', url: GH1('kyiv'), label: 'GitHub 1' }] },
  { key: 'dniproRegionGroups', name: 'Дніпропетровська обл. (ДТЕК)', sources: [{ kind: 'yasno', url: YASNO(3, 301), label: 'Yasno' }, { kind: 'gh', url: GH1('dnipro'), label: 'GitHub 1' }] },
  { key: 'dniproCEKRegionGroups', name: 'Дніпропетровська обл. (ЦЕК)', sources: [{ kind: 'yasno', url: YASNO(3, 303), label: 'Yasno' }], note: 'Запасного джерела немає.' },
  { key: 'kyivRegionGroups', name: 'Київська обл.', sources: [{ kind: 'gh', url: GH1('kyiv-region'), label: 'GitHub 1' }], note: 'Сайт ДТЕК Київські регіональні показує програмі перевірку на бота (Incapsula), тому лише GitHub.' },
  { key: 'odesaRegionGroups', name: 'Одеська обл.', sources: [{ kind: 'gh', url: GH1('odesa'), label: 'GitHub 1' }, { kind: 'dtek', url: DTEK('dtek-oem'), label: 'ДТЕК Одеські' }], note: 'Сайт ДТЕК Одеські з 15.12 показує програмі перевірку на бота (Incapsula), тому основне джерело — GitHub 1, а сайт ДТЕК — запасне.' },
  { key: 'lvivRegionGroups', name: 'Львівська обл.', sources: [{ kind: 'loe', url: LOE.today, label: 'Львівобленерго' }, { kind: 'gh', url: GH2('Lvivoblenerho'), label: 'GitHub 2' }] },
  { key: 'kharkivRegionGroups', name: 'Харківська обл.', sources: [{ kind: 'gh', url: GH2('Kharkivoblenerho'), label: 'GitHub 2' }], note: 'Сайт Харківобленерго закритий перевіркою Cloudflare на бота, тому лише GitHub.' },
  { key: 'poltavaRegionGroups', name: 'Полтавська обл.', sources: [{ kind: 'poe', url: POE, label: 'Полтаваобленерго' }, { kind: 'gh', url: GH2('Poltavaoblenergo'), label: 'GitHub 2' }] },
  { key: 'cherkasyRegionGroups', name: 'Черкаська обл.', sources: [{ kind: 'coe', url: COE + '/media?lang=uk', label: 'Черкасиобленерго' }, { kind: 'gh', url: GH2('Cherkasyoblenergo'), label: 'GitHub 2' }] },
  { key: 'chernihivRegionGroups', name: 'Чернігівська обл.', sources: [{ kind: 'gh', url: GH2('Chernihivoblenergo'), label: 'GitHub 2' }], note: 'Чернігівобленерго віддає графік лише після перевірки «я не робот», тому лише GitHub.' },
  { key: 'khmelnytskyiRegion1Groups', name: 'Хмельницька обл.', sources: [{ kind: 'hoe', url: HOE, label: 'Хмельницькобленерго' }, { kind: 'gh', url: GH2('Khmelnytskoblenerho'), label: 'GitHub 2' }] },
  { key: 'ivanoFrankivskRegionGroups', name: 'Івано-Франківська обл.', sources: [{ kind: 'ifoe', url: IFOE, label: 'Прикарпаттяобленерго' }, { kind: 'gh', url: GH2('Prykarpattiaoblenerho'), label: 'GitHub 2' }] },
  { key: 'rivneRegionGroups', name: 'Рівненська обл.', sources: [{ kind: 'roe', url: ROE, label: 'Рівнеобленерго' }, { kind: 'gh', url: GH2('Rivneoblenergo'), label: 'GitHub 2' }] },
  { key: 'ternopilRegionGroups', name: 'Тернопільська обл.', sources: [{ kind: 'gh', url: GH2('Ternopiloblenerho'), label: 'GitHub 2' }], note: 'Сайт Тернопільобленерго закритий перевіркою Cloudflare на бота, тому лише GitHub.' },
  { key: 'uzhhorodRegionGroups', name: 'Закарпатська обл.', sources: [{ kind: 'gh', url: GH2('Zakarpattiaoblenerho'), label: 'GitHub 2' }], note: 'Закарпаттяобленерго публікує графік лише картинкою, тому лише GitHub.' },
  { key: 'zaporizhzhiaRegionGroups', name: 'Запорізька обл.', sources: [{ kind: 'zoe', url: ZOE, label: 'Запоріжжяобленерго' }, { kind: 'gh', url: GH2('Zaporizhzhiaoblenergo'), label: 'GitHub 2' }] },
  { key: 'kirovohradRegionGroups', name: 'Кіровоградська обл.', sources: [{ kind: 'tg', url: TG('SvitloKropyvnytskyiMisto'), label: 'Кіровоградобленерго (Telegram)' }, { kind: 'tg', url: TG('SvitloOleksandriyskohoRaionu'), label: 'Кіровоградобленерго (Олександрія, Telegram)' }] },
  { key: 'vinnytsiaRegionGroups', name: 'Вінницька обл.', sources: [{ kind: 'gh', url: GH3('Vinnytsiaoblenerho'), label: 'GitHub 3' }], note: 'Сайт Вінницяобленерго закритий перевіркою на бота (Cloudflare), тому лише GitHub 3.' },
  { key: 'chernivtsiRegionGroups', name: 'Чернівецька обл.', sources: [{ kind: 'cvoe', url: CVOE, label: 'Чернівціобленерго' }], note: 'Запасного джерела немає.' },
  { key: 'mykolaivRegionGroups', name: 'Миколаївська обл.', sources: [{ kind: 'mkoe', url: MKOE + '/api/v2/schedule/active', label: 'Миколаївобленерго' }], note: 'Запасного джерела немає.' },
  { key: 'zhytomyrRegionGroups', name: 'Житомирська обл.', sources: [{ kind: 'ztoe', url: ZTOE, label: 'Житомиробленерго' }, { kind: 'gh', url: GH2('Zhytomyroblenergo'), label: 'GitHub 2' }] },
];

// --- Kyiv calendar ------------------------------------------------------------

const kyivDate = (ms) => new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Kyiv' }).format(new Date(ms)); // 2026-12-15
export const kyivHour = (ms = Date.now()) =>
  Number(new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Kyiv', hour: '2-digit', hourCycle: 'h23' }).format(new Date(ms)));
const weekday = (ymd) => (new Date(ymd + 'T12:00:00Z').getUTCDay() + 6) % 7; // 0 = Monday
export function kyivDays(now = Date.now()) {
  const today = kyivDate(now);
  const tomorrow = kyivDate(new Date(today + 'T12:00:00Z').getTime() + 86400000);
  return { today, tomorrow, todayIdx: weekday(today), tomorrowIdx: weekday(tomorrow) };
}

// --- Fetching (with ETag, so an unchanged GitHub file costs nothing) -----------

const cache = new Map(); // url → { etag, body }
async function getJson(url, text = false, encoding = '') {
  const prev = cache.get(url);
  const headers = { 'User-Agent': UA, Accept: text ? 'text/html' : 'application/json' };
  if (prev?.etag) headers['If-None-Match'] = prev.etag;
  const res = await fetch(url, { headers, signal: AbortSignal.timeout(20000) });
  if (res.status === 304 && prev) return prev.body;
  if (!res.ok) {
    const err = new Error(`HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  const body = text ? (encoding ? new TextDecoder(encoding).decode(await res.arrayBuffer()) : await res.text()) : await res.json();
  cache.set(url, { etag: res.headers.get('etag'), body });
  return body;
}

// --- Converting -----------------------------------------------------------------

// Adjacent slots of the same type become one.
function merge(slots) {
  const out = [];
  for (const s of slots.sort((a, b) => a.s - b.s)) {
    const last = out[out.length - 1];
    if (last && last.t === s.t && last.e === s.s) last.e = s.e;
    else out.push({ ...s });
  }
  return out;
}

// Yasno: { "1.1": { today: { slots: [{start, end, type}], date, status }, tomorrow, updatedOn } }
function fromYasno(data, days) {
  const queues = new Map();
  let updated = 0;
  for (const [n, q] of Object.entries(data)) {
    const d = {};
    for (const [which, idx, ymd] of [['today', days.todayIdx, days.today], ['tomorrow', days.tomorrowIdx, days.tomorrow]]) {
      const day = q[which];
      if (!day || day.status !== 'ScheduleApplies' || !String(day.date).startsWith(ymd)) continue;
      d[idx] = merge((day.slots || [])
        .filter((s) => s.type !== 'NotPlanned')
        .map((s) => ({ s: s.start, e: s.end, t: s.type === 'Definite' ? 'D' : 'P' })));
    }
    queues.set(n, d);
    updated = Math.max(updated, Date.parse(q.updatedOn) || 0);
  }
  return { queues, updated };
}

// GitHub: { fact: { data: { "<unix sec of the day>": { "GPV1.1": { "1": "yes"|"no"|"first"|... } } } } }
// Hour "1" is 00:00–01:00. first/second = the first/second half of the hour.
// One word per hour cannot say "possible, then outage" (official sites draw
// 09:00–09:30 possible, 09:30–10:00 outage; GitHub writes only "mfirst").
// Outages are one block with "possible" at its edges, so the silent half of
// a "possible" hour is an outage when it touches an outage half next to it.
// Checked against the official Poltava site: 0 of 12 queues matched as is, 11 with this.
export function githubHalves(hours) {
  const HALVES = { yes: '..', no: 'DD', first: 'D.', second: '.D', maybe: 'PP', mfirst: 'P.', msecond: '.P' };
  const cells = [];
  for (let h = 1; h <= 24; h++) cells.push(...(HALVES[String(hours[h] ?? 'yes').toLowerCase()] || '..'));
  for (let h = 0; h < 24; h++) {
    const v = String(hours[h + 1] ?? 'yes').toLowerCase();
    if (v === 'mfirst' && cells[2 * h + 2] === 'D') cells[2 * h + 1] = 'D';
    if (v === 'msecond' && cells[2 * h - 1] === 'D') cells[2 * h] = 'D';
  }
  return cells;
}

function halfHoursToSlots(cells) {
  const slots = [];
  cells.forEach((t, i) => { if (t !== '.') slots.push({ s: i * 30, e: i * 30 + 30, t }); });
  return merge(slots);
}

function fromGithub(data, days) {
  const queues = new Map();
  for (const [ts, groups] of Object.entries(data?.fact?.data || {})) {
    const ymd = kyivDate(Number(ts) * 1000);
    const idx = ymd === days.today ? days.todayIdx : ymd === days.tomorrow ? days.tomorrowIdx : null;
    if (idx === null) continue;
    for (const [name, hours] of Object.entries(groups)) {
      const n = name.replace(/^GPV/, '');
      const slots = halfHoursToSlots(githubHalves(hours));
      if (!queues.has(n)) queues.set(n, {});
      queues.get(n)[idx] = merge(slots);
    }
  }
  return { queues, updated: Date.parse(data?.lastUpdated) || 0 };
}

// DTEK: the "Відключення" page carries the same table the site draws, as
// "DisconSchedule.fact = {data:{...}, update:"15.12.2026 12:55"}" (the format GitHub 1 copies).
function fromDtek(page, days) {
  const m = page.match(/DisconSchedule\.fact\s*=\s*(\{.*?\})\s*<\/script>/s);
  if (!m) throw new Error(page.length < 5000 ? 'сайт показав перевірку на бота замість сторінки' : 'не знайшов таблиці графіка на сторінці');
  const fact = JSON.parse(m[1].replace(/;\s*$/, ''));
  const u = String(fact.update || '').match(/(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}:\d{2})/);
  const parsed = fromGithub({ fact }, days);
  parsed.updated = u ? Date.parse(`${u[3]}-${u[2]}-${u[1]}T${u[4]}:00+02:00`) || 0 : 0;
  return parsed;
}

// --- Text published by the oblenergo itself -------------------------------------

const htmlToText = (h) => String(h || '')
  .replace(/<(script|style)[\s\S]*?<\/\1>/gi, '')
  .replace(/<br\s*\/?>|<\/(p|div|li|h\d|tr)>/gi, '\n')
  .replace(/<[^>]+>/g, '')
  .replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&#0?39;|&rsquo;/g, "'").replace(/&quot;|&laquo;|&raquo;/g, '"')
  .replace(/&#(\d+);/g, (_, n) => String.fromCharCode(n));
const minutes = (hhmm) => { const [h, m] = hhmm.split(':').map(Number); return h * 60 + m; };
// "09:30 – 12:00, 16:00 – 20:00" or "з 09:30 до 12:00, з 16:00 до 20:00"
function ranges(text) {
  const out = [];
  for (const m of text.matchAll(/(\d{1,2}:\d{2})\s*(?:–|—|-|до)\s*(\d{1,2}:\d{2})/g)) {
    const s = minutes(m[1]), e = m[2] === '23:59' ? 1440 : minutes(m[2]);
    if (e > s && e <= 1440) out.push({ s, e, t: 'D' });
  }
  return merge(out);
}

// Lviv: one entry for today and one for tomorrow, each a text like
// "Графік погодинних відключень на 15.12.2026 … Група 1.1. Електроенергії немає з 09:30 до 12:00, з 16:00 до 20:00."
async function fromLoe(days) {
  const queues = new Map();
  let updated = 0;
  for (const url of [LOE.today, LOE.tomorrow]) {
    const item = await getJson(url);
    const text = htmlToText(item.rawHtml);
    const date = text.match(/на\s+(\d{2})\.(\d{2})\.(\d{4})/);
    if (!date) continue; // tomorrow is empty until it is published
    const ymd = `${date[3]}-${date[2]}-${date[1]}`;
    const idx = ymd === days.today ? days.todayIdx : ymd === days.tomorrow ? days.tomorrowIdx : null;
    if (idx === null) continue;
    const at = text.match(/станом на\s+(\d{2}:\d{2})\s+(\d{2})\.(\d{2})\.(\d{4})/);
    if (at) updated = Math.max(updated, Date.parse(`${at[4]}-${at[3]}-${at[2]}T${at[1]}:00+02:00`) || 0);
    for (const line of text.split('\n')) {
      const m = line.match(/Груп[аи]\s+(\d+\.\d+)\.?\s*(.*)/);
      if (!m) continue;
      if (!queues.has(m[1])) queues.set(m[1], {});
      queues.get(m[1])[idx] = /немає/i.test(m[2]) ? ranges(m[2]) : [];
    }
  }
  return { queues, updated };
}

// Zaporizhzhia: a page of posts, newest first. A post starts with a heading
// like "ОНОВЛЕНО ГПВ НА 15 ГРУДНЯ … (оновлено 05:14)" and lists "1.1: 01:00 – 06:00, …".
// For every date the newest post with a list wins; a forecast has no list.
const MONTHS = ['січня', 'лютого', 'березня', 'квітня', 'травня', 'червня', 'липня', 'серпня', 'вересня', 'жовтня', 'листопада', 'грудня'];
const MONTH_RE = new RegExp(`(\\d{1,2})\\s+(${MONTHS.join('|')})`, 'i');
function zoeDate(day, month, days) {
  const m = MONTHS.indexOf(month.toLowerCase()) + 1;
  for (const ymd of [days.today, days.tomorrow]) {
    if (Number(ymd.slice(5, 7)) === m && Number(ymd.slice(8, 10)) === Number(day)) return ymd;
  }
  return null;
}
function fromZoe(page, days) {
  const posts = [];
  for (const raw of htmlToText(page).split('\n')) {
    const line = raw.trim();
    if (!line) continue;
    // The heading is in capitals, except "(оновлено 05:14)" at its end.
    const head = line.replace(/\([^)]*\)/g, '');
    const heading = /ГПВ/.test(head) && head === head.toUpperCase() && MONTH_RE.test(head);
    if (heading) {
      const [, day, month] = line.match(MONTH_RE);
      posts.push({ ymd: zoeDate(day, month, days), title: line, queues: new Map() });
      continue;
    }
    const q = line.match(/^(\d\.\d)\s*[:.]\s*(.*)$/);
    // Only the first list in a post counts, so a misread heading cannot mix posts.
    if (q && posts.length && !posts[posts.length - 1].queues.has(q[1])) posts[posts.length - 1].queues.set(q[1], ranges(q[2]));
  }
  const queues = new Map();
  let updated = 0;
  for (const [ymd, idx] of [[days.today, days.todayIdx], [days.tomorrow, days.tomorrowIdx]]) {
    const post = posts.find((p) => p.ymd === ymd && !/ПРОГНОЗ/.test(p.title) && (p.queues.size || /НЕ\s+(ЗАСТОСОВУ|БУДУТЬ|ДІЯТИМУТЬ)/.test(p.title)));
    if (!post) continue;
    const at = post.title.match(/оновлено\s+(\d{1,2}:\d{2})/i);
    if (at) updated = Math.max(updated, Date.parse(`${ymd}T${at[1].padStart(5, '0')}:00+02:00`) || 0);
    for (const n of ['1.1', '1.2', '2.1', '2.2', '3.1', '3.2', '4.1', '4.2', '5.1', '5.2', '6.1', '6.2']) {
      if (!queues.has(n)) queues.set(n, {});
      queues.get(n)[idx] = post.queues.get(n) ?? [];
    }
  }
  return { queues, updated };
}

const QUEUES = ['1.1', '1.2', '2.1', '2.2', '3.1', '3.2', '4.1', '4.2', '5.1', '5.2', '6.1', '6.2'];
const CANCELLED = /не\s+(?:буде\s+|будуть\s+)?(застосов|діятим)/i;
function dayIndex(day, month, days) {
  const ymd = zoeDate(day, month, days);
  return ymd === days.today ? days.todayIdx : ymd === days.tomorrow ? days.tomorrowIdx : null;
}

// Poltava: a block per day, "… <b>15 грудня 2026 року</b> …" and a table whose
// half-hour cells say "1.1: 03:00–03:30 — «Вимкнено», електроенергія відсутня".
// gpv-s2 = off, gpv-s3 = switching time ("може не бути") → possible.
function fromPoe(page, days) {
  const queues = new Map();
  for (const block of page.split(/class="gpvinfodetail"/).slice(1)) {
    const date = block.match(MONTH_RE);
    if (!date) continue;
    const idx = dayIndex(date[1], date[2], days);
    if (idx === null) continue;
    const off = new Map(QUEUES.map((n) => [n, new Map()]));
    let cells = 0;
    for (const m of block.matchAll(/class="[^"]*gpv-s(\d)[^"]*"\s+title="(\d\.\d):\s*(\d{2}:\d{2})[–-](\d{2}:\d{2})/g)) {
      cells++;
      const [, st, n, a, b] = m;
      if (!off.has(n) || st === '1') continue;
      off.get(n).set(a, { s: minutes(a), e: b === '00:00' ? 1440 : minutes(b), t: st === '2' ? 'D' : 'P' });
    }
    if (!cells && !CANCELLED.test(htmlToText(block))) continue;
    for (const n of QUEUES) {
      if (!queues.has(n)) queues.set(n, {});
      queues.get(n)[idx] = merge([...off.get(n).values()]);
    }
  }
  return { queues, updated: 0 };
}

// Cherkasy: the news list, newest first. For each date the newest post titled
// "… графік погодинних відключень (ГПВ) на 15 грудня" is read; its text lists
// "1.1 13:00 - 16:00, 18:00 - 21:00 …" (split by tags, so tags become spaces).
async function fromCoe(listUrl, days) {
  const list = await getJson(listUrl, true);
  const queues = new Map();
  let updated = 0;
  const seen = new Set();
  const posts = [];
  for (const m of list.matchAll(/href="(\/media\/[^"]+)"[^>]*>([^<]+)</g)) {
    const title = m[2].trim();
    if (!/ГПВ|погодинн/i.test(title)) continue;
    const date = title.match(MONTH_RE);
    if (!date) continue;
    const idx = dayIndex(date[1], date[2], days);
    if (idx === null || seen.has(idx)) continue;
    seen.add(idx);
    const page = await getJson(COE + m[1], true);
    const body = page.slice(page.indexOf('<h1'))
      .replace(/<(script|style)[\s\S]*?<\/\1>/gi, '')
      .replace(/<[^>]+>/g, ' ')
      .replace(/&nbsp;/g, ' ')
      .replace(/(\d{1,2})\s*:\s*(\d{2})/g, '$1:$2')
      .replace(/\s+/g, ' ');
    const at = page.replace(/<[^>]+>/g, ' ').match(/(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}:\d{2})/);
    if (at) updated = Math.max(updated, Date.parse(`${at[3]}-${at[2]}-${at[1]}T${at[4]}:00+02:00`) || 0);
    const found = new Map();
    for (const q of body.matchAll(/(?<![\d.])([1-6]\.[12])(?![\d.])\s*:?\s*((?:\d{1,2}:\d{2}\s*[-–—]\s*\d{1,2}:\d{2}[\s,;]*)+)/g)) {
      if (!found.has(q[1])) found.set(q[1], ranges(q[2]));
    }
    if (!found.size && !CANCELLED.test(title + ' ' + body)) { seen.delete(idx); continue; }
    posts.push({ t: `Новина на ${idx === days.todayIdx ? 'сьогодні' : 'завтра'}: «${title}»`, u: COE + m[1] });
    for (const n of QUEUES) {
      if (!queues.has(n)) queues.set(n, {});
      queues.get(n)[idx] = found.get(n) ?? [];
    }
  }
  return { queues, updated, links: posts };
}

// Khmelnytskyi: one page of posts, newest first. A post starts with
// "За розпорядженням … 15.12.2026 р. … (ГПВ) (оновлення, 08:50)." and lists
// "Підчерга 1.1 – 01:00-04:00; 06:00-10:00; 14:00-18:00."
function fromHoe(page, days) {
  const posts = [];
  for (const raw of htmlToText(page).split('\n')) {
    const line = raw.trim();
    if (!line) continue;
    const date = line.match(/(\d{2})\.(\d{2})\.(\d{4})/);
    if (date && /ГПВ|погодинн/i.test(line) && !/Підчерга/i.test(line)) {
      const at = line.match(/оновлення,?\s*(\d{1,2}:\d{2})/i);
      posts.push({ ymd: `${date[3]}-${date[2]}-${date[1]}`, title: line, at: at?.[1], queues: new Map() });
      continue;
    }
    if (!posts.length) continue;
    const post = posts[posts.length - 1];
    for (const q of line.matchAll(/(?:Під)?черга\s+(\d\.\d)\s*[–—:-]\s*([^П]*)/gi)) {
      if (!post.queues.has(q[1])) post.queues.set(q[1], ranges(q[2]));
    }
  }
  const queues = new Map();
  let updated = 0;
  for (const [ymd, idx] of [[days.today, days.todayIdx], [days.tomorrow, days.tomorrowIdx]]) {
    const post = posts.find((p) => p.ymd === ymd && (p.queues.size || CANCELLED.test(p.title)));
    if (!post) continue;
    if (post.at) updated = Math.max(updated, Date.parse(`${ymd}T${post.at.padStart(5, '0')}:00+02:00`) || 0);
    for (const n of QUEUES) {
      if (!queues.has(n)) queues.set(n, {});
      queues.get(n)[idx] = post.queues.get(n) ?? [];
    }
  }
  return { queues, updated };
}

// Rivne: a table with a row per date ("15.12.2026") and a column per queue
// (1.1 … 6.2), each cell like "06:00 - 10:00<br>14:00 - 18:00".
// "Очікується" = not published yet.
function fromRoe(page, days) {
  const start = page.indexOf('fetched-data-container');
  if (start < 0) return { queues: new Map(), updated: 0 };
  const table = page.slice(start, page.indexOf('</table>', start));
  const queues = new Map();
  let order = null;
  for (const row of table.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)) {
    const cells = [...row[1].matchAll(/<td[^>]*>([\s\S]*?)<\/td>/g)].map((c) => htmlToText(c[1].replace(/<br\s*\/?>/gi, ' ')).replace(/\s+/g, ' ').trim());
    if (cells[0] === 'Підчерга') { order = cells.slice(1); continue; }
    const date = cells[0]?.match(/^(\d{2})\.(\d{2})\.(\d{4})$/);
    if (!date || !order) continue;
    const ymd = `${date[3]}-${date[2]}-${date[1]}`;
    const idx = ymd === days.today ? days.todayIdx : ymd === days.tomorrow ? days.tomorrowIdx : null;
    if (idx === null || cells.slice(1).some((c) => /Очіку/i.test(c))) continue;
    order.forEach((n, i) => {
      if (!QUEUES.includes(n)) return;
      if (!queues.has(n)) queues.set(n, {});
      queues.get(n)[idx] = ranges(cells[i + 1] || '');
    });
  }
  const at = page.slice(start).match(/Оновлено:\s*(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}:\d{2})/);
  return { queues, updated: at ? Date.parse(`${at[3]}-${at[2]}-${at[1]}T${at[4]}:00+02:00`) || 0 : 0 };
}

// Ivano-Frankivsk: the oblenergo's own schedule service, one request per queue.
// Answer: [{eventDate:"15.12.2026", queues:{"1.1":[{from:"10:00",to:"12:30"}]},
// scheduleApprovedSince:"15.12.2026 13:32"}]. An empty list = no outages that
// day; a date that is missing = not published yet.
async function fromIfoe(base, days) {
  const queues = new Map();
  let updated = 0;
  const answers = await Promise.all(QUEUES.map((n) => getJson(base + n).then((a) => [n, a])));
  for (const [n, list] of answers) {
    for (const day of Array.isArray(list) ? list : []) {
      const d = String(day.eventDate || '').match(/^(\d{2})\.(\d{2})\.(\d{4})$/);
      if (!d) continue;
      const ymd = `${d[3]}-${d[2]}-${d[1]}`;
      const idx = ymd === days.today ? days.todayIdx : ymd === days.tomorrow ? days.tomorrowIdx : null;
      const slots = day.queues?.[n];
      if (idx === null || !Array.isArray(slots)) continue;
      if (!queues.has(n)) queues.set(n, {});
      queues.get(n)[idx] = merge(slots.map((x) => ({ s: minutes(x.from), e: x.to === '24:00' || x.to === '23:59' || x.to === '00:00' ? 1440 : minutes(x.to), t: 'D' })));
      const at = String(day.scheduleApprovedSince || '').match(/^(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}:\d{2})/);
      if (at) updated = Math.max(updated, Date.parse(`${at[3]}-${at[2]}-${at[1]}T${at[4]}:00+02:00`) || 0);
    }
  }
  return { queues, updated };
}

// Zhytomyr: a windows-1251 page with a table. The first row holds the dates
// (each spans 48 half-hour columns); each queue row has its label ("1.1") and
// then one coloured cell per half hour: white = power, red = outage.
// Telegram channel (public t.me/s page): the newest post for each date, lines
// "Черга 1.1: 00-02, 04-05:30, 22-24". An empty line after the colon = no outages.
function fromTelegram(page, days) {
  const queues = new Map();
  const latest = new Map();
  for (const part of page.split('tgme_widget_message_wrap').slice(1)) {
    const body = part.match(/<div class="tgme_widget_message_text[^>]*>([\s\S]*?)<\/div>/)?.[1];
    const at = Date.parse(part.match(/<time datetime="([^"]+)"/)?.[1] || '');
    if (!body || !at) continue;
    const text = htmlToText(body.replace(/<br\s*\/?>/g, '\n'));
    const d = text.match(/(\d{2})\.(\d{2})\.(\d{4})/);
    if (!d || !/ГПВ|погодинних відключень/.test(text) || !/Черга\s+\d\.\d\s*:/.test(text)) continue;
    const ymd = `${d[3]}-${d[2]}-${d[1]}`;
    if (!latest.has(ymd) || latest.get(ymd).at < at) latest.set(ymd, { at, text });
  }
  let updated = 0;
  const hm = (t) => { const [h, m = '0'] = t.split(':'); return Number(h) * 60 + Number(m); };
  for (const [ymd, { at, text }] of latest) {
    const idx = ymd === days.today ? days.todayIdx : ymd === days.tomorrow ? days.tomorrowIdx : null;
    if (idx === null) continue;
    updated = Math.max(updated, at);
    for (const line of text.matchAll(/Черга\s+(\d\.\d)\s*:([^\n]*)/g)) {
      const slots = [];
      for (const r of line[2].matchAll(/(\d{1,2}(?::\d{2})?)\s*[-–—]\s*(\d{1,2}(?::\d{2})?)/g)) {
        const s0 = hm(r[1]), e0 = hm(r[2]);
        if (!(s0 >= 0 && e0 <= 1440 && e0 > s0)) throw new Error(`черга ${line[1]}: незрозумілий проміжок «${r[0]}»`);
        slots.push({ s: s0, e: e0, t: 'D' });
      }
      if (!queues.has(line[1])) queues.set(line[1], {});
      queues.get(line[1])[idx] = merge(slots);
    }
  }
  return { queues, updated };
}

// Chernivtsi: <ul><p>15.12.2026</p> … </ul> then <div id="infN"> with 48 cells (в / мз / з).
function fromCvoe(page, days) {
  const queues = new Map();
  const marks = [...page.matchAll(/<ul>\s*<p>\s*(\d{2})\.(\d{2})\.(\d{4})\s*<\/p>/g)];
  marks.forEach((m, k) => {
    const ymd = `${m[3]}-${m[2]}-${m[1]}`;
    const idx = ymd === days.today ? days.todayIdx : ymd === days.tomorrow ? days.tomorrowIdx : null;
    if (idx === null) return;
    const part = page.slice(m.index, marks[k + 1]?.index ?? page.length);
    for (const row of part.matchAll(/<div id="inf(\d+)"[^>]*>([\s\S]*?)<\/div>/g)) {
      const cells = [...row[2].matchAll(/<[a-z]+>([^<]*)<\/[a-z]+>/g)].map((c) => c[1].trim().toLowerCase());
      if (cells.length !== 48) throw new Error(`група ${row[1]}: ${cells.length} клітинок замість 48`);
      const slots = [];
      cells.forEach((c, i) => {
        if (c === 'з') return;
        if (c !== 'в' && c !== 'мз') throw new Error(`невідома позначка «${c}»`);
        slots.push({ s: i * 30, e: i * 30 + 30, t: c === 'в' ? 'D' : 'P' });
      });
      if (!queues.has(row[1])) queues.set(row[1], {});
      queues.get(row[1])[idx] = merge(slots);
    }
  });
  const at = page.match(/id="gsv_t"[\s\S]*?(\d{2})\.(\d{2})\.(\d{4})[\s\S]*?станом на\s*(?:<b>)?\s*(\d{2}:\d{2})/);
  return { queues, updated: at ? Date.parse(`${at[3]}-${at[2]}-${at[1]}T${at[4]}:00+02:00`) || 0 : 0 };
}

// Mykolaiv: /api/v2/schedule/active = days, each with {time_series_id, outage_queue_id, type};
// time-series = the half hours, outage-queue/by-type/3 = queues 1.1–6.2.
async function fromMkoe(days) {
  const [active, series, queueList] = await Promise.all([
    getJson(MKOE + '/api/v2/schedule/active'), getJson(MKOE + '/api/schedule/time-series'), getJson(MKOE + '/api/outage-queue/by-type/3'),
  ]);
  const slotOf = new Map(series.map((t) => { const [h, m] = t.start.split(':').map(Number); return [t.id, h * 60 + m]; }));
  const nameOf = new Map(queueList.map((q) => [q.id, q.name]));
  const queues = new Map();
  let updated = 0;
  for (const day of active) {
    const ymd = new Date(Date.parse(day.from) + 60e3).toLocaleDateString('sv-SE', { timeZone: 'Europe/Kyiv' });
    const idx = ymd === days.today ? days.todayIdx : ymd === days.tomorrow ? days.tomorrowIdx : null;
    if (idx === null) continue;
    const byQueue = new Map([...nameOf.values()].map((n) => [n, []]));
    for (const x of day.series) {
      const n = nameOf.get(x.outage_queue_id), s0 = slotOf.get(x.time_series_id);
      if (!n || s0 === undefined) continue;
      if (!/^(OFF|SURE_OFF|PROBABLY_OFF)$/.test(x.type)) throw new Error(`невідомий тип «${x.type}»`);
      byQueue.get(n).push({ s: s0, e: s0 + 30, t: x.type === 'PROBABLY_OFF' ? 'P' : 'D' });
      updated = Math.max(updated, Date.parse(x.updated_at) || 0);
    }
    for (const [n, slots] of byQueue) {
      if (!queues.has(n)) queues.set(n, {});
      // D wins over P when both are given for the same half hour.
      const best = new Map();
      for (const sl of slots) if (!best.has(sl.s) || sl.t === 'D') best.set(sl.s, sl);
      queues.get(n)[idx] = merge([...best.values()]);
    }
  }
  return { queues, updated };
}

function fromZtoe(page, days) {
  const start = page.indexOf('Графіки погодинних відключень</h3>');
  const queues = new Map();
  if (start < 0) return { queues, updated: 0 };
  const table = page.slice(start).match(/<table x:str[\s\S]*?<\/table>/)?.[0] || '';
  const rows = [...table.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)].map((r) => [...r[1].matchAll(/<td([^>]*)>([\s\S]*?)<\/td>/g)]);
  const dates = [];
  for (const row of rows) for (const c of row) {
    const d = htmlToText(c[2]).trim().match(/^(\d{2})\.(\d{2})\.(\d{4})$/);
    if (d && /colspan="48"/.test(c[1])) dates.push(`${d[3]}-${d[2]}-${d[1]}`);
  }
  for (const row of rows) {
    const at = row.findIndex((c) => /^\d\.\d$/.test(htmlToText(c[2]).trim()));
    if (at < 0) continue;
    const n = htmlToText(row[at][2]).trim();
    if (!QUEUES.includes(n)) continue;
    const cells = row.slice(at + 1).map((c) => (c[1].match(/background:\s*([^;"]+)/i) || [])[1]).filter(Boolean).map((x) => x.trim().toLowerCase());
    dates.forEach((ymd, k) => {
      const idx = ymd === days.today ? days.todayIdx : ymd === days.tomorrow ? days.tomorrowIdx : null;
      const half = cells.slice(k * 48, k * 48 + 48);
      if (idx === null || half.length < 48) return;
      const slots = [];
      half.forEach((col, i) => {
        if (col === 'white' || col === '#ffffff' || col === '#fff') return;
        slots.push({ s: i * 30, e: i * 30 + 30, t: /^#ff(0000|3333)$|^red$/.test(col) ? 'D' : 'P' });
      });
      if (!queues.has(n)) queues.set(n, {});
      queues.get(n)[idx] = merge(slots);
    });
  }
  const at = page.match(/Дата оновлення інформації\s*-\s*(\d{2}:\d{2})\s+(\d{2})\.(\d{2})\.(\d{4})/);
  return { queues, updated: at ? Date.parse(`${at[4]}-${at[3]}-${at[2]}T${at[1]}:00+02:00`) || 0 : 0 };
}

// --- One region -------------------------------------------------------------------

// Reads the region's sources in order and returns the first that answers.
// Network errors in plain words.
function plain(e) {
  if (e.name === 'TimeoutError' || e.name === 'AbortError') return 'сайт не відповів за 20 секунд';
  if (e.message === 'fetch failed') {
    const code = e.cause?.code || '';
    if (/ENOTFOUND|EAI_AGAIN/.test(code)) return 'немає зв\'язку: не вдалося знайти сайт (інтернет або адреса)';
    if (/ECONNREFUSED|ECONNRESET|UND_ERR_SOCKET/.test(code)) return 'сайт обірвав з\'єднання';
    if (/CERT|SSL|TLS/i.test(code)) return 'проблема з сертифікатом сайту';
    return `немає зв'язку з сайтом (інтернет або сайт не відповів${code ? ', ' + code : ''})`;
  }
  return e.message;
}

// DTEK sites show a bot check when asked too often, so their page is fetched
// at most once in 5 minutes (in between the last page is reused), and after a
// bot check the site is left alone for an hour (the backup source is used).
const DTEK_EVERY = 5 * 60e3, DTEK_PAUSE = 60 * 60e3;
const dtekGate = new Map();
export const sourcePauses = () => Object.fromEntries([...dtekGate].filter(([, g]) => g.pausedUntil > Date.now()).map(([u, g]) => [u, g.pausedUntil]));
export function restorePauses(saved) { for (const [u, until] of Object.entries(saved || {})) if (until > Date.now()) dtekGate.set(u, { pausedUntil: until }); }
async function dtekPage(url, now) {
  const g = dtekGate.get(url) || {};
  if (g.pausedUntil > now) throw new Error(`сайт показав перевірку на бота, не чіпаю його до ${new Date(g.pausedUntil).toLocaleTimeString('uk-UA', { timeZone: 'Europe/Kyiv', hour: '2-digit', minute: '2-digit' })}`);
  if (g.page && now - g.at < DTEK_EVERY) return g.page;
  const page = await getJson(url, true);
  if (!/DisconSchedule\.fact/.test(page) && page.length < 5000) {
    dtekGate.set(url, { pausedUntil: now + DTEK_PAUSE });
    throw new Error('сайт показав перевірку на бота замість сторінки; пауза на годину');
  }
  dtekGate.set(url, { page, at: now });
  return page;
}

const OFFICIAL_EVERY = 5 * 60e3;
const officialCache = new Map();
// When each official site was last really asked. Kept in state.json, so neither a
// restart nor anything on the page can make the program ask more often than once in 5 min.
const lastRead = new Map();
export const readTimes = () => Object.fromEntries([...lastRead].filter(([, t]) => Date.now() - t < OFFICIAL_EVERY));
export function restoreReadTimes(saved) { for (const [u, t] of Object.entries(saved || {})) lastRead.set(u, t); }
// Until when the region's first official source must not be asked (0 = may ask now).
export function restingUntil(region, now = Date.now()) {
  const src = region.sources[0];
  if (src.kind === 'gh' || officialCache.has(src.url) && now - officialCache.get(src.url).at < OFFICIAL_EVERY) return 0;
  const t = lastRead.get(src.url);
  return t && now - t < OFFICIAL_EVERY ? t + OFFICIAL_EVERY : 0;
}

export async function fetchRegion(region, now = Date.now()) {
  const days = kyivDays(now);
  const errors = [];
  for (const src of region.sources) {
    try {
      // Official sites (everything except GitHub) are read at most once in 5 minutes;
      // in between the last good result is reused. GitHub is read every time.
      const hit = src.kind !== 'gh' && officialCache.get(src.url);
      if (hit && hit.day === days.today && now - hit.at < OFFICIAL_EVERY) return { ...hit.parsed, source: src.label, url: src.url, days, errors, readAt: hit.at, nextReadAt: hit.at + OFFICIAL_EVERY };
      if (src.kind !== 'gh') {
        const t = lastRead.get(src.url);
        if (t && now - t < OFFICIAL_EVERY) throw new Error(`сайт читали ${Math.round((now - t) / 60e3)} хв тому, раніше ніж за 5 хв не питаю`);
        lastRead.set(src.url, now);
      }
      let parsed;
      if (src.kind === 'loe') parsed = await fromLoe(days);
      else if (src.kind === 'zoe') parsed = fromZoe(await getJson(src.url, true), days);
      else if (src.kind === 'poe') parsed = fromPoe(await getJson(src.url, true), days);
      else if (src.kind === 'coe') parsed = await fromCoe(src.url, days);
      else if (src.kind === 'hoe') parsed = fromHoe(await getJson(src.url, true), days);
      else if (src.kind === 'roe') parsed = fromRoe(await getJson(src.url, true), days);
      else if (src.kind === 'ifoe') parsed = await fromIfoe(src.url, days);
      else if (src.kind === 'dtek') parsed = fromDtek(await dtekPage(src.url, now), days);
      else if (src.kind === 'tg') parsed = fromTelegram(await getJson(src.url, true), days);
      else if (src.kind === 'cvoe') parsed = fromCvoe(await getJson(src.url, true), days);
      else if (src.kind === 'mkoe') parsed = await fromMkoe(days);
      else if (src.kind === 'ztoe') parsed = fromZtoe(await getJson(src.url, true, 'windows-1251'), days);
      else {
        const data = await getJson(src.url);
        parsed = src.kind === 'yasno' ? fromYasno(data, days) : fromGithub(data, days);
      }
      // A site that answered but gave no schedule at all is treated as a failure,
      // so the next source is tried (a changed page must not look like "no outages").
      if (!parsed.queues.size) throw new Error('не знайшов графіка на сторінці');
      if (src.kind !== 'gh') officialCache.set(src.url, { parsed, day: days.today, at: now });
      parsed.readAt = now;
      parsed.nextReadAt = src.kind !== 'gh' ? now + OFFICIAL_EVERY : null;
      return { ...parsed, source: src.label, url: src.url, days, errors };
    } catch (e) {
      errors.push(`${src.label}: ${plain(e)}`);
    }
  }
  return { error: errors.join('; '), errors, days };
}

// Our JSON for the region: the queue list (ids, numbers) from our file, the days
// from the source. Queues the source does not have are listed in `missing`.
export function buildJson(template, parsed, now = Date.now()) {
  const missing = [];
  const c = parsed.updated || now;
  const groups = template.map((g) => {
    const d = parsed.queues.get(String(g.n).trim());
    if (!d) missing.push(g.n);
    return { id: g.id, n: g.n, c, d: d ? { ...d } : {} };
  });
  // Queues the source has but our list does not: new queues to add in the admin.
  const ours = new Set(template.map((g) => String(g.n).trim()));
  const extra = [...parsed.queues.keys()].filter((n) => !ours.has(n))
    .sort((a, b) => a.localeCompare(b, 'uk', { numeric: true }));
  const has = (idx) => groups.some((g) => Array.isArray(g.d[idx]));
  return {
    groups,
    missing,
    extra,
    today: has(parsed.days.todayIdx),
    tomorrow: has(parsed.days.tomorrowIdx),
  };
}
