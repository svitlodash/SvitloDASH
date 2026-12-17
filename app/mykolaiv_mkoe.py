"""Парсер графіків Миколаївобленерго (MKOE) — як у svitlo-watcher/sources.mjs."""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Any

BASE = "https://off.energy.mk.ua"
HEADERS = {"User-Agent": "svitlo/1.0", "Accept": "application/json"}


def _get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _fmt(m: int) -> str:
    if m >= 1440:
        return "24:00"
    return f"{m // 60:02d}:{m % 60:02d}"


def _merge(ranges: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    out = []
    for s, e, t in sorted(ranges, key=lambda x: x[0]):
        if s >= e:
            continue
        if out and out[-1][2] == t and out[-1][1] == s:
            out[-1] = (out[-1][0], e, t)
        else:
            out.append((s, e, t))
    return out


def ranges_to_slots(outage_ranges: list[tuple[int, int, str]]) -> list[dict[str, Any]]:
    off = _merge(outage_ranges)
    slots = []
    cur = 0
    for s, e, _t in off:
        s = max(0, min(1440, s))
        e = max(0, min(1440, e))
        if s > cur:
            slots.append({"time": f"{_fmt(cur)} - {_fmt(s)}", "power": True, "from": _fmt(cur), "to": _fmt(s)})
        if e > s:
            slots.append({"time": f"{_fmt(s)} - {_fmt(e)}", "power": False, "from": _fmt(s), "to": _fmt(e)})
            cur = e
    if cur < 1440:
        slots.append({"time": f"{_fmt(cur)} - 24:00", "power": True, "from": _fmt(cur), "to": "24:00"})
    if not slots:
        slots.append({"time": "00:00 - 24:00", "power": True, "from": "00:00", "to": "24:00"})
    return slots


def _kyiv_date_from_iso(iso: str) -> str:
    # "from" is ISO; add 1 min as in JS, then convert to Kyiv date
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    dt = dt + timedelta(minutes=1)
    kyiv = dt.astimezone(timezone(timedelta(hours=2)))  # winter-safe enough; dates match local
    return kyiv.strftime("%Y-%m-%d")


def fetch_mykolaiv_schedule(today_iso: str, tomorrow_iso: str) -> dict[str, Any]:
    active = _get_json(BASE + "/api/v2/schedule/active")
    series = _get_json(BASE + "/api/schedule/time-series")
    queue_list = _get_json(BASE + "/api/outage-queue/by-type/3")

    slot_of: dict[Any, int] = {}
    for t in series:
        start = str(t.get("start") or "")
        if ":" in start:
            h, m = start.split(":")[:2]
            slot_of[t.get("id")] = int(h) * 60 + int(m)
    name_of = {q.get("id"): q.get("name") for q in queue_list}
    queues: dict[str, dict[str, list]] = {}
    updated = None

    for day in active:
        ymd = _kyiv_date_from_iso(day.get("from"))
        if ymd == today_iso:
            day_key = "today"
        elif ymd == tomorrow_iso:
            day_key = "tomorrow"
        else:
            continue
        by_queue: dict[str, list[tuple[int, int, str]]] = {n: [] for n in name_of.values() if n}
        for x in day.get("series") or []:
            n = name_of.get(x.get("outage_queue_id"))
            s0 = slot_of.get(x.get("time_series_id"))
            if not n or s0 is None:
                continue
            typ = str(x.get("type") or "")
            if typ not in ("OFF", "SURE_OFF", "PROBABLY_OFF"):
                # skip unknown types instead of crashing
                continue
            tflag = "P" if typ == "PROBABLY_OFF" else "D"
            by_queue.setdefault(n, []).append((s0, s0 + 30, tflag))
            ua = x.get("updated_at")
            if ua:
                try:
                    ts = datetime.fromisoformat(str(ua).replace("Z", "+00:00")).isoformat()
                    if not updated or ts > updated:
                        updated = ts
                except Exception:
                    pass
        for n, slots in by_queue.items():
            queues.setdefault(n, {"today": [], "tomorrow": []})
            # D wins over P for same half hour
            best: dict[int, tuple[int, int, str]] = {}
            for sl in slots:
                if sl[0] not in best or sl[2] == "D":
                    best[sl[0]] = sl
            queues[n][day_key] = ranges_to_slots(list(best.values()))
    return {"queues": queues, "updated": updated}
