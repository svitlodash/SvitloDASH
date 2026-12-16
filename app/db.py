"""SQLite-сховище знімків графіків.

Кожен знімок — це повний JSON-документ від одного джерела на конкретний день.
Так історія оновлень зберігається без дублювання логіки парсерів.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import DB_PATH, ROOT, ensure_directories

# Скільки знімків зберігати для кожного джерела (історія змін).
SNAPSHOT_RETENTION = int(os.getenv("SVITLO_SNAPSHOT_RETENTION", "40"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source       TEXT NOT NULL,
    day          TEXT NOT NULL DEFAULT 'today',
    generated_at TEXT,
    payload      TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_snapshots_source_day
    ON snapshots(source, day, id DESC);

CREATE TABLE IF NOT EXISTS refresh_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    source     TEXT NOT NULL,
    day        TEXT NOT NULL,
    ok         INTEGER NOT NULL,
    error      TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_refresh_log_source
    ON refresh_log(source, id DESC);

-- Факти «яка година була без світла» по чергах. Один рядок — одна черга
-- на одну дату; hours_off — бітова маска з 24 бітів (біт h = 1, якщо в
-- годину h графік передбачав відключення). Звідси рахуємо прогноз і тренди.
CREATE TABLE IF NOT EXISTS outage_facts (
    region_slug TEXT NOT NULL,
    queue       TEXT NOT NULL,
    date        TEXT NOT NULL,
    hours_off   INTEGER NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (region_slug, queue, date)
);
CREATE INDEX IF NOT EXISTS idx_outage_facts_date ON outage_facts(date);

-- Підписки клієнтів на «мою чергу»: сервер сам нагадує про відключення.
CREATE TABLE IF NOT EXISTS subscriptions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    slug            TEXT NOT NULL,
    queue           TEXT NOT NULL,
    remind_minutes  INTEGER NOT NULL DEFAULT 15,
    created_at      TEXT NOT NULL,
    last_sent       TEXT
);
CREATE INDEX IF NOT EXISTS idx_subscriptions_slug
    ON subscriptions(slug, queue);
"""

