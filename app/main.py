"""FastAPI-застосунок «Без світла».

Запуск:
    python3 serve.py            # порт 5678
    python3 serve.py 5678
    uvicorn app.main:app --reload
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

import bezsvitla_api as api

from . import events, firebase_sync, gitupdate, lansync, readstate, services, ternopil_toe
from .config import (
    CEK_STALE_SECONDS,
    CORE_REFRESH_MINUTES,
    CORE_STALE_SECONDS,
    EMERG_REFRESH_MINUTES,
    EMERG_STALE_SECONDS,
    EXTRAS_REFRESH_MINUTES,
    FORECAST_DEFAULT_DAYS,
    PROXY_PATHS,
    REFRESH_TIMEOUT,
    REMIND_CHECK_MINUTES,
    ROOT,
    SCHEDULER_ENABLED,
    STATIC_DIR,
    STALE_SECONDS,
    TOMORROW_REFRESH_MINUTES,
)
from .db import history, init_db, seed_from_json

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("svitlo")

NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate"}


def _static(name: str) -> Path:
    for directory in (STATIC_DIR, ROOT):
        path = directory / name
        if path.is_file():
            return path
    raise HTTPException(status_code=404, detail=f"Немає файлу {name}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    imported = seed_from_json()
    if imported:
        log.info("Імпортовано старі знімки: %s", ", ".join(imported))

    # Таблиця фактів «годин без світла» порожня при першому запуску —
    # досипаємо її з наявних знімків, щоб прогноз не чекав кількох днів.
    try:
        filled = await asyncio.to_thread(services.backfill_outage_facts)
        if filled:
            log.info("Історія відключень: записано %s фактів зі знімків", filled)
    except Exception:  # noqa: BLE001
        log.warning("Не вдалося наповнити історію відключень", exc_info=True)

    scheduler = None
    if SCHEDULER_ENABLED:
        try:
            from apscheduler.schedulers.asyncio import AsyncIOScheduler

            scheduler = AsyncIOScheduler(timezone="Europe/Kyiv")
            scheduler.add_job(
                services.refresh_core, "interval", minutes=CORE_REFRESH_MINUTES,
                args=["today"], id="core-today", replace_existing=True,
                max_instances=1, coalesce=True,
            )
            scheduler.add_job(
                services.refresh_core, "interval", minutes=TOMORROW_REFRESH_MINUTES,
                args=["tomorrow"], id="core-tomorrow", replace_existing=True,
                max_instances=1, coalesce=True,
            )
            # Швидка перевірка нових графіків на завтра: щокварту в вікні
            # публікації, рідше — поза ним.
            scheduler.add_job(
                services.watch_tomorrow_if_due, "interval", minutes=1,
                id="core-tomorrow-watch", replace_existing=True,
                max_instances=1, coalesce=True,
            )
            scheduler.add_job(
                services.refresh_extras, "interval", minutes=EXTRAS_REFRESH_MINUTES,
                id="extras", replace_existing=True, max_instances=1, coalesce=True,
            )
            # Аварійні відключення: повідомлення Telegram-каналів.
            if services.emergency_module() is not None:
                scheduler.add_job(
                    services.refresh_source, "interval", minutes=EMERG_REFRESH_MINUTES,
                    args=["emerg"], id="emerg", replace_existing=True,
                    max_instances=1, coalesce=True,
                )
            # Нагадування про «мою чергу»: підписки клієнтів у SQLite.
            scheduler.add_job(
                services.check_reminders, "interval", minutes=REMIND_CHECK_MINUTES,
                id="reminders", replace_existing=True,
                max_instances=1, coalesce=True,
            )
            scheduler.start()
            log.info(
                "Планувальник: core %s хв, tomorrow %s хв, extras %s хв",
                CORE_REFRESH_MINUTES, TOMORROW_REFRESH_MINUTES, EXTRAS_REFRESH_MINUTES,
            )
        except Exception:  # noqa: BLE001
            log.exception("Не вдалося запустити планувальник")

    # Перше наповнення бази не блокує старт сервера.
    asyncio.create_task(services.warmup())

    try:
        yield
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)


app = FastAPI(
    title="Без світла API",
    version="2.2.0",
    lifespan=lifespan,
)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.middleware("http")
async def cache_static_assets(request: Request, call_next):
    """Кешування статичних ресурсів (герби/шрифти) для швидшого повторного завантаження."""
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/flag/") or path.startswith("/fonts/"):
        response.headers.setdefault("Cache-Control", "public, max-age=604800, immutable")
    return response


# Публічні шляхи пошуку/підключення по LAN: токена на новому пристрої ще
# немає — саме його й узгоджує pairing після підтвердження користувачем.
_LAN_PUBLIC_PATHS = {
    "/api/lan/discover-info",
    "/api/lan-update/pair-request",
    "/api/lan-update/pair-status",
}


@app.middleware("http")
async def _sync_token_guard(request: Request, call_next):
    """LAN-доступ укріплено спільним токеном синхронізації.

    Сервер зазвичай слухає тільки loopback (локальний застосунок працює
    без змін). Коли на хабі ввімкнено SVITLO_HOST=0.0.0.0 +
    SVITLO_SYNC_TOKEN, нелокальні запити без правильного
    X-Svitlo-Sync-Token отримують 401 — інакше вся локальна API
    була б відкритою домашній мережі.
    """
    if request.url.path in _LAN_PUBLIC_PATHS:
        return await call_next(request)
    token = readstate.sync_token()
    if token:
        client = request.client.host if request.client else ""
        if client not in ("127.0.0.1", "::1", "localhost"):
            given = request.headers.get("x-svitlo-sync-token") or ""
            if not secrets.compare_digest(given, token):
                return JSONResponse({"detail": "sync token required"}, status_code=401)
    return await call_next(request)

# Локальні шрифти e-Ukraine. У MAC-додатку вони лежать у ROOT/fonts,
# у вебверсії — у static/fonts.
FONTS_DIR = STATIC_DIR / "fonts"
if not FONTS_DIR.is_dir():
    FONTS_DIR = ROOT / "fonts"
if FONTS_DIR.is_dir():
    app.mount("/fonts", StaticFiles(directory=FONTS_DIR), name="fonts")

# Прапори/герби областей (static/flag/*.png)
FLAG_DIR = STATIC_DIR / "flag"
if FLAG_DIR.is_dir():
    app.mount("/flag", StaticFiles(directory=FLAG_DIR), name="flag")

# React-фронтенд (/app) видалено — використовується лише dashboard.html.


# --------------------------------------------------------------------------
# Статика
# --------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(_static("dashboard.html"), media_type="text/html",
                        headers=NO_CACHE)


@app.get("/dashboard.html", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(_static("dashboard.html"), media_type="text/html",
                        headers=NO_CACHE)


@app.get("/sw.js", include_in_schema=False)
def service_worker() -> FileResponse:
    return FileResponse(_static("sw.js"), media_type="application/javascript",
                        headers=NO_CACHE)


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest() -> FileResponse:
    return FileResponse(_static("manifest.webmanifest"),
                        media_type="application/manifest+json", headers=NO_CACHE)


@app.get("/icon.svg", include_in_schema=False)
def icon() -> FileResponse:
    return FileResponse(_static("icon.svg"), media_type="image/svg+xml",
                        headers=NO_CACHE)


@app.get("/ternopil-lookup", include_in_schema=False)
@app.get("/ternopil-lookup.html", include_in_schema=False)
def ternopil_lookup_page() -> FileResponse:
    return FileResponse(_static("ternopil-lookup.html"), media_type="text/html", headers=NO_CACHE)


@app.get("/Grand-Theft-Auto-VI-Logo-PNG-Cutout.png", include_in_schema=False)
def gta_vi_logo() -> FileResponse:
    return FileResponse(_static("Grand-Theft-Auto-VI-Logo-PNG-Cutout.png"),
                        media_type="image/png", headers=NO_CACHE)


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------
def _ver_tuple(value: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in str(value or "").split("+", 1)[0].split("."):
        digits = ""
        for ch in chunk:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _git_marker() -> tuple[str, str]:
    """(sha, версія) з .git-update-marker формату "<sha>|<версія>", або ("", "")."""
    try:
        gm = (ROOT / ".git-update-marker").read_text(encoding="utf-8").strip()
        sha, _, ver = gm.partition("|")
        return sha.strip(), ver.strip()
    except OSError:
        return "", ""


def _app_version() -> str | None:
    """Версія застосунку для UI (бейдж у шапці дашборда).

    Показуємо старшу семантичну версію з усіх джерел (git-маркер,
    SVITLO_VERSION від Electron/Swift, маркер .version, package.json,
    штамп app-version у самому dashboard.html). Штамп важливий для Mac:
    старий Swift-бінарник пише в маркер версію свого бандла, а файли
    дашборда git-оновлення замінює — штамп єдиний, що доїжджає без DMG.
    Якщо старша версія збігається з маркером/штампом і є sha, додаємо
    "+<short sha>": бейдж тоді змінюється з кожним застосованим комітом,
    навіть коли semver у package.json не підіймали.
    """
    gsha, gver = _git_marker()
    candidates: list[str] = []
    if gver and gver[0].isdigit():
        candidates.append(gver)
    stamp = ""
    try:
        with open(STATIC_DIR / "dashboard.html", encoding="utf-8", errors="ignore") as fh:
            m = re.search(r"app-version:\s*(\d+\.\d+\.\d+)", fh.read(65536))
            stamp = m.group(1) if m else ""
    except OSError:
        pass
    if stamp:
        candidates.append(stamp)
    env_ver = (os.getenv("SVITLO_VERSION") or "").strip()
    if env_ver and env_ver[0].isdigit():
        candidates.append(env_ver)
    try:
        marker = (ROOT / ".version").read_text(encoding="utf-8").strip()
        if marker and marker[0].isdigit():
            candidates.append(marker)
    except OSError:
        pass
    try:
        package = json.loads((ROOT.parent / "package.json").read_text(encoding="utf-8"))
        number = str(package.get("version") or "").strip()
        if number and number[0].isdigit():
            candidates.append(number)
    except (OSError, ValueError):
        pass
    if not candidates:
        return None
    best = max(candidates, key=_ver_tuple)
    if gsha and any(_ver_tuple(v) == _ver_tuple(best) for v in (gver, stamp) if v):
        return f"{best}+{gsha[:7]}"
    return best


@app.get("/api/health")
@app.get("/health")
def health() -> dict[str, Any]:
    result: dict[str, Any] = {
        "ok": True,
        "version": _app_version(),
        "gitSha": _git_marker()[0] or None,
        "core": services.last_updated("core"),
        "tomorrow": services.last_updated("core", "tomorrow"),
        "scheduler": SCHEDULER_ENABLED,
        # Підключений по LAN пристрій — дашборд пише його під бейджем версії.
        # Лише env (без мережевих проб): health опитується дуже часто.
        "lanPeer": readstate.peer_url() or None,
        "lanPeerName": lansync.peer_name()
        or lansync.peer_host(readstate.peer_url()) or None,
    }
    return result


_wan_cache: dict[str, Any] = {"ip": None, "ts": 0.0}


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
        finally:
            s.close()
    except Exception:
        pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return "—"


def _wan_ip() -> str:
    now = time.time()
    if _wan_cache["ip"] and now - float(_wan_cache["ts"] or 0) < 300:
        return str(_wan_cache["ip"])
    try:
        req = urllib.request.Request(
            "https://api.ipify.org?format=json",
            headers={"User-Agent": "SvitloDash/1.0"},
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.load(resp)
        ip = str(data.get("ip") or "").strip()
        if ip:
            _wan_cache["ip"] = ip
            _wan_cache["ts"] = now
            return ip
    except Exception as exc:
        logging.getLogger(__name__).debug("netinfo wan failed: %s", exc)
    return str(_wan_cache["ip"] or "—")


@app.get("/api/netinfo")
def netinfo() -> dict[str, Any]:
    return {"lan_ip": _lan_ip(), "wan_ip": _wan_ip()}


@app.get("/api/state")
def state() -> dict[str, Any]:
    return services.state()


@app.get("/api/core")
async def core() -> dict[str, Any]:
    # Клієнт питає дані постійно — тому оновлення запускається на вимогу,
    # щоб новий графік з'явився не за 30 хвилин, а за секунди.
    # Читання SQLite + розбір JSON — у потоці, не в event loop: інакше
    # кожен poll на миті блокує всі інші запити (health, віджет, SSE).
    services.refresh_if_stale("core", "today", max_age=CORE_STALE_SECONDS)
    data = await asyncio.to_thread(services.latest, "core")
    return data or {"generated_at": None, "regions": []}


@app.get("/api/tomorrow")
async def tomorrow() -> dict[str, Any]:
    services.refresh_if_stale("core", "tomorrow", max_age=STALE_SECONDS)
    data = await asyncio.to_thread(services.latest, "core", "tomorrow")
    return data or {"generated_at": None, "regions": []}


@app.get("/api/yesterday")
async def yesterday() -> dict[str, Any]:
    # Вчорашній графік беремо для конкретної дати; якщо знімок з іншого дня —
    # примусово перезавантажуємо (інакше після зміни доби показувались старі дані).
    expected = (services.kyiv_now() - timedelta(days=1)).strftime("%Y-%m-%d")
    snap = services.latest("yesterday", "today") or {}
    dates = {
        str(r.get("date") or "")[:10]
        for r in (snap.get("regions") or [])
        if isinstance(r, dict)
    }
    dates.discard("")
    if not dates or expected not in dates:
        data = await services.refresh_source("yesterday", force=True)
        if data:
            return data
    else:
        # Дані за потрібну дату вже є — не смикаємо сайт частіше, ніж раз на 6 год.
        services.refresh_if_stale("yesterday", "today", max_age=6 * 3600)
    return services.latest("yesterday", "today") or {"generated_at": None, "regions": []}


@app.get("/api/refresh-tg")
async def refresh_tg(day: str = Query("both")) -> dict[str, Any]:
    """Оновлення графіків лише з Telegram-каналів областей (без сайтів).

    day=today|tomorrow|both. Повертає списки оновлених областей і документи.
    """
    if day == "today":
        return await services.refresh_telegram("today")
    if day == "tomorrow":
        return await services.refresh_telegram("tomorrow")
    today = await services.refresh_telegram("today")
    tomorrow = await services.refresh_telegram("tomorrow")
    return {"today": today, "tomorrow": tomorrow}


@app.get("/api/refresh-ua")
async def refresh_ua(day: str = Query("today")) -> dict[str, Any]:
    """Оновлення тільки з ua_outages (ukraine-energy-monitor) парсерів."""
    return await services.refresh_ua_outages(day)


@app.get("/api/refresh")
async def refresh(tomorrow: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    """Примусовий скрейп bezsvitla.

    Ніколи не повертаємо 5xx, якщо в базі є останній знімок: краще
    показати трохи застарілі дані, ніж обривати запит (шлюз перед
    сервером відповів би 502/504). Якщо скрейп не встиг — віддаємо
    останні дані з поміткою.
    """
    day = "tomorrow" if tomorrow else "today"
    task = asyncio.create_task(
        services.refresh_source("core", day, force=True))
    try:
        # shield: при таймауті не зупиняємо сам скрейп — він допише
        # результат у базу, а клієкт уже отримає знімок із бази.
        data = await asyncio.wait_for(asyncio.shield(task), timeout=REFRESH_TIMEOUT)
    except asyncio.TimeoutError:
        log.warning("Скрейп %s не встиг за %s с — віддаю знімок із бази",
                    day, REFRESH_TIMEOUT)
        data = services.latest("core", day)
        if data is not None:
            data = {**data, "warning": "Скрейп не встиг завершитися — показано останні дані"}
    if data is None:
        raise HTTPException(status_code=503, detail="Не вдалося отримати дані з bezsvitla.com.ua")
    return data


async def _get_or_refresh(source: str, day: str, refresh: bool) -> dict[str, Any] | None:
    """Спершу віддаємо знімок із SQLite; скрейпимо, лише якщо його немає або є refresh=1."""
    data = services.latest(source, day)
    if data is not None and not refresh:
        return data
    return await services.refresh_source(source, day)


@app.get("/api/cek")
async def cek(tomorrow: int = Query(0, ge=0, le=1),
              refresh: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    day = "tomorrow" if tomorrow else "today"
    # Як і решта джерел (core, emerg): клієнт питає дані регулярно, тож
    # застарілий знімок сам запускає фоновий скрейп — відповідь не чекає,
    # але наступний poll (або SSE-подію про зміну) уже показує свіже.
    services.refresh_if_stale("cek", day, max_age=CEK_STALE_SECONDS)
    data = await _get_or_refresh("cek", day, bool(refresh))
    if data is None:
        raise HTTPException(status_code=503, detail="Не вдалося отримати дані ЦЕК")
    return data


@app.get("/api/shander")
async def shander(refresh: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    # Без force віддаємо свіжий склад із поточних core + cek: окремий знімок
    # shander може бути дуже старим, бо оновлюється лише повним скрейпом.
    if not refresh:
        data = services.shander_snapshot()
        if data is not None and data.get("regions"):
            return data
    data = await _get_or_refresh("shander", "today", bool(refresh))
    if data is None:
        raise HTTPException(status_code=503, detail="Не вдалося отримати дані ShAnDeR")
    return data


@app.get("/api/yasno")
async def yasno(tomorrow: int = Query(0, ge=0, le=1),
                refresh: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    day = "tomorrow" if tomorrow else "today"
    data = await _get_or_refresh("yasno", day, bool(refresh))
    if data is None:
        raise HTTPException(status_code=503, detail="Не вдалося отримати дані Yasno")
    return data


@app.get("/api/dtek")
async def dtek(refresh: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    # Синхронний мережевий скрейп не можна викликати прямо в event loop —
    # на час запиту до зовнішнього сайту завис би весь сервер.
    from bezsvitla_api import dtek_krem_schedule
    return await asyncio.to_thread(dtek_krem_schedule)


@app.get("/api/alerts")
async def alerts(refresh: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    data = await _get_or_refresh("alerts", "today", bool(refresh))
    if data is None:
        raise HTTPException(status_code=503, detail="Не вдалося отримати alerts.energy")
    return data


@app.get("/api/alertsq")
async def alertsq(tomorrow: int = Query(0, ge=0, le=1),
                  refresh: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    day = "tomorrow" if tomorrow else "today"
    data = await _get_or_refresh("alertsq", day, bool(refresh))
    if data is None:
        raise HTTPException(status_code=503, detail="Не вдалося отримати графіки alerts.energy")
    return data


@app.get("/api/history")
def api_history(source: str = "core", day: str = "today",
                limit: int = Query(50, ge=1, le=500),
                payload: int = Query(0, ge=0, le=1)) -> list[dict[str, Any]]:
    return history(source, day, limit=limit, include_payload=bool(payload))


# --------------------------------------------------------------------------
# Події в реальному часі (Server-Sent Events)
# --------------------------------------------------------------------------
@app.get("/api/events", include_in_schema=False)
async def sse_events():
    """Потік подій: зміни графіка, нові графіки на завтра, аварії,
    нагадування про «мою чергу». Клієнт підключається через EventSource.
    """
    return events.sse_response()


@app.get("/api/events/log")
def events_log(limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    """Останні події з кільця в пам'яті (для тих, хто пропустив потік)."""
    return {"events": events.recent(limit), "heartbeat": events.HEARTBEAT_SECONDS}


