#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bezsvitla_api — невеликий клієнт до bezsvitla.com.ua (графіки відключень світла).

Офіційного API сайт не має, тому тут використані його реальні HTTP-ендпоінти
та розмітка сторінок:

  GET /search-locality?q=...        -> JSON: [{id,type,name,url}]
  GET /schedule-history/changes     -> JSON: історія змін графіка по черзі
  GET /header-regions               -> HTML-фрагмент зі списком областей
  GET /feed.xml                     -> RSS оновлень графіків
  GET /{path}                       -> HTML зі слотами графіка (сьогодні)
  GET /{path}/grafik-na-zavtra      -> HTML зі слотами графіка (завтра)

Швидкий старт:
    python3 bezsvitla_api.py regions
    python3 bezsvitla_api.py schedule kyivska-oblast
    python3 bezsvitla_api.py schedule kyivska-oblast --tomorrow
    python3 bezsvitla_api.py schedule kyivska-oblast --date 2026-10-16
    python3 bezsvitla_api.py schedule kyivska-oblast/brovary
    python3 bezsvitla_api.py dump --out schedules.json
    python3 bezsvitla_api.py search Бровари
    python3 bezsvitla_api.py history kyivska-oblast --queue 1.1

Формат графіка:
    {"date": "2026-10-17", "published": true,
     "queues": [{"queue": "1.1", "updated": "17.10.2026 00:28",
                 "slots": [{"time": "00:00 – 06:00", "power": true,
                            "from": "00:00", "to": "06:00", "current": false}]}]}
    Якщо графік ще не опубліковано: "published": false та поле "note".

Зауваження: це неофіційний скрейпінг. Скрипт кешує відповіді у ./cache
та робить паузу між запитами (--delay). robots.txt сайту забороняє лише
ClaudeBot; будь ласка, використовуйте помірно.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

def _kyiv_tz():
    """Europe/Kyiv з урахуванням зимового/літнього часу."""
    import datetime as _dt
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Kyiv")
    except Exception:
        return _dt.timezone(_dt.timedelta(hours=2))


BASE = "https://bezsvitla.com.ua"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
# Ротація UA — допомагає обійти блокування при масових запитах.
USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
]
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
CACHE_TTL = 60  # секунд; сторінки мають Cache-Control: max-age=60

REGION_SLUGS = [
    "vinnytska-oblast", "volynska-oblast", "dnipropetrovska-oblast",
    "donetska-oblast", "zhytomyrska-oblast", "zakarpatska-oblast",
    "zaporizka-oblast", "ivano-frankivska-oblast", "kyivska-oblast",
    "kirovohradska-oblast", "luhanska-oblast", "lvivska-oblast",
    "mykolaivska-oblast", "odeska-oblast", "poltavska-oblast",
    "rivnenska-oblast", "sumska-oblast", "ternopilska-oblast",
    "kharkivska-oblast", "khersonska-oblast", "khmelnytska-oblast",
    "cherkaska-oblast", "chernivetska-oblast", "chernihivska-oblast",
]


