"""Парсери GitHub (GH1/GH2/GH3) для областей — як у svitlo-watcher/sources.mjs."""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Any

HEADERS = {"User-Agent": "svitlo/1.0", "Accept": "application/json"}

GH1 = "https://raw.githubusercontent.com/uapowerguardkit/outage-data-ua/main/data/{name}.json"
GH2 = "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/{name}.json"
GH3 = "https://raw.githubusercontent.com/vn-progr/gpv-voe-vinnytsia/main/data/{name}.json"

# app slug -> (url, label)  (from svitlo-watcher sources.mjs)
GITHUB_SOURCES: dict[str, tuple[str, str]] = {
    "kyiv": (GH1.format(name="kyiv"), "GitHub 1"),
    "dnipropetrovska-oblast": (GH1.format(name="dnipro"), "GitHub 1"),
    "kyivska-oblast": (GH1.format(name="kyiv-region"), "GitHub 1"),
    "odeska-oblast": (GH1.format(name="odesa"), "GitHub 1"),
    "kharkivska-oblast": (GH2.format(name="Kharkivoblenerho"), "GitHub 2"),
    "poltavska-oblast": (GH2.format(name="Poltavaoblenergo"), "GitHub 2"),
    "cherkaska-oblast": (GH2.format(name="Cherkasyoblenergo"), "GitHub 2"),
    "chernihivska-oblast": (GH2.format(name="Chernihivoblenergo"), "GitHub 2"),
    "khmelnytska-oblast": (GH2.format(name="Khmelnytskoblenerho"), "GitHub 2"),
    "ivano-frankivska-oblast": (GH2.format(name="Prykarpattiaoblenerho"), "GitHub 2"),
    "rivnenska-oblast": (GH2.format(name="Rivneoblenergo"), "GitHub 2"),
    "ternopilska-oblast": (GH2.format(name="Ternopiloblenerho"), "GitHub 2"),
    "zakarpatska-oblast": (GH2.format(name="Zakarpattiaoblenerho"), "GitHub 2"),
    "zaporizka-oblast": (GH2.format(name="Zaporizhzhiaoblenergo"), "GitHub 2"),
    "zhytomyrska-oblast": (GH2.format(name="Zhytomyroblenergo"), "GitHub 2"),
    "lvivska-oblast": (GH2.format(name="Lvivoblenerho"), "GitHub 2"),
    "vinnytska-oblast": (GH3.format(name="Vinnytsiaoblenerho"), "GitHub 3"),
}


def _get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _kyiv_date(ts_ms: int) -> str:
    dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone(timedelta(hours=2)))
    return dt.strftime("%Y-%m-%d")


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


def _fmt(m: int) -> str:
    if m >= 1440:
        return "24:00"
    return f"{m // 60:02d}:{m % 60:02d}"


def github_halves(hours: dict[str, Any]) -> list[str]:
    mapping = {
        "yes": "..", "no": "DD", "first": "D.", "second": ".D",
        "maybe": "PP", "mfirst": "P.", "msecond": ".P",
    }
    cells: list[str] = []
    for h in range(1, 25):
        v = str(hours.get(str(h), hours.get(h, "yes"))).lower()
        cells.extend(list(mapping.get(v, "..")))
    for h in range(24):
        v = str(hours.get(str(h + 1), hours.get(h + 1, "yes"))).lower()
        if v == "mfirst" and (2 * h + 2) < len(cells) and cells[2 * h + 2] == "D":
            if 2 * h + 1 < len(cells):
                cells[2 * h + 1] = "D"
        if v == "msecond" and (2 * h - 1) >= 0 and cells[2 * h - 1] == "D":
            if 2 * h < len(cells):
                cells[2 * h] = "D"
    return cells


def halfhours_to_slots(cells: list[str]) -> list[dict[str, Any]]:
    ranges = []
    for i, t in enumerate(cells):
        if t != ".":
            ranges.append((i * 30, i * 30 + 30, t))
    merged = _merge(ranges)
    slots = []
    cur = 0
    for s, e, _t in merged:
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


def fetch_github_schedule(slug: str, today_iso: str, tomorrow_iso: str) -> dict[str, Any]:
    src = GITHUB_SOURCES.get(slug)
    if not src:
        return {"queues": {}, "updated": None, "error": "no github source"}
    url, label = src
    data = _get_json(url)
    queues: dict[str, dict[str, list]] = {}
    for ts, groups in ((data or {}).get("fact", {}).get("data") or {}).items():
        try:
            ts_num = int(ts)
        except Exception:
            continue
        ts_ms = ts_num * 1000 if ts_num < 10_000_000_000 else ts_num
        ymd = _kyiv_date(ts_ms)
        if ymd == today_iso:
            day_key = "today"
        elif ymd == tomorrow_iso:
            day_key = "tomorrow"
        else:
            continue
        if not isinstance(groups, dict):
            continue
        for name, hours in groups.items():
            n = str(name).replace("GPV", "").strip()
            if not isinstance(hours, dict):
                continue
            slots = halfhours_to_slots(github_halves(hours))
            queues.setdefault(n, {"today": [], "tomorrow": []})
            queues[n][day_key] = slots
    return {"queues": queues, "updated": (data or {}).get("lastUpdated"), "source": url, "label": label}