# --------------------------------------------------------------------------
# Прогноз, тренди, статистика (історія «годин без світла»)
# --------------------------------------------------------------------------
@app.get("/api/forecast")
def api_forecast(slug: str = Query(..., description="slug області"),
                 queue: str = Query(..., description="номер черги, напр. 2.1"),
                 days: int = Query(0, ge=0, le=365)) -> dict[str, Any]:
    """Шанс відключення по годинах і днях тижня — з історії графіків."""
    return services.forecast(slug, queue, days or None)


@app.get("/api/trends")
def api_trends(slug: str = Query(...),
               queue: str = Query(...),
               days: int = Query(0, ge=0, le=365)) -> dict[str, Any]:
    """Години відключення по днях + порівняння двох останніх тижнів."""
    return services.trends(slug, queue, days or None)


@app.get("/api/stats")
def api_stats(days: int = Query(7, ge=1, le=90)) -> dict[str, Any]:
    """Топ областей за годинами відключення (нормалізовано на черги)."""
    return services.outage_stats(days)


@app.get("/api/forecast/queues")
def forecast_queues(slug: str = Query(...)) -> dict[str, Any]:
    """Черги області, для яких уже накопичена історія."""
    return {"slug": slug, "queues": services.outage_queues(slug)}


# --------------------------------------------------------------------------
# Тернопільобленерго: пошук черги/графіка за адресою (відкритий API TOE)
# --------------------------------------------------------------------------
@app.get("/api/ternopil/lookup")
def ternopil_lookup(
    settlement: str = Query(..., min_length=2, description="Населений пункт"),
    street: str = Query(..., min_length=2, description="Вулиця"),
    house: str = Query(..., min_length=1, description="Будинок"),
    include_schedule: bool = Query(True, description="Підтягувати графік"),
) -> dict[str, Any]:
    """Пошук черги/підчерги та графіка відключень за адресою (Тернопільська обл.)."""
    try:
        return ternopil_toe.lookup_address(settlement, street, house, include_schedule=include_schedule)
    except ternopil_toe.ToeApiError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        log.warning("ternopil lookup failed: %s", e, exc_info=True)
        raise HTTPException(status_code=502, detail="Сервіс Тернопільобленерго тимчасово недоступний.") from e