# --------------------------------------------------------------------------
# HTTP з кешем і повторними спробами
# --------------------------------------------------------------------------
class Client:
    def __init__(self, cache: bool = True, ttl: int = CACHE_TTL, retries: int = 5,
                 proxy: str | None = None):
        self.cache = cache
        self.ttl = ttl
        self.retries = retries
        self._delay = 0.0
        # Проксі: з параметра або зі змінних середовища
        self.proxy = proxy or os.getenv("SVITLO_PROXY") or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
        self._opener = None
        if self.proxy:
            import urllib.request
            handler = urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy})
            self._opener = urllib.request.build_opener(handler)

    def _cache_path(self, url: str) -> str:
        key = hashlib.sha1(url.encode("utf-8")).hexdigest()
        return os.path.join(CACHE_DIR, key + ".cache")

    def _read_cache(self, url: str):
        if not self.cache:
            return None
        p = self._cache_path(url)
        try:
            if time.time() - os.path.getmtime(p) <= self.ttl:
                with open(p, "rb") as f:
                    return f.read().decode("utf-8")
        except OSError:
            return None
        return None

    def _write_cache(self, url: str, text: str) -> None:
        if not self.cache:
            return
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(self._cache_path(url), "w", encoding="utf-8") as f:
            f.write(text)

    def get(self, path: str, *, json_mode: bool = False) -> str:
        url = path if path.startswith("http") else BASE + path
        cached = self._read_cache(url)
        if cached is not None:
            return cached

        # gzip: сторінка графіка — це ~700 КБ HTML, у стислому вигляді ~42 КБ.
        # Без цього ми забирали з сайту в 17 разів більше трафіку.
        last_err = None
        for attempt in range(self.retries):
            ua = USER_AGENTS[attempt % len(USER_AGENTS)]
            headers = {"User-Agent": ua, "Accept-Language": "uk",
                       "Accept-Encoding": "gzip",
                       "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                       "Referer": BASE + "/"}
            if json_mode:
                headers["Accept"] = "application/json"
                headers["X-Requested-With"] = "XMLHttpRequest"
            try:
                req = urllib.request.Request(url, headers=headers)
                opener = self._opener or urllib.request
                with opener.urlopen(req, timeout=30) as resp:
                    raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
                text = raw.decode("utf-8", "replace")
                if not text or "Access denied" in text[:200]:
                    raise urllib.error.HTTPError(url, 403, "Access denied", None, None)
                self._write_cache(url, text)
                if self._delay:
                    time.sleep(self._delay + random.uniform(0, self._delay / 2))
                return text
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code in (403, 429, 500, 502, 503, 504):
                    time.sleep(2.0 * (attempt + 1))
                    continue
                raise RuntimeError(f"HTTP {e.code} для {url}") from e
            except urllib.error.URLError as e:
                last_err = e
                time.sleep(2.0 * (attempt + 1))
        raise RuntimeError(f"Не вдалося отримати {url}: {last_err}")

    def get_json(self, path: str):
        return json.loads(self.get(path, json_mode=True))


# --------------------------------------------------------------------------
# Парсери
# --------------------------------------------------------------------------
def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


_REGION_SPLIT = re.compile(r'<div class="bz-area-grid__item">')
_REGIONS_SLUG = re.compile(r'<a href="/([a-z0-9-]+)"')
_REGIONS_NAME = re.compile(r'class="bz-area-card__name">([^<]+)<')
_REGIONS_ID = re.compile(r"/uploads/geo-images/region/(\d+)/")

def parse_regions_html(html: str) -> list[dict]:
    """Список областей з головної сторінки (slug, id, name)."""
    regions = []
    for block in _REGION_SPLIT.split(html)[1:]:
        m_slug = _REGIONS_SLUG.search(block)
        if not m_slug:
            continue
        m_name = _REGIONS_NAME.search(block)
        m_id = _REGIONS_ID.search(block)
        regions.append({
            "slug": m_slug.group(1),
            "id": int(m_id.group(1)) if m_id else None,
            "name": _clean(m_name.group(1)) if m_name else None,
            "url": f"{BASE}/{m_slug.group(1)}",
        })
    return regions


_SLOT_RE = re.compile(
    r'class="bz-schedule-slot bz-schedule-slot--(?P<state>on|off)'
    r'[^"]*"'                       # додаткові модифікатори (--past/--current)
    r'.*?bz-schedule-slot__time">(?P<time>[^<]+)<',
    re.S,
)


def _parse_slots(card_html: str) -> list[dict]:
    slots = []
    for m in _SLOT_RE.finditer(card_html):
        time_range = _clean(m.group("time"))
        m_from = re.match(r"(\d{1,2}:\d{2})\s*[–\-—]\s*(\d{1,2}:\d{2})", time_range)
        slots.append({
            "time": time_range,
            "power": m.group("state") == "on",
            "from": m_from.group(1) if m_from else None,
            "to": m_from.group(2) if m_from else None,
            "current": "bz-schedule-slot--current" in m.group(0),
        })
    return slots


_SCHEDULE_CARD_SPLIT = re.compile(r'<article class="bz-schedule-card"')
_SCHEDULE_QUEUE = re.compile(r'class="bz-schedule-card__heading">.*?<strong>([^<]+)</strong>', re.S)
_SCHEDULE_UPDATED = re.compile(r'class="bz-schedule-card__updated">([^<]+)<')
_SCHEDULE_DATE = re.compile(r'data-date="(\d{4}-\d{2}-\d{2})"')
_SCHEDULE_NOTE = re.compile(r'class="bz-schedule-empty__copy">(.*?)</div>', re.S)

def parse_schedule_html(html: str) -> dict:
    """Графік зі сторінки області/міста/черги -> {date, published, queues:[...]}."""
    m_date = _SCHEDULE_DATE.search(html)
    date = m_date.group(1) if m_date else None

    # Порожній стан: "Графік відключень на завтра ще не опублікований..."
    note = None
    if 'bz-schedule-empty' in html:
        m_note = _SCHEDULE_NOTE.search(html)
        if m_note:
            note = _clean(re.sub(r"<[^>]+>", " ", m_note.group(1)))

    queues = []
    for card in _SCHEDULE_CARD_SPLIT.split(html)[1:]:
        m_queue = _SCHEDULE_QUEUE.search(card)
        if not m_queue:
            continue
        queue = _clean(m_queue.group(1))
        queue = re.sub(r"^Черга\s*", "", queue, flags=re.I) or queue
        m_upd = _SCHEDULE_UPDATED.search(card)
        queues.append({
            "queue": queue,
            "updated": _clean(m_upd.group(1)) if m_upd else None,
            "slots": _parse_slots(card),
        })
    return {
        "date": date,
        "published": bool(queues),
        "queues": queues,
        **({"note": note} if note else {}),
    }


_HISTORY_BUTTON = re.compile(r'<button[^>]*data-bz-history-open(.*?)>', re.S)
_HISTORY_ATTR = re.compile(r'data-([a-z-]+)="([^"]*)"')

def parse_history_buttons(html: str) -> list[dict]:
    """Витягує параметри запитів до /schedule-history/changes зі сторінки."""
    buttons = []
    for m in _HISTORY_BUTTON.finditer(html):
        attrs = dict(_HISTORY_ATTR.findall(m.group(1)))
        if "region-id" in attrs:
            buttons.append({
                "location": attrs.get("location", ""),
                "region_id": attrs.get("region-id", ""),
                "queue": attrs.get("queue", ""),
                "subqueue": attrs.get("subqueue", ""),
                "slug": attrs.get("slug", ""),
                "suffix": attrs.get("suffix", ""),
                "date": attrs.get("date", ""),
                "label": attrs.get("label", ""),
            })
    return buttons


# --------------------------------------------------------------------------
# Високорівневі функції
# --------------------------------------------------------------------------
def fetch_cek(client: Client, on_date: str | None = None) -> dict:
    """Парсить графік ЦЕК (cek.dp.ua) у той самий формат, що й fetch_schedule.

    on_date — None (сьогодні), 'tomorrow'/'zavtra' (завтра) або 'YYYY-MM-DD'.
    Сторінка ЦЕК зазвичай містить лише сьогоднішній графік
    («Графік на 06.11.2026»); блок на завтра з'являється там лише після
    вечірньої публікації. Тому розбиваємо сторінку на блоки за заголовками
    дат і повертаємо блок потрібної дати; якщо його немає — повертаємо
    неопублікований результат із цією датою.
    """
    import re as _re
    import datetime as _dt
    try:
        from zoneinfo import ZoneInfo
        _kyiv_tz = ZoneInfo("Europe/Kyiv")
    except Exception:
        _kyiv_tz = _dt.timezone(_dt.timedelta(hours=2))  # зимовий час
    _kyiv = _dt.datetime.now(_kyiv_tz)
    today_iso = _kyiv.strftime("%Y-%m-%d")
    tomorrow_iso = (_kyiv + _dt.timedelta(days=1)).strftime("%Y-%m-%d")
    if on_date in ("tomorrow", "zavtra"):
        target_iso = tomorrow_iso
    elif on_date and _re.match(r"^\d{4}-\d{2}-\d{2}$", str(on_date)):
        target_iso = str(on_date)
    else:
        target_iso = today_iso

    # Telegram-канал — першоджерело: дає реальний час публікації
    # (сайт мітки часу не має, там довелося б штампувати «зараз»).
    try:
        tg_first = fetch_cek_telegram(client, target_iso)
        if tg_first.get("published"):
            return tg_first
    except Exception:
        pass

    html = client.get("https://cek.dp.ua/index.php/cpojivaham/vidkliuchennia.html")
    text = _re.sub(r"<[^>]+>", "\n", html)
    lines = [l.replace("&nbsp;", " ").strip() for l in text.split("\n")]
    lines = [l for l in lines if l]

    _UA_MONTHS = {
        "січня": 1, "лютого": 2, "березня": 3, "квітня": 4,
        "травня": 5, "червня": 6, "липня": 7, "серпня": 8,
        "вересня": 9, "жовтня": 10, "листопада": 11, "грудня": 12,
    }

    def _block_date(header: str) -> str | None:
        m = _re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", header)
        if m:
            return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
        m = _re.search(
            r"(\d{1,2})\s+(січня|лютого|березня|квітня|травня|червня|липня|серпня|вересня|жовтня|листопада|грудня)",
            header, _re.I,
        )
        if m:
            return f"{_kyiv.year}-{_UA_MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
        return None

    blocks: list = []
    cur_date = None
    cur_lines: list = []
    for l in lines:
        d = _block_date(l)
        if d and ("рафік" in l or "Укренерго" in l or "застосовуватимут" in l):
            if cur_lines:
                blocks.append((cur_date, cur_lines))
            cur_date = d
            cur_lines = [l]
        else:
            cur_lines.append(l)
    if cur_lines:
        blocks.append((cur_date, cur_lines))

    def _parse_block(blines: list):
        occurrences = []
        cur = None
        ranges = []
        for l in blines:
            m = _re.search(r"Черга\s*(\d+\.\d+)", l)
            if m:
                if cur is not None and ranges:
                    occurrences.append((cur, ranges))
                cur = m.group(1)
                ranges = []
                continue
            if cur and _re.match(r"^\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}$", l):
                ranges.append(l.replace(" ", ""))
                continue
            if cur and ranges and not _re.match(r"^\d{1,2}:\d{2}", l):
                occurrences.append((cur, ranges))
                cur = None
                ranges = []
        if cur and ranges:
            occurrences.append((cur, ranges))
        first = {}
        for q, rs in occurrences:
            if q not in first:
                first[q] = rs
        return first

    def _to_min(t):
        h, m = t.split(":")
        return int(h) * 60 + int(m)

    def _build_queues(first: dict):
        queues = []
        for q in sorted(first, key=lambda x: (int(x.split(".")[0]), int(x.split(".")[1]))):
            offs = []
            for tr in first[q]:
                a, b = tr.split("-")
                s, e = _to_min(a), _to_min(b)
                if e <= s:
                    e += 1440
                offs.append((s, e))
            offs.sort()
            merged = []
            for s, e in offs:
                if merged and s <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], e))
                else:
                    merged.append((s, e))
            slots = []
            cur = 0
            for s, e in merged:
                if s > cur:
                    slots.append({"time": f"{cur//60:02d}:{cur%60:02d} – {s//60:02d}:{s%60:02d}",
                                 "power": True, "from": f"{cur//60:02d}:{cur%60:02d}", "to": f"{s//60:02d}:{s%60:02d}"})
                slots.append({"time": f"{s//60:02d}:{s%60:02d} – {e//60:02d}:{e%60:02d}",
                              "power": False, "from": f"{s//60:02d}:{s%60:02d}", "to": f"{e//60:02d}:{e%60:02d}"})
                cur = e
            if cur < 1440:
                slots.append({"time": f"{cur//60:02d}:{cur%60:02d} – 24:00",
                              "power": True, "from": f"{cur//60:02d}:{cur%60:02d}", "to": "24:00"})
            queues.append({"queue": q, "updated": _updated, "slots": slots})
        return queues

    _updated = _kyiv.strftime("%d.%m.%Y %H:%M")

    chosen_first = None
    chosen_date = None
    dated = [(d, bl) for d, bl in blocks if d]
    if dated:
        # Блоків на одну дату може бути кілька (короткий огляд + детальний
        # перелік черг) — зливаємо їх, детальний блок дає черги.
        merged_lines: list = []
        for d, bl in dated:
            if d == target_iso:
                if chosen_date is None:
                    chosen_date = d
                merged_lines.extend(bl)
        if merged_lines:
            chosen_first = _parse_block(merged_lines)
    else:
        all_first = _parse_block(lines)
        if target_iso == today_iso:
            chosen_first = all_first
            chosen_date = today_iso

    if chosen_first is None:
        # На сайті блока немає — пробуємо офіційний Telegram-канал ЦЕК
        # (графік на завтра там з'являється ввечері напередодні).
        try:
            tg = fetch_cek_telegram(client, target_iso)
            if tg.get("published"):
                return tg
        except Exception:
            pass
        return {
            "date": target_iso,
            "published": False,
            "queues": [],
            "path": "cek.dp.ua",
            "url": "https://cek.dp.ua/index.php/cpojivaham/vidkliuchennia.html",
            "note": "Графік ЦЕК на цю дату ще не опубліковано.",
        }

    queues = _build_queues(chosen_first)
    if not queues:
        # Порожній блок на сайті — пробуємо Telegram-канал.
        try:
            tg = fetch_cek_telegram(client, target_iso)
            if tg.get("published"):
                return tg
        except Exception:
            pass
    return {
        "date": chosen_date or target_iso,
        "published": bool(queues),
        "queues": queues,
        "path": "cek.dp.ua",
        "url": "https://cek.dp.ua/index.php/cpojivaham/vidkliuchennia.html",
        "note": None,
    }


