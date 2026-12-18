"""Сервісний шар: скрейп джерел, збереження знімків, single-flight."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import bezsvitla_api as api

from .config import (
    CORE_REFRESH_MINUTES,
    DATA_DIR,
    EMERG_REFRESH_MINUTES,
    EXTRAS_REFRESH_MINUTES,
    FORECAST_DEFAULT_DAYS,
    MIN_REFRESH_SECONDS,
    OUTAGE_FACT_RETENTION_DAYS,
    REMIND_DEFAULT_MINUTES,
    SLOW_WATCH_MINUTES,
    TOMORROW_REFRESH_MINUTES,
    WATCH_MINUTES,
)
from . import events
from .db import (
    add_subscription,
    history,
    latest_saved_at,
    latest_snapshot,
    list_subscriptions,
    log_refresh,
    mark_subscription_sent,
    outage_facts,
    outage_queues,
    outage_totals,
    prune_outage_facts,
    prune_snapshots,
    remove_subscription,
    save_snapshot,
    upsert_outage_facts,
)

log = logging.getLogger("svitlo.services")


# Типи подій для шини подій (SSE). Значення — те, що бачить клієнт.
EVENT_SCHEDULE = "schedule"          # зміна графіка протягом дня
EVENT_TOMORROW = "schedule_tomorrow" # опублікували графік на завтра
EVENT_REMINDER = "reminder"          # нагадування про «мою чергу»


def notify_telegram(kind: str, title: str, text: str, *, region: str | None = None,
                    url: str | None = None, priority: str = "normal",
                    dedupe_key: str | None = None) -> bool:
    """Публікує подію в шину SSE (Telegram-бот вилучено).

    Викликається з emit_*_changes і watch_tomorrow — тож кожен шлях
    оновлення (скрейп сайту, Telegram-канали, швидка перевірка) однаково
    доставляє подію клієнтові, який слухає /api/events.
    """
    event = events.publish(
        kind, title, text, region=region, url=url,
        priority=priority, dedupe_key=dedupe_key,
    )
    if event is None:
        return False
    log.info("Подія %s: %s", kind, title)
    return True


def _queue_sort_key(number: str) -> tuple[int, int]:
    try:
        major, minor = str(number).split(".", 1)
        return int(major), int(minor)
    except (ValueError, TypeError):
        return 10**6, 0


def _outage_times(region: dict[str, Any]) -> dict[str, list[str]]:
    """Час відключень по чергах: {"2.1": ["06:00-13:30", ...]}."""
    result: dict[str, list[str]] = {}
    for q in (region.get("queues") or []):
        if not isinstance(q, dict) or q.get("queue") is None:
            continue
        times = []
        for slot in (q.get("slots") or []):
            if not isinstance(slot, dict) or slot.get("power"):
                continue
            text = str(slot.get("time") or "")
            start = slot.get("from") or (text.split("–")[0].strip() if text else "")
            end = slot.get("to") or (text.split("–")[-1].strip() if text else "")
            if start or end:
                times.append(f"{str(start or '?').strip()}-{str(end or '?').strip()}")
        result[str(q["queue"])] = times
    return result


def _queue_change_map(before: dict[str, Any], after: dict[str, Any]) -> dict[str, str]:
    """Блок «Було / Стало» для кожної зміненої черги, ключ — номер черги."""
    old = _outage_times(before)
    new = _outage_times(after)
    result: dict[str, str] = {}
    for number in set(old) | set(new):
        if old.get(number) == new.get(number):
            continue
        was = ", ".join(f"🕒 {t}" for t in old.get(number, [])) or "—"
        now = ", ".join(f"🕒 {t}" for t in new.get(number, [])) or "—"
        result[number] = (
            f"⚡ Змінився графік для Черга {number}:\n"
            f"Було: {was}\nСтало: {now}"
        )
    return result


def _queue_changes(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Блоки «Було / Стало» для кожної черги, у якій змінився графік."""
    changes = _queue_change_map(before, after)
    return [changes[n] for n in sorted(changes, key=_queue_sort_key)]


def emit_core_changes(before: dict[str, Any] | None,
                      after: dict[str, Any], day: str) -> list[str]:
    """Надсилає в Telegram реальні зміни графіків, знайдені додатком.

    Використовується для будь-якого шляху оновлення core: скрейп сайту
    (refresh_source) і Telegram-канали (refresh_telegram). Ключ дедуплікації
    однаковий для всіх шляхів, тому одна зміна не приходить двічі.
    """
    if not before:
        return []
    old = {r.get("slug"): r for r in (before.get("regions") or [])
           if isinstance(r, dict) and r.get("slug")}
    sent: list[str] = []
    for region in (after.get("regions") or []):
        if not isinstance(region, dict):
            continue
        slug = region.get("slug")
        previous = old.get(slug)
        if not previous or slug in OCCUPIED_SLUGS:
            continue
        # Зміна дня — це новий графік, а не «змінився» старий.
        if previous.get("date") != region.get("date"):
            continue
        try:
            if _schedule_content_key(previous) == _schedule_content_key(region):
                continue
        except Exception:  # noqa: BLE001
            continue
        name = str(region.get("name") or REGION_NAMES_UK.get(slug, slug) or slug)
        notify_telegram(
            EVENT_TOMORROW if day == "tomorrow" else EVENT_SCHEDULE,
            f"Графік: {name}",
            changes_text(region, previous),
            region=name,
            url=region.get("url") or None,
            dedupe_key=f"schedule|{day}|{slug}|{_schedule_content_key(region)}",
        )
        sent.append(name)
    return sent


# Публічні назви для використання в API.
queue_changes = _queue_changes
schedule_content_key = lambda region: _schedule_content_key(region)


def _queue_summary(region: dict[str, Any], limit: int = 8) -> str:
    """Короткий текст черг для повідомлення: «Черга 2.1: 00:00–02:00 …»."""
    lines: list[str] = []
    for q in (region.get("queues") or []):
        if not isinstance(q, dict):
            continue
        number = q.get("queue")
        if number in (None, ""):
            continue
        slots = [
            f"{s.get('from') or s.get('start') or '?'}–{s.get('to') or s.get('end') or '?'}"
            for s in (q.get("slots") or [])
            if isinstance(s, dict) and not s.get("power")
        ]
        lines.append(f"Черга {number}: " + (", ".join(slots) if slots else "без відключень"))
        if len(lines) >= limit:
            break
    if len(lines) == limit:
        lines.append("…")
    return "\n".join(lines)


def changes_text(region: dict[str, Any],
                 before: dict[str, Any] | None = None) -> str:
    """Автоматичне сповіщення: тільки реальні зміни, без всього графіка.

    Показуємо назву області й лише ті черги, де графік справді змінився,
    з блоками «⚡ Було / Стало». Повний графік доступний окремо в боті
    через «📄 Весь графік».
    """
    name = str(region.get("name") or region.get("slug") or "?")
    lines = [f"🏘 {name}"]
    changes = _queue_change_map(before, region) if before else {}
    for number in sorted(changes, key=_queue_sort_key):
        lines.extend(["", changes[number]])
    return "\n".join(lines)


# Yasno розділяє Дніпропетровщину на ДнЕМ (ДТЕК) і ЦЕК — це окремі графи.
DNIPRO_SUPPLIER_REGIONS = (
    ("ДнЕМ", "dnipropetrovska-oblast-dtek", "Дніпропетровська область (ДТЕК)"),
    ("ЦЕК", "dnipropetrovska-oblast-cek", "Дніпропетровська область (ЦЕК)"),
)