@app.get("/api/ternopil/schedule")
def ternopil_schedule(group: str = Query(..., min_length=1, description="Черга/підчерга, напр. 1.2")) -> dict[str, Any]:
    """Графік відключень для черги/підчерги (Тернопільська обл.)."""
    try:
        members = ternopil_toe.get_schedule_for_group(group.strip())
        return {
            "ok": True,
            "group": group.strip(),
            "schedule": [ternopil_toe._simplify_schedule_record(r, group.strip()) for r in members[-2:]],
            "source": ternopil_toe.SITE_URL,
        }
    except ternopil_toe.ToeApiError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        log.warning("ternopil schedule failed: %s", e, exc_info=True)
        raise HTTPException(status_code=502, detail="Сервіс Тернопільобленерго тимчасово недоступний.") from e


# --------------------------------------------------------------------------
# Підписки на «мою чергу» — нагадування про відключення
# --------------------------------------------------------------------------
@app.get("/api/subscriptions")
def get_subscriptions() -> dict[str, Any]:
    """Наявні підписки + довідник областей/черг для форми."""
    return {
        "subscriptions": services.list_subscriptions(),
        "options": services.subscription_options(),
    }


@app.post("/api/subscriptions")
async def create_subscription(payload: dict = Body(...)) -> dict[str, Any]:
    slug = str(payload.get("slug") or "").strip()
    queue = str(payload.get("queue") or "").strip()
    if not slug or not queue:
        raise HTTPException(status_code=400, detail="Потрібні slug і queue")
    try:
        remind = int(payload.get("remind_minutes")
                     or services.REMIND_DEFAULT_MINUTES)
    except (TypeError, ValueError):
        remind = services.REMIND_DEFAULT_MINUTES
    sub = services.add_subscription(slug, queue, remind)
    return {"ok": True, "subscription": sub}