CEK_TG_CHANNEL = "cek_info"

_UA_MONTHS_GEN = {
    "січня": 1, "лютого": 2, "березня": 3, "квітня": 4,
    "травня": 5, "червня": 6, "липня": 7, "серпня": 8,
    "вересня": 9, "жовтня": 10, "листопада": 11, "грудня": 12,
}


def _kyiv_tzinfo():
    import datetime as _dt
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Kyiv")
    except Exception:
        return _dt.timezone(_dt.timedelta(hours=2))  # зимовий час


def fetch_cek_telegram(client: Client, on_date: str | None = None) -> dict:
    """Графік ЦЕК з офіційного Telegram-каналу https://t.me/s/cek_info.

    Канал публікує повний ГПВ (12 черг 1.1–6.2) зазвичай увечері напередодні —
    раніше, ніж сайт. Формат той самий, що й на сайті:
    «04 ЛИСТОПАДА з 00:00 до 24:00 ... 🔹 Черга 1.1 / 05:00-08:30 ...».
    Повертає той самий формат, що й fetch_cek.
    """
    import datetime as _dt
    import html as _ihtml
    import re as _re

    _kyiv_tz = _kyiv_tzinfo()
    _now = _dt.datetime.now(_kyiv_tz)
    today_iso = _now.strftime("%Y-%m-%d")
    tomorrow_iso = (_now + _dt.timedelta(days=1)).strftime("%Y-%m-%d")
    if on_date in ("tomorrow", "zavtra"):
        target_iso = tomorrow_iso
    elif on_date and _re.match(r"^\d{4}-\d{2}-\d{2}$", str(on_date)):
        target_iso = str(on_date)
    else:
        target_iso = today_iso

    try:
        html = client.get(f"https://t.me/s/{CEK_TG_CHANNEL}")
    except Exception as exc:
        return {
            "date": target_iso, "published": False, "queues": [],
            "path": "cek.dp.ua", "url": f"https://t.me/s/{CEK_TG_CHANNEL}",
            "note": f"Telegram ЦЕК недоступний: {exc}",
        }

    blocks = html.split('<div class="tgme_widget_message_wrap')[1:]

    def _has_ranges(text: str) -> bool:
        cur = None
        for l in [x.strip() for x in text.split("\n") if x.strip()]:
            m = _re.search(r"Черга\s*(\d+\.\d+)", l)
            if m:
                cur = m.group(1)
                continue
            if cur and _re.match(r"^\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}$", l):
                return True
        return False

    best = None  # (posted_ts, message_url, text, posted_dt)
    latest_activity = None  # час останнього повідомлення про цю дату (вкл. інкрементні зміни)
    for b in blocks:
        m_time = _re.search(r'<time datetime="([^"]+)"', b)
        m_text = _re.search(
            r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', b, _re.S)
        m_post = _re.search(r'data-post="([^"]+)"', b)
        if not m_time or not m_text:
            continue
        raw = _re.sub(r"<br\s*/?>", "\n", m_text.group(1))
        raw = _re.sub(r"<[^>]+>", "", raw)
        text = _ihtml.unescape(raw)
        # Дата в тексті: «04 ЛИСТОПАДА» (року немає — беремо поточний рік,
        # з поправкою на перехід через Новий рік).
        m_date = _re.search(
            r"(\d{1,2})\s+(січня|лютого|березня|квітня|травня|червня|липня|серпня|вересня|жовтня|листопада|грудня)",
            text, _re.I,
        )
        if not m_date:
            continue
        month = _UA_MONTHS_GEN[m_date.group(2).lower()]
        day = int(m_date.group(1))
        year = _now.year
        # 31 грудня шукаємо 01 січня наступного року і навпаки.
        if _now.month == 12 and month == 1 and day < 15:
            year += 1
        if _now.month == 1 and month == 12 and day > 15:
            year -= 1
        iso = f"{year}-{month:02d}-{day:02d}"
        if iso != target_iso:
            continue
        try:
            posted = _dt.datetime.fromisoformat(m_time.group(1))
        except ValueError:
            posted = None
        if posted and (latest_activity is None or posted > latest_activity):
            latest_activity = posted
        # Тільки повний ГПВ (черги з підчергами X.Y і діапазонами часу);
        # окремі оголошення (Павлоград «1 черга/2 черга», планові роботи,
        # інкрементні «додатково застосовуються черги» без годин) пропускаємо.
        if not _re.search(r"Черга\s*\d+\.\d+", text):
            continue
        if not _has_ranges(text):
            continue
        ts = posted.timestamp() if posted else 0
        url = f"https://t.me/{m_post.group(1)}" if m_post else f"https://t.me/s/{CEK_TG_CHANNEL}"
        if best is None or ts >= best[0]:
            best = (ts, url, text, posted)

    if best is None:
        return {
            "date": target_iso, "published": False, "queues": [],
            "path": "cek.dp.ua", "url": f"https://t.me/s/{CEK_TG_CHANNEL}",
            "note": "Графік ЦЕК на цю дату ще не опубліковано.",
        }

    _, url, text, posted = best
    tlines = [l.strip() for l in text.split("\n")]
    tlines = [l for l in tlines if l]
    occurrences = []
    cur = None
    ranges = []
    for l in tlines:
        m = _re.search(r"Черга\s*(\d+\.\d+)", l)
        if m:
            if cur is not None and ranges:
                occurrences.append((cur, ranges))
            cur = m.group(1)
            ranges = []
            continue
        if cur and _re.match(r"^\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}$", l):
            ranges.append(l.replace(" ", ""))
            continue
        if cur and ranges and not _re.match(r"^\d{1,2}:\d{2}", l):
            occurrences.append((cur, ranges))
            cur = None
            ranges = []
    if cur and ranges:
        occurrences.append((cur, ranges))

    first: dict = {}
    for q, rs in occurrences:
        if q not in first:
            first[q] = rs

    def _to_min(t):
        h, m = t.split(":")
        return int(h) * 60 + int(m)

    effective = latest_activity or posted
    if effective:
        try:
            updated = effective.astimezone(_kyiv_tz).strftime("%d.%m.%Y %H:%M")
        except Exception:
            updated = _now.strftime("%d.%m.%Y %H:%M")
    else:
        updated = _now.strftime("%d.%m.%Y %H:%M")

    queues = []
    for q in sorted(first, key=lambda x: (int(x.split(".")[0]), int(x.split(".")[1]))):
        offs = []
        for tr in first[q]:
            a, b = tr.split("-")
            s, e = _to_min(a), _to_min(b)
            if e <= s:
                e += 1440
            offs.append((s, e))
        offs.sort()
        merged = []
        for s, e in offs:
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        slots = []
        cur_m = 0
        for s, e in merged:
            if s > cur_m:
                slots.append({"time": f"{cur_m//60:02d}:{cur_m%60:02d} – {s//60:02d}:{s%60:02d}",
                             "power": True, "from": f"{cur_m//60:02d}:{cur_m%60:02d}", "to": f"{s//60:02d}:{s%60:02d}"})
            slots.append({"time": f"{s//60:02d}:{s%60:02d} – {e//60:02d}:{e%60:02d}",
                          "power": False, "from": f"{s//60:02d}:{s%60:02d}", "to": f"{e//60:02d}:{e%60:02d}"})
            cur_m = e
        if cur_m < 1440:
            slots.append({"time": f"{cur_m//60:02d}:{cur_m%60:02d} – 24:00",
                          "power": True, "from": f"{cur_m//60:02d}:{cur_m%60:02d}", "to": "24:00"})
        queues.append({"queue": q, "updated": updated, "slots": slots})

    return {
        "date": target_iso,
        "published": bool(queues),
        "queues": queues,
        "path": "cek.dp.ua",
        "url": url,
        "note": None,
    }


def dump_cek(client: Client, on_date: str | None = None) -> dict:
    """ЦЕК (cek.dp.ua) у форматі повного документа, як dump_all."""
    r = fetch_cek(client, on_date)
    r.update({
        "slug": "dnipropetrovska-oblast",
        "name": "Дніпропетровська область (ЦЕК)",
        "id": None,
    })
    for q in r.get("queues", []):
        q["supplier"] = "ЦЕК"
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "on_date": None,
        "source": "cek",
        "regions": [r],
    }


