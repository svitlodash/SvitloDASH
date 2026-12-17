"""Парсер графіків Львівобленерго (LOE) — як у svitlo-watcher/sources.mjs."""
from __future__ import annotations

import json
import re
import urllib.request
from datetime import datetime
from typing import Any

LOE_TODAY = "https://api.loe.lviv.ua/api/menus?page=1&type=photo-grafic&slug=photo-grafic"
LOE_API = {
    "today": "https://api.loe.lviv.ua/api/menu_items/238",
    "tomorrow": "https://api.loe.lviv.ua/api/menu_items/256",
}
HEADERS = {"User-Agent": "svitlo/1.0", "Accept": "application/json"}


def _get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _html_to_text(html: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", html or "", flags=re.I)
    text = re.sub(r"</p>|</div>|</li>|</tr>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&#39;", "'").replace("&quot;", '"')
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s+", "\n", text)
    return text.strip()


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _ranges(text: str) -> list[dict[str, Any]]:
    # "з 09:30 до 12:00" or "09:00-12:00"
    out = []
    for m in re.finditer(r"(\d{1,2}:\d{2})\s*(?:до|[-–])\s*(\d{1,2}:\d{2})", text):
        s = _minutes(m.group(1))
        e = _minutes(m.group(2))
        if e == 0:
            e = 1440
        if 0 <= s < e <= 1440:
            out.append({"start": m.group(1), "end": "24:00" if m.group(2) == "00:00" else m.group(2), "type": "Definite"})
    # merge adjacent same type not needed much
    return out


def fetch_loe_schedule(today_iso: str, tomorrow_iso: str) -> dict[str, Any]:
    """Return {today: {queue: [slots]}, tomorrow: {queue: [slots]}, updated: iso|None}"""
    queues: dict[str, dict[str, list]] = {}
    updated = None
    for key, ymd, url in [("today", today_iso, LOE_API["today"]), ("tomorrow", tomorrow_iso, LOE_API["tomorrow"])]:
        try:
            item = _get_json(url)
        except Exception:
            continue
        text = _html_to_text((item or {}).get("rawHtml") or "")
        date_m = re.search(r"на\s+(\d{2})\.(\d{2})\.(\d{4})", text)
        if not date_m:
            continue
        found_ymd = f"{date_m.group(3)}-{date_m.group(2)}-{date_m.group(1)}"
        if found_ymd != ymd:
            # still accept if it matches the other day
            if found_ymd == tomorrow_iso:
                key, ymd = "tomorrow", tomorrow_iso
            elif found_ymd == today_iso:
                key, ymd = "today", today_iso
            else:
                continue
        at = re.search(r"станом на\s+(\d{2}:\d{2})\s+(\d{2})\.(\d{2})\.(\d{4})", text)
        if at:
            updated = f"{at.group(4)}-{at.group(3)}-{at.group(2)}T{at.group(1)}:00+02:00"
        for line in text.split("\n"):
            m = re.search(r"Груп[аи]\s+(\d+\.\d+)\.?\s*(.*)", line)
            if not m:
                continue
            q = m.group(1)
            rest = m.group(2)
            queues.setdefault(q, {"today": [], "tomorrow": []})
            if re.search(r"немає", rest, re.I):
                queues[q][key] = _ranges(rest)
            else:
                queues[q][key] = []
    return {"queues": queues, "updated": updated}
