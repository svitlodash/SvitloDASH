#!/usr/bin/env node
// Fetch unified schedule JSON for one region (or all) and print to stdout.
// Usage:
//   node svitlo-watcher/fetch.mjs --list
//   node svitlo-watcher/fetch.mjs --region ternopilRegionGroups
//   node svitlo-watcher/fetch.mjs --all
import { REGIONS, fetchRegion, kyivDays } from './sources.mjs';

const args = process.argv.slice(2);
const getArg = (name) => { const i = args.indexOf(name); return i >= 0 ? args[i + 1] : null; };
const has = (name) => args.includes(name);

if (has('--list')) {
  console.log(JSON.stringify(REGIONS.map(r => ({ key: r.key, name: r.name, sources: r.sources.map(s => ({ kind: s.kind, label: s.label, url: s.url })), note: r.note || null })), null, 2));
  process.exit(0);
}

const wantAll = has('--all');
const key = getArg('--region');
const now = Date.now();
const days = kyivDays(now);

const selected = wantAll ? REGIONS : REGIONS.filter(r => r.key === key);
if (!selected.length) {
  console.error(JSON.stringify({ ok: false, error: 'Region not found. Use --list.', key }));
  process.exit(2);
}

function groupsFromParsed(region, parsed) {
  const c = parsed.updated || now;
  const names = [...parsed.queues.keys()].sort((a, b) => String(a).localeCompare(String(b), 'uk', { numeric: true }));
  return names.map(n => ({ id: region.key + String(n), n: String(n), c, d: { ...(parsed.queues.get(n) || {}) } }));
}

const out = {};
for (const region of selected) {
  try {
    const parsed = await fetchRegion(region, now);
    if (parsed.error) {
      out[region.key] = { ok: false, name: region.name, error: parsed.error, errors: parsed.errors || [] };
    } else {
      out[region.key] = {
        ok: true,
        name: region.name,
        source: parsed.source,
        url: parsed.url,
        days: parsed.days,
        groups: groupsFromParsed(region, parsed),
      };
    }
  } catch (e) {
    out[region.key] = { ok: false, name: region.name, error: String(e && e.message || e) };
  }
}

if (!wantAll) {
  const only = out[key];
  console.log(JSON.stringify(only, null, 2));
} else {
  console.log(JSON.stringify({ ok: true, days, regions: out }, null, 2));
}