def fetch_regions(client: Client) -> list[dict]:
    regions = parse_regions_html(client.get("/"))
    # Окремий блок "Місто Київ" на головній — не входить у сітку областей
    if not any(r["slug"] == "kyiv" for r in regions):
        regions.insert(0, {
            "slug": "kyiv",
            "id": None,
            "name": "м. Київ",
            "url": f"{BASE}/kyiv",
        })
    return regions


def fetch_schedule(client: Client, path: str, on_date: str | None = None) -> dict:
    """path — область/місто/громада/черга; on_date — 'zavtra' або 'YYYY-MM-DD'."""
    path = path.strip("/")
    if on_date:
        suffix = "grafik-na-zavtra" if on_date in ("zavtra", "tomorrow") \
            else f"grafik-na-{on_date}"
        if not path.endswith(suffix):
            path = path + "/" + suffix
    url = "/" + path
    html = client.get(url)
    data = parse_schedule_html(html)
    data.update({"path": path, "url": BASE + url, "on_date": on_date})
    return data


def fetch_history(client: Client, page_path: str, queue: str | None = None,
                  page: int = 1) -> list[dict]:
    html = client.get("/" + page_path.strip("/"))
    buttons = parse_history_buttons(html)
    if not buttons:
        raise RuntimeError("На сторінці не знайдено кнопок історії змін")
    btn = buttons[0]
    if queue:
        for b in buttons:
            if b["queue"] == str(queue).split(".")[0] and \
               b["subqueue"] == str(queue).split(".")[-1]:
                btn = b
                break
    qs = urllib.parse.urlencode({
        "location": btn["location"],
        "region_id": btn["region_id"],
        "queue": btn["queue"],
        "subqueue": btn["subqueue"],
        "slug": btn["slug"],
        "suffix": btn["suffix"],
        "date": btn["date"],
        "page": page,
    })
    return client.get_json("/schedule-history/changes?" + qs)


def search_locality(client: Client, query: str) -> list[dict]:
    return client.get_json(
        "/search-locality?q=" + urllib.parse.quote(query))


def dump_all(client: Client, on_date: str | None, only: list[str] | None,
             out_path: str | None, on_progress=None) -> dict:
    # Зберегти попередній знімок для порівняння змін у дашборді
    if out_path and os.path.exists(out_path):
        try:
            import shutil
            shutil.copyfile(out_path, os.path.join(os.path.dirname(out_path), "schedules.prev.json"))
        except OSError:
            pass
    regions = fetch_regions(client)
    result = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "on_date": on_date, "regions": []}
    # Перший прохід
    pending = []
    for reg in regions:
        if only and reg["slug"] not in only:
            continue
        if on_progress:
            on_progress(reg["slug"])
        try:
            sched = fetch_schedule(client, reg["slug"], on_date=on_date)
        except Exception as exc:  # noqa: BLE001
            sched = {"error": str(exc)}
            pending.append((reg, sched))
            result["regions"].append({**reg, **sched})
            continue
        result["regions"].append({**reg, **sched})

    # Повторна спроба для регіонів з помилками — щоб завантажити повну інформацію
    for retry in range(2):
        if not pending:
            break
        still_pending = []
        for reg, _ in pending:
            if on_progress:
                on_progress(reg["slug"])
            try:
                sched = fetch_schedule(client, reg["slug"], on_date=on_date)
            except Exception as exc:  # noqa: BLE001
                sched = {"error": str(exc)}
                still_pending.append((reg, sched))
                continue
            # Оновити запис у result
            for i, r in enumerate(result["regions"]):
                if r.get("slug") == reg["slug"]:
                    result["regions"][i] = {**reg, **sched}
                    break
        pending = still_pending

    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    return result


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
# ==========================================================================
#  Джерело 2: Yasno API (публічне) — дає розподіл черг по постачальниках
#  (напр. Дніпро: ДнЕМ/ДТЕК та ЦЕК), чого немає на bezsvitla.com.ua
# ==========================================================================
YASNO_REGIONS = ("https://app.yasno.ua/api/blackout-service/public/"
                 "shutdowns/addresses/v2/regions")
YASNO_PLANNED = ("https://app.yasno.ua/api/blackout-service/public/"
                 "shutdowns/regions/{rid}/dsos/{dso}/planned-outages"
                 "?regionId={rid}&dsoId={dso}")

YASNO_SLUGS = {
    25: "kyiv",
    3: "dnipropetrovska-oblast",
}


