#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Графіки погодинних відключень з офіційних Telegram-каналів обленерго.

Канали публікують ГПВ зазвичай увечері напередодні — раніше, ніж сайти.
Формати різні, тому під кожен канал свій парсер рядків, а вихід уніфіковано
до формату fetch_schedule: {date, published, queues:[{queue, updated, slots}]}.

Реєстр:
    TG_REGISTRY: slug області -> {channel, parser, name}
"""
from __future__ import annotations

import datetime as _dt
import html as _ihtml
import re as _re

UA_MONTHS_GEN = {
    "січня": 1, "лютого": 2, "березня": 3, "квітня": 4,
    "травня": 5, "червня": 6, "липня": 7, "серпня": 8,
    "вересня": 9, "жовтня": 10, "листопада": 11, "грудня": 12,
}


def kyiv_tzinfo():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Kyiv")
    except Exception:
        return _dt.timezone(_dt.timedelta(hours=2))  # зимовий час


def target_iso(on_date: str | None) -> str:
    now = _dt.datetime.now(kyiv_tzinfo())
    if on_date in ("tomorrow", "zavtra"):
        return (now + _dt.timedelta(days=1)).strftime("%Y-%m-%d")
    if on_date and _re.match(r"^\d{4}-\d{2}-\d{2}$", str(on_date)):
        return str(on_date)
    return now.strftime("%Y-%m-%d")


def fetch_channel_messages(client, channel: str, want_iso: str | None = None,
                           max_pages: int = 4) -> list[tuple]:
    """[(posted_utc, url, text)] з каналу (новіші спочатку).

    t.me/s/ показує лише ~20 останніх постів; для жвавих каналів гортаємо
    назад через ?before=, доки не знайдемо дату want_iso (або не вичерпаємо
    max_pages). Без want_iso — лише перша сторінка.
    """
    out: list = []
    seen: set = set()
    before = None
    now = _dt.datetime.now(kyiv_tzinfo())
    for _ in range(max(1, max_pages if want_iso else 1)):
        page_url = (f"https://t.me/s/{channel}?before={before}"
                    if before else f"https://t.me/s/{channel}")
        try:
            html = client.get(page_url)
        except Exception:
            break
        blocks = html.split('<div class="tgme_widget_message_wrap')[1:]
        if not blocks:
            break
        min_id = None
        want_found = False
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
            try:
                posted = _dt.datetime.fromisoformat(m_time.group(1))
            except ValueError:
                posted = None
            url = (f"https://t.me/{m_post.group(1)}"
                   if m_post else f"https://t.me/s/{channel}")
            if url not in seen:
                seen.add(url)
                out.append((posted, url, text))
            if m_post:
                try:
                    mid = int(m_post.group(1).rsplit("/", 1)[1])
                    min_id = mid if min_id is None else min(min_id, mid)
                except ValueError:
                    pass
            if want_iso and message_iso(text, now) == want_iso:
                want_found = True
        if not want_iso or want_found or min_id is None or min_id <= 1:
            break
        before = min_id
    return out


def message_iso(text: str, now: _dt.datetime) -> str | None:
    """Дата ГПВ з тексту («на 4 листопада», «06 ЛИСТОПАДА»)."""
    m = _re.search(
        r"(\d{1,2})\s+(січня|лютого|березня|квітня|травня|червня|липня|серпня|вересня|жовтня|листопада|грудня)",
        text, _re.I,
    )
    if not m:
        return None
    month = UA_MONTHS_GEN[m.group(2).lower()]
    day = int(m.group(1))
    year = now.year
    if now.month == 12 and month == 1 and day < 15:
        year += 1
    if now.month == 1 and month == 12 and day > 15:
        year -= 1
    return f"{year}-{month:02d}-{day:02d}"


def _queue_sort_key(q: str):
    nums = [int(x) for x in _re.findall(r"\d+", q)]
    return tuple(nums) + (0,) * (2 - len(nums)) if len(nums) <= 2 else tuple(nums)


def _slots_from_ranges(ranges: list[str], updated: str) -> list[dict]:
    def to_min(t):
        h, m = t.split(":")
        return int(h) * 60 + int(m)

    offs = []
    for tr in ranges:
        a, b = tr.split("-")
        s, e = to_min(a), to_min(b)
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
                         "power": True, "from": f"{cur//60:02d}:{cur%60:02d}",
                         "to": f"{s//60:02d}:{s%60:02d}"})
        slots.append({"time": f"{s//60:02d}:{s%60:02d} – {e//60:02d}:{e%60:02d}",
                      "power": False, "from": f"{s//60:02d}:{s%60:02d}",
                      "to": f"{e//60:02d}:{e%60:02d}"})
        cur = e
    if cur < 1440:
        slots.append({"time": f"{cur//60:02d}:{cur%60:02d} – 24:00",
                      "power": True, "from": f"{cur//60:02d}:{cur%60:02d}", "to": "24:00"})
    return slots


def parse_cek_blocks(text: str) -> dict:
    """Формат ЦЕК: '🔹 Черга 1.1' + рядки '00:00-02:30'."""
    tlines = [l.strip() for l in text.split("\n") if l.strip()]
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
    return first


def _unit_key(unit: str, num: str) -> str:
    unit = (unit or "").lower()
    if "груп" in unit or "group" in unit:
        return f"Група {num}"
    return num


def parse_inline_queues(text: str) -> dict:
    """Формат Черкас/Чернівців: '1.1 00:00 - 04:00, ...' або 'Група 1: ...'."""
    first: dict = {}
    for l in [x.strip() for x in text.split("\n") if x.strip()]:
        m = _re.match(r"^(?:(Черга|Група|Группа)\s*)?([\d.]+)\s*:?\s+(.+)$", l, _re.I)
        if not m:
            continue
        ranges = _re.findall(r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", m.group(3))
        if not ranges:
            continue
        key = _unit_key(m.group(1), m.group(2))
        if key not in first:
            first[key] = [f"{a}-{b}" for a, b in ranges]
    return first


PARSERS = {
    "cek_blocks": parse_cek_blocks,
    "inline_queues": parse_inline_queues,
}

# slug області -> канал і парсер. Формат повідомлень перевірено вручну.
TG_REGISTRY: dict[str, dict] = {
    "kyiv": {
        "channel": "kyiv_bezsvitla",
        "parser": "kyiv_parts",
        "name": "м. Київ",
    },
    "kyivska-oblast": {
        "channel": "kyivska_bezsvitla",
        "parser": "kyiv_parts",
        "name": "Київська область",
    },
    "vinnytska-oblast": {
        "channel": "vinnytska_bezsvitla", "bezsvitla_tg": True,
        "name": "Вінницька область",
    },
    "volynska-oblast": {
        "channel": "volynska_bezsvitla", "bezsvitla_tg": True,
        "name": "Волинська область",
    },
    "dnipropetrovska-oblast": {
        "channel": "dnipropetrovska_bezsvitla", "bezsvitla_tg": True,
        "name": "Дніпропетровська область",
    },
    "zhytomyrska-oblast": {
        "channel": "zhytomyrska_bezsvitla", "bezsvitla_tg": True,
        "name": "Житомирська область",
    },
    "zakarpatska-oblast": {
        "channel": "zakarpatska_bezsvitla", "bezsvitla_tg": True,
        "name": "Закарпатська область",
    },
    "zaporizka-oblast": {
        "channel": "zaporizka_bezsvitla", "bezsvitla_tg": True,
        "name": "Запорізька область",
    },
    "kirovohradska-oblast": {
        "channel": "kirovohradska_bezsvitla", "bezsvitla_tg": True,
        "name": "Кіровоградська область",
    },
    "lvivska-oblast": {
        "channel": "lvivska_bezsvitla", "bezsvitla_tg": True,
        "name": "Львівська область",
    },
    "mykolaivska-oblast": {
        "channel": "mykolaivska_bezsvitla", "bezsvitla_tg": True,
        "name": "Миколаївська область",
    },
    "odeska-oblast": {
        "channel": "odeska_bezsvitla", "bezsvitla_tg": True,
        "name": "Одеська область",
    },
    "poltavska-oblast": {
        "channel": "poltavska_bezsvitla", "bezsvitla_tg": True,
        "name": "Полтавська область",
    },
    "rivnenska-oblast": {
        "channel": "rivnenska_bezsvitla", "bezsvitla_tg": True,
        "name": "Рівненська область",
    },
    "sumska-oblast": {
        "channel": "sumska_bezsvitla", "bezsvitla_tg": True,
        "name": "Сумська область",
    },
    "ternopilska-oblast": {
        "channel": "ternopilska_bezsvitla", "bezsvitla_tg": True,
        "name": "Тернопільська область",
    },
    "kharkivska-oblast": {
        "channel": "kharkivska_bezsvitla", "bezsvitla_tg": True,
        "name": "Харківська область",
    },
    "khmelnytska-oblast": {
        "channel": "khmelnytska_bezsvitla", "bezsvitla_tg": True,
        "name": "Хмельницька область",
    },
    "chernivetska-oblast": {
        "channel": "chernivetska_bezsvitla", "bezsvitla_tg": True,
        "name": "Чернівецька область",
    },
    "chernihivska-oblast": {
        "channel": "chernihivska_bezsvitla", "bezsvitla_tg": True,
        "name": "Чернігівська область",
    },
    "ivano-frankivska-oblast": {
        "channel": "ivano_frankivska_bezsvitla", "bezsvitla_tg": True,
        "name": "Івано-Франківська область",
    },
    "dnipropetrovska-oblast-cek": {
        "channel": "cek_info",
        "parser": "cek_blocks",
        "name": "Дніпропетровська область (ЦЕК)",
    },
    "cherkaska-oblast": {
        "channel": "pat_cherkasyoblenergo",
        "parser": "inline_queues",
        "name": "Черкаська область",
    },
}


def fetch_region(client, slug: str, on_date: str | None = None) -> dict | None:
    """Графік області з Telegram. None — канал не налаштовано або графіка немає."""
    if slug in TG_HANDLERS:
        try:
            return TG_HANDLERS[slug](client, on_date)
        except Exception:
            return None
    cfg = TG_REGISTRY.get(slug)
    if not cfg:
        return None
    if cfg.get("bezsvitla_tg"):
        try:
            return fetch_kyiv_region(client, on_date,
                                     channel=cfg["channel"],
                                     slug=slug,
                                     name=cfg["name"])
        except Exception:
            return None
    want = target_iso(on_date)
    now = _dt.datetime.now(kyiv_tzinfo())
    parser = PARSERS[cfg["parser"]]
    try:
        messages = fetch_channel_messages(client, cfg["channel"], want_iso=want)
    except Exception:
        return None
    # Об'єднуємо всі пости на цю дату: новіші перекривають ті самі черги,
    # відсутні в них черги добираємо зі старіших (вечірні пости часто
    # містять лише групи з вечірніми відключеннями).
    dated = []
    for posted, url, text in messages:
        if message_iso(text, now) != want:
            continue
        first = parser(text)
        if not first:
            continue
        ts = posted.timestamp() if posted else 0
        dated.append((ts, url, first, posted))
    if not dated:
        return None
    dated.sort(key=lambda x: x[0], reverse=True)  # новіші спочатку
    first = {}
    q_ts: dict[str, float] = {}
    q_posted: dict[str, object] = {}
    for ts, purl, part, pposted in dated:
        for q, rs in part.items():
            if q not in first:
                first[q] = rs
                q_ts[q] = ts
                q_posted[q] = pposted
    _, url, _, posted = dated[0]
    def _fmt_posted(pposted, ts):
        p = pposted or posted
        if p:
            try:
                return p.astimezone(kyiv_tzinfo()).strftime("%d.%m.%Y %H:%M")
            except Exception:
                pass
        if ts:
            try:
                return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).astimezone(kyiv_tzinfo()).strftime("%d.%m.%Y %H:%M")
            except Exception:
                pass
        return now.strftime("%d.%m.%Y %H:%M")
    queues = []
    for q in sorted(first, key=_queue_sort_key):
        upd = _fmt_posted(q_posted.get(q), q_ts.get(q, 0.0))
        slots = _slots_from_ranges(first[q], upd)
        if not any(not s["power"] for s in slots):
            continue
        queues.append({"queue": q, "updated": upd, "slots": slots})
    if not queues:
        return None
    return {
        "slug": slug,
        "name": cfg["name"],
        "id": None,
        "url": url,
        "date": want,
        "published": True,
        "queues": queues,
        "path": f"tg:{cfg['channel']}",
        "note": None,
    }


def apply_core_overrides(doc: dict, client, on_date: str | None = None) -> dict:
    """Замінює області в документі dump_all свіжішими даними з Telegram.

    Умова заміни: Telegram опублікував графік саме на очікувану дату
    (сьогодні/завтра за Києвом) з непорожніми чергами. Інакше лишаємо сайт.
    """
    if not isinstance(doc, dict) or not doc.get("regions"):
        return doc
    want = target_iso("tomorrow" if on_date in ("tomorrow", "zavtra") else None)
    # Явна дата dump_all (grafik-na-YYYY-MM-DD) має пріоритет.
    if isinstance(on_date, str) and __import__("re").match(r"^\d{4}-\d{2}-\d{2}$", on_date):
        want = on_date
    replaced = []
    regions = []
    for r in doc["regions"]:
        slug = r.get("slug") if isinstance(r, dict) else None
        if slug in TG_REGISTRY:
            try:
                tg = fetch_region(client, slug, want)
            except Exception:
                tg = None
            if (isinstance(tg, dict) and tg.get("published")
                    and tg.get("date") == want and tg.get("queues")):
                merged = dict(r)
                # Об'єднуємо черги: база (сайт) + Telegram. Telegram дає свіжіші
                # слоти для тих черг, що він публікує; черги, яких у Telegram
                # немає (напр. 1.1, 4.1 у Тернополі), лишаються з сайту.
                tg_queues = {q.get("queue"): q for q in tg.get("queues", [])
                             if isinstance(q, dict) and q.get("queue") is not None}
                base_queues = list(merged.get("queues") or [])
                merged_queues = []
                seen_q = set()
                def _ts(q):
                    try:
                        u = str((q or {}).get("updated") or "")
                        import datetime as _dt
                        return _dt.datetime.strptime(u, "%d.%m.%Y %H:%M")
                    except Exception:
                        return None
                for q in base_queues:
                    qn = q.get("queue")
                    seen_q.add(qn)
                    if qn in tg_queues:
                        tq = dict(tg_queues[qn])
                        if q.get("supplier") and not tq.get("supplier"):
                            tq["supplier"] = q.get("supplier")
                        # Якщо сайт має новіший час оновлення для цієї черги — лишаємо сайт.
                        ts_site = _ts(q)
                        ts_tg = _ts(tq)
                        if ts_site and ts_tg and ts_site > ts_tg:
                            merged_queues.append(q)
                        else:
                            merged_queues.append(tq)
                    else:
                        merged_queues.append(q)
                for qn, tq in tg_queues.items():
                    if qn not in seen_q:
                        merged_queues.append(tq)
                merged["queues"] = merged_queues
                for k in ("date", "published", "url", "path", "note"):
                    if tg.get(k) is not None:
                        merged[k] = tg.get(k)
                regions.append(merged)
                replaced.append(slug)
                continue
        regions.append(r)
    if replaced:
        import logging as _logging
        _logging.getLogger("svitlo.services").info(
            "Telegram-override (%s): %s", want, ", ".join(replaced))
    doc["regions"] = regions
    return doc


def _kyiv_times(s: str) -> list[str]:
    return [f"{a}-{b}" for a, b in _re.findall(r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", s)]


_QUEUE_HEAD = _re.compile(r"(Черга|Група|Группа)\s*([\d.]+)\s*:?", _re.I)


def fetch_kyiv_region(client, on_date: str | None = None,
                      channel: str = "kyiv_bezsvitla",
                      slug: str = "kyiv",
                      name: str = "м. Київ") -> dict | None:
    """Області з Telegram-каналів bezsvitla (повні частини + «Стало»-зміни).

    Повний графік розбито на частини («Частина 1/2», «Частина 2/2»);
    протягом дня зміни приходять окремими постами
    («Змінився графік для Черга X: ... Стало: ...»).
    Збираємо базу з повних частин і накладаємо «Стало»-зміни за часом.
    """
    want = target_iso(on_date)
    now = _dt.datetime.now(kyiv_tzinfo())
    try:
        messages = fetch_channel_messages(client, channel, want_iso=want)
    except Exception:
        return None

    base: dict = {}
    q_ts: dict[str, float] = {}
    base_ts = 0.0
    base_url = None
    changes: list = []  # (ts, url, {queue: [ranges]})
    for posted, url, text in messages:
        m_date = _re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
        if not m_date:
            continue
        iso = f"{m_date.group(3)}-{int(m_date.group(2)):02d}-{int(m_date.group(1)):02d}"
        if iso != want:
            continue
        head = text[:300].lower()
        is_change = "змін" in head
        ts = posted.timestamp() if posted else 0
        if not is_change:
            # Повна частина: «Черга 1.1: 🕒 04:00 - 10:30, ...»
            found = 0
            parts = _QUEUE_HEAD.split(text)
            for i in range(1, len(parts) - 1, 3):
                unit, num, body = parts[i], parts[i + 1], parts[i + 2]
                # У повних частинах «Було/Стало» немає; якщо є — беремо «Стало».
                if "стало" in body.lower():
                    body = body.lower().split("стало", 1)[1]
                ranges = _kyiv_times(body)
                key = _unit_key(unit, num)
                if ranges and key not in base:
                    base[key] = ranges
                    q_ts[key] = ts
                    found += 1
            if found:
                if ts >= base_ts:
                    base_ts = ts
                    base_url = url
        else:
            # Зміна: «Змінився графік для Черга 1.1: Було: ... Стало: ...»
            ov: dict = {}
            parts = _QUEUE_HEAD.split(text)
            for i in range(1, len(parts) - 1, 3):
                unit, num, body = parts[i], parts[i + 1], parts[i + 2]
                low = body.lower()
                if "стало" in low:
                    body = low.split("стало", 1)[1]
                else:
                    continue
                ranges = _kyiv_times(body)
                if ranges:
                    ov[_unit_key(unit, num)] = ranges
                elif "немає" in low or "зникл" in low:
                    ov[_unit_key(unit, num)] = []
            if ov:
                changes.append((ts, url, ov))

    if not base:
        return None
    changes.sort(key=lambda x: x[0])
    latest_ts, latest_url = base_ts, base_url
    for ts, url, ov in changes:
        base.update(ov)
        for k in ov:
            q_ts[k] = max(ts, q_ts.get(k, 0.0))
        if ts >= latest_ts:
            latest_ts = ts
            latest_url = url

    def _fmt_ts(ts: float) -> str:
        if ts:
            try:
                return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc
                    ).astimezone(kyiv_tzinfo()).strftime("%d.%m.%Y %H:%M")
            except Exception:
                pass
        return now.strftime("%d.%m.%Y %H:%M")

    queues = []
    for q in sorted(base, key=_queue_sort_key):
        upd = _fmt_ts(q_ts.get(q, latest_ts))
        slots = _slots_from_ranges(base[q], upd)
        if not any(not s["power"] for s in slots):
            continue
        queues.append({"queue": q, "updated": upd, "slots": slots})
    if not queues:
        return None
    return {
        "slug": slug,
        "name": name,
        "id": None,
        "url": latest_url or f"https://t.me/s/{channel}",
        "date": want,
        "published": True,
        "queues": queues,
        "path": f"tg:{channel}",
        "note": None,
    }


def fetch_kyivska_region(client, on_date: str | None = None) -> dict | None:
    """Київська область з https://t.me/s/kyivska_bezsvitla (той самий формат)."""
    return fetch_kyiv_region(client, on_date,
                             channel="kyivska_bezsvitla",
                             slug="kyivska-oblast",
                             name="Київська область")


TG_HANDLERS = {
    "kyiv": fetch_kyiv_region,
    "kyivska-oblast": fetch_kyivska_region,
}