@app.delete("/api/subscriptions/{sub_id}")
async def delete_subscription(sub_id: int) -> dict[str, Any]:
    if not services.remove_subscription(sub_id):
        raise HTTPException(status_code=404, detail="Підписку не знайдено")
    return {"ok": True, "id": sub_id}


# --------------------------------------------------------------------------
# Аварійні відключення
# --------------------------------------------------------------------------
@app.get("/api/emergencies")
async def emergencies(refresh: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    """Аварійні (екстрені) відключення з усіх джерел.

    Джерела: alerts.energy (рівень аварії по областях) і Telegram-канали
    НЕК «Укренерго» та ДТЕК (свіжі повідомлення з областями).
    """
    if services.emergency_module() is None:
        raise HTTPException(
            status_code=503,
            detail="Немає файлу emergency_api.py — аварійні відключення недоступні",
        )
    services.refresh_if_stale("emerg", "today", max_age=EMERG_STALE_SECONDS)
    if refresh:
        await services.refresh_source("emerg", force=True)
    return services.emergency_state()




@app.get("/api/telegram")
@app.get("/api/telegram-report")
def telegram_report() -> Response:
    """Текстовий звіт для Telegram (області з графіком на завтра)."""
    return Response(content=services.telegram_report(),
                    media_type="text/plain; charset=utf-8")



@app.get("/api/queues")
async def telegram_queues(refresh: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    """Черги й області для команди бота /queues.

    refresh=1 — спершу тягнемо свіжий графік із сайту в основну БД (svitlo.db),
    а вже потім віддаємо його боту. refresh=0 — віддаємо знімок із БД і
    запускаємо фонове оновлення, якщо він застарів.
    """
    if refresh:
        task = asyncio.create_task(
            services.refresh_source("core", "today", wait=True, force=True))
        # Дніпро · ДТЕК / ЦЕК беруться з Yasno — оновлюємо й його, щоб кнопка
        # «Оновити» справді підтягувала свіжі дані постачальників.
        yasno_task = asyncio.create_task(
            services.refresh_source("yasno", "today", wait=True, force=True))
        try:
            # Не тримаємо бота дві хвилини: локальний скрейп триває у фарі,
            # а користувачеві повертаємо поточний знімок уже через ~25 с.
            await asyncio.wait_for(asyncio.shield(task), timeout=min(REFRESH_TIMEOUT, 25))
        except asyncio.TimeoutError:
            log.warning("Скрейп для /api/queues не встиг — віддаю знімок із БД")
        try:
            await asyncio.wait_for(yasno_task, timeout=5)
        except asyncio.TimeoutError:
            log.warning("Yasno для /api/queues не встиг — віддаю знімок із БД")
    else:
        services.refresh_if_stale("core", "today", max_age=CORE_STALE_SECONDS)
    core = services.latest("core", "today") or {"regions": []}

    # Дніпропетровщина в Yasno розділена на ДнЕМ (ДТЕК) і ЦЕК. Показуємо дві
    # окремі області з даних додатка замість однієї узагальненої з core.
    dnipro_extra = services.dnipro_supplier_regions()

    # Історія знімків тієї самої БД — щоб показати останні реальні «Було / Стало».
    # Шукаємо не просто попередній знімок (він може бути ідентичним), а останній,
    # де вміст графіка області відрізнявся.
    past_docs: list[dict[str, Any]] = []
    try:
        past_docs = [
            row.get("payload") or {}
            for row in history("core", "today", limit=40, include_payload=True)[1:]
        ]
    except Exception:  # noqa: BLE001
        pass

    regions = []
    dnipro_replaced = False
    for region in (core.get("regions") or []):
        if not isinstance(region, dict):
            continue
        if dnipro_extra and region.get("slug") == "dnipropetrovska-oblast":
            # Замість однієї узагальненої області — ДТЕК (ДнЕМ) і ЦЕК окремо.
            regions.extend(dnipro_extra)
            dnipro_replaced = True
            continue
        queues = []
        for q in (region.get("queues") or []):
            if not isinstance(q, dict) or q.get("queue") is None:
                continue
            slots = []
            for s in (q.get("slots") or []):
                if not isinstance(s, dict):
                    continue
                slots.append({
                    "from": s.get("from"),
                    "to": s.get("to"),
                    "power": bool(s.get("power")),
                    "time": s.get("time"),
                })
            queues.append({
                "queue": q.get("queue"),
                "updated": q.get("updated"),
                "slots": slots,
            })
        before = None
        for doc in past_docs:
            candidate = next(
                (r for r in (doc.get("regions") or [])
                 if isinstance(r, dict) and r.get("slug") == region.get("slug")),
                None,
            )
            if not candidate or candidate.get("date") != region.get("date"):
                continue
            try:
                if (services.schedule_content_key(candidate)
                        == services.schedule_content_key(region)):
                    continue
            except Exception:  # noqa: BLE001
                continue
            before = candidate
            break
        regions.append({
            "slug": region.get("slug"),
            "name": region.get("name"),
            "published": bool(region.get("published")),
            "date": region.get("date"),
            "url": region.get("url"),
            "queues": queues,
            "changes": (services.queue_changes(before, region) if before else []),
        })
    if dnipro_extra and not dnipro_replaced:
        regions.extend(dnipro_extra)
    return {
        "generated_at": core.get("generated_at"),
        "regions": regions,
        "total_queues": sum(len(r["queues"]) for r in regions),
    }


# --------------------------------------------------------------------------
# Синхронізація прочитаності між пристроями (Windows ↔ Mac по LAN)
# --------------------------------------------------------------------------
@app.get("/api/readstate")
async def readstate_get(peer: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    """Позначки прочитаного цього пристрою; з peer=1 — перш підтягнути піра."""
    if peer:
        await asyncio.to_thread(readstate.pull_peer)
    return {
        "ok": True,
        "marks": readstate.load_marks(),
        "sync": {"peer": bool(readstate.peer_url()), "token": bool(readstate.sync_token())},
    }


@app.post("/api/readstate")
async def readstate_post(payload: dict = Body(...)) -> dict[str, Any]:
    """Злити отримані позначки, розіслати подію локальним вкладкам і піру."""
    changed = await asyncio.to_thread(readstate.merge, payload.get("marks") or [])
    if changed:
        events.publish("readstate", "Прочитаність синхронізовано", data={"marks": changed})

        async def _push() -> None:
            await asyncio.to_thread(readstate.push_peer)

        asyncio.create_task(_push())
    return {"ok": True, "marks": readstate.load_marks()}



# --------------------------------------------------------------------------
# Оновлення з GitHub (лише змінені файли)
# --------------------------------------------------------------------------
_git_update_lock = threading.Lock()
_git_update_active_job: str | None = None


@app.get("/api/git-update/status")
def git_update_status() -> dict[str, Any]:
    sha, ver = _git_marker()
    return {
        "ok": True,
        "version": _app_version(),
        "gitSha": sha or None,
        "markerVersion": ver or None,
        "repo": gitupdate.REPO_DEFAULT,
        "branch": gitupdate.BRANCH_DEFAULT,
    }


@app.post("/api/git-update/check")
def git_update_check() -> dict[str, Any]:
    try:
        plan = gitupdate.plan_update(ROOT, gitupdate.REPO_DEFAULT, gitupdate.BRANCH_DEFAULT)
        # запам'ятовуємо останній план для apply
        _GIT_UPDATE_STATE["plan"] = plan
        _GIT_UPDATE_STATE["planTs"] = time.time()
        return plan
    except gitupdate.GitUpdateError as e:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(e), "retryable": e.retryable})
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e), "retryable": True})