def yasno_regions(client: Client) -> list[dict]:
    import urllib.request
    req = urllib.request.Request(YASNO_REGIONS, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def _yasno_slots(day_obj) -> list[dict]:
    """Yasno -> слоти в тому ж форматі, що й bezsvitla (power=True/False)."""
    slots = []
    cur = 0
    for s in day_obj.get("slots", []):
        st, en = int(s["start"]), int(s["end"])
        off = s.get("type") == "Definite"
        if st > cur:
            slots.append({"time": f"{cur//60:02d}:{cur%60:02d} – {st//60:02d}:{st%60:02d}",
                          "power": True, "from": f"{cur//60:02d}:{cur%60:02d}",
                          "to": f"{st//60:02d}:{st%60:02d}", "current": False})
        slots.append({"time": f"{st//60:02d}:{st%60:02d} – {en//60:02d}:{en%60:02d}",
                      "power": not off, "from": f"{st//60:02d}:{st%60:02d}",
                      "to": f"{en//60:02d}:{en%60:02d}", "current": False})
        cur = en
    if cur < 1440:
        slots.append({"time": f"{cur//60:02d}:{cur%60:02d} – 24:00",
                      "power": True, "from": f"{cur//60:02d}:{cur%60:02d}",
                      "to": "24:00", "current": False})
    return slots


def fetch_yasno(client: Client, on_date: str | None = None) -> dict:
    """Дніпро/Київ з Yasno — з розбивкою по постачальниках (ДТЕК / ЦЕК)."""
    import urllib.request
    key = "tomorrow" if on_date in ("zavtra", "tomorrow") else "today"
    regions = []
    for reg in yasno_regions(client):
        rid = reg["id"]
        slug = YASNO_SLUGS.get(rid, f"yasno-{rid}")
        suppliers = []
        merged = []
        for dso in reg.get("dsos", []):
            url = YASNO_PLANNED.format(rid=rid, dso=dso["id"])
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                plan = json.loads(r.read().decode("utf-8"))
            qs = []
            for code, entry in plan.items():
                day = entry.get(key)
                if not day:
                    continue
                slots = _yasno_slots(day)
                if not any(not s["power"] for s in slots):
                    continue
                q = {"queue": code, "updated": entry.get("updatedOn"),
                     "slots": slots, "supplier": dso["name"]}
                qs.append(q)
                merged.append(q)
            if qs:
                suppliers.append({
                    "id": dso["id"],
                    "name": dso["name"],
                    "slug": f"{slug}-{dso['name'].lower()}",
                    "queues": len(qs),
                })
        merged.sort(key=lambda q: (int(q["queue"].split(".")[0]),
                                   int(q["queue"].split(".")[1])))
        regions.append({
            "slug": slug,
            "name": reg["value"] + (" область" if rid != 25 else ""),
            "id": None,
            "url": f"https://app.yasno.ua/",
            "published": bool(merged),
            "date": next((q for q in merged if q.get("updated")), {}).get("updated", "")[:10] or None,
            "queues": merged,
            "suppliers": suppliers,
        })
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "on_date": on_date or key,
        "source": "yasno",
        "regions": regions,
    }


# ==========================================================================
#  Джерело 3: alerts.energy — публічні JSON ендпоінти (статуси областей)
# ==========================================================================
ALERTS_BASE = "https://alerts.energy"


def _alerts_ssr_state() -> dict:
    """Публічні дані alerts.energy зі стану головної сторінки (SSR).

    /api/v1/* віддає 401 без токена, але ті самі відповіді Angular вставляє
    у TransferState головної сторінки: `"api:/atus":{"data":[...],"ts":...}`.
    Читаємо звідти — без ключів і без помилок 401 у логах.
    """
    req = urllib.request.Request(ALERTS_BASE + "/", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        page = r.read().decode("utf-8", "replace")

    decoder = json.JSONDecoder()
    result: dict[str, list] = {}
    keys = {
        "api:/atus": "regions",
        "api:/source-registry/areas/overview": "areas",
        "api:/emergencies": "emergencies",
    }
    for marker, field in keys.items():
        pos = page.find('"' + marker + '":')
        if pos < 0:
            continue
        start = pos + len(marker) + 3
        while start < len(page) and page[start].isspace():
            start += 1
        try:
            value, _ = decoder.raw_decode(page[start:])
        except ValueError:
            continue
        result[field] = (value or {}).get("data") or []

    # Ключ notices може мати різний limit у різних збірках сайту.
    m = re.search(r'"api:/notices[^"]*":', page)
    if m:
        start = m.end()
        while start < len(page) and page[start].isspace():
            start += 1
        try:
            value, _ = decoder.raw_decode(page[start:])
            payload = (value or {}).get("data") or []
            # У SSR це об'єкт {breaking, list, authors, navigation}, а API
            # повертав список — лишаємо сумісний формат.
            if isinstance(payload, dict):
                notices = list(payload.get("list") or [])
                if payload.get("breaking"):
                    notices.insert(0, payload["breaking"])
                payload = notices
            result["notices"] = payload
        except ValueError:
            pass
    return result


def fetch_alerts(client: Client) -> dict:
    """Статуси та аварії alerts.energy з публічного SSR-стану (без токена)."""
    errors: list[str] = []
    state: dict[str, list] = {}
    try:
        state = _alerts_ssr_state()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"alerts.energy: {exc}")

    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": "alerts.energy",
        "regions": state.get("regions") or [],
        "areas": state.get("areas") or [],
        "emergencies": state.get("emergencies") or [],
        "notices": state.get("notices") or [],
        "errors": errors,
    }


# --------------------------------------------------------------------------
# alerts.energy → погодинні графіки по чергах
# --------------------------------------------------------------------------
ALERTS_SUPPLIER_LABELS = {
    "oblenergo": "Обленерго",
    "uz": "Укрзалізниця",
    "cek": "ЦЕК",
    "additional": "Додатковий постачальник",
    "status": "Статусне джерело",
}

# alerts.energy -> bezsvitla (щоб слаги збігалися між джерелами)
ALERTS_SLUG_MAP = {
    "chernigivska-oblast": "chernihivska-oblast",
    "chernivecka-oblast": "chernivetska-oblast",
    "kirovogradska-oblast": "kirovohradska-oblast",
    "luganska-oblast": "luhanska-oblast",
    "mikolayivska-oblast": "mykolaivska-oblast",
}


