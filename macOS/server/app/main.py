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

from . import events, firebase_sync, readstate, services
from .config import (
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
async def _sync_token_guard(request: Request, call_next):
    """LAN-доступ укріплено спільним токеном синхронізації.

    Сервер зазвичай слухає тільки loopback (локальний застосунок працює
    без змін). Коли на хабі ввімкнено SVITLO_HOST=0.0.0.0 +
    SVITLO_SYNC_TOKEN, нелокальні запити без правильного
    X-Svitlo-Sync-Token отримують 401 — інакше вся локальна API
    була б відкритою домашній мережі.
    """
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

# Герби областей (static/gerby/*.png, джерело: inside-ua.com/regions/symbols)
GERBY_DIR = STATIC_DIR / "gerby"
if GERBY_DIR.is_dir():
    app.mount("/gerby", StaticFiles(directory=GERBY_DIR), name="gerby")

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