_GIT_UPDATE_STATE: dict[str, Any] = {"plan": None, "planTs": 0.0}


@app.post("/api/git-update/apply")
def git_update_apply() -> dict[str, Any]:
    plan = _GIT_UPDATE_STATE.get("plan")
    plan_ts = float(_GIT_UPDATE_STATE.get("planTs") or 0)
    if not plan or (time.time() - plan_ts) > 600:
        return JSONResponse(status_code=400, content={"ok": False, "error": "Спочатку натисніть «Перевірити оновлення»."})
    if plan.get("upToDate"):
        return {"ok": True, "upToDate": True, "jobId": None}
    global _git_update_active_job
    with _git_update_lock:
        if _git_update_active_job:
            job = gitupdate.get_job(_git_update_active_job)
            if job and job.get("state") == "running":
                return {"ok": True, "jobId": _git_update_active_job, "alreadyRunning": True}
        jid = gitupdate.start_apply(ROOT, plan)
        _git_update_active_job = jid
    return {"ok": True, "jobId": jid}


@app.get("/api/git-update/progress/{job_id}")
def git_update_progress(job_id: str) -> dict[str, Any]:
    job = gitupdate.get_job(job_id)
    if not job:
        return JSONResponse(status_code=404, content={"ok": False, "error": "job not found"})
    return {"ok": True, **job}