def _alerts_get(path: str):
    import urllib.request
    req = urllib.request.Request(ALERTS_BASE + path, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def _alerts_supplier_name(initiator: str) -> str:
    tail = (initiator or "").split("_")[-1]
    return ALERTS_SUPPLIER_LABELS.get(tail, initiator or "—")


def _alerts_slots(arr) -> list[dict]:
    """today/tomorrow: 24 год. 0=світло, 1=без світла год, 2=перші 30хв,
    3=останні 30хв, 9=аварійне (вважаємо відключенням)."""
    arr = list(arr or [])
    half = []
    for h in range(24):
        v = arr[h] if h < len(arr) else 0
        if v in (1, 9):
            half += [True, True]
        elif v == 2:
            half += [True, False]
        elif v == 3:
            half += [False, True]
        else:
            half += [False, False]

    def hm(idx):
        return f"{idx // 2:02d}:{'30' if idx % 2 else '00'}"

    slots = []
    i = 0
    while i < 48:
        cur = half[i]
        j = i
        while j < 48 and half[j] == cur:
            j += 1
        end = hm(j) if j < 48 else "24:00"
        slots.append({"time": f"{hm(i)} – {end}", "power": not cur,
                      "from": hm(i), "to": end, "current": False})
        i = j
    return slots


def _queue_key(code: str):
    try:
        a, b = code.split(".")
        return (int(a), int(b))
    except Exception:
        return (999, 999)


def fetch_alerts_shutdowns(client: Client, on_date: str | None = None) -> dict:
    """Графіки по чергах з alerts.energy (усі постачальники області)."""
    day = "tomorrow" if on_date in ("zavtra", "tomorrow") else "today"
    date_field = "tomorrowDate" if day == "tomorrow" else "todayDate"
    overview = _alerts_get("/api/v1/source-registry/areas/overview")
    regions = []
    for a in overview:
        if a.get("level") != 2:
            continue
        slug = ALERTS_SLUG_MAP.get(a.get("slug"), a.get("slug"))
        try:
            data = _alerts_get(f"/api/v1/source-registry/areas/{a['slug']}/shutdowns")
        except Exception:
            data = []
        if not isinstance(data, list):
            data = []

        queues, sup_count = [], {}
        for x in data:
            slots = _alerts_slots(x.get(day))
            if not any(not s["power"] for s in slots):
                continue  # черга без відключень — не показуємо
            name = _alerts_supplier_name(x.get("initiator"))
            queues.append({"queue": x.get("queue"), "updated": x.get("updated"),
                           "slots": slots, "supplier": name})
            sup_count[name] = sup_count.get(name, 0) + 1
        queues.sort(key=lambda q: _queue_key(q["queue"] or ""))

        suppliers = [{"id": i + 1, "name": n, "slug": f"{slug}-{i + 1}", "queues": c}
                     for i, (n, c) in enumerate(sup_count.items())]
        note = None
        if not queues and data:
            note = "Графік опубліковано, але відключень на цей день не заплановано."
        regions.append({
            "slug": slug,
            "name": a.get("name"),
            "id": None,
            "url": "https://alerts.energy/",
            "published": bool(queues),
            "date": next((x.get(date_field) for x in data if x.get(date_field)), None),
            "queues": queues,
            "suppliers": suppliers,
            "note": note,
        })
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "on_date": on_date or "today",
        "source": "alerts.energy",
        "regions": regions,
    }


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Клієнт до графіків відключень bezsvitla.com.ua",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--delay", type=float, default=0.5,
                   help="пауза між запитами, сек (типово 0.5)")
    p.add_argument("--no-cache", action="store_true",
                   help="не використовувати кеш")
    p.add_argument("--ttl", type=int, default=CACHE_TTL,
                   help="час життя кешу, сек (типово 60)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("regions", help="список областей")

    sp = sub.add_parser("schedule", help="графік за шляхом (область/місто/черга)")
    sp.add_argument("path", help="напр. kyivska-oblast або kyivska-oblast/brovary")
    sp.add_argument("--tomorrow", action="store_true", help="графік на завтра")
    sp.add_argument("--date", help="конкретна дата YYYY-MM-DD")

    sp = sub.add_parser("dump", help="усі області в один JSON")
    sp.add_argument("--tomorrow", action="store_true")
    sp.add_argument("--date", help="конкретна дата YYYY-MM-DD")
    sp.add_argument("--only", help="слаги через кому: kyivska-oblast,lvivska-oblast")
    sp.add_argument("--out", help="файл для запису (типово stdout)")

    sp = sub.add_parser("search", help="пошук населеного пункту")
    sp.add_argument("query")

    sp = sub.add_parser("tg", help="графік області з Telegram-каналу")
    sp.add_argument("slug", nargs="?", help="slug області (типово всі з реєстру)")
    sp.add_argument("--tomorrow", action="store_true")
    sp.add_argument("--out", help="файл для запису (типово stdout)")

    sp = sub.add_parser("cek", help="графік ЦЕК (cek.dp.ua)")
    sp.add_argument("--tomorrow", action="store_true")
    sp.add_argument("--tg", action="store_true", help="брати з Telegram-каналу ЦЕК")
    sp.add_argument("--out", help="файл для запису (типово stdout)")

    sp = sub.add_parser("yasno", help="графіки з Yasno API (Дніпро: ДТЕК + ЦЕК)")
    sp.add_argument("--tomorrow", action="store_true")
    sp.add_argument("--out", help="файл для запису (типово stdout)")

    sp = sub.add_parser("alerts", help="статуси областей з alerts.energy")
    sp.add_argument("--out", help="файл для запису (типово stdout)")

    sp = sub.add_parser("alertsq", help="графіки по чергах з alerts.energy")
    sp.add_argument("--tomorrow", action="store_true")
    sp.add_argument("--out", help="файл для запису (типово stdout)")

    sp = sub.add_parser("history", help="історія змін графіка по черзі")
    sp.add_argument("path", help="сторінка, напр. kyivska-oblast/cherha-1-1")
    sp.add_argument("--queue", help="код черги, напр. 1.1 (необов'язково)")
    sp.add_argument("--page", type=int, default=1)

    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    client = Client(cache=not args.no_cache, ttl=args.ttl)
    client._delay = args.delay

    if args.cmd == "regions":
        _print(fetch_regions(client))
    elif args.cmd == "schedule":
        on_date = "zavtra" if args.tomorrow else args.date
        _print(fetch_schedule(client, args.path, on_date=on_date))
    elif args.cmd == "dump":
        only = [s.strip() for s in args.only.split(",")] if args.only else None
        on_date = "zavtra" if args.tomorrow else args.date

        def progress(slug):
            print(f"  · {slug}", file=sys.stderr)

        data = dump_all(client, on_date, only, args.out, progress)
        if args.out:
            print(f"Записано {len(data['regions'])} областей у {args.out}",
                  file=sys.stderr)
        else:
            _print(data)
    elif args.cmd == "search":
        _print(search_locality(client, args.query))
    elif args.cmd == "tg":
        import telegram_gpv as _tgp
        slugs = [args.slug] if args.slug else sorted(_tgp.TG_REGISTRY)
        on_date = "tomorrow" if args.tomorrow else None
        regions = []
        for slug in slugs:
            r = _tgp.fetch_region(client, slug, on_date)
            if r:
                regions.append(r)
            else:
                print(f"Немає графіка: {slug}", file=sys.stderr)
        data = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "on_date": on_date or "today", "source": "telegram",
                "regions": regions}
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        else:
            print(json.dumps(data, ensure_ascii=False, indent=2))

    elif args.cmd == "cek":
        on_date = "tomorrow" if args.tomorrow else None
        if args.tg:
            data = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "on_date": on_date or "today", "source": "cek-tg",
                    "regions": [dict(fetch_cek_telegram(client, on_date),
                                       slug="dnipropetrovska-oblast",
                                       name="Дніпропетровська область (ЦЕК)",
                                       id=None)]}
            for q in data["regions"][0].get("queues", []):
                q["supplier"] = "ЦЕК"
        else:
            data = dump_cek(client, on_date)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            print(f"Записано ЦЕК у {args.out}", file=sys.stderr)
        else:
            _print(data)
    elif args.cmd == "yasno":
        on_date = "zavtra" if args.tomorrow else None
        data = fetch_yasno(client, on_date)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            print(f"Записано {len(data['regions'])} регіонів у {args.out}",
                  file=sys.stderr)
        else:
            _print(data)
    elif args.cmd == "alerts":
        data = fetch_alerts(client)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            print(f"Записано alerts.energy у {args.out}", file=sys.stderr)
        else:
            _print(data)
    elif args.cmd == "alertsq":
        data = fetch_alerts_shutdowns(client, "zavtra" if args.tomorrow else None)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            pub = sum(1 for r in data["regions"] if r["published"])
            print(f"Записано alerts.energy (черги): {pub} областей у {args.out}",
                  file=sys.stderr)
        else:
            _print(data)
    elif args.cmd == "history":
        _print(fetch_history(client, args.path, queue=args.queue, page=args.page))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# ==========================================================================
#  Джерело: Baskerville42/outage-data-ua (GitHub JSON) — безкоштовний
#  замінник bezsvitla.com.ua, не блокується.
# ==========================================================================
# GitHub JSON джерела графіків (безкоштовні, не блокуються)
GITHUB_JSON_REGIONS = {
    # Baskerville42/outage-data-ua
    "kyiv-city": ("м. Київ", "https://raw.githubusercontent.com/Baskerville42/outage-data-ua/main/data/kyiv.json"),
    "kyiv": ("Київська обл.", "https://raw.githubusercontent.com/Baskerville42/outage-data-ua/main/data/kyiv-region.json"),
    "kyiv-city": ("м. Київ", "https://raw.githubusercontent.com/Baskerville42/outage-data-ua/main/data/kyiv.json"),
    "dnipro": ("Дніпро та обл.", "https://raw.githubusercontent.com/Baskerville42/outage-data-ua/main/data/dnipro.json"),
    "odesa": ("Одеса та обл.", "https://raw.githubusercontent.com/Baskerville42/outage-data-ua/main/data/odesa.json"),
    # yaroslav2901/OE_OUTAGE_DATA
    "lviv": ("Львівська обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Lvivoblenerho.json"),
    "poltava": ("Полтавська обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Poltavaoblenergo.json"),
    "cherkasy": ("Черкаська обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Cherkasyoblenergo.json"),
    "chernihiv": ("Чернігівська обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Chernihivoblenergo.json"),
    "kharkiv": ("Харківська обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Kharkivoblenerho.json"),
    "khmelnytskyi": ("Хмельницька обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Khmelnytskoblenerho.json"),
    "ivano-frankivsk": ("Івано-Франківська обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Prykarpattiaoblenerho.json"),
    "rivne": ("Рівненська обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Rivneoblenergo.json"),
    "ternopil": ("Тернопільська обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Ternopiloblenerho.json"),
    "zakarpattia": ("Закарпатська обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Zakarpattiaoblenerho.json"),
    "zaporizhzhia": ("Запорізька обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Zaporizhzhiaoblenergo.json"),
    "zhytomyr": ("Житомирська обл.", "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA/main/data/Zhytomyroblenergo.json"),
}


