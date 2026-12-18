"""Adapter for https://github.com/fastiuk/ukraine-energy-monitor (ua_outages).
Used as an extra parser/source for SvitloDASH."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

# Map SvitloDASH slugs to ua_outages operator IDs
SLUG_TO_OPERATOR = {
    "kyiv": "dtek-kem",
    "kyivska-oblast": "dtek-krem",
    "vinnytska-oblast": "vinnytsia-oe",
    "volynska-oblast": "volyn-oe",
    "dnipropetrovska-oblast": "dtek-dnem",
    # "dnipropetrovska-oblast-cek": "cek",  # handled separately in SvitloDASH
    "zhytomyrska-oblast": "zhytomyr-oe",
    "zakarpatska-oblast": "zakarpattia-oe",
    "zaporizka-oblast": "zaporizhzhia-oe",
    "ivano-frankivska-oblast": "prykarpattia-oe",
    "kirovohradska-oblast": "kirovohrad-oe",
    "lvivska-oblast": "lviv-oe",
    "mykolaivska-oblast": "mykolaiv-oe",
    "odeska-oblast": "dtek-oem",
    "poltavska-oblast": "poltava-oe",
    "rivnenska-oblast": "rivne-oe",
    "sumska-oblast": "sumy-oe",
    "ternopilska-oblast": "ternopil-oe",
    "kharkivska-oblast": "kharkiv-oe",
    "khmelnytska-oblast": "khmelnytskyi-oe",
    "cherkaska-oblast": "cherkasy-oe",
    "chernivetska-oblast": "chernivtsi-oe",
    "chernihivska-oblast": "chernihiv-oe",
}


def _fmt_minutes(m: int) -> str:
    if m >= 1440:
        return "24:00"
    return f"{m//60:02d}:{m%60:02d}"


def outages_to_slots(outages: list[dict[str, Any]], day_iso: str) -> list[dict[str, Any]]:
    """Convert outage intervals [{start,end,possible}] into SvitloDASH slots."""
    off = []
    for o in outages:
        s = o.get("start")
        e = o.get("end")
        if not isinstance(s, str) or not isinstance(e, str):
            continue
        # ISO datetimes; compare by HH:MM in local time string
        try:
            # keep local wall-clock part
            ss = s[11:16]
            ee = e[11:16]
            sh, sm = map(int, ss.split(":"))
            eh, em = map(int, ee.split(":"))
            smin = sh * 60 + sm
            emin = eh * 60 + em
        except Exception:
            continue
        if emin == 0 and e[:10] != s[:10]:
            emin = 1440
        if smin == 0 and emin == 0:
            continue
        # handle midnight end
        if emin <= smin and ee in ("00:00",):
            emin = 1440
        if 0 <= smin < emin <= 1440:
            off.append((smin, emin))
    # merge
    off.sort()
    merged = []
    for a,b in off:
        if not merged or a > merged[-1][1]:
            merged.append([a,b])
        else:
            merged[-1][1] = max(merged[-1][1], b)
    slots = []
    cur = 0
    for a,b in merged:
        if a > cur:
            slots.append({"time": f"{_fmt_minutes(cur)} - {_fmt_minutes(a)}", "power": True, "from": _fmt_minutes(cur), "to": _fmt_minutes(a)})
        slots.append({"time": f"{_fmt_minutes(a)} - {_fmt_minutes(b)}", "power": False, "from": _fmt_minutes(a), "to": _fmt_minutes(b)})
        cur = b
    if cur < 1440:
        slots.append({"time": f"{_fmt_minutes(cur)} - 24:00", "power": True, "from": _fmt_minutes(cur), "to": "24:00"})
    if not slots:
        slots.append({"time":"00:00 - 24:00","power":True,"from":"00:00","to":"24:00"})
    return slots


async def fetch_operator_schedule(operator_id: str, today_iso: str, tomorrow_iso: str) -> dict[str, Any]:
    """Fetch via ua_outages provider and return {queues:{n:{today:slots,tomorrow:slots}}, updated}."""
    from ua_outages.registry import OPERATORS
    from ua_outages.http import Fetcher

    op = next((o for o in OPERATORS if o.id == operator_id), None)
    if op is None or not op.sources:
        return {"queues": {}, "updated": None, "error": "operator not found or no sources"}
    now = datetime.now().astimezone()
    last_err = None
    async with Fetcher() as http:
        for src in op.sources:
            try:
                days = await src.fetch(http, now)
            except Exception as e:
                last_err = str(e)
                continue
            queues: dict[str, dict[str, list]] = {}
            updated = None
            for day_date, sched in (days or {}).items():
                iso = day_date.isoformat() if hasattr(day_date, "isoformat") else str(day_date)
                if iso == today_iso:
                    day_key = "today"
                elif iso == tomorrow_iso:
                    day_key = "tomorrow"
                else:
                    continue
                if getattr(sched, "updated_at", None):
                    updated = sched.updated_at.isoformat()
                groups = getattr(sched, "groups", {}) or {}
                for gname, outages in groups.items():
                    out_list = []
                    for o in outages or []:
                        start = getattr(o, "start", None)
                        end = getattr(o, "end", None)
                        if start is None or end is None:
                            continue
                        out_list.append({
                            "start": start.isoformat(),
                            "end": end.isoformat(),
                            "possible": bool(getattr(o, "possible", False)),
                        })
                    queues.setdefault(str(gname), {"today": [], "tomorrow": []})
                    queues[str(gname)][day_key] = outages_to_slots(out_list, iso)
            if queues:
                return {"queues": queues, "updated": updated, "source": op.sources[0].name}
            # if source returned empty, try next
    return {"queues": {}, "updated": None, "error": last_err or "no data"}


async def fetch_for_slug(slug: str, today_iso: str, tomorrow_iso: str) -> dict[str, Any]:
    op = SLUG_TO_OPERATOR.get(slug)
    if not op:
        return {"queues": {}, "updated": None, "error": "no mapping"}
    return await fetch_operator_schedule(op, today_iso, tomorrow_iso)