def _yasno_dnipro(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doc:
        return None
    return next(
        (r for r in (doc.get("regions") or [])
         if isinstance(r, dict) and r.get("slug") == "dnipropetrovska-oblast"),
        None,
    )


def split_dnipro_region(raw: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Один знімок Yasno -> дві області в форматі /api/queues."""
    if not raw:
        return []
    result: list[dict[str, Any]] = []
    for supplier, slug, name in DNIPRO_SUPPLIER_REGIONS:
        queues: list[dict[str, Any]] = []
        for q in (raw.get("queues") or []):
            if not isinstance(q, dict):
                continue
            if str(q.get("supplier") or "").upper() != supplier.upper():
                continue
            queues.append({
                "queue": q.get("queue"),
                "updated": q.get("updated"),
                "slots": [
                    {"from": s.get("from"), "to": s.get("to"),
                     "power": bool(s.get("power")), "time": s.get("time")}
                    for s in (q.get("slots") or []) if isinstance(s, dict)
                ],
            })
        if queues:
            result.append({
                "slug": slug,
                "name": name,
                "published": True,
                "date": raw.get("date") or None,
                "url": raw.get("url"),
                "queues": queues,
                "changes": [],
            })
    return result


def dnipro_supplier_regions() -> list[dict[str, Any]]:
    """Дві області Дніпропетровщини з поточним і минулим знімком Yasno."""
    regions = split_dnipro_region(_yasno_dnipro(latest("yasno", "today")))
    if not regions:
        return []
    past: list[dict[str, Any]] = []
    try:
        past = [row.get("payload") or {}
                for row in history("yasno", "today", limit=40, include_payload=True)[1:]]
    except Exception:  # noqa: BLE001
        pass
    for region in regions:
        for doc in past:
            candidates = split_dnipro_region(_yasno_dnipro(doc))
            before = next((r for r in candidates if r["slug"] == region["slug"]), None)
            if not before or before.get("date") != region.get("date"):
                continue
            try:
                if schedule_content_key(before) == schedule_content_key(region):
                    continue
            except Exception:  # noqa: BLE001
                continue
            region["changes"] = queue_changes(before, region)
            break
    return regions


def emit_yasno_changes(before_doc: dict[str, Any] | None,
                       after_doc: dict[str, Any] | None, day: str) -> list[str]:
    """Реальні зміни ДТЕК/ЦЕК із даних додатка — у Telegram."""
    old = {r["slug"]: r
           for r in split_dnipro_region(_yasno_dnipro(before_doc))}
    sent: list[str] = []
    for region in split_dnipro_region(_yasno_dnipro(after_doc)):
        previous = old.get(region["slug"])
        if not previous or previous.get("date") != region.get("date"):
            continue
        try:
            if _schedule_content_key(previous) == _schedule_content_key(region):
                continue
        except Exception:  # noqa: BLE001
            continue
        name = str(region["name"])
        notify_telegram(
            EVENT_TOMORROW if day == "tomorrow" else EVENT_SCHEDULE,
            f"Графік: {name}",
            changes_text(region, previous),
            region=name,
            url=region.get("url") or None,
            dedupe_key=(f"schedule|{day}|{region['slug']}|"
                        f"{_schedule_content_key(region)}"),
        )
        sent.append(name)
    return sent


def emit_cek_changes(before_doc: dict[str, Any] | None,
                     after_doc: dict[str, Any] | None, day: str) -> list[str]:
    """Реальні зміни графіка ЦЕК — у шину подій (SSE).

    ЦЕК публікує графік на завтра ввечері напередодні (іноді — із наступним
    виправленням тієї самої ночі) і може оновити сьогоднішній протягом дня.
    Раніше джерело cek жодних подій не надсилало: дашборд дізнавався про
    новий графік лише з чергового опитування, а завтрашній ЦЕК у ньому
    узагалі не опитувався — тож оновлення ставало видимим тільки наступного
    дня, коли «завтра» перетворювалося на «сьогодні». Тепер зміна одразу
    летить клієнтам подією schedule/schedule_tomorrow, і дашборд за нею
    перечитує дані.
    """
    if not before_doc:
        return []

    def _region(doc: dict[str, Any] | None) -> dict[str, Any] | None:
        if not doc:
            return None
        return next((r for r in (doc.get("regions") or [])
                     if isinstance(r, dict)), None)

    previous = _region(before_doc)
    region = _region(after_doc)
    if not previous or not region or not region.get("published"):
        return []
    # Зміна дати в тому самому bucket — це новий день, а не «змінився» старий:
    # його графік уже анонсувався ввечері як «на завтра». Не спамимо подією
    # опівночі; натомість ловимо першу публікацію на дату (попередній знімок
    # неопублікований) і зміну вмісту тієї самої дати протягом дня.
    if previous.get("published") and previous.get("date") != region.get("date"):
        return []
    try:
        content_key = _schedule_content_key(region)
        if _schedule_content_key(previous) == content_key:
            return []
    except Exception:  # noqa: BLE001
        return []
    name = "Дніпропетровська область (ЦЕК)"
    notify_telegram(
        EVENT_TOMORROW if day == "tomorrow" else EVENT_SCHEDULE,
        f"Графік: {name}",
        changes_text(region, previous),
        region=name,
        url=region.get("url") or None,
        dedupe_key=f"schedule|{day}|dnipropetrovska-oblast-cek|{content_key}",
    )
    return [name]


SOURCES = (
    "core", "tomorrow", "alerts", "alertsq", "alertsq_tomorrow",
    "emerg", "yesterday",
)

# alerts.energy вживає іншу транслітерацію для частини областей.
ALERTS_SLUG_ALIAS = {
    "chernigivska-oblast": "chernihivska-oblast",
    "chernivecka-oblast": "chernivetska-oblast",
    "kirovogradska-oblast": "kirovohradska-oblast",
    "luganska-oblast": "luhanska-oblast",
    "mikolayivska-oblast": "mykolaivska-oblast",
}

REGION_NAMES_UK = {
    "kyiv": "м. Київ",
    "kyivska-oblast": "Київська область",
    "vinnytska-oblast": "Вінницька область",
    "volynska-oblast": "Волинська область",
    "dnipropetrovska-oblast": "Дніпропетровська область",
    "donetska-oblast": "Донецька область",
    "zhytomyrska-oblast": "Житомирська область",
    "zakarpatska-oblast": "Закарпатська область",
    "zaporizka-oblast": "Запорізька область",
    "ivano-frankivska-oblast": "Івано-Франківська область",
    "kirovohradska-oblast": "Кіровоградська область",
    "luhanska-oblast": "Луганська область",
    "lvivska-oblast": "Львівська область",
    "mykolaivska-oblast": "Миколаївська область",
    "odeska-oblast": "Одеська область",
    "poltavska-oblast": "Полтавська область",
    "rivnenska-oblast": "Рівненська область",
    "sumska-oblast": "Сумська область",
    "ternopilska-oblast": "Тернопільська область",
    "kharkivska-oblast": "Харківська область",
    "khersonska-oblast": "Херсонська область",
    "khmelnytska-oblast": "Хмельницька область",
    "cherkaska-oblast": "Черкаська область",
    "chernivetska-oblast": "Чернівецька область",
    "chernihivska-oblast": "Чернігівська область",
    "avtonomna-respublika-krym": "Автономна Республіка Крим",
}

# Тимчасово окуповані території: не скрейпимо і не оновлюємо взагалі.
OCCUPIED_SLUGS = frozenset({
    "donetska-oblast", "luhanska-oblast", "khersonska-oblast",
})

_locks: dict[str, asyncio.Lock] = {}
_background: dict[str, asyncio.Task] = {}
_last_watch: float = 0.0

# Київський час з урахуванням зимового/літнього (зараз взимку UTC+2).
def _kyiv_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Kyiv")
    except Exception:
        return timezone(timedelta(hours=2))
KYIV_TZ = _kyiv_tz()
# Вікно, у якому оператори публікують графіки на завтра.
PUBLISH_HOURS = range(10, 24)


def kyiv_now() -> datetime:
    return datetime.now(KYIV_TZ)


def watch_interval_seconds() -> float:
    """Як часто перевіряти нові графіки: у вікні публікації — щохвилини,
    поза ним — рідше, щоб не дергати сайт без потреби."""
    if kyiv_now().hour in PUBLISH_HOURS:
        return WATCH_MINUTES * 60
    return SLOW_WATCH_MINUTES * 60


def _lock_for(source: str, day: str) -> asyncio.Lock:
    key = f"{source}:{day}"
    lock = _locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _locks[key] = lock
    return lock


def _client() -> api.Client:
    import os
    proxy = os.getenv("SVITLO_PROXY") or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
    client = api.Client(cache=False, ttl=0, proxy=proxy)
    client._delay = 0.2
    return client


def emergency_module():
    """Модуль аварійних відключень — за потреби."""
    try:
        import emergency_api
    except ImportError:
        return None
    return emergency_api


def _compose_shander(dtek: dict[str, Any], cek: dict[str, Any]) -> dict[str, Any]:
    """Збирає документ ShAnDeR з ДТЕК (core) і ЦЕК.

    Дніпропетровщина в bezsvitla — одна область, а в ShAnDeR вона розділена
    на дві картки: ДТЕК і ЦЕК. Решта областей лишаються як є.
    """
    regions = [dict(r) for r in (dtek.get("regions") or []) if isinstance(r, dict)]
    for r in regions:
        if r.get("slug") == "dnipropetrovska-oblast":
            r["slug"] = "dnipropetrovska-oblast-dtek"
            r["name"] = "Дніпропетровська область (ДТЕК)"
    seen_cek = any(r.get("slug") == "dnipropetrovska-oblast-cek" for r in regions)
    for r in (cek.get("regions") or []):
        if seen_cek:
            break
        card = {**r, "slug": "dnipropetrovska-oblast-cek",
                "name": r.get("name") or "Дніпропетровська область (ЦЕК)"}
        index = next((i for i, x in enumerate(regions)
                      if x.get("slug") == "dnipropetrovska-oblast-dtek"), -1)
        if index >= 0:
            regions.insert(index + 1, card)
        else:
            regions.append(card)
        seen_cek = True
    return {
        "generated_at": dtek.get("generated_at") or cek.get("generated_at"),
        "on_date": dtek.get("on_date"),
        "regions": regions,
    }


def shander_snapshot() -> dict[str, Any] | None:
    """Свіжий ShAnDeR із поточних знімків core + cek.

    Окремий знімок shander може бути дуже старим (оновлюється лише повним
    скрейпом), тому для віддачі клієнту збираємо його з актуальних частин.
    """
    core = latest("core", "today")
    cek = latest("cek", "today")
    if core is None and cek is None:
        return latest("shander", "today")
    return _compose_shander(core or {}, cek or {})


def _scrape(source: str, day: str) -> dict[str, Any]:
    """Синхронний скрейп (виконується в окремому потоці)."""
    client = _client()
    on_date = "zavtra" if day == "tomorrow" else None

    if source == "core":
        doc = api.dump_all(client, on_date, None, None)
        # Telegram-канали обленерго — першоджерело: свіжіше за сайт.
        try:
            import telegram_gpv as _tgp
            doc = _tgp.apply_core_overrides(doc, client, on_date)
        except Exception as exc:  # noqa: BLE001
            log.warning("Telegram-override пропущено: %s", exc)
        return doc
    if source == "yesterday":
        y = (kyiv_now() - timedelta(days=1)).strftime("%Y-%m-%d")
        return api.dump_all(client, y, None, None)
    if source == "alerts":
        return api.fetch_alerts(client)
    if source == "alertsq":
        return api.fetch_alerts_shutdowns(client, on_date)
    if source == "emerg":
        module = emergency_module()
        if module is None:
            raise RuntimeError(
                "Немає файлу emergency_api.py — аварійні відключення недоступні"
            )
        return module.fetch_telegram_emergencies()
    if source == "cek":
        return api.dump_cek(client, "zavtra" if day == "tomorrow" else None)
    if source == "yasno":
        return api.fetch_yasno(client, on_date)
    if source == "shander":
        from concurrent.futures import ThreadPoolExecutor
        def fetch_dtek():
            return api.dump_all(client, None, None, None)
        def fetch_cek():
            return api.dump_cek(client)
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_dtek = ex.submit(fetch_dtek)
            f_cek = ex.submit(fetch_cek)
            try:
                dtek = f_dtek.result(timeout=60)
            except Exception as exc:
                log.warning("ShAnDeR ДТЕК не вдалося: %s", exc)
                # Повертаємося до останнього знімку з бази, щоб не втрачати області
                dtek = latest("core", "today") or {}
            try:
                cek = f_cek.result(timeout=60)
            except Exception as exc:
                log.warning("ShAnDeR ЦЕК не вдалося: %s", exc)
                cek = latest("cek", "today") or {}
        return _compose_shander(dtek, cek)
    raise ValueError(f"Невідоме джерело: {source}")


def _scrape_regions(day: str, slugs: list[str]) -> dict[str, Any]:
    """Синхронний скрейп bezsvitla для вказаних областей."""
    from .config import WEBSITE_ENABLED
    if not WEBSITE_ENABLED:
        return latest("core", day) or {"generated_at": None, "regions": []}
    client = _client()
    on_date = "zavtra" if day == "tomorrow" else None
    return api.dump_all(client, on_date, slugs, None)


def latest(source: str, day: str = "today") -> dict[str, Any] | None:
    if source == "tomorrow":
        source, day = "core", "tomorrow"
    return latest_snapshot(source, day)


def last_updated(source: str, day: str = "today") -> str | None:
    if source == "tomorrow":
        source, day = "core", "tomorrow"
    return latest_saved_at(source, day)


async def refresh_ua_outages(day: str = "today") -> dict[str, Any]:
    """Refresh schedules using only ua_outages (ukraine-energy-monitor) providers."""
    base = latest_snapshot("core", day) or latest("core", day) or {"regions": []}
    regions = list(base.get("regions") or [])
    if len(regions) < 5:
        full = latest("core", day)
        if isinstance(full, dict) and len(list(full.get("regions") or [])) > len(regions):
            base = full
            regions = list(base.get("regions") or [])
    idx = {r.get("slug"): i for i, r in enumerate(regions) if isinstance(r, dict) and r.get("slug")}
    want = kyiv_now().strftime("%Y-%m-%d")
    if day == "tomorrow":
        want = (kyiv_now() + timedelta(days=1)).strftime("%Y-%m-%d")
    tomorrow_want = (datetime.fromisoformat(want) + timedelta(days=1)).date().isoformat()
    updated = []
    touched = False
    try:
        from .ua_monitor import SLUG_TO_OPERATOR, fetch_for_slug as fetch_ua_slug
        for slug in list(SLUG_TO_OPERATOR.keys()):
            if slug not in idx:
                continue
            try:
                ua = await fetch_ua_slug(slug, want, tomorrow_want)
            except Exception:
                continue
            ua_q = (ua or {}).get("queues") or {}
            if not ua_q:
                continue
            before = regions[idx[slug]]
            merged = dict(before)
            day_key = "tomorrow" if day == "tomorrow" else "today"
            by_q = {q.get("queue"): dict(q) for q in (before.get("queues") or []) if isinstance(q, dict) and q.get("queue")}
            changed_any = False
            for qn, qdays in ua_q.items():
                slots = qdays.get(day_key)
                if slots is None:
                    continue
                qq = dict(by_q.get(qn, {"queue": qn}))
                qq["queue"] = qn
                qq["slots"] = slots
                by_q[qn] = qq
                changed_any = True
            if not changed_any:
                continue
            merged["queues"] = list(by_q.values())
            merged["date"] = want
            merged["published"] = True
            if _schedule_content_key(merged) != _schedule_content_key(before) or _schedule_time_key(merged) != _schedule_time_key(before):
                if slug not in updated:
                    updated.append(slug)
                regions[idx[slug]] = merged
                touched = True
    except Exception:
        log.warning("refresh_ua_outages failed", exc_info=True)
    payload = dict(base)
    payload["regions"] = regions
    if touched and len(regions) >= 5:
        _save_snapshot("core", day, payload)
    payload["_uaOk"] = True
    payload["_uaUpdated"] = updated
    return payload


async def refresh_source(source: str, day: str = "today",
                         wait: bool = False, force: bool = False,
                         min_interval: float = 0.0) -> dict[str, Any] | None:
    """Оновлює джерело. Якщо такий самий скрейп уже йде — повертає останній знімок.

    force=True — ігнорувати мінімальний інтервал (ручне оновлення з кнопки).
    min_interval — не скрейпити, якщо попередній знімок новіший за N секунд.
    """
    if source == "tomorrow":
        source, day = "core", "tomorrow"

    lock = _lock_for(source, day)
    if lock.locked() and not wait:
        return latest_snapshot(source, day)

    async with lock:
        if min_interval and not force:
            saved = latest_saved_at(source, day)
            if saved and _age_seconds(saved) < min_interval:
                return latest_snapshot(source, day)
        try:
            previous = latest_snapshot(source, day)
            payload = await asyncio.to_thread(_scrape, source, day)
            # Порівнюємо з попереднім знімком; однаковий dedupe_key блокує
            # повторну відправку, якщо скрейп запуститься ще раз.
            if source == "core":
                changed = emit_core_changes(previous, payload, day)
                if changed:
                    log.info("Telegram: зміни графіка (%s): %s", day, ", ".join(changed))
            elif source == "yasno":
                changed = emit_yasno_changes(previous, payload, day)
                if changed:
                    log.info("Telegram: зміни Дніпропетровщини: %s", ", ".join(changed))
            elif source == "cek":
                changed = emit_cek_changes(previous, payload, day)
                if changed:
                    log.info("ЦЕК: зміни графіка (%s): %s", day, ", ".join(changed))
            # Запис у SQLite — у потоці: синхронні commit/prune в event loop
            # на мить зупиняють усі відповіді сервера після кожного скрейпу.
            def _persist() -> None:
                save_snapshot(source, day, payload)
                prune_snapshots()
                if source == "core":
                    _record_facts(payload)
                log_refresh(source, day, True)

            await asyncio.to_thread(_persist)
            log.info("Оновлено %s/%s", source, day)
            # Автоматично передаємо доступні графіки до Firebase Realtime Database.
            # Push — синхронний мережевий виклик (тайм-аути до 20+30 с): лише в потоці,
            # інакше на час запиту зависне весь сервер.
            try:
                from . import firebase_sync
                await asyncio.to_thread(firebase_sync.push, source, day, payload)
            except Exception:  # noqa: BLE001
                log.warning("Не вдалося передати знімок %s/%s до Firebase", source, day)
            return payload
        except Exception as exc:  # noqa: BLE001
            log_refresh(source, day, False, str(exc))
            log.exception("Помилка оновлення %s/%s", source, day)
            snap = latest_snapshot(source, day)
            if snap is not None:
                snap = {**snap, "warning": f"Не вдалося оновити: {exc}"}
            return snap


async def refresh_telegram(day: str = "today") -> dict[str, Any]:
    """Оновлення лише з Telegram-каналів областей (без скрейпу сайтів).

    Бере останній знімок core і замінює в ньому області, для яких Telegram
    опублікував графік на потрібну дату. Нові області не додаємо — лише
    оновлюємо ті, що вже є в документі (CEK-карка живе в cek/shander).
    """
    import telegram_gpv as tgp

    if day == "tomorrow":
        want = (kyiv_now() + timedelta(days=1)).strftime("%Y-%m-%d")
        tg_day = "tomorrow"
    else:
        day = "today"
        want = kyiv_now().strftime("%Y-%m-%d")
        tg_day = None

    base = latest_snapshot("core", day) or {"generated_at": None, "regions": []}
    regions = [r for r in (base.get("regions") or []) if isinstance(r, dict)]
    idx = {r.get("slug"): i for i, r in enumerate(regions) if r.get("slug")}

    slugs = [s for s in tgp.TG_REGISTRY
             if s in idx and s not in OCCUPIED_SLUGS]
    sem = asyncio.Semaphore(5)

    async def _one(slug: str):
        async with sem:
            try:
                return slug, await asyncio.to_thread(
                    tgp.fetch_region, _client(), slug, tg_day)
            except Exception:  # noqa: BLE001
                return slug, None

    results = await asyncio.gather(*(_one(s) for s in slugs))
    before_by_slug = {s: regions[idx[s]] for s in slugs}
    updated: list[str] = []       # лише реальні зміни вмісту
    touched = False               # змінився вміст або час публікації
    for slug, tg in results:
        if not (isinstance(tg, dict) and tg.get("published")
                and tg.get("queues") and tg.get("date") == want):
            continue
        before = regions[idx[slug]]
        merged = dict(before)
        # Telegram публікує не всі черги (наприклад, ті, що без відключень).
        # Черги з бази лишаємо, а ті, що Telegram все ж подав, оновлюємо —
        # інакше кожен refresh «змінював» графік і статус мінявся на «оновлено».
        tg_queues = {
            q.get("queue"): q for q in (tg.get("queues") or [])
            if isinstance(q, dict) and q.get("queue") is not None
        }
        merged_queues = []
        seen_q = set()
        for q in (before.get("queues") or []):
            qn = q.get("queue")
            seen_q.add(qn)
            if qn in tg_queues:
                fresh_q = dict(tg_queues[qn])
                if q.get("supplier") and not fresh_q.get("supplier"):
                    fresh_q["supplier"] = q["supplier"]
                # Сайт може мати свіжішу версію черги, ніж Telegram (наприклад,
                # Львівщина публікує зміну на сайті без поста в каналі). Не
                # відкочуємо таку чергу назад лише тому, що вона є в Telegram.
                merged_queues.append(_newer_queue(q, fresh_q))
            else:
                merged_queues.append(q)
        for qn, fresh_q in tg_queues.items():
            if qn not in seen_q:
                merged_queues.append(fresh_q)
        merged["queues"] = merged_queues
        for k in ("date", "published", "url", "path"):
            if tg.get(k) is not None:
                merged[k] = tg[k]

        content_changed = _schedule_content_key(merged) != _schedule_content_key(before)
        time_changed = _schedule_time_key(merged) != _schedule_time_key(before)
        if not content_changed and not time_changed:
            continue
        regions[idx[slug]] = merged
        touched = True
        if content_changed:
            updated.append(slug)


    # LOE (Львівобленерго) direct parser from svitlo-watcher logic
    if False and "lvivska-oblast" in idx and want:
        try:
            from .lviv_loe import fetch_loe_schedule
            tomorrow_want = (datetime.fromisoformat(want) + timedelta(days=1)).date().isoformat()
            loe = await asyncio.to_thread(fetch_loe_schedule, want, tomorrow_want)
            loe_q = (loe or {}).get("queues") or {}
            if loe_q:
                slug = "lvivska-oblast"
                before = regions[idx[slug]]
                merged = dict(before)
                day_key = "tomorrow" if day == "tomorrow" else "today"
                by_q = {q.get("queue"): dict(q) for q in (before.get("queues") or []) if isinstance(q, dict) and q.get("queue")}
                for qn, qdays in loe_q.items():
                    slots = qdays.get(day_key) or []
                    qq = by_q.get(qn, {"queue": qn})
                    qq = dict(qq)
                    qq["queue"] = qn
                    qq["slots"] = slots
                    by_q[qn] = qq
                merged["queues"] = list(by_q.values())
                merged["date"] = want
                merged["published"] = True
                if _schedule_content_key(merged) != _schedule_content_key(before) or _schedule_time_key(merged) != _schedule_time_key(before):
                    if slug not in updated:
                        updated.append(slug)
                    touched = True
                    regions[idx[slug]] = merged
                # same content -> do not mark as updated
        except Exception:
            log.warning("LOE Lviv override failed", exc_info=True)

    # GitHub (GH1/GH2/GH3) parsers from svitlo-watcher for all mapped regions
    if want:
        try:
            from .github_gpv import GITHUB_SOURCES, fetch_github_schedule
            tomorrow_want = (datetime.fromisoformat(want) + timedelta(days=1)).date().isoformat()
            from .ua_monitor import SLUG_TO_OPERATOR as _UA_SLUGS
            skip = set(_UA_SLUGS.keys()) | {"lvivska-oblast"}  # ua_outages parsers preferred
            for slug in list(GITHUB_SOURCES.keys()):
                if slug not in idx or slug in skip:
                    continue
                try:
                    gh = await asyncio.to_thread(fetch_github_schedule, slug, want, tomorrow_want)
                except Exception:
                    continue
                gh_q = (gh or {}).get("queues") or {}
                if not gh_q:
                    continue
                before = regions[idx[slug]]
                merged = dict(before)
                day_key = "tomorrow" if day == "tomorrow" else "today"
                by_q = {q.get("queue"): dict(q) for q in (before.get("queues") or []) if isinstance(q, dict) and q.get("queue")}
                changed_any = False
                for qn, qdays in gh_q.items():
                    slots = qdays.get(day_key)
                    if slots is None:
                        continue
                    qq = dict(by_q.get(qn, {"queue": qn}))
                    qq["queue"] = qn
                    qq["slots"] = slots
                    if ua.get("updated"):
                        qq["updated"] = ua.get("updated")
                    by_q[qn] = qq
                    changed_any = True
                if not changed_any:
                    continue
                merged["queues"] = list(by_q.values())
                merged["date"] = want
                merged["published"] = True
                if _schedule_content_key(merged) != _schedule_content_key(before) or _schedule_time_key(merged) != _schedule_time_key(before):
                    if slug not in updated:
                        updated.append(slug)
                    regions[idx[slug]] = merged
                    touched = True
                # same content -> do not overwrite/mark updated
        except Exception:
            log.warning("GitHub GPV overrides failed", exc_info=True)

    # ua_outages (fastiuk/ukraine-energy-monitor) providers as extra source
    if want:
        try:
            from .ua_monitor import SLUG_TO_OPERATOR, fetch_for_slug as fetch_ua_slug
            tomorrow_want = (datetime.fromisoformat(want) + timedelta(days=1)).date().isoformat()
            # skip slugs already handled by dedicated direct parsers above
            skip_ua = set()  # use ua_outages for all mapped regions
            for slug in list(SLUG_TO_OPERATOR.keys()):
                if slug not in idx or slug in skip_ua:
                    continue
                try:
                    ua = await fetch_ua_slug(slug, want, tomorrow_want)
                except Exception:
                    continue
                ua_q = (ua or {}).get("queues") or {}
                if not ua_q:
                    continue
                before = regions[idx[slug]]
                merged = dict(before)
                day_key = "tomorrow" if day == "tomorrow" else "today"
                by_q = {q.get("queue"): dict(q) for q in (before.get("queues") or []) if isinstance(q, dict) and q.get("queue")}
                changed_any = False
                for qn, qdays in ua_q.items():
                    slots = qdays.get(day_key)
                    if slots is None:
                        continue
                    qq = dict(by_q.get(qn, {"queue": qn}))
                    qq["queue"] = qn
                    qq["slots"] = slots
                    if ua.get("updated"):
                        qq["updated"] = ua.get("updated")
                    by_q[qn] = qq
                    changed_any = True
                if not changed_any:
                    continue
                merged["queues"] = list(by_q.values())
                merged["date"] = want
                merged["published"] = True
                if _schedule_content_key(merged) != _schedule_content_key(before) or _schedule_time_key(merged) != _schedule_time_key(before):
                    if slug not in updated:
                        updated.append(slug)
                    regions[idx[slug]] = merged
                    touched = True
        except Exception:
            log.warning("ua_outages override failed", exc_info=True)

    # Kirovohrad (Telegram "Світло Кропивницький") parser from svitlo-watcher logic
    if False and "kirovohradska-oblast" in idx and want:
        try:
            from .kirovohrad_tg import fetch_kirovohrad_schedule
            tomorrow_want = (datetime.fromisoformat(want) + timedelta(days=1)).date().isoformat()
            kr = await asyncio.to_thread(fetch_kirovohrad_schedule, want, tomorrow_want)
            kr_q = (kr or {}).get("queues") or {}
            if kr_q:
                slug = "kirovohradska-oblast"
                before = regions[idx[slug]]
                merged = dict(before)
                day_key = "tomorrow" if day == "tomorrow" else "today"
                by_q = {q.get("queue"): dict(q) for q in (before.get("queues") or []) if isinstance(q, dict) and q.get("queue")}
                changed_any = False
                for qn, qdays in kr_q.items():
                    slots = qdays.get(day_key)
                    if slots is None:
                        continue
                    qq = dict(by_q.get(qn, {"queue": qn}))
                    qq["queue"] = qn
                    qq["slots"] = slots
                    if ua.get("updated"):
                        qq["updated"] = ua.get("updated")
                    by_q[qn] = qq
                    changed_any = True
                if changed_any:
                    merged["queues"] = list(by_q.values())
                    merged["date"] = want
                    merged["published"] = True
                    if _schedule_content_key(merged) != _schedule_content_key(before) or _schedule_time_key(merged) != _schedule_time_key(before):
                        if slug not in updated:
                            updated.append(slug)
                        regions[idx[slug]] = merged
                        touched = True
                    # same content -> do not mark as updated
        except Exception:
            log.warning("Kirovohrad Telegram override failed", exc_info=True)

    # Mykolaiv (MKOE API) direct parser from svitlo-watcher logic
    if False and "mykolaivska-oblast" in idx and want:
        try:
            from .mykolaiv_mkoe import fetch_mykolaiv_schedule
            tomorrow_want = (datetime.fromisoformat(want) + timedelta(days=1)).date().isoformat()
            mko = await asyncio.to_thread(fetch_mykolaiv_schedule, want, tomorrow_want)
            mko_q = (mko or {}).get("queues") or {}
            if mko_q:
                slug = "mykolaivska-oblast"
                before = regions[idx[slug]]
                merged = dict(before)
                day_key = "tomorrow" if day == "tomorrow" else "today"
                by_q = {q.get("queue"): dict(q) for q in (before.get("queues") or []) if isinstance(q, dict) and q.get("queue")}
                for qn, qdays in mko_q.items():
                    slots = qdays.get(day_key) or []
                    qq = by_q.get(qn, {"queue": qn})
                    qq = dict(qq)
                    qq["queue"] = qn
                    qq["slots"] = slots
                    by_q[qn] = qq
                merged["queues"] = list(by_q.values())
                merged["date"] = want
                merged["published"] = True
                if _schedule_content_key(merged) != _schedule_content_key(before) or _schedule_time_key(merged) != _schedule_time_key(before):
                    if slug not in updated:
                        updated.append(slug)
                    regions[idx[slug]] = merged
                    touched = True
                # same content -> do not mark as updated
        except Exception:
            log.warning("Mykolaiv MKOE override failed", exc_info=True)
    payload = dict(base)
    payload["regions"] = regions
    if touched:
        payload["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        save_snapshot("core", day, payload)
        prune_snapshots()
        _record_facts(payload)
        log_refresh("core", day, True)
        if updated:
            log.info("Telegram-оновлення %s: %s", day, ", ".join(updated))
            for slug in updated:
                region = regions[idx[slug]]
                name = region.get("name") or REGION_NAMES_UK.get(slug, slug)
                notify_telegram(
                    EVENT_TOMORROW if day == "tomorrow" else EVENT_SCHEDULE,
                    f"Графік: {name}",
                    changes_text(region, before_by_slug.get(slug)),
                    region=name,
                    url=region.get("url") or None,
                    dedupe_key=f"schedule|{day}|{slug}|{_schedule_content_key(region)}",
                )
    return {"day": day, "date": want, "updated": updated,
            "checked": len(slugs), "doc": payload}


async def refresh_core(day: str = "today") -> dict[str, Any] | None:
    from .config import WEBSITE_ENABLED
    if not WEBSITE_ENABLED:
        return await refresh_telegram(day)
    return await refresh_source("core", day)


def _hours_since(stamp: str | None) -> float:
    """Скільки годин минуло від мітки часу (ISO)."""
    if not stamp:
        return float("inf")
    try:
        created = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return float("inf")
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - created).total_seconds() / 3600


def emergency_state(max_age_hours: float = 36.0) -> dict[str, Any]:
    """Аварійні відключення: карта alerts.energy + канали обленерго.

    Джерела: emergency_api.fetch_telegram_emergencies() → знімок "emerg".
    """
    emerg = latest("emerg", "today") or {}

    # Українські назви: спершу з поточного знімка областей, далі — статичні.
    core_names = {
        r.get("slug"): r.get("name")
        for r in (latest("core", "today") or {}).get("regions") or []
        if isinstance(r, dict) and r.get("slug")
    }

    def name_for(slug: str) -> str:
        return core_names.get(slug) or REGION_NAMES_UK.get(slug) or slug

    regions: dict[str, dict[str, Any]] = {}

    for item in emerg.get("regions") or []:
        if not isinstance(item, dict) or not item.get("slug"):
            continue
        slug = ALERTS_SLUG_ALIAS.get(item["slug"], item["slug"])
        source = str(item.get("source") or "alerts.energy")
        rec = regions.get(slug)
        if rec is None:
            rec = {
                "slug": slug, "name": item.get("name") or name_for(slug),
                "level": 0, "sources": [], "notices": [],
            }
            regions[slug] = rec
        rec["level"] = max(rec["level"], int(item.get("level") or 1))
        if source not in rec["sources"]:
            rec["sources"].append(source)
        for extra in item.get("also_from") or []:
            if extra not in rec["sources"]:
                rec["sources"].append(extra)

    # Посилання на повідомлення: підтягуємо до областей, які вони стосуються.
    notices = [n for n in (emerg.get("notices") or []) if isinstance(n, dict)]
    for notice in notices:
        fresh = _notice_fresh(notice)
        notice["fresh"] = fresh
        if not fresh:
            continue
        for slug in notice.get("regions") or []:
            slug = ALERTS_SLUG_ALIAS.get(str(slug), str(slug))
            rec = regions.get(slug)
            if rec is None:
                continue
            url = notice.get("url")
            if url and url not in rec["notices"]:
                rec["notices"].append(url)

    items = sorted(regions.values(), key=lambda r: (-r["level"], r["name"]))
    sources: list[str] = []
    for rec in items:
        for source in rec["sources"]:
            if source not in sources:
                sources.append(source)
    if notices:
        sources.append("telegram")
    return {
        "generated_at": (emerg.get("generated_at")
                         or datetime.now(timezone.utc).isoformat(timespec="seconds")),
        "sources": sources or ["alerts.energy"],
        "active_count": len(items),
        "regions": items,
        "notices": notices,
    }


def _notice_fresh(notice: dict[str, Any], hours: float = 36.0) -> bool:
    """Чи повідомлення молодше за N годин (свіжі додають область до активних)."""
    posted = notice.get("posted_at")
    if not posted:
        return False
    try:
        stamp = datetime.fromisoformat(str(posted).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - stamp).total_seconds() < hours * 3600


async def refresh_extras() -> dict[str, Any]:
    """ЦЕК, Yasno, alerts.energy — паралельно, щоб не затягувати відповідь."""
    results = await asyncio.gather(
        refresh_source("cek"),
        refresh_source("cek", "tomorrow"),
        refresh_source("yasno"),
        refresh_source("alerts"),
        refresh_source("alertsq"),
        return_exceptions=True,
    )
    return {name: result for name, result in zip(
        ("cek", "cek_tomorrow", "yasno", "alerts", "alertsq"), results)}


def telegram_report() -> str:
    """Текстовий звіт для Telegram: області, де графік на завтра вже доступний."""
    snapshot = latest("core", "tomorrow") or {}
    regions = [r for r in (snapshot.get("regions") or [])
               if isinstance(r, dict) and r.get("published")]
    months = [
        "січня", "лютого", "березня", "квітня", "травня", "червня",
        "липня", "серпня", "вересня", "жовтня", "листопада", "грудня",
    ]
    date_value = None
    for region in regions:
        if region.get("date"):
            date_value = region.get("date")
            break
    if not date_value:
        date_value = (kyiv_now() + timedelta(days=1)).strftime("%Y-%m-%d")
    try:
        parsed = datetime.fromisoformat(str(date_value)[:10])
        date_str = f"{parsed.day} {months[parsed.month - 1]} {parsed.year} року"
    except (TypeError, ValueError):
        now = kyiv_now()
        date_str = f"{now.day} {months[now.month - 1]} {now.year} року"
    lines = [
        "💡 СТАН ЕНЕРГОСИСТЕМИ | Графіки відключень",
        f"🗓 {date_str}",
        "",
        "🔄 Наразі уже доступне офіційне оновлення погодинних графіків для наступних регіонів:",
        "",
    ]
    for region in regions:
        name = region.get("name") or region.get("slug") or ""
        if name:
            lines.append(f"📍 {name}")
    return "\n".join(lines)


def state() -> dict[str, Any]:
    """Повний стан для початкового завантаження дашборду."""
    return {
        "core": latest("core", "today") or {"generated_at": None, "regions": []},
        "tomorrow": latest("core", "tomorrow"),
        "cek": latest("cek", "today"),
        "shander": shander_snapshot(),
        "cek_tomorrow": latest("cek", "tomorrow"),
        "yasno": latest("yasno", "today"),
        "alerts": latest("alerts", "today"),
        "alertsq": latest("alertsq", "today"),
        "alertsq_tomorrow": latest("alertsq", "tomorrow"),
        "emerg": latest("emerg", "today"),
    }


def _is_stale(source: str, day: str, minutes: int) -> bool:
    saved = latest_saved_at(source, day)
    if not saved:
        return True
    age = _age_seconds(saved)
    if age == float("inf"):
        return True
    return age >= minutes * 60


def _age_seconds(saved: str | None) -> float:
    """Скільки секунд минуло від збереження знімка. inf — якщо дата не читається."""
    if not saved:
        return float("inf")
    try:
        created = datetime.fromisoformat(saved)
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - created).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def _region_fingerprint(region: dict[str, Any]) -> tuple:
    """Відбиток графіка області — щоб зрозуміти, чи змінилося щось суттєве."""
    queues = region.get("queues") or []
    return (
        bool(region.get("published")),
        region.get("date"),
        tuple(
            (
                queue.get("queue"),
                queue.get("updated"),
                tuple(
                    (slot.get("time"), bool(slot.get("power")))
                    for slot in (queue.get("slots") or [])
                ),
            )
            for queue in queues
        ),
    )


def _schedule_content_key(region: dict[str, Any]) -> tuple:
    """Вміст графіка без часу публікації.

    Час публікації може оновлюватися сам по собі — це не зміна графіка,
    тому статус «оновлено» не має з’являтися лише через нову мітку часу.
    """
    queues = []
    for queue in (region.get("queues") or []):
        slots = tuple(sorted(
            (slot.get("time"), bool(slot.get("power")))
            for slot in (queue.get("slots") or [])
        ))
        queues.append((queue.get("queue"), slots))
    # Порядок черг і слотів не має значення: сайт і Telegram можуть віддавати
    # той самий графік у різному порядку — це не «оновлення».
    queues.sort(key=lambda item: str(item[0]))
    return (bool(region.get("published")), region.get("date"), tuple(queues))


def _updated_ts(value: Any) -> datetime | None:
    """Час «оновлено» черги у форматі «23.11.2026 14:05» (київський час).

    Потрібен, щоб порівнювати свіжість сайту й Telegram і не відкочувати
    графік назад, коли один із каналів відстав.
    """
    try:
        return datetime.strptime(str(value or ""), "%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return None


def _newer_queue(base: dict[str, Any], fresh: dict[str, Any]) -> dict[str, Any]:
    """Бере свіжішу версію черги: сайт інколи оновлюється раніше за Telegram."""
    ts_base = _updated_ts(base.get("updated"))
    ts_fresh = _updated_ts(fresh.get("updated"))
    if ts_base and ts_fresh and ts_base > ts_fresh:
        return base
    return fresh


def _schedule_time_key(region: dict[str, Any]) -> tuple:
    """Мітки часу черг — оновлюємо їх, навіть якщо слоти не змінилися."""
    return tuple(
        sorted(
            str(q.get("updated") or "")
            for q in (region.get("queues") or [])
            if q.get("updated")
        )
    )


async def watch_tomorrow() -> dict[str, Any] | None:
    """Швидко знаходить нові графіки на завтра.

    Оператор публікує графік на завтра увечері, і повний скрейп усіх областей
    раз на 30 хвилин не встигав за це вікно. Тому окремо перевіряємо лише ті
    області, де графіка на завтра ще немає: це в рази дешевше за повний скрейп
    і дозволяє перевіряти щохвилини.
    """
    global _last_watch
    _last_watch = time.monotonic()

    snapshot = latest_snapshot("core", "tomorrow")
    if snapshot is None:
        return await refresh_source("core", "tomorrow")

    # Якщо знімок застарів (дата вже не «завтра») — повний перескрейп,
    # інакше нові графіки на новий день ніколи не підхопляться.
    try:
        snap_date = None
        for r in (snapshot.get("regions") or []):
            if r.get("date"):
                snap_date = r.get("date")
                break
        today = kyiv_now().date().isoformat()
        if snap_date and snap_date <= today:
            log.info("Знімок «завтра» застарів (дата %s) — повний перескрейп", snap_date)
            return await refresh_source("core", "tomorrow")
    except Exception:  # noqa: BLE001
        pass

    regions = snapshot.get("regions") or []
    pending = [r.get("slug") for r in regions
               if r.get("slug") and not r.get("published")
               and r.get("slug") not in OCCUPIED_SLUGS]
    if not pending:
        log.info("Перевірка завтра: усі області вже мають графік")
        return snapshot
    log.info("Перевірка завтра: %d областей без графіка", len(pending))

    try:
        fresh = await asyncio.to_thread(_scrape_regions, "tomorrow", pending)
    except Exception:  # noqa: BLE001
        log.exception("Помилка швидкої перевірки графіків на завтра")
        return snapshot

    updated = {r.get("slug"): r for r in (fresh.get("regions") or [])}
    changed: list[str] = []
    before_by_name: dict[str, dict[str, Any]] = {}
    for index, region in enumerate(regions):
        new = updated.get(region.get("slug"))
        if not new:
            continue
        if _region_fingerprint(region) == _region_fingerprint(new):
            continue
        name = str(new.get("name") or region.get("slug") or "?")
        before_by_name[name] = region
        # Замінюємо область повністю, а не дописуємо: разом зі старим
        # «ще не опубліковано», яке після публікації більше не актуальне.
        regions[index] = new
        changed.append(name)

    if changed:
        snapshot["generated_at"] = fresh.get("generated_at") or snapshot.get("generated_at")
        save_snapshot("core", "tomorrow", snapshot)
        prune_snapshots()
        _record_facts(snapshot)
        log.info("Нові графіки на завтра: %s", ", ".join(changed))
        for name in changed:
            region = next((r for r in regions if (r.get("name") or r.get("slug")) == name), {})
            notify_telegram(
                EVENT_TOMORROW,
                f"Графік на завтра: {name}",
                changes_text(region, before_by_name.get(name)),
                region=name,
                url=region.get("url") or None,
                dedupe_key=("schedule|tomorrow|"
                            f"{region.get('slug') or name}|"
                            f"{_schedule_content_key(region)}"),
            )
    return snapshot


async def watch_tomorrow_if_due() -> dict[str, Any] | None:
    """Перевіряє нові графіки на завтра, якщо минув потрібний інтервал."""
    if not watch_due():
        return None
    return await watch_tomorrow()


def watch_due() -> bool:
    """Чи час знову перевіряти графіки на завтра.

    Рахуємо від часу останньої перевірки, а не від дати знімка: знімок
    не зберігається, якщо нічого не змінилося, тож дата знімка «старіє»
    сама по собі.
    """
    return (time.monotonic() - _last_watch) >= watch_interval_seconds()


def refresh_if_stale(source: str, day: str = "today",
                     max_age: float = MIN_REFRESH_SECONDS) -> None:
    """Запускає фонове оновлення, якщо знімок застарілий.

    Клієнт питає дані щосекунди — тому оновлення запускається саме тоді,
    коли воно потрібне, а не за розкладом. Відповідь при цьому не чекає.
    """
    if source == "tomorrow":
        source, day = "core", "tomorrow"

    key = f"{source}:{day}"
    task = _background.get(key)
    if task is not None and not task.done():
        return
    if source == "core" and day == "tomorrow":
        # Для «завтра» важливий час останньої перевірки, а не дата знімка:
        # знімок не перезаписується, якщо нічого не змінилося.
        if not watch_due():
            return
    elif _age_seconds(latest_saved_at(source, day)) < max_age:
        return

    async def _run() -> None:
        if source == "core" and day == "tomorrow":
            await watch_tomorrow_if_due()
        else:
            await refresh_source(source, day)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # виклик поза event loop — оновлення запустить ніде
        return
    log.info("Дані %s/%s застаріли — запускаю фонове оновлення", source, day)
    task = loop.create_task(_run())
    _background[key] = task
    task.add_done_callback(lambda _t, k=key: _background.pop(k, None))


async def warmup() -> None:
    """Перший запуск: тягнемо дані, лише якщо база порожня або застаріла."""
    if _is_stale("core", "today", CORE_REFRESH_MINUTES):
        await refresh_core("today")
    if _is_stale("core", "tomorrow", TOMORROW_REFRESH_MINUTES):
        await refresh_core("tomorrow")
    if _is_stale("alerts", "today", EXTRAS_REFRESH_MINUTES):
        await refresh_source("alerts")
    if emergency_module() is not None and _is_stale("emerg", "today", EMERG_REFRESH_MINUTES):
        await refresh_source("emerg", min_interval=MIN_REFRESH_SECONDS)


# --------------------------------------------------------------------------
# Історія «годин без світла»: факти, прогноз, тренди
# --------------------------------------------------------------------------
def _hm_minutes(value: Any) -> int | None:
    """\"HH:MM\" -> хвилини від початку доби."""
    try:
        text = str(value or "").strip()
        hours, minutes = text.split(":", 1)
        result = int(hours) * 60 + int(minutes)
    except (ValueError, AttributeError, TypeError):
        return None
    return result if 0 <= result <= 1440 else None


def _slot_range(slot: dict[str, Any]) -> tuple[int | None, int | None]:
    """Початок і кінець слота в хвилинах (з поля time як запасного)."""
    start = _hm_minutes(slot.get("from"))
    end = _hm_minutes(slot.get("to"))
    if start is None:
        text = str(slot.get("time") or "")
        for separator in ("–", "—", "-"):
            if separator in text:
                left, right = text.split(separator, 1)
                start = _hm_minutes(left)
                end = _hm_minutes(right)
                break
    return start, end


def _hour_mask(slots: Any) -> int:
    """Бітова маска з 24 бітів: біт h = 1, якщо в годину h було відключення.

    Година вважається відключеною, коли без світла було щонайменше 30 хв —
    так півгодинні слоти не «фарбують» сусідню годину повністю.
    """
    minutes = [False] * 1440
    for slot in slots or []:
        if not isinstance(slot, dict) or slot.get("power"):
            continue
        start, end = _slot_range(slot)
        if start is None:
            continue
        span = (end - start) if (end is not None and end > start) else 60
        for offset in range(min(span, 1440)):
            minutes[(start + offset) % 1440] = True

    mask = 0
    for hour in range(24):
        if sum(minutes[hour * 60:hour * 60 + 60]) >= 30:
            mask |= 1 << hour
    return mask


def _popcount(value: Any) -> int:
    try:
        return bin(int(value or 0)).count("1")
    except (TypeError, ValueError):
        return 0


def _record_facts(doc: dict[str, Any], prune: bool = True) -> int:
    """Зберігає факти «які години були без світла» з документа core."""
    if not isinstance(doc, dict):
        return 0
    rows: list[tuple[str, str, str, int]] = []
    for region in (doc.get("regions") or []):
        if not isinstance(region, dict):
            continue
        slug = region.get("slug")
        date = str(region.get("date") or "")[:10]
        if not slug or not date:
            continue
        for queue in (region.get("queues") or []):
            if not isinstance(queue, dict) or queue.get("queue") in (None, ""):
                continue
            rows.append((str(slug), str(queue["queue"]), date,
                         _hour_mask(queue.get("slots"))))
    if not rows:
        return 0
    try:
        upsert_outage_facts(rows)
        if prune:
            prune_outage_facts(OUTAGE_FACT_RETENTION_DAYS)
    except Exception:  # noqa: BLE001
        log.warning("Не вдалося записати факти відключень", exc_info=True)
        return 0
    return len(rows)


def backfill_outage_facts() -> int:
    """Переносить усі наявні знімки core у таблицю фактів (одноразово).

    Викликається при старті: історія накопичується тільки з моменту
    появи таблиці, тому старі знімки досипаємо вручну.
    """
    total = 0
    for source, day in (("core", "today"), ("core", "tomorrow")):
        try:
            rows = history(source, day, limit=500, include_payload=True)
        except Exception:  # noqa: BLE001
            continue
        for row in rows:
            payload = row.get("payload")
            if isinstance(payload, dict):
                total += _record_facts(payload, prune=False)
    if total:
        prune_outage_facts(OUTAGE_FACT_RETENTION_DAYS)
    return total


def _facts_series(slug: str, queue: str, days: int) -> list[dict[str, Any]]:
    """Ряд фактів за період, від найдавніших до найновіших."""
    since = (kyiv_now().date() - timedelta(days=max(1, days) - 1)).isoformat()
    rows = outage_facts(slug, queue, since=since, limit=2000)
    return sorted(rows, key=lambda row: str(row.get("date") or ""))


def _weekday_name(index: int) -> str:
    return ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд")[index]


def forecast(slug: str, queue: str, days: int | None = None) -> dict[str, Any]:
    """Шанс відключення по годинах і днях тижня — з історії графіків.

    Рахується як частка діб, коли в цю годину графік передбачав
    відключення для вказаної черги. Це історична ймовірність, а не
    обіцянка: графіки публікують щодня по-різному.
    """
    days = days or FORECAST_DEFAULT_DAYS
    rows = _facts_series(slug, queue, days)
    generated_at = kyiv_now().isoformat(timespec="seconds")

    if not rows:
        return {
            "slug": slug, "queue": queue, "days": days, "days_sample": 0,
            "available": False, "by_hour": [], "by_weekday": [],
            "avg_hours_per_day": 0.0, "worst_hour": None, "best_hour": None,
            "this_week_hours": 0, "last_week_hours": 0, "delta_pct": None,
            "generated_at": generated_at,
        }

    hour_off = [0] * 24
    weekday_off = [0] * 7
    weekday_days = [0] * 7
    weekday_hours = [0] * 7
    total_off = 0

    for row in rows:
        mask = int(row.get("hours_off") or 0)
        hours = _popcount(mask)
        total_off += hours
        for hour in range(24):
            if (mask >> hour) & 1:
                hour_off[hour] += 1
        try:
            weekday = datetime.fromisoformat(str(row["date"])[:10]).weekday()
        except (TypeError, ValueError):
            continue
        weekday_days[weekday] += 1
        weekday_hours[weekday] += hours

    sample = len(rows)
    by_hour = [{
        "hour": hour,
        "chance": round(hour_off[hour] / sample, 3),
        "off_days": hour_off[hour],
    } for hour in range(24)]
    by_weekday = [{
        "weekday": weekday,
        "name": _weekday_name(weekday),
        "chance": (round(weekday_hours[weekday] / (weekday_days[weekday] * 24), 3)
                   if weekday_days[weekday] else 0.0),
        "days": weekday_days[weekday],
        "hours": weekday_hours[weekday],
    } for weekday in range(7)]

    worst = max(by_hour, key=lambda item: item["chance"])
    best = min(by_hour, key=lambda item: item["chance"])
    this_week, last_week = _week_hours(rows)

    return {
        "slug": slug, "queue": queue, "days": days, "days_sample": sample,
        "available": True,
        "by_hour": by_hour,
        "by_weekday": by_weekday,
        "avg_hours_per_day": round(total_off / sample, 2),
        "worst_hour": worst if worst["chance"] > 0 else None,
        "best_hour": best,
        "this_week_hours": this_week,
        "last_week_hours": last_week,
        "delta_pct": _delta_pct(this_week, last_week),
        "generated_at": generated_at,
    }


def _delta_pct(current: float, previous: float) -> float | None:
    if not previous:
        return None
    return round((current - previous) / previous * 100, 1)


def _week_hours(rows: list[dict[str, Any]]) -> tuple[int, int]:
    """Години відключення цього тижня і попереднього."""
    today = kyiv_now().date()
    this_start = today - timedelta(days=today.weekday())
    last_start = this_start - timedelta(days=7)
    last_end = this_start - timedelta(days=1)
    this_week = last_week = 0
    for row in rows:
        try:
            date = datetime.fromisoformat(str(row["date"])[:10]).date()
        except (TypeError, ValueError):
            continue
        hours = _popcount(row.get("hours_off"))
        if this_start <= date <= today:
            this_week += hours
        elif last_start <= date <= last_end:
            last_week += hours
    return this_week, last_week


def trends(slug: str, queue: str, days: int | None = None) -> dict[str, Any]:
    """Ряд годин відключення по днях + порівняння двох останніх тижнів."""
    days = days or FORECAST_DEFAULT_DAYS
    rows = _facts_series(slug, queue, days)
    series = [{
        "date": row.get("date"),
        "hours": _popcount(row.get("hours_off")),
        "chance": round(_popcount(row.get("hours_off")) / 24, 3),
    } for row in rows]
    this_week, last_week = _week_hours(rows)
    return {
        "slug": slug, "queue": queue, "days": days,
        "series": series,
        "this_week_hours": this_week,
        "last_week_hours": last_week,
        "delta_pct": _delta_pct(this_week, last_week),
        "available": bool(series),
        "generated_at": kyiv_now().isoformat(timespec="seconds"),
    }


def outage_stats(days: int = 7) -> dict[str, Any]:
    """Топ областей за годинами відключення (нормалізовано на кількість черг)."""
    since = (kyiv_now().date() - timedelta(days=max(1, min(days, 90)) - 1)).isoformat()
    rows = outage_totals(since)
    items = []
    for row in rows:
        queues = int(row.get("queues") or 0)
        dates = int(row.get("days") or 0)
        hours = int(row.get("hours_off") or 0)
        if not queues or not dates:
            continue
        items.append({
            "slug": row.get("region_slug"),
            "name": REGION_NAMES_UK.get(row.get("region_slug"), row.get("region_slug")),
            "hours": hours,
            "days": dates,
            "queues": queues,
            "avg_hours_per_day": round(hours / (dates * queues), 2),
        })
    items.sort(key=lambda item: -item["avg_hours_per_day"])
    return {
        "days": days,
        "regions": items[:30],
        "generated_at": kyiv_now().isoformat(timespec="seconds"),
    }


# --------------------------------------------------------------------------
# Нагадування про «мою чергу»
# --------------------------------------------------------------------------
_reminded: dict[str, float] = {}


def _queue_transitions(slots: Any) -> list[tuple[int, bool]]:
    """Межі змін стану протягом доби: (хвилини, новий стан «є світло»)."""
    points: list[tuple[int, bool]] = []
    for slot in slots or []:
        if not isinstance(slot, dict):
            continue
        start, _end = _slot_range(slot)
        if start is None:
            continue
        points.append((start, bool(slot.get("power"))))
    points.sort()
    clean: list[tuple[int, bool]] = []
    for minute, power in points:
        if clean and clean[-1][1] == power:
            continue
        clean.append((minute, power))
    return clean


def _reminder_seen(key: str) -> bool:
    now = time.monotonic()
    if len(_reminded) > 512:
        for item in [k for k, ts in _reminded.items() if now - ts > 6 * 3600]:
            _reminded.pop(item, None)
    if key in _reminded:
        return True
    _reminded[key] = now
    return False


async def check_reminders() -> list[dict[str, Any]]:
    """Шукає підписки, чия зміна стану вже близько, і публікує нагадування.

    Працює щохвилини (SVITLO_REMIND_CHECK_MINUTES); одне нагадування на
    підписку на зміну — dedupe-key містить дату й хвилину переходу.
    """
    try:
        subscriptions = list_subscriptions()
    except Exception:  # noqa: BLE001
        log.warning("Не вдалося прочитати підписки", exc_info=True)
        return []
    if not subscriptions:
        return []

    now = kyiv_now()
    now_minutes = now.hour * 60 + now.minute
    today = now.date().isoformat()
    doc = latest("core", "today") or {}
    regions = {
        region.get("slug"): region
        for region in (doc.get("regions") or [])
        if isinstance(region, dict) and region.get("slug")
    }

    sent: list[dict[str, Any]] = []
    for sub in subscriptions:
        region = regions.get(sub.get("slug"))
        if not region:
            continue
        queue = next(
            (q for q in (region.get("queues") or [])
             if isinstance(q, dict) and str(q.get("queue")) == str(sub.get("queue"))),
            None,
        )
        if not queue:
            continue

        horizon = int(sub.get("remind_minutes") or REMIND_DEFAULT_MINUTES)
        for minute, power in _queue_transitions(queue.get("slots")):
            delta = minute - now_minutes
            if not 0 <= delta <= horizon:
                continue
            key = f"remind|{sub.get('id')}|{today}|{minute}|{int(power)}"
            if sub.get("last_sent") == key or _reminder_seen(key):
                continue

            name = str(region.get("name")
                       or REGION_NAMES_UK.get(sub.get("slug"), sub.get("slug")))
            hhmm = f"{minute // 60:02d}:{minute % 60:02d}"
            if power:
                title = f"💡 Світло повернеться о {hhmm}"
                text = (f"🏘 {name} · черга {sub.get('queue')}\n\n"
                        f"Через {delta} хв світло має з'явитися.")
            else:
                title = f"⚡ Вимкнуть о {hhmm}"
                text = (f"🏘 {name} · черга {sub.get('queue')}\n\n"
                        f"Через {delta} хв — відключення за графіком.")

            if notify_telegram(EVENT_REMINDER, title, text, region=name,
                               priority="high", dedupe_key=key):
                try:
                    mark_subscription_sent(int(sub["id"]), key)
                except Exception:  # noqa: BLE001
                    pass
                sent.append({
                    "slug": sub.get("slug"), "queue": sub.get("queue"),
                    "at": hhmm, "power": power, "minutes": delta,
                })
    return sent


def subscription_options() -> dict[str, Any]:
    """Довідник для форми підписки: області та черги з поточного графіка."""
    doc = latest("core", "today") or {}
    regions = []
    for region in (doc.get("regions") or []):
        if not isinstance(region, dict) or not region.get("slug"):
            continue
        if region.get("slug") in OCCUPIED_SLUGS:
            continue
        regions.append({
            "slug": region.get("slug"),
            "name": region.get("name") or REGION_NAMES_UK.get(region.get("slug"),
                                                               region.get("slug")),
            "queues": sorted(
                (str(q.get("queue")) for q in (region.get("queues") or [])
                 if isinstance(q, dict) and q.get("queue") not in (None, "")),
                key=_queue_sort_key,
            ),
        })
    regions.sort(key=lambda item: str(item.get("name") or ""))
    return {
        "regions": regions,
        "default_remind_minutes": REMIND_DEFAULT_MINUTES,
        "generated_at": kyiv_now().isoformat(timespec="seconds"),
    }