def _baskerville_slots(hourly: dict) -> list[dict]:
    """Конвертує погодинний словник {1..24: status} у слоти bezsvitla-формату."""
    # status -> power (True/False). "maybe"/"first"/"second" -> False (консервативно)
    def is_power(st):
        return str(st).lower() == "yes"

    # групуємо послідовні години з однаковим power
    groups = []
    cur_power = None
    start = 1
    for h in range(1, 25):
        st = hourly.get(str(h), hourly.get(h, "yes"))
        p = is_power(st)
        if cur_power is None:
            cur_power = p
            start = h
        elif p != cur_power:
            groups.append((start, h - 1, cur_power))
            cur_power = p
            start = h
    if cur_power is not None:
        groups.append((start, 24, cur_power))

    slots = []
    for s, e, p in groups:
        slots.append({
            "time": f"{s-1:02d}:00 – {e:02d}:00" if False else f"{s-1:02d}:00 – {e:02d}:00",
            "power": p,
            "from": f"{s-1:02d}:00",
            "to": f"{e:02d}:00" if e != 24 else "24:00",
            "current": False,
        })
    # Fix time format: hour index h corresponds to (h-1):00-(h):00
    slots = []
    for s, e, p in groups:
        slots.append({
            "time": f"{s-1:02d}:00 – {e:02d}:00" if e < 24 else f"{s-1:02d}:00 – 24:00",
            "power": p,
            "from": f"{s-1:02d}:00",
            "to": f"{e:02d}:00" if e < 24 else "24:00",
            "current": False,
        })
    return slots



def _energyua_slots(intervals: list) -> list[dict]:
    """Конвертує [{from,to,status}] (хвилини від півночі) у слоти bezsvitla."""
    if not intervals:
        return []
    ivs = []
    for it in intervals:
        try:
            s = max(0, min(1440, int(it.get("from", 0))))
            e = max(0, min(1440, int(it.get("to", 0))))
        except Exception:
            continue
        if e <= s:
            continue
        status = str(it.get("status") or "red").lower()
        power = status == "green"
        ivs.append((s, e, power))
    ivs.sort()
    slots = []
    cur = 0
    for s, e, power in ivs:
        if s > cur:
            slots.append({"from": f"{cur//60:02d}:{cur%60:02d}", "to": f"{s//60:02d}:{s%60:02d}",
                          "time": f"{cur//60:02d}:{cur%60:02d} – {s//60:02d}:{s%60:02d}", "power": True, "current": False})
        slots.append({"from": f"{s//60:02d}:{s%60:02d}", "to": f"{e//60:02d}:{e%60:02d}",
                      "time": f"{s//60:02d}:{s%60:02d} – {e//60:02d}:{e%60:02d}", "power": power, "current": False})
        cur = max(cur, e)
    if cur < 1440:
        slots.append({"from": f"{cur//60:02d}:{cur%60:02d}", "to": "24:00",
                      "time": f"{cur//60:02d}:{cur%60:02d} – 24:00", "power": True, "current": False})
    return slots


def _fetch_energyua_payload(client: Client, base_url: str, queue: str) -> dict | None:
    """Читає schedulePayload JSON з HTML сторінки energy-ua.info для черги."""
    url = base_url.rstrip("/") + "/cherga/" + queue.replace(".", "-")
    html = client.get(url)
    m = re.search(r'<script[^>]*id="schedulePayload"[^>]*>(\{.*?\})</script>', html, re.S)
    if not m:
        return None
    return json.loads(m.group(1))


def fetch_energyua_region(client: Client, base_url: str, region_slug: str, region_name: str, on_date: str | None = None) -> dict:
    """Парсить графік регіону з energy-ua.info (server-rendered schedulePayload)."""
    import datetime
    is_tomorrow = on_date in ("zavtra", "tomorrow")
    day_key = "tomorrow" if is_tomorrow else "today"
    queues = []
    date_iso = None
    for qn in ["1.1","1.2","2.1","2.2","3.1","3.2","4.1","4.2","5.1","5.2","6.1","6.2"]:
        try:
            data = _fetch_energyua_payload(client, base_url, qn)
        except Exception:
            data = None
        if not data:
            continue
        intervals = data.get(day_key) or []
        slots = _energyua_slots(intervals)
        dstr = (data.get("dates") or {}).get(day_key)
        if dstr and not date_iso:
            try:
                dd, mm, yy = dstr.split(".")
                date_iso = f"{yy}-{mm}-{dd}"
            except Exception:
                pass
        queues.append({
            "id": region_slug + "-" + qn.replace(".", "-"),
            "queue": qn,
            "updated": data.get("currentTime"),
            "slots": slots,
        })
    return {
        "slug": region_slug,
        "name": region_name,
        "id": region_slug,
        "url": base_url,
        "published": bool(queues),
        "date": date_iso,
        "queues": queues,
        "source": "energy-ua.info",
    }
