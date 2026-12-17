"""Парсер графіків Кіровоградської області з Telegram-каналу "Світло Кропивницький".
Логіка як у svitlo-watcher/sources.mjs (fromTelegram)."""
from __future__ import annotations

import re
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Any

CHANNEL = "SvitloKropyvnytskyiMisto"
URL = f"https://t.me/s/{CHANNEL}"
HEADERS = {"User-Agent": "Mozilla/5.0"}


def _get_html(url: str) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", errors="ignore")


def _html_to_text(html: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", html or "", flags=re.I)
    text = re.sub(r"</p>|</div>|</li>|</tr>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&#39;", "'").replace("&quot;", '"')
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s+", "\n", text)
    return text.strip()


def _minutes(token: str) -> int:
    token = token.strip()
    if token in ("24", "24:00"):
        return 1440
    parts = token.split(":")
    h = int(parts[0])
    m = int(parts[1]) if len(parts) > 1 else 0
    return h * 60 + m


def _fmt(m: int) -> str:
    if m >= 1440:
        return "24:00"
    return f"{m // 60:02d}:{m % 60:02d}"


def _merge(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out = []
    for s, e in sorted(ranges):
        if s >= e:
            continue
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def ranges_to_slots(outage_ranges: list[tuple[int, int]]) -> list[dict[str, Any]]:
    off = _merge(outage_ranges)
    slots = []
    cur = 0
    for s, e in off:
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


def fetch_kirovohrad_schedule(today_iso: str, tomorrow_iso: str) -> dict[str, Any]:
    """Parse Telegram channel page and return schedules for today/tomorrow."""
    html = _get_html(URL)
    latest: dict[str, dict[str, Any]] = {}

    for part in html.split("tgme_widget_message_wrap")[1:]:
        m_body = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>([\s\S]*?)</div>', part)
        m_time = re.search(r'<time datetime="([^"]+)"', part)
        if not m_body or not m_time:
            continue
        try:
            at = datetime.fromisoformat(m_time.group(1).replace("Z", "+00:00"))
        except Exception:
            continue
        text = _html_to_text(m_body.group(1).replace("<br/>", "\n").replace("<br>", "\n"))
        d = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", text)
        if not d:
            continue
        if not re.search(r"ГПВ|графік", text, re.I):
            continue
        if not re.search(r"Черга\s+\d\.\d\s*:", text, re.I):
            continue
        ymd = f"{d.group(3)}-{d.group(2)}-{d.group(1)}"
        prev = latest.get(ymd)
        if (prev is None) or (at > prev["at"]):
            latest[ymd] = {"at": at, "text": text}

    queues: dict[str, dict[str, list]] = {}
    updated = None
    for ymd, item in latest.items():
        if ymd == today_iso:
            day_key = "today"
        elif ymd == tomorrow_iso:
            day_key = "tomorrow"
        else:
            continue
        updated_dt = item["at"].astimezone(timezone(timedelta(hours=2))).isoformat()
        if (updated is None) or (updated_dt > updated):
            updated = updated_dt
        text = item["text"]
        for line_m in re.finditer(r"Черга\s+(\d\.\d)\s*:([^\n]*)", text, flags=re.I):
            qn = line_m.group(1)
            rest = line_m.group(2)
            slots_ranges = []
            for r in re.finditer(r"(\d{1,2}(?::\d{2})?)\s*[–\-−]\s*(\d{1,2}(?::\d{2})?)", rest):
                try:
                    s0 = _minutes(r.group(1))
                    e0 = _minutes(r.group(2))
                except Exception:
                    continue
                if 0 <= s0 < e0 <= 1440:
                    slots_ranges.append((s0, e0))
            queues.setdefault(qn, {"today": [], "tomorrow": []})
            queues[qn][day_key] = ranges_to_slots(slots_ranges)

    return {"queues": queues, "updated": updated, "source": URL}