@app.post("/api/git-update/push")
def git_update_push() -> dict[str, Any]:
    """Завантажити (push) локальні коміти на GitHub origin/main."""
    import subprocess
    # Визначаємо git-репозиторій: у dev це ROOT; у packaged режимі ROOT = userData/server (не git).
    candidates = []
    env_dir = (os.environ.get("SVITLO_GIT_REPO_DIR") or "").strip()
    if not env_dir:
        # fallback: read from svitlo.local.env
        for env_path in (Path(ROOT) / "svitlo.local.env", Path(__file__).resolve().parent.parent / "svitlo.local.env"):
            try:
                for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.strip().startswith("SVITLO_GIT_REPO_DIR="):
                        env_dir = line.split("=", 1)[1].strip().strip('"').strip("'")
                        break
            except Exception:
                pass
            if env_dir:
                break
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(Path(__file__).resolve().parent.parent)
    candidates.append(Path(ROOT))
    repo_dir = None
    for c in candidates:
        try:
            if (c / ".git").exists():
                repo_dir = c
                break
        except Exception:
            pass
    if repo_dir is None:
        return JSONResponse(status_code=400, content={
            "ok": False,
            "error": "Не знайдено git-репозиторій. Запустіть сервер із вихідного репозиторію або задайте SVITLO_GIT_REPO_DIR.",
        })
    try:
        r = subprocess.run(
            ["git", "push", "origin", "main"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            timeout=90,
        )
        out = ((r.stdout or "") + ("\n" + (r.stderr or ""))).strip()
        return {"ok": r.returncode == 0, "code": r.returncode, "output": out, "repoDir": str(repo_dir)}
    except Exception as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

# --------------------------------------------------------------------------
# Unified schedule (svitlo-watcher/sources.mjs) - новий JSON формат для всіх областей
# --------------------------------------------------------------------------
@app.get("/api/regions-json")
def regions_json_list() -> dict[str, Any]:
    """Список JSON файлів з папки regions."""
    d = ROOT / "svitlo-watcher" / "regions"
    if not d.is_dir():
        return {"ok": False, "files": [], "error": "regions dir not found"}
    files = sorted([p.name for p in d.glob("*.json")])
    return {"ok": True, "files": files}


@app.get("/api/regions-json/{name}")
def regions_json_file(name: str) -> Any:
    """Повертає JSON з папки svitlo-watcher/regions."""
    safe = Path(name).name
    if not safe.endswith('.json'):
        safe += '.json'
    p = ROOT / "svitlo-watcher" / "regions" / safe
    if not p.is_file():
        return JSONResponse(status_code=404, content={"ok": False, "error": "not found"})
    try:
        return JSONResponse(content=json.loads(p.read_text(encoding="utf-8")))
    except Exception as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@app.get("/api/unified-schedule/regions")
def unified_schedule_regions() -> dict[str, Any]:
    import subprocess, json as _json
    script = ROOT / "svitlo-watcher" / "fetch.mjs"
    if not script.is_file():
        return JSONResponse(status_code=404, content={"ok": False, "error": "svitlo-watcher/fetch.mjs not found"})
    r = subprocess.run(["node", str(script), "--list"], cwd=str(ROOT), capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return JSONResponse(status_code=500, content={"ok": False, "error": (r.stderr or r.stdout or "").strip()})
    try:
        return {"ok": True, "regions": _json.loads(r.stdout)}
    except Exception as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e), "raw": (r.stdout or "")[:2000]})


@app.get("/api/unified-schedule")
async def unified_schedule(region: str = Query("")) -> dict[str, Any]:
    import subprocess, json as _json
    script = ROOT / "svitlo-watcher" / "fetch.mjs"
    if not script.is_file():
        return JSONResponse(status_code=404, content={"ok": False, "error": "svitlo-watcher/fetch.mjs not found"})
    if not region:
        return JSONResponse(status_code=400, content={"ok": False, "error": "region is required (use /api/unified-schedule/regions for keys)"})
    def _run():
        return subprocess.run(["node", str(script), "--region", region], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    r = await asyncio.to_thread(_run)
    if r.returncode != 0:
        return JSONResponse(status_code=500, content={"ok": False, "error": (r.stderr or r.stdout or "").strip(), "region": region})
    try:
        return _json.loads(r.stdout)
    except Exception as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e), "raw": (r.stdout or "")[:2000]})


# --------------------------------------------------------------------------
# Оновлення файлів по локальній мережі (LAN) між Mac і Windows
# --------------------------------------------------------------------------
_peer_info_cache: dict[str, Any] = {"url": None, "ts": 0.0, "info": None}


def _peer_info_cached(peer_url: str) -> dict | None:
    """Живий опис піра з коротким кешем; заодно запамʼовує його імʼя в env."""
    if not peer_url:
        return None
    now = time.time()
    if _peer_info_cache["url"] == peer_url and now - float(_peer_info_cache["ts"] or 0) < 20:
        return _peer_info_cache["info"]
    info = lansync.probe_peer_info(peer_url)
    _peer_info_cache.update({"url": peer_url, "ts": now, "info": info})
    if info and info.get("hostname") and not lansync.peer_name():
        lansync.persist_sync_env(ROOT, peer_name=info["hostname"])
    return info


@app.get("/api/lan-update/status")
def lan_update_status() -> dict[str, Any]:
    """Стан LAN-синхронізації файлів: версія, кількість файлів, адреса піра.

    Сюди ж — результат останньої перевірки оновлень і стан документації
    (``updates/lan-check-state.json``): коли на іншому ПК є зміни в коді,
    ``docsNeedsUpdate`` лишається true, доки користувач не позначить
    документацію як актуальну.
    """
    sha, _ = _git_marker()
    lan_sha, lan_ver = lansync.read_marker_version(ROOT)
    peer_url = readstate.peer_url()
    peer_info = _peer_info_cached(peer_url) if peer_url else None
    check = lansync.check_state_view(ROOT)
    return {
        "ok": True,
        "version": _app_version(),
        "gitSha": sha or lan_sha or None,
        "lanVersion": lan_ver or None,
        "files": len(lansync.local_hashes(ROOT)),
        "peerUrl": peer_url or None,
        "hasToken": bool(readstate.sync_token()),
        "peerName": (peer_info or {}).get("hostname") or lansync.peer_name()
        or lansync.peer_host(peer_url) or None,
        "peerOnline": peer_info is not None,
        "peerVersion": (peer_info or {}).get("version"),
        "lastCheckAt": check["lastCheckAt"],
        "lastAttemptAt": check["lastAttemptAt"],
        "lastError": check["lastError"],
        "lastModifiedAt": check["lastModifiedAt"],
        "changes": check["changes"],
        "docsStatus": check["docsStatus"],
        "docsNeedsUpdate": check["docsNeedsUpdate"],
        "docsNeedingUpdate": check["docsNeedingUpdate"],
        "docsPending": check["docsPending"],
        "docsChanges": check["docsChanges"],
        "docsFingerprint": check["docsFingerprint"],
        "docsAcknowledgedAt": check["docsAcknowledgedAt"],
        "docsNotification": check["docsNotification"],
    }