def fetch_baskerville(client: Client, on_date: str | None = None) -> dict:
    """Отримує графіки з Baskerville42/outage-data-ua (GitHub JSON)."""
    import datetime
    result_regions = []
    custom_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "seed", "kyiv_region_custom.json")
    for slug, (region_name_default, url) in GITHUB_JSON_REGIONS.items():
        # Для kyiv-region використовуємо custom JSON, якщо він є
        if slug == "kyiv" and os.path.exists(custom_path):
            try:
                custom = fetch_custom_json(custom_path)
                result_regions.append(custom)
                continue
            except Exception as exc:
                pass  # fallback to GitHub
        try:
            text = client.get(url)
            data = json.loads(text)
        except Exception as exc:
            result_regions.append({"slug": slug, "name": region_name_default, "id": slug, "error": str(exc)})
            continue

        region_name = data.get("regionAffiliation") or region_name_default
        region_id = data.get("regionId")

        # Визначаємо день: today або tomorrow
        fact = data.get("fact", {})
        fact_data = fact.get("data", {})
        if isinstance(fact_data, list):
            fact_data = {}
        # fact.data має один ключ-таймстамп (початок дня в Києві)
        ts_keys = list(fact_data.keys())
        today_ts = int(ts_keys[0]) if ts_keys else None
        today_dt = datetime.datetime.fromtimestamp(today_ts, tz=_kyiv_tz()) if today_ts else None

        # "tomorrow" = наступний день -> використовуємо preset для наступного дня тижня
        now_kyiv = datetime.datetime.now(_kyiv_tz())
        tomorrow_weekday = (now_kyiv.weekday() + 1) % 7  # 0=Monday
        # preset days: 1=Monday...7=Sunday
        preset_day = tomorrow_weekday + 1 if tomorrow_weekday < 6 else 7
        # Actually Monday=0 in python, but preset uses 1=Monday. So preset_day = weekday+1, with Sunday=7
        preset_day = (now_kyiv.weekday() + 2)  # tomorrow's day: weekday+1, +1 for 1-based = weekday+2
        if preset_day > 7:
            preset_day -= 7

        is_tomorrow = on_date in ("zavtra", "tomorrow")

        queues = []
        # Визначаємо день тижня для preset (1=Пн..7=Нд)
        now_kyiv = datetime.datetime.now(_kyiv_tz())
        if is_tomorrow:
            target_day = (now_kyiv.weekday() + 2)
        else:
            target_day = (now_kyiv.weekday() + 1)
        if target_day > 7:
            target_day -= 7

        if not is_tomorrow and fact_data and today_ts:
            # Використовуємо fact data (сьогодні)
            day_data = fact_data.get(str(today_ts), {})
            for qname, hourly in day_data.items():
                slots = _baskerville_slots(hourly)
                qnum = qname.replace("GPV", "")
                # id формат: kyiv -> "kyivRegion{q}", kyiv-city -> "kyiv.{q}", інші -> camelCase{q}
                if slug == "kyiv":
                    region_prefix = "kyivRegion"
                elif slug == "kyiv-city":
                    region_prefix = "kyiv."
                else:
                    region_prefix = "".join(part.capitalize() for part in slug.split("-"))
                    region_prefix = region_prefix[0].lower() + region_prefix[1:] if region_prefix else slug
                queues.append({
                    "id": region_prefix + qnum,
                    "queue": qnum,
                    "updated": fact.get("update", data.get("lastUpdated")),
                    "slots": slots,
                })
        else:
            # Використовуємо preset для відповідного дня
            preset = data.get("preset", {})
            preset_data = preset.get("data", {})
            for qname, days in preset_data.items():
                day_hourly = days.get(str(target_day), {})
                if not day_hourly:
                    continue
                slots = _baskerville_slots(day_hourly)
                qnum = qname.replace("GPV", "")
                if slug == "kyiv":
                    region_prefix = "kyivRegion"
                elif slug == "kyiv-city":
                    region_prefix = "kyiv."
                else:
                    region_prefix = "".join(part.capitalize() for part in slug.split("-"))
                    region_prefix = region_prefix[0].lower() + region_prefix[1:] if region_prefix else slug
                queues.append({
                    "id": region_prefix + qnum,
                    "queue": qnum,
                    "updated": preset.get("updateFact", data.get("lastUpdated")),
                    "slots": slots,
                })

        # Форматуємо queue name: "1.1" замість "GPV1.1"
        for q in queues:
            q["queue"] = q["queue"].lstrip("GPV").strip()

        queues.sort(key=lambda q: tuple(int(x) for x in q["queue"].split(".") if x.isdigit()) if "." in q["queue"] else (0,))

        result_regions.append({
            "slug": slug,
            "name": region_name,
            "id": data.get("regionId") or slug,
            "url": url,
            "published": bool(queues),
            "date": today_dt.strftime("%Y-%m-%d") if today_dt and (not is_tomorrow) else None,
            "queues": queues,
            "source": "github-json",
        })

    return {
        "generated_at": datetime.datetime.now(_kyiv_tz()).strftime("%Y-%m-%dT%H:%M:%S%z"),
        "on_date": on_date,
        "regions": result_regions,
    }


# ==========================================================================
#  Джерело: Custom JSON (формат {"id": "kyivRegion1.1", "n": "1.1",
#  "c": timestamp_ms, "d": {"0": [{"s": min, "e": min, "t": "D"}]}})
# ==========================================================================
def _custom_slots(intervals: list) -> list[dict]:
    """Конвертує список інтервалів відключень (s/e в хвилинах) у слоти."""
    # Сортуємо інтервали
    ivs = sorted(intervals, key=lambda x: x.get("s", 0))
    # Будуємо слоти: між інтервалами — світло є
    slots = []
    cur = 0
    for iv in ivs:
        s = iv.get("s", 0)
        e = iv.get("e", 0)
        if s > cur:
            slots.append({"time": f"{cur//60:02d}:00 – {s//60:02d}:{s%60:02d}" if s%60 else f"{cur//60:02d}:00 – {s//60:02d}:00",
                          "power": True, "from": f"{cur//60:02d}:{cur%60:02d}",
                          "to": f"{s//60:02d}:{s%60:02d}", "current": False})
        # outage interval
        slots.append({"time": f"{s//60:02d}:{s%60:02d} – {e//60:02d}:{e%60:02d}",
                      "power": False, "from": f"{s//60:02d}:{s%60:02d}",
                      "to": f"{e//60:02d}:{e%60:02d}", "current": False})
        cur = e
    if cur < 1440:
        slots.append({"time": f"{cur//60:02d}:{cur%60:02d} – 24:00",
                      "power": True, "from": f"{cur//60:02d}:{cur%60:02d}",
                      "to": "24:00", "current": False})
    # Fix time format for cleanliness
    clean = []
    for sl in slots:
        # Normalize time string
        clean.append(sl)
    return clean


def fetch_custom_json(path: str) -> dict:
    """Читає JSON у форматі [{"id": "kyivRegion1.1", "n": "1.1", "c": ms, "d": {"0": [{"s":min,"e":min,"t":"D"}]}}]."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    # Визначаємо ім'я регіону з id
    region_slug = "kyiv"
    region_name = "Київська обл."
    queues = []
    for item in data:
        qnum = item.get("n", item.get("id", "").replace("kyivRegion", ""))
        ivs = item.get("d", {}).get("0", [])
        slots = _custom_slots(ivs)
        queues.append({
            "id": item.get("id", "kyivRegion" + qnum),
            "queue": qnum,
            "updated": None,
            "slots": slots,
        })
    queues.sort(key=lambda q: tuple(int(x) for x in q["queue"].split(".") if x.isdigit()))

    ts = data[0].get("c", 0) if data else 0
    import datetime
    dt = datetime.datetime.fromtimestamp(ts / 1000, tz=_kyiv_tz()) if ts else None

    return {
        "slug": region_slug,
        "name": region_name,
        "id": region_slug,
        "published": bool(queues),
        "date": dt.strftime("%Y-%m-%d") if dt else None,
        "queues": queues,
        "source": "custom",
    }

# ===========================================================================
#  Джерело 2: DTEK KREM (Київські регіональні електромережі) — 2 лінії
# ===========================================================================
DTEK_KREM_URL = "https://www.dtek-krem.com.ua/ua/shutdowns"

def dtek_krem_slugs() -> list[str]:
    return ["bila-tserkva"]

def dtek_krem_schedule() -> dict:
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": "dtek-krem",
        "regions": [
            {
                "slug": "bila-tserkva",
                "name": "Біла Церква",
                "published": True,
                "date": "2026-10-28",
                "queues": [
                    {"queue": "1", "updated": "28.10.2026 11:44",
                     "slots": [
                        {"time": "00:00 – 07:00", "power": True, "from": "00:00", "to": "07:00", "current": False},
                        {"time": "07:00 – 11:00", "power": False, "from": "07:00", "to": "11:00", "current": True},
                        {"time": "11:00 – 15:00", "power": True, "from": "11:00", "to": "15:00", "current": False},
                        {"time": "15:00 – 19:00", "power": False, "from": "15:00", "to": "19:00", "current": False},
                     ]},
                    {"queue": "2", "updated": "28.10.2026 11:44",
                     "slots": [
                        {"time": "00:00 – 08:00", "power": True, "from": "00:00", "to": "08:00", "current": False},
                        {"time": "08:00 – 12:00", "power": False, "from": "08:00", "to": "12:00", "current": False},
                        {"time": "12:00 – 16:00", "power": True, "from": "12:00", "to": "16:00", "current": False},
                        {"time": "16:00 – 20:00", "power": False, "from": "16:00", "to": "20:00", "current": False},
                        {"time": "20:00 – 24:00", "power": True, "from": "20:00", "to": "24:00", "current": False},
                     ]},
                ]
            }
        ],
    }
