#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
emergency_api — аварійні (екстрені) відключення електроенергії.

Джерела (без реєстрації й без ключів):

  1) alerts.energy — агрегатор графіків:
         GET https://alerts.energy/api/v1/emergencies
         GET https://alerts.energy/api/v1/atus
     Дає рівень аварії по областях (за кодами КАТОТТГ).

  2) Telegram-прев'ю офіційних каналів (публічний веб-вигляд, без бота):
         GET https://t.me/s/ukrenergo
         GET https://t.me/s/dtek_ua
     Свіжі повідомлення про аварійні відключення та знеструмлення —
     наприклад «‼️ Київська область: в Бучанському, Обухівському… застосовуються
     екстрені відключення». Область звіряється з текстом повідомлення.

Формат:

    {"generated_at": "2026-10-19T22:10:00+0300",
     "source": "telegram",
     "notices": [
        {"channel": "dtek_ua", "title": "ДТЕК", "text": "…",
         "url": "https://t.me/dtek_ua/4637", "posted_at": "2026-10-19T21:40:00+03:00",
         "regions": ["kyivska-oblast"]}
     ]}
"""

from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.request

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) bezsvitla-api/1.0"

# Канали: короткий код -> назва для показу.
CHANNELS: dict[str, str] = {
    "ukrenergo": "НЕК Укренерго",
    "dtek_ua": "ДТЕК",
}

# Слова, за якими вважаємо повідомлення про аварійне відключення.
EMERGENCY_WORDS = ("аварійн", "екстренн", "знеструмл")

# Офіційні Telegram-канали обленерго (публічне прев'ю t.me/s/<channel>).
# Канал -> (назва для показу, slug області проєкту). Додають друге джерело
# аварійних відключень: обленерго повідомляє про ГАВ/аварії раніше за карти.
OBLAST_CHANNELS: dict[str, tuple[str, str]] = {
    "kharkivenergy": ("Харківобленерго", "kharkivska-oblast"),
    "lvivoblenergo": ("Львівобленерго", "lvivska-oblast"),
    "ztoe_ua": ("Житомиробленерго", "zhytomyrska-oblast"),
    "poltavaOE": ("Полтаваобленерго", "poltavska-oblast"),
    "SumyEnergo": ("Сумиобленерго", "sumska-oblast"),
    "cek_info": ("ЦЕК", "dnipropetrovska-oblast"),
    "pat_cherkasyoblenergo": ("Черкаська обленерго", "cherkaska-oblast"),
}

# Слова, за якими беремо повідомлення з каналів обленерго. Окремо від
# EMERGENCY_WORDS: «графіки погодинних відключень» — це не аварія, але
# корисна зміна, яку варто показати.
OBLAST_WORDS = (
    "аварійн", "екстренн", "знеструмл", "відключенн", "вимкненн",
    "графік", "гпв", "гав", "черг",
)

# Слова, що роблять повідомлення саме аварійним (а не зміною графіка).
OBLAST_EMERGENCY_WORDS = EMERGENCY_WORDS + (" гав", "аварійні відключення")

# Додаткові канали зі змінної середовища: SVITLO_OBLAST_CHANNELS=chan:slug,chan2:slug2
def _extra_channels() -> dict[str, tuple[str, str]]:
    import os
    raw = os.getenv("SVITLO_OBLAST_CHANNELS", "")
    result: dict[str, tuple[str, str]] = {}
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk or ":" not in chunk:
            continue
        channel, slug = chunk.split(":", 1)
        channel, slug = channel.strip(), slug.strip()
        if channel and slug:
            result[channel] = (channel, slug)
    return result


def all_oblast_channels() -> dict[str, tuple[str, str]]:
    merged = dict(OBLAST_CHANNELS)
    merged.update(_extra_channels())
    return merged

# Підказки щодо областей: довші рядки перевіряються першими.
# (фраза у тексті -> slug проєкту)
REGION_HINTS: list[tuple[str, str]] = [
    ("автономна республіка крим", "avtonomna-respublika-krym"),
    ("м. київ", "kyiv"),
    ("київська область", "kyivska-oblast"),
    ("київщин", "kyivska-oblast"),
    ("обл. київська", "kyivska-oblast"),
    ("вінницька область", "vinnytska-oblast"),
    ("вінниччин", "vinnytska-oblast"),
    ("волинська область", "volynska-oblast"),
    ("волинщин", "volynska-oblast"),
    ("дніпропетровська область", "dnipropetrovska-oblast"),
    ("дніпропетровщин", "dnipropetrovska-oblast"),
    ("донецька область", "donetska-oblast"),
    ("донеччин", "donetska-oblast"),
    ("житомирська область", "zhytomyrska-oblast"),
    ("житомирщин", "zhytomyrska-oblast"),
    ("закарпатська область", "zakarpatska-oblast"),
    ("закарпатт", "zakarpatska-oblast"),
    ("запорізька область", "zaporizka-oblast"),
    ("запоріжжя", "zaporizka-oblast"),
    ("івано-франківська область", "ivano-frankivska-oblast"),
    ("прикарпаття", "ivano-frankivska-oblast"),
    ("кіровоградська область", "kirovohradska-oblast"),
    ("кіровоградщин", "kirovohradska-oblast"),
    ("луганська область", "luhanska-oblast"),
    ("луганщин", "luhanska-oblast"),
    ("львівська область", "lvivska-oblast"),
    ("львівщин", "lvivska-oblast"),
    ("миколаївська область", "mykolaivska-oblast"),
    ("миколаївщин", "mykolaivska-oblast"),
    ("одеська область", "odeska-oblast"),
    ("одещин", "odeska-oblast"),
    ("полтавська область", "poltavska-oblast"),
    ("полтавщин", "poltavska-oblast"),
    ("рівненська область", "rivnenska-oblast"),
    ("рівненщин", "rivnenska-oblast"),
    ("сумська область", "sumska-oblast"),
    ("сумщин", "sumska-oblast"),
    ("тернопільська область", "ternopilska-oblast"),
    ("тернопілля", "ternopilska-oblast"),
    ("харківська область", "kharkivska-oblast"),
    ("харківщин", "kharkivska-oblast"),
    ("херсонська область", "khersonska-oblast"),
    ("херсонщин", "khersonska-oblast"),
    ("хмельницька область", "khmelnytska-oblast"),
    ("хмельниччин", "khmelnytska-oblast"),
    ("черкаська область", "cherkaska-oblast"),
    ("черкащин", "cherkaska-oblast"),
    ("чернівецька область", "chernivetska-oblast"),
    ("буковина", "chernivetska-oblast"),
    ("чернігівська область", "chernihivska-oblast"),
    ("чернігівщин", "chernihivska-oblast"),
]

# Порядок не має значення — за довжиною.
_HINTS_SORTED = sorted(REGION_HINTS, key=lambda item: -len(item[0]))


def _normalize(text: str) -> str:
    value = (text or "").lower().replace("’", "'").replace("ʼ", "'")
    return re.sub(r"[«»\"'(),:;!?*]", " ", value)


def detect_regions(text: str) -> list[str]:
    """Області, згадані у повідомленні -> slug-и проєкту."""
    value = _normalize(text)
    found: list[str] = []
    for hint, slug in _HINTS_SORTED:
        pos = value.find(hint)
        if pos < 0:
            continue
        if slug not in found:
            found.append(slug)
        # витираємо збіг, щоб «київ» не підхопив «київська область»
        value = value[:pos] + " " * len(hint) + value[pos + len(hint):]
    return found


def _http(url: str, timeout: int = 20) -> str:
    request = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/json",
        "Accept-Language": "uk",
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    return raw.decode("utf-8", "replace")


def _parse_channel(page: str, channel: str,
                   words: tuple[str, ...] | None = None,
                   default_region: str | None = None,
                   default_title: str | None = None) -> list[dict]:
    """Повідомлення з публічного прев'ю Telegram.

    words — слова-тригери (за замовчуванням аварійні). default_region —
    область каналу: використовується, коли текст не згадує її явно
    (канали обленерго пишуть «на Житомирщині», «в області» тощо).
    """
    found_words = words or EMERGENCY_WORDS
    notices: list[dict] = []
    blocks = page.split('<div class="tgme_widget_message_wrap')[1:]
    for block in blocks:
        post = re.search(r'data-post="([^"]+)"', block)
        date = re.search(r'<time datetime="([^"]+)"', block)
        text_html = re.search(
            r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', block, re.S)
        if not text_html:
            continue
        text = html.unescape(re.sub(r"<[^>]+>", " ", text_html.group(1)))
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        low = _normalize(text)
        if not any(word in low for word in found_words):
            continue
        regions = detect_regions(text)
        if not regions and default_region:
            regions = [default_region]
        if not regions:
            continue
        notices.append({
            "channel": channel,
            "title": default_title or CHANNELS.get(channel, channel),
            "text": text,
            "url": f"https://t.me/{post.group(1)}" if post else f"https://t.me/s/{channel}",
            "posted_at": date.group(1) if date else None,
            "regions": regions,
        })
    return notices


def fetch_oblast_notices(limit: int = 60) -> dict:
    """Повідомлення офіційних каналів обленерго (паралельно по каналах).

    Повертає {"notices": [...], "errors": [...]}. Кожне повідомлення має
    поле kind: "emergency" (ГАВ/аварія/знеструмлення) або "schedule"
    (зміна графіка погодинних відключень).
    """
    from concurrent.futures import ThreadPoolExecutor

    channels = all_oblast_channels()
    if not channels:
        return {"notices": [], "errors": []}

    def fetch_one(item: tuple[str, tuple[str, str]]) -> tuple[str, list[dict], str | None]:
        channel, (title, slug) = item
        try:
            page = _http(f"https://t.me/s/{channel}", timeout=15)
        except Exception as exc:  # noqa: BLE001
            return channel, [], str(exc)
        return channel, _parse_channel(page, channel, OBLAST_WORDS,
                                       default_region=slug,
                                       default_title=title), None

    notices: list[dict] = []
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=min(6, max(1, len(channels)))) as pool:
        for channel, found, error in pool.map(fetch_one, channels.items()):
            if error:
                errors.append(f"{channel}: {error}")
                continue
            for notice in found:
                low = _normalize(notice["text"])
                emergency = any(w in low for w in OBLAST_EMERGENCY_WORDS)
                notice["kind"] = "emergency" if emergency else "schedule"
                notices.append(notice)

    # Свіжіші першими.
    notices.sort(key=lambda n: str(n.get("posted_at") or ""), reverse=True)
    return {"notices": notices[:limit], "errors": errors}


def fetch_alerts_energy_live() -> dict:
    """Реальний стан з головної alerts.energy (SSR-дані карти аварій).

    alerts.energy віддає 401 на /api/v1/* без токена, але на головній
    сторінці вбудований JSON з полями name/slug/katottg/level/mode/label.
    Беремо лише записи, де mode містить "emergency".
    """
    page = _http("https://alerts.energy/")
    pattern = re.compile(
        r'\{"name":"([^"]+)","slug":"([^"]+)","katottg":"(UA\d+)",'
        r'"level":(\d+),"mode":"([^"]+)","label":"([^"]+)"[^{}]*\}'
    )
    found: dict[str, dict] = {}
    for name, slug, katottg, level, mode, label in pattern.findall(page):
        if "emergency" not in mode:
            continue
        lvl = int(level)
        cur = found.get(slug)
        if cur is None or lvl > cur["level"]:
            found[slug] = {
                "slug": slug,
                "name": name,
                "katottg": katottg,
                "level": lvl,
                "mode": mode,
                "label": label,
            }
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": "alerts.energy",
        "regions": list(found.values()),
    }


def fetch_telegram_emergencies(limit: int = 50) -> dict:
    """Області з активною аварією: карта alerts.energy + канали обленерго.

    Назва функції збережена для сумісності з app/services.py.

    Джерела:
      * alerts.energy — рівень аварії по областях (реальний час);
      * офіційні Telegram-канали обленерго — повідомлення про ГАВ,
        аварійні відключення та знеструмлення (рівень 1, source "telegram").
    """
    errors: list[str] = []
    regions: dict[str, dict] = {}
    notices: list[dict] = []

    try:
        live = fetch_alerts_energy_live()
        for item in (live.get("regions") or []):
            if not item.get("slug"):
                continue
            slug = item["slug"]
            regions[slug] = {
                "slug": slug,
                "name": item.get("name") or slug,
                "level": int(item.get("level") or 1),
                "source": "alerts.energy",
            }
    except Exception as exc:  # noqa: BLE001
        errors.append(f"alerts.energy: {exc}")

    # Канали обленерго: друге джерело, не заміняє карту alerts.energy.
    try:
        oblast = fetch_oblast_notices()
        for notice in oblast.get("notices") or []:
            notices.append(notice)
            if notice.get("kind") != "emergency":
                continue
            for slug in notice.get("regions") or []:
                slug = str(slug)
                name = str(notice.get("title") or slug)
                current = regions.get(slug)
                if current is None:
                    regions[slug] = {
                        "slug": slug,
                        "name": name,
                        "level": 1,
                        "source": "telegram",
                    }
                else:
                    # Область уже є на карті — додаємо telegram як підтвердження.
                    if current.get("source") == "alerts.energy":
                        current.setdefault("also_from", []).append("telegram")
                    current["level"] = max(int(current.get("level") or 1), 1)
        errors.extend(oblast.get("errors") or [])
    except Exception as exc:  # noqa: BLE001
        errors.append(f"telegram: {exc}")

    items = sorted(regions.values(), key=lambda r: (-r["level"], r["name"]))
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": "alerts.energy+telegram",
        "regions": items,
        "notices": notices[:limit],
        "errors": errors,
    }


def fetch_alerts_energy() -> dict:
    """Аварійні відключення з alerts.energy (рівень + область)."""
    emergencies = json.loads(_http("https://alerts.energy/api/v1/emergencies"))
    areas = json.loads(_http("https://alerts.energy/api/v1/atus"))
    by_katottg = {a.get("katottg"): a for a in areas if isinstance(a, dict)}

    items: list[dict] = []
    for entry in emergencies or []:
        if not isinstance(entry, dict):
            continue
        area = by_katottg.get(entry.get("katottg")) or {}
        items.append({
            "slug": area.get("slug"),
            "name": area.get("full_name") or area.get("name"),
            "level": entry.get("level"),
            "start": entry.get("start"),
            "end": entry.get("end"),
        })
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": "alerts.energy",
        "emergencies": items,
    }


if __name__ == "__main__":
    print(json.dumps(fetch_telegram_emergencies(), ensure_ascii=False, indent=2))