@app.get("/api/lan-update/manifest")
def lan_update_manifest() -> dict[str, Any]:
    """Маніфест файлів цієї теки сервера (шлях + SHA-256 + розмір) для піра."""
    manifest = lansync.build_manifest(ROOT)
    manifest["version"] = _app_version() or manifest.get("version")
    manifest["gitSha"] = _git_marker()[0] or manifest.get("gitSha")
    return manifest


@app.get("/api/lan-update/file")
def lan_update_file(path: str = Query(...)) -> FileResponse:
    """Один дозволений файл для піра (allowlist — див. app/lansync.py)."""
    try:
        target = lansync.resolve_peer_file(ROOT, path)
    except lansync.LansyncError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(target, media_type="application/octet-stream")


def _lan_peer_and_token(payload: dict) -> tuple[str, str]:
    peer = str(payload.get("peer_url") or payload.get("peerUrl") or "").strip()
    token = str(payload.get("token") or "").strip()
    return peer or readstate.peer_url(), token or readstate.sync_token()


@app.post("/api/lan-update/check")
async def lan_update_check(payload: dict = Body(default=None)) -> dict[str, Any]:
    """«Перевірити оновлення»: порівняти файли піра з локальними.

    Нічого не завантажує і не копіює — лише показує різницю. Успішний
    результат зберігається (час перевірки, зміни, документація до
    перегляду); невдалий записують як спробу, не чіпаючи останній успіх.
    """
    peer, token = _lan_peer_and_token(payload or {})
    try:
        manifest, plan = await asyncio.to_thread(lansync.fetch_plan, ROOT, peer, token)
    except lansync.LansyncError as exc:
        await asyncio.to_thread(lansync.record_check_failure, ROOT, peer, str(exc))
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    summary = lansync.plan_summary(manifest, plan)
    check = await asyncio.to_thread(lansync.record_check, ROOT, summary, peer)
    return {"ok": True, "peerOnline": True, **summary, **check}


@app.post("/api/lan-update/sync")
async def lan_update_sync(payload: dict = Body(default=None)) -> dict[str, Any]:
    """Завантажити змінені файли з піра по LAN у локальну теку сервера."""
    peer, token = _lan_peer_and_token(payload or {})
    try:
        summary = await asyncio.to_thread(lansync.apply_sync, ROOT, peer, token)
    except lansync.LansyncError as exc:
        await asyncio.to_thread(lansync.record_check_failure, ROOT, peer, str(exc))
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    # Знімок змін — до завантаження: саме лише завантаження документацію
    # актуальною не робить, тож прапор «потребує оновлення» лишається.
    check = await asyncio.to_thread(lansync.record_check, ROOT, summary, peer)
    return {"ok": True, "restartRequired": True, **summary, **check}


@app.post("/api/lan-update/ping")
async def lan_update_ping(payload: dict = Body(default=None)) -> dict[str, Any]:
    """Перевірити доступність іншого ПК (IP і порт) без завантаження файлів."""
    peer, _token = _lan_peer_and_token(payload or {})
    try:
        info = await asyncio.to_thread(lansync.ping_peer, peer)
    except lansync.LansyncError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **info}


@app.get("/api/lan-update/check-state")
def lan_update_check_state() -> dict[str, Any]:
    """Стан останньої перевірки оновлень і документації (без мережі/хешів)."""
    return {"ok": True, **lansync.check_state_view(ROOT)}


@app.post("/api/lan-update/docs-acknowledge")
async def lan_update_docs_acknowledge() -> dict[str, Any]:
    """Користувач оновив документацію — позначити її як актуальну."""
    check = await asyncio.to_thread(lansync.acknowledge_docs, ROOT)
    return {"ok": True, **check}


@app.get("/api/lan/discover-info")
def lan_discover_info(request: Request) -> dict[str, Any]:
    """Публічна візитка для кнопки «Пошук ПК у локальній мережі» (без секретів)."""
    return {
        "app": "SvitloDash",
        "version": _app_version(),
        "hostname": socket.gethostname(),
        "port": request.base_url.port,
        "hasToken": bool(readstate.sync_token()),
    }


@app.post("/api/lan-update/discover")
async def lan_update_discover() -> dict[str, Any]:
    """Знайти запущені копії SvitloDash у локальній мережі (без введення IP)."""
    devices = await asyncio.to_thread(lansync.discover_devices)
    return {"ok": True, "devices": devices, "selfIps": lansync.local_ipv4s()}


@app.post("/api/lan-update/pair")
async def lan_update_pair(request: Request, payload: dict = Body(...)) -> dict[str, Any]:
    """Ініціювати підключення: код піде піру, там його треба підтвердити."""
    peer = lansync.normalize_peer_url(
        str(payload.get("peer_url") or payload.get("peerUrl") or ""))
    code = lansync.new_pair_code()
    from_ip = _lan_ip()
    from_port = request.base_url.port or 5678
    try:
        await asyncio.to_thread(
            lansync.send_pair_request, peer, code, from_ip,
            socket.gethostname(), from_port)
    except lansync.LansyncError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "code": code, "peerUrl": peer,
            "expiresIn": lansync.PAIR_TTL_SECONDS}


@app.post("/api/lan-update/pair-request")
async def lan_update_pair_request(request: Request, payload: dict = Body(...)) -> dict[str, Any]:
    """Публічний прийом запиту на підключення (дашборд покаже підтвердження)."""
    code = str(payload.get("code") or "").strip()
    if len(code) != 6 or not code.isdigit():
        raise HTTPException(status_code=400, detail="Невалідний код підтвердження")
    client_ip = request.client.host if request.client else ""
    from_ip = str(payload.get("fromIp") or client_ip or "").strip()
    try:
        from_port = int(payload.get("fromPort") or 5678)
    except (TypeError, ValueError):
        from_port = 5678
    try:
        state = lansync.pair_create(
            code, from_ip, str(payload.get("fromName") or "").strip(), from_port)
    except lansync.LansyncError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _ = state
    return {"ok": True, "expiresIn": lansync.PAIR_TTL_SECONDS}