_local = threading.local()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    """Одне з'єднання на потік (FastAPI виконує синхронні запити в threadpool)."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        ensure_directories()
        conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        _local.conn = conn
    return conn


_schema_lock = threading.Lock()
_schema_ready = False


def init_db() -> None:
    # Схема застосовується один раз на процес. Раніше init_db() викликався
    # на КОЖЕН запит (latest_snapshot/history/… роблять це перед SELECT) —
    # executescript із DDL на кожному poll'і дашборду/віджета марно тримав потік.
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        ensure_directories()
        conn = connect()
        conn.executescript(SCHEMA)
        conn.commit()
        _schema_ready = True


def save_snapshot(source: str, day: str, payload: dict[str, Any],
                  created_at: str | None = None) -> int:
    """Зберігає повний знімок і повертає його id."""
    init_db()
    generated_at = payload.get("generated_at") or _now()
    conn = connect()
    cur = conn.execute(
        "INSERT INTO snapshots(source, day, generated_at, payload, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (source, day, generated_at, json.dumps(payload, ensure_ascii=False),
         created_at or _now()),
    )
    conn.commit()
    return int(cur.lastrowid)


def prune_snapshots(keep: int = SNAPSHOT_RETENTION) -> int:
    """Видаляє старі знімки, залишаючи останні N для кожного джерела.

    Історія змін потрібна лише для останніх знімків, а база без очищення
    росла б безмежно.
    """
    if keep <= 0:
        return 0
    conn = connect()
    removed = 0
    groups = conn.execute(
        "SELECT DISTINCT source, day FROM snapshots").fetchall()
    for source, day in groups:
        cur = conn.execute(
            "DELETE FROM snapshots WHERE source=? AND day=? AND id NOT IN ("
            "  SELECT id FROM snapshots WHERE source=? AND day=? "
            "  ORDER BY id DESC LIMIT ?)",
            (source, day, source, day, keep),
        )
        removed += cur.rowcount or 0
    conn.commit()
    return removed


REFRESH_LOG_RETENTION = int(os.getenv("SVITLO_REFRESH_LOG_RETENTION", "500"))


def prune_refresh_log(keep: int = REFRESH_LOG_RETENTION) -> int:
    """Тримаємо лише останні записи про оновлення —-table інакше росте безмежно."""
    if keep <= 0:
        return 0
    conn = connect()
    cur = conn.execute(
        "DELETE FROM refresh_log WHERE id NOT IN "
        "(SELECT id FROM refresh_log ORDER BY id DESC LIMIT ?)",
        (keep,),
    )
    conn.commit()
    return cur.rowcount or 0


def log_refresh(source: str, day: str, ok: bool, error: str | None = None) -> None:
    init_db()
    conn = connect()
    conn.execute(
        "INSERT INTO refresh_log(source, day, ok, error, created_at) VALUES (?, ?, ?, ?, ?)",
        (source, day, 1 if ok else 0, error, _now()),
    )
    conn.commit()
    prune_refresh_log()


def latest_snapshot(source: str, day: str = "today") -> dict[str, Any] | None:
    init_db()
    row = connect().execute(
        "SELECT payload FROM snapshots WHERE source=? AND day=? ORDER BY id DESC LIMIT 1",
        (source, day),
    ).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["payload"])
    except (TypeError, ValueError):
        return None


def latest_saved_at(source: str, day: str = "today") -> str | None:
    init_db()
    row = connect().execute(
        "SELECT created_at FROM snapshots WHERE source=? AND day=? ORDER BY id DESC LIMIT 1",
        (source, day),
    ).fetchone()
    return row["created_at"] if row else None


def history(source: str, day: str = "today", limit: int = 50,
            include_payload: bool = False) -> list[dict[str, Any]]:
    init_db()
    rows = connect().execute(
        "SELECT id, source, day, generated_at, created_at, payload "
        "FROM snapshots WHERE source=? AND day=? ORDER BY id DESC LIMIT ?",
        (source, day, max(1, min(limit, 500))),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        item = {
            "id": row["id"],
            "source": row["source"],
            "day": row["day"],
            "generated_at": row["generated_at"],
            "created_at": row["created_at"],
        }
        if include_payload:
            try:
                item["payload"] = json.loads(row["payload"])
            except (TypeError, ValueError):
                item["payload"] = None
        out.append(item)
    return out


# --------------------------------------------------------------------------
# Факти відключень (для прогнозу та трендів)
# --------------------------------------------------------------------------
def upsert_outage_facts(rows: list[tuple[str, str, str, int]]) -> int:
    """Вставляє/оновлює рядки (region_slug, queue, date, hours_off)."""
    if not rows:
        return 0
    init_db()
    conn = connect()
    now = _now()
    conn.executemany(
        "INSERT INTO outage_facts(region_slug, queue, date, hours_off, updated_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(region_slug, queue, date) DO UPDATE SET "
        "  hours_off=excluded.hours_off, updated_at=excluded.updated_at",
        [(slug, queue, date, hours & 0xFFFFFF, now)
         for slug, queue, date, hours in rows],
    )
    conn.commit()
    return len(rows)


def outage_facts(region_slug: str, queue: str | None = None,
                 since: str | None = None, until: str | None = None,
                 limit: int = 400) -> list[dict[str, Any]]:
    """Рядки фактів для області (за потреби — однієї черги), новіші першими."""
    init_db()
    query = ("SELECT region_slug, queue, date, hours_off, updated_at "
             "FROM outage_facts WHERE region_slug=?")
    args: list[Any] = [region_slug]
    if queue:
        query += " AND queue=?"
        args.append(queue)
    if since:
        query += " AND date>=?"
        args.append(since)
    if until:
        query += " AND date<=?"
        args.append(until)
    query += " ORDER BY date DESC LIMIT ?"
    args.append(max(1, min(int(limit), 2000)))
    return [dict(row) for row in connect().execute(query, args).fetchall()]


def outage_queues(region_slug: str) -> list[str]:
    """Черги, для яких уже є факти по області."""
    init_db()
    rows = connect().execute(
        "SELECT DISTINCT queue FROM outage_facts WHERE region_slug=? ORDER BY queue",
        (region_slug,),
    ).fetchall()
    return [row["queue"] for row in rows]


def outage_totals(since: str, until: str | None = None) -> list[dict[str, Any]]:
    """Підсумки по областях за період: години відключення, дні, черги.

    hours_off у таблиці — бітова маска, тому рахуємо в Python: складання
    масок як чисел дало б хибну «кількість годин».
    """
    init_db()
    query = "SELECT region_slug, queue, date, hours_off FROM outage_facts WHERE date>=?"
    args: list[Any] = [since]
    if until:
        query += " AND date<=?"
        args.append(until)
    rows = connect().execute(query, args).fetchall()

    agg: dict[str, dict[str, Any]] = {}
    for row in rows:
        slug = row["region_slug"]
        rec = agg.get(slug)
        if rec is None:
            rec = {"region_slug": slug, "hours_off": 0, "days": 0,
                   "queues": set(), "_dates": set()}
            agg[slug] = rec
        rec["hours_off"] += bin(int(row["hours_off"] or 0)).count("1")
        rec["queues"].add(row["queue"])
        rec["_dates"].add(row["date"])

    result: list[dict[str, Any]] = []
    for rec in agg.values():
        result.append({
            "region_slug": rec["region_slug"],
            "hours_off": rec["hours_off"],
            "days": len(rec["_dates"]),
            "queues": len(rec["queues"]),
        })
    result.sort(key=lambda item: -item["hours_off"])
    return result


def prune_outage_facts(keep_days: int) -> int:
    """Видаляє факти старіші за N днів — історія не має рости безмежно."""
    if keep_days <= 0:
        return 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)
              ).strftime("%Y-%m-%d")
    init_db()
    conn = connect()
    cur = conn.execute("DELETE FROM outage_facts WHERE date<?", (cutoff,))
    conn.commit()
    return cur.rowcount or 0


# --------------------------------------------------------------------------
# Підписки на «мою чергу» (нагадування про відключення)
# --------------------------------------------------------------------------
def list_subscriptions() -> list[dict[str, Any]]:
    init_db()
    return [dict(row) for row in connect().execute(
        "SELECT id, slug, queue, remind_minutes, created_at, last_sent "
        "FROM subscriptions ORDER BY id").fetchall()]


def add_subscription(slug: str, queue: str,
                     remind_minutes: int = 15) -> dict[str, Any]:
    """Додає підписку або повертає вже наявну (унікально за slug+queue)."""
    init_db()
    conn = connect()
    row = conn.execute(
        "SELECT id, slug, queue, remind_minutes, created_at, last_sent "
        "FROM subscriptions WHERE slug=? AND queue=?",
        (slug, queue),
    ).fetchone()
    if row:
        return dict(row)
    cur = conn.execute(
        "INSERT INTO subscriptions(slug, queue, remind_minutes, created_at) "
        "VALUES (?, ?, ?, ?)",
        (slug, queue, max(1, min(int(remind_minutes), 180)), _now()),
    )
    conn.commit()
    return {"id": int(cur.lastrowid), "slug": slug, "queue": queue,
            "remind_minutes": max(1, min(int(remind_minutes), 180)),
            "created_at": _now(), "last_sent": None}


def remove_subscription(sub_id: int) -> bool:
    init_db()
    conn = connect()
    cur = conn.execute("DELETE FROM subscriptions WHERE id=?", (sub_id,))
    conn.commit()
    return bool(cur.rowcount)


def mark_subscription_sent(sub_id: int, key: str) -> None:
    init_db()
    conn = connect()
    conn.execute("UPDATE subscriptions SET last_sent=? WHERE id=?",
                 (key, sub_id))
    conn.commit()


# --------------------------------------------------------------------------
# Міграція старих JSON-файлів у SQLite (одноразово)
# --------------------------------------------------------------------------
SEED_MAP: tuple[tuple[str, str, str], ...] = (
    ("core", "today", "schedules.json"),
    ("core", "tomorrow", "schedules.tomorrow.json"),
    ("cek", "today", "schedules.cek.json"),
    ("yasno", "today", "schedules.yasno.json"),
    ("alerts", "today", "schedules.alerts.json"),
    ("alertsq", "today", "schedules.alertsq.json"),
    ("alertsq", "tomorrow", "schedules.alertsq.tomorrow.json"),
)


def _seed_path(name: str) -> Path | None:
    for directory in (ROOT / "data" / "seed", ROOT):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def seed_from_json(force: bool = False) -> list[str]:
    """Імпортує старі schedules*.json, якщо для джерела ще немає знімків."""
    init_db()
    imported: list[str] = []
    for source, day, filename in SEED_MAP:
        if not force and latest_snapshot(source, day) is not None:
            continue
        path = _seed_path(filename)
        if path is None:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        save_snapshot(source, day, payload,
                      created_at=payload.get("generated_at"))
        imported.append(f"{source}/{day}")
    return imported