@app.post("/api/lan-update/pair-status")
def lan_update_pair_status(payload: dict = Body(...)) -> dict[str, Any]:
    """Статус запиту для ініціатора; токен віддається лише після підтвердження."""
    status = lansync.pair_status(str(payload.get("code") or ""))
    if status.get("status") == "approved":
        status["hostname"] = socket.gethostname()
        status["version"] = _app_version()
    return {"ok": True, **status}


@app.post("/api/lan-update/pair-check")
async def lan_update_pair_check(request: Request, payload: dict = Body(...)) -> dict[str, Any]:
    """Опитування піра ініціатором; після підтвердження — застосувати пару."""
    peer = lansync.normalize_peer_url(
        str(payload.get("peer_url") or payload.get("peerUrl") or ""))
    code = str(payload.get("code") or "").strip()
    try:
        status = await asyncio.to_thread(lansync.fetch_pair_status, peer, code)
    except lansync.LansyncError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if status.get("status") != "approved" or not status.get("token"):
        return {"ok": True, "status": status.get("status") or "unknown"}
    token = str(status["token"])
    await asyncio.to_thread(
        lansync.persist_sync_env, ROOT, peer, token, status.get("hostname"))
    try:
        await asyncio.to_thread(
            lansync.notify_pair_complete, peer, token, _lan_ip(),
            request.base_url.port or 5678, socket.gethostname())
    except lansync.LansyncError:
        pass  # звʼязок уже встановлено з нашого боку; пір підхопить peer сам
    return {"ok": True, "status": "connected", "peerUrl": peer,
            "peerVersion": status.get("version"), "peerHostname": status.get("hostname")}


@app.get("/api/lan-update/pair-pending")
def lan_update_pair_pending() -> dict[str, Any]:
    """Наявний запит, що чекає підтвердження користувача цього пристрою."""
    return {"ok": True, "pending": lansync.pair_pending()}


@app.post("/api/lan-update/pair-respond")
async def lan_update_pair_respond(payload: dict = Body(...)) -> dict[str, Any]:
    """Користувач цього ПК підтверджує (або відхиляє) запит на підключення."""
    code = str(payload.get("code") or "").strip()
    approve = bool(payload.get("approve"))
    token = await asyncio.to_thread(lansync.ensure_sync_token, ROOT) if approve else None
    try:
        state = lansync.pair_respond(code, approve, token)
    except lansync.LansyncError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if approve:
        peer_url = f"http://{state['fromIp']}:{state['fromPort']}"
        await asyncio.to_thread(
            lansync.persist_sync_env, ROOT, peer_url, None, state.get("fromName"))
        return {"ok": True, "status": "approved", "peerUrl": peer_url}
    return {"ok": True, "status": "rejected"}


@app.post("/api/lan-update/pair-complete")
async def lan_update_pair_complete(payload: dict = Body(...)) -> dict[str, Any]:
    """Ініціатор підтвердив отримання спільного токена — фіксуємо його peer."""
    peer_ip = str(payload.get("peerIp") or "").strip()
    try:
        port = int(payload.get("peerPort") or 5678)
    except (TypeError, ValueError):
        port = 5678
    if peer_ip:
        await asyncio.to_thread(
            lansync.persist_sync_env, ROOT, f"http://{peer_ip}:{port}", None,
            str(payload.get("peerName") or "").strip() or None)
    lansync.pair_clear()
    return {"ok": True}


# --------------------------------------------------------------------------
# Firebase — автоматичний push доступних графіків
# --------------------------------------------------------------------------
@app.get("/api/firebase/state")
def firebase_state() -> dict[str, Any]:
    """Стан синхронізації з Firebase (які знімки були передані)."""
    return {
        "enabled": firebase_sync.firebase_enabled(),
        "project_id": firebase_sync.FIREBASE_PROJECT_ID,
        "database_url": firebase_sync.FIREBASE_DATABASE_URL,
        "sources": firebase_sync.push_available(),
    }


@app.post("/api/firebase/push")
async def firebase_push() -> dict[str, Any]:
    """Примусовимо передати всі доступні графіки до Firebase."""
    pushed = await asyncio.to_thread(firebase_sync.push_available)
    return {"pushed": pushed}


# --------------------------------------------------------------------------
# Проксі до bezsvitla.com.ua (пошук населених пунктів та історія змін)
# --------------------------------------------------------------------------
async def _proxy(request: Request) -> Response:
    path = request.url.path
    if path not in PROXY_PATHS:
        raise HTTPException(status_code=404, detail="Невідомий проксі-шлях")
    url = api.BASE + path
    if request.url.query:
        url += "?" + request.url.query

    def fetch() -> tuple[bytes, str, int]:
        req = urllib.request.Request(url, headers={
            "User-Agent": api.UA,
            "Accept": "application/json, text/html",
            "Accept-Language": "uk",
            "X-Requested-With": "XMLHttpRequest",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return (
                    response.read(),
                    response.headers.get("Content-Type", "application/json"),
                    response.status,
                )
        except urllib.error.HTTPError as exc:
            return (exc.read() or b"", "text/plain; charset=utf-8", exc.code)

    try:
        body, content_type, status = await asyncio.to_thread(fetch)
        return Response(content=body, media_type=content_type.split(";")[0],
                        status_code=status)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=502)


QUEUE_LABELS_PATH = Path(__file__).resolve().parent.parent / "data" / "queue_labels.json"


def _load_all_labels() -> dict:
    try:
        return json.loads(QUEUE_LABELS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


# Синхронні хендлери FastAPI виконує в threadpool — файловий ввід/вивід
# тут не блокує event loop (async-версія робила б навпаки).
@app.get("/api/labels")
def get_labels() -> dict:
    return _load_all_labels()


@app.put("/api/labels/{slug}")
def put_labels(slug: str, payload: dict = Body(...)) -> dict:
    data = _load_all_labels()
    data[slug] = payload
    QUEUE_LABELS_PATH.parent.mkdir(parents=True, exist_ok=True)
    QUEUE_LABELS_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "slug": slug}


@app.get("/search-locality")
async def proxy_search(request: Request) -> Response:
    return await _proxy(request)


@app.get("/schedule-history/changes")
async def proxy_history(request: Request) -> Response:
    return await _proxy(request)


@app.get("/header-regions")
async def proxy_regions(request: Request) -> Response:
    return await _proxy(request)
