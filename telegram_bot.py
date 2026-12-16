#!/usr/bin/env python3
"""
SvitloDash Telegram Bot — написаний з нуля на стандартній бібліотеці Python.

Ідея (build-your-own-x): не використовуємо python-telegram-bot / aiogram.
Самі робимо HTTP-клієнт до Bot API, long-polling, чергу подій у SQLite,
розсилку, команди та inline-клавіатуру.

Події приходять локальним webhook-ом: POST /api/telegram/notify
(або напряму через Store.enqueue_event()), і бот розсилає їх підписникам.

Конфіг: ~/Library/Application Support/BezSvitla/telegram_config.json
{
  "bot_token": "123456:ABC...",
  "admin_ids": [123456789],
  "notify": {"schedule": true, "blackout": true, "queue": true, "system": true},
  "regions": []
}
Без bot_token бот не падає: він чекає, поки токен з'явиться у файлі.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import signal
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

APP_DIR = Path(os.environ.get(
    "SVITLO_DATA_DIR",
    str(Path.home() / "Library" / "Application Support" / "BezSvitla"),
))
CONFIG_PATH = APP_DIR / "telegram_config.json"
DB_PATH = APP_DIR / "telegram_bot.sqlite3"
LOG_PATH = APP_DIR / "telegram_bot.log"
DEFAULT_API = "http://127.0.0.1:5678"
BOT_API = "https://api.telegram.org/bot"

MAX_TEXT = 3900
POLL_TIMEOUT = 5  # короткий long-polling: події з додатка доходять за ~5 с
EVENT_SLEEP = 1.0
CONFIG_RELOAD_SLEEP = 15.0

COMMANDS = [
    ("start", "Підписатися на оновлення"),
    ("help", "Довідка"),
    ("status", "Стан бота й додатка"),
    ("queues", "Графіки й зміни по областях"),
    ("graph", "Графіки по областях (як /queues)"),
    ("myregion", "Моя область для сповіщень"),
    ("subscribe", "Увімкнути розсилку"),
    ("unsubscribe", "Вимкнути розсилку"),
    ("mute", "Тимчасово без звуку"),
    ("unmute", "Знову отримувати"),
    ("ping", "Перевірка зв'язку"),
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def human_time(value: Any) -> str:
    """ISO-мітку часу показуємо як «24.11.2026 13:16» за Києвом."""
    if not value:
        return "—"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return str(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        dt = dt.astimezone(ZoneInfo("Europe/Kyiv"))
    except Exception:  # noqa: BLE001 — старі Python без tzdata
        dt = dt.astimezone(timezone(timedelta(hours=2)))
    return dt.strftime("%d.%m.%Y %H:%M")


def log(message: str) -> None:
    line = f"[{now_iso()}] {message}"
    print(line, flush=True)
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=False)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

@dataclass
class Config:
    bot_token: str = ""
    admin_ids: List[int] = field(default_factory=list)
    notify: Dict[str, bool] = field(default_factory=lambda: {
        "schedule": True,
        "blackout": True,
        "queue": True,
        "system": True,
    })
    regions: List[str] = field(default_factory=list)
    _mtime: float = 0.0

    @property
    def valid(self) -> bool:
        return bool(self.bot_token and ":" in self.bot_token)

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "Config":
        cfg = cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            cls.ensure_template(path)
            return cfg
        except (OSError, ValueError) as exc:
            log(f"Не вдалося прочитати telegram_config.json: {exc}")
            return cfg

        cfg.bot_token = str(raw.get("bot_token") or "").strip()
        cfg.admin_ids = [int(x) for x in (raw.get("admin_ids") or []) if str(x).isdigit()]
        notify = raw.get("notify") or {}
        if isinstance(notify, dict):
            for key in cfg.notify:
                cfg.notify[key] = bool(notify.get(key, cfg.notify[key]))
        cfg.regions = [str(x) for x in (raw.get("regions") or [])]
        try:
            cfg._mtime = path.stat().st_mtime
        except OSError:
            cfg._mtime = 0.0
        return cfg

    @staticmethod
    def ensure_template(path: Path) -> None:
        if path.exists():
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            template = {
                "bot_token": "",
                "admin_ids": [],
                "notify": {"schedule": True, "blackout": True, "queue": True, "system": True},
                "regions": [],
                "_comment": "Отримайте токен у @BotFather; chat_id бот запам'ятає сам після /start.",
            }
            path.write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
            os.chmod(path, 0o600)
            log(f"Створено шаблон конфігу: {path}")
        except OSError as exc:
            log(f"Не вдалося створити конфіг: {exc}")

    def changed(self, path: Path = CONFIG_PATH) -> bool:
        try:
            return path.stat().st_mtime != self._mtime
        except OSError:
            return False


# ---------------------------------------------------------------------------
# Store (SQLite black-box)
# ---------------------------------------------------------------------------

class Store:
    def __init__(self, path: Path = DB_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), timeout=10, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=10000")
        self.lock = threading.RLock()
        self._migrate()

    def _migrate(self) -> None:
        with self.lock, self.conn:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS subscribers (
                    chat_id INTEGER PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    subscribed_at TEXT NOT NULL,
                    muted INTEGER NOT NULL DEFAULT 0,
                    region TEXT
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    title TEXT,
                    text TEXT NOT NULL,
                    region TEXT,
                    url TEXT,
                    priority TEXT NOT NULL DEFAULT 'normal',
                    dedupe_key TEXT UNIQUE,
                    created_at TEXT NOT NULL,
                    processed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_events_pending
                    ON events(processed_at, id);
                CREATE TABLE IF NOT EXISTS bot_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    error TEXT,
                    sent_at TEXT NOT NULL
                );
                """
            )

    def get_state(self, key: str, default: str = "") -> str:
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM bot_state WHERE key=?", (key,)
            ).fetchone()
        return row["value"] if row else default

    def set_state(self, key: str, value: str) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT INTO bot_state(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def add_subscriber(self, chat_id: int, username: str = "", first_name: str = "") -> bool:
        with self.lock, self.conn:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO subscribers"
                "(chat_id,username,first_name,subscribed_at,muted,region) "
                "VALUES(?,?,?,?,0,NULL)",
                (chat_id, username or "", first_name or "", now_iso()),
            )
            if cur.rowcount:
                self.conn.execute(
                    "UPDATE subscribers SET username=?, first_name=? WHERE chat_id=?",
                    (username or "", first_name or "", chat_id),
                )
            return bool(cur.rowcount)

    def remove_subscriber(self, chat_id: int) -> bool:
        with self.lock, self.conn:
            cur = self.conn.execute("DELETE FROM subscribers WHERE chat_id=?", (chat_id,))
            return bool(cur.rowcount)

    def set_muted(self, chat_id: int, muted: bool) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "UPDATE subscribers SET muted=? WHERE chat_id=?",
                (1 if muted else 0, chat_id),
            )

    def set_region(self, chat_id: int, region: Optional[str]) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "UPDATE subscribers SET region=? WHERE chat_id=?", (region, chat_id)
            )

    def subscriber(self, chat_id: int) -> Optional[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM subscribers WHERE chat_id=?", (chat_id,)
            ).fetchone()

    def subscribers(self) -> List[sqlite3.Row]:
        with self.lock:
            return self.conn.execute("SELECT * FROM subscribers ORDER BY chat_id").fetchall()

    def enqueue_event(self, payload: Dict[str, Any]) -> Tuple[bool, int]:
        kind = str(payload.get("kind") or "system")
        text = str(payload.get("text") or payload.get("message") or "").strip()
        if not text:
            return False, 0
        title = str(payload.get("title") or "").strip()
        region = str(payload.get("region") or "").strip() or None
        url = str(payload.get("url") or "").strip() or None
        priority = str(payload.get("priority") or "normal")
        dedupe = str(payload.get("dedupe_key") or "").strip() or None
        if not dedupe:
            raw = f"{kind}|{title}|{text}|{region}".encode("utf-8")
            dedupe = hashlib.sha256(raw).hexdigest()[:24]
        try:
            with self.lock, self.conn:
                cur = self.conn.execute(
                    "INSERT OR IGNORE INTO events"
                    "(kind,title,text,region,url,priority,dedupe_key,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (kind, title, text, region, url, priority, dedupe, now_iso()),
                )
                return bool(cur.rowcount), int(cur.lastrowid or 0)
        except sqlite3.Error as exc:
            log(f"SQLite enqueue: {exc}")
            return False, 0

    def pending_events(self, limit: int = 30) -> List[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM events WHERE processed_at IS NULL ORDER BY id LIMIT ?",
                (limit,),
            ).fetchall()

    def mark_processed(self, event_id: int) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "UPDATE events SET processed_at=? WHERE id=?", (now_iso(), event_id)
            )

    def log_delivery(self, event_id: int, chat_id: int, status: str, error: str = "") -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT INTO deliveries(event_id,chat_id,status,error,sent_at) "
                "VALUES(?,?,?,?,?)",
                (event_id, chat_id, status, error[:300], now_iso()),
            )

    def last_events(self, limit: int = 5) -> List[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()

    def close(self) -> None:
        with self.lock:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass

    def stats(self) -> Dict[str, int]:
        with self.lock:
            return {
                "subscribers": int(self.conn.execute(
                    "SELECT COUNT(*) AS n FROM subscribers WHERE muted=0"
                ).fetchone()["n"]),
                "muted": int(self.conn.execute(
                    "SELECT COUNT(*) AS n FROM subscribers WHERE muted=1"
                ).fetchone()["n"]),
                "pending": int(self.conn.execute(
                    "SELECT COUNT(*) AS n FROM events WHERE processed_at IS NULL"
                ).fetchone()["n"]),
                "delivered": int(self.conn.execute(
                    "SELECT COUNT(*) AS n FROM deliveries WHERE status='ok'"
                ).fetchone()["n"]),
                "failed": int(self.conn.execute(
                    "SELECT COUNT(*) AS n FROM deliveries WHERE status!='ok'"
                ).fetchone()["n"]),
            }


# ---------------------------------------------------------------------------
# Telegram Bot API client — handwriting the wire protocol
# ---------------------------------------------------------------------------

class TelegramError(RuntimeError):
    def __init__(self, description: str, code: int = 0, retry_after: int = 0):
        super().__init__(description)
        self.description = description
        self.code = code
        self.retry_after = retry_after


class Telegram:
    def __init__(self, token: str) -> None:
        self.token = token
        self.base = f"{BOT_API}{token}/"

    def call(self, method: str, params: Optional[Dict[str, Any]] = None,
             timeout: int = 20) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        data = json.dumps(params, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base + method,
            data=data,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                body = json.loads(raw)
            except ValueError:
                raise TelegramError(raw or str(exc), exc.code) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TelegramError(str(exc)) from exc

        if not body.get("ok"):
            params_err = body.get("parameters") or {}
            raise TelegramError(
                str(body.get("description") or "Telegram API error"),
                int(body.get("error_code") or 0),
                int(params_err.get("retry_after") or 0),
            )
        return body.get("result")

    def get_me(self) -> Dict[str, Any]:
        return self.call("getMe") or {}

    def get_updates(self, offset: int, timeout: int = POLL_TIMEOUT) -> List[Dict[str, Any]]:
        return self.call("getUpdates", {
            "offset": offset,
            "timeout": timeout,
            "allowed_updates": ["message", "callback_query"],
        }, timeout=timeout + 10) or []

    def send_message(self, chat_id: Any, text: str,
                     reply_markup: Optional[Dict[str, Any]] = None,
                     parse_mode: str = "HTML") -> Dict[str, Any]:
        chunks = list(self._chunks(text))
        for index, chunk in enumerate(chunks):
            # Клавіатура — лише на останній частині, щоб не дублювати кнопки.
            markup = reply_markup if index == len(chunks) - 1 else None
            result = self.call("sendMessage", {
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": parse_mode,
                "disable_web_page_preview": True,
                "reply_markup": json.dumps(markup, ensure_ascii=False) if markup else None,
            })
        return result or {}

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})

    def edit_message(self, chat_id: int, message_id: int, text: str,
                     reply_markup: Optional[Dict[str, Any]] = None) -> None:
        """Редагуємо повідомлення зі списком областей замість нового повідомлення."""
        chunk = next(self._chunks(text), "")
        self.call("editMessageText", {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": (json.dumps(reply_markup, ensure_ascii=False)
                             if reply_markup else None),
        })

    def set_commands(self) -> None:
        self.call("setMyCommands", {
            "commands": [{"command": c, "description": d} for c, d in COMMANDS]
        })

    @staticmethod
    def _chunks(text: str) -> Iterable[str]:
        text = text[:MAX_TEXT]
        while text:
            if len(text) <= MAX_TEXT:
                yield text
                return
            cut = text.rfind("\n", 0, MAX_TEXT)
            cut = cut if cut > MAX_TEXT // 2 else MAX_TEXT
            yield text[:cut]
            text = text[cut:].lstrip("\n")


# ---------------------------------------------------------------------------
# Keyboards and message formatting
# ---------------------------------------------------------------------------

def main_keyboard(subscribed: bool, muted: bool) -> Dict[str, Any]:
    rows = [
        [
            {"text": "📊 Статус", "callback_data": "status"},
            {"text": "🔔 Черги", "callback_data": "queues"},
        ],
        [
            {"text": "📍 Моя область", "callback_data": "myregion"},
            {"text": "ℹ️ Довідка", "callback_data": "help"},
        ],
        [
            {"text": "🔕 Без звуку" if not muted else "🔔 Увімкнути звук",
             "callback_data": "mute" if not muted else "unmute"},
            {"text": "Відписатися" if subscribed else "Підписатися",
             "callback_data": "unsub" if subscribed else "sub"},
        ],
    ]
    return {"inline_keyboard": rows}


def format_event(row: sqlite3.Row) -> str:
    icons = {
        "schedule": "🗓", "blackout": "⚡", "queue": "🔔", "system": "🛠",
    }
    icon = icons.get(row["kind"], "📣")
    title = esc(row["title"] or icons.get(row["kind"], "SvitloDash"))
    region = f"\n📍 <b>{esc(row['region'])}</b>" if row["region"] else ""
    priority = "\n🔥 <b>ТЕРМІНОВО</b>" if row["priority"] == "high" else ""
    text = str(row["text"] or "")
    stamp = esc(human_time(row["created_at"]))
    # Графіки вже мають власний заголовок «🏘 Область» — не дублюємо його
    # і не додаємо посилання «Відкрити →».
    if row["kind"] in ("schedule", "blackout") and text.lstrip().startswith("🏘"):
        return (
            f"{esc(text)}\n\n"
            f"<i>SvitloDash · {stamp}</i>"
        )
    return (
        f"{icon} <b>{title}</b>{priority}{region}\n\n"
        f"{esc(text)}\n\n"
        f"<i>SvitloDash · {stamp}</i>"
    )


def region_matches(event_region: Optional[str], wanted: Optional[str]) -> bool:
    """Порівнюємо область події з налаштуванням (назва або slug)."""
    if not event_region or not wanted:
        return True
    actual = str(event_region).upper().strip()
    expected = str(wanted).upper().strip()
    if actual == expected:
        return True
    # Короткі назви на кшталт «Київ» не повинні ловити «Київська область».
    if min(len(actual), len(expected)) < 6:
        return False
    return actual in expected or expected in actual


def region_button_label(name: str, slug: str = "") -> str:
    """Короткі підписи, щоб ДТЕК і ЦЕК не обрізались однаково."""
    if slug == "dnipropetrovska-oblast-dtek":
        return "Дніпро · ДТЕК"
    if slug == "dnipropetrovska-oblast-cek":
        return "Дніпро · ЦЕК"
    return name[:28]


REGION_PAGE_SIZE = 8


def queues_keyboard(regions: List[Dict[str, Any]], page: int = 0) -> Dict[str, Any]:
    """Інтерактивний вибір області: по 8 кнопок на сторінку + навігація."""
    pages = max(1, (len(regions) + REGION_PAGE_SIZE - 1) // REGION_PAGE_SIZE)
    page %= pages
    chunk = regions[page * REGION_PAGE_SIZE:(page + 1) * REGION_PAGE_SIZE]
    rows: List[List[Dict[str, str]]] = []
    for i in range(0, len(chunk), 2):
        row = []
        for region in chunk[i:i + 2]:
            slug = str(region.get("slug") or "")
            name = str(region.get("name") or slug or "?")
            row.append({
                "text": region_button_label(name, slug),
                "callback_data": f"r:{slug}"[:60],
            })
        rows.append(row)
    nav: List[Dict[str, str]] = []
    if pages > 1:
        nav.extend([
            {"text": "◀", "callback_data": f"qp:{(page - 1) % pages}"},
            {"text": f"{page + 1}/{pages}", "callback_data": "qnoop"},
            {"text": "▶", "callback_data": f"qp:{(page + 1) % pages}"},
        ])
    nav.append({"text": "Оновити", "callback_data": "qrefresh"})
    rows.append(nav)
    return {"inline_keyboard": rows}


REGION_PICKER_PAGE_SIZE = 8


def region_picker_keyboard(regions: List[Dict[str, Any]],
                           current: Optional[str] = None,
                           page: int = 0) -> Dict[str, Any]:
    """Вибір персональної області: 8 на сторінку + навігація + скидання."""
    all_regions = [r for r in regions if r.get("slug")]
    pages = max(1, (len(all_regions) + REGION_PICKER_PAGE_SIZE - 1)
                // REGION_PICKER_PAGE_SIZE)
    page %= pages
    chunk = all_regions[page * REGION_PICKER_PAGE_SIZE:
                        (page + 1) * REGION_PICKER_PAGE_SIZE]
    rows: List[List[Dict[str, str]]] = []
    for i in range(0, len(chunk), 2):
        row = []
        for region in chunk[i:i + 2]:
            name = str(region.get("name") or region.get("slug") or "?")
            slug = str(region["slug"])
            mark = "✅ " if current and current.upper() == name.upper() else ""
            row.append({
                "text": f"{mark}{region_button_label(name, slug)}"[:28],
                "callback_data": f"setregion:{slug}"[:60],
            })
        rows.append(row)
    nav: List[Dict[str, str]] = []
    if pages > 1:
        nav.extend([
            {"text": "◀", "callback_data": f"rp:{(page - 1) % pages}"},
            {"text": f"{page + 1}/{pages}", "callback_data": "rpnoop"},
            {"text": "▶", "callback_data": f"rp:{(page + 1) % pages}"},
        ])
    nav.append({"text": "🌐 Усі області", "callback_data": "setregion:none"})
    rows.append(nav)
    return {"inline_keyboard": rows}


def queues_list_text(data: Dict[str, Any], page: int = 0) -> str:
    regions = data.get("regions") or []
    published = [r for r in regions if r.get("published")]
    pages = max(1, (len(published) + REGION_PAGE_SIZE - 1) // REGION_PAGE_SIZE)
    page %= pages
    generated = esc(human_time(data.get("generated_at")))
    return (
        "<b>Черги Telegram</b>\n"
        f"Опубліковано: {len(published)} з {len(regions)} · "
        f"всього черг: {data.get('total_queues', '?')}\n"
        f"Оновлено: {generated}\n"
        f"Сторінка {page + 1} з {pages}\n\n"
        "Оберіть область — покажу зміни графіка ⚡"
    )


def format_region_detail(region: Dict[str, Any], mode: str = "changes") -> str:
    """Зміни «Було/Стало» або компактний графік тільки з часом відключень."""
    name = esc(region.get("name") or region.get("slug") or "?")
    header = f"🏘 <b>{name}</b>"

    changes = region.get("changes") or []
    if mode == "changes" and changes:
        return header + "\n\n" + "\n\n".join(changes)

    lines = [header]
    date = str(region.get("date") or "")
    parts = date.split("-")
    pretty_date = ".".join(reversed(parts)) if len(parts) == 3 else date
    if pretty_date:
        status = "✅ опубліковано" if region.get("published") else "⏳ ще не опубліковано"
        lines.append(f"📅 {esc(pretty_date)} · {status}")

    queues = region.get("queues") or []
    if not queues:
        lines.append("Черг поки немає.")
    # У повному графіку показуємо тільки черги й час відключень, без ⚡-блоків.
    for queue in queues:
        if not isinstance(queue, dict):
            continue
        outages = []
        for slot in (queue.get("slots") or []):
            if not isinstance(slot, dict) or slot.get("power"):
                continue
            time_text = str(slot.get("time") or "")
            frm = slot.get("from") or (time_text.split("–")[0].strip() if time_text else "") or "?"
            to = slot.get("to") or (time_text.split("–")[-1].strip() if time_text else "") or "?"
            outages.append(f"🕒 {esc(frm)}-{esc(to)}")
        number = str(queue.get("queue") or "?")
        lines.append(
            f"<b>Черга {esc(number)}:</b> "
            + (", ".join(outages) if outages else "без відключень")
        )
    return "\n\n".join(lines)


# ---------------------------------------------------------------------------
# The bot itself
# ---------------------------------------------------------------------------

class SvitloBot:
    def __init__(self, data_dir: Path, api_url: str) -> None:
        self.data_dir = data_dir
        self.api_url = api_url.rstrip("/")
        self.config = Config.load(data_dir / "telegram_config.json")
        self.store = Store(data_dir / "telegram_bot.sqlite3")
        self.stop_event = threading.Event()
        self.telegram: Optional[Telegram] = None
        self.bot_username = ""
        self._refresh_client()

    def _refresh_client(self) -> bool:
        if not self.config.valid:
            self.telegram = None
            return False
        self.telegram = Telegram(self.config.bot_token)
        return True

    def reload_config_if_needed(self) -> None:
        path = self.data_dir / "telegram_config.json"
        if not self.config.changed(path):
            return
        old_token = self.config.bot_token
        self.config = Config.load(path)
        if old_token != self.config.bot_token:
            log("Токен Telegram оновлено з конфігу.")
            self._refresh_client()
            if self.telegram:
                self._bootstrap()

    def _bootstrap(self) -> None:
        if not self.telegram:
            return
        try:
            me = self.telegram.get_me()
            self.bot_username = me.get("username", "")
            self.telegram.set_commands()
            log(f"Бот підключено: @{self.bot_username or '?'} ({me.get('id', '?')})")
        except TelegramError as exc:
            log(f"Не вдалося підключитися до Telegram: {exc.description}")

    def run(self) -> None:
        log(f"Старт Telegram-бота. Дані: {self.data_dir}")
        log("Щоб активувати: заповніть bot_token у telegram_config.json і надішліть боту /start.")
        # При старті з уже валідним токеном теж реєструємо команди й логімо ім'я.
        if self.telegram:
            self._bootstrap()
        while not self.stop_event.is_set():
            self.reload_config_if_needed()
            if self.telegram:
                # Спочатку розсилаємо вже накопичені події, потім чекаємо
                # нові команди — так webhook-повідомлення не губиться за
                # довгим getUpdates.
                self._process_events()
                self._poll_updates()
                self._process_events()
            self.stop_event.wait(EVENT_SLEEP)
        log("Telegram-бот зупинено.")

    def stop(self, *_: Any) -> None:
        self.stop_event.set()

    # ---- updates -----------------------------------------------------------

    def _poll_updates(self) -> None:
        assert self.telegram is not None
        offset = int(self.store.get_state("update_offset", "0") or 0)
        try:
            updates = self.telegram.get_updates(offset)
        except TelegramError as exc:
            if exc.retry_after:
                log(f"Telegram rate limit: {exc.retry_after}s")
                self.stop_event.wait(min(exc.retry_after, 30))
            else:
                log(f"getUpdates: {exc.description}")
            return

        for update in updates:
            uid = int(update.get("update_id", 0))
            if uid >= offset:
                offset = uid + 1
            try:
                if "message" in update:
                    self._handle_message(update["message"])
                elif "callback_query" in update:
                    self._handle_callback(update["callback_query"])
            except Exception as exc:  # never kill the loop on one bad update
                log(f"Помилка обробки update {uid}: {exc}")
        if offset:
            self.store.set_state("update_offset", str(offset))

    def _chat_id(self, obj: Dict[str, Any]) -> Optional[int]:
        # У callback_query chat лежить всередині message, а не зверху.
        chat = (obj.get("chat")
                or (obj.get("message") or {}).get("chat")
                or {})
        try:
            return int(chat.get("id"))
        except (TypeError, ValueError):
            return None

    def _handle_message(self, message: Dict[str, Any]) -> None:
        assert self.telegram is not None
        chat_id = self._chat_id(message)
        if chat_id is None:
            return
        user = message.get("from") or {}
        username = str(user.get("username") or "")
        first_name = str(user.get("first_name") or "")
        text = str(message.get("text") or "").strip()
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""

        if command in ("/start", "/subscribe", "/sub"):
            self.store.add_subscriber(chat_id, username, first_name)
            self.store.set_muted(chat_id, False)
            self.telegram.send_message(
                chat_id,
                "👋 <b>SvitloDash</b> підключено!\n\n"
                "Приходитимуть оновлення графіків, відключень і черг.\n"
                "Команди: /help · /status · /queues · /myregion",
                main_keyboard(True, False),
            )
            return

        if command in ("/unsubscribe", "/unsub", "/stop"):
            self.store.remove_subscriber(chat_id)
            self.telegram.send_message(chat_id, "Ви відписалися. Повернутися: /start")
            return

        sub = self.store.subscriber(chat_id)
        if command in ("/mute", "/unmute"):
            muted = command == "/mute"
            if sub:
                self.store.set_muted(chat_id, muted)
            self.telegram.send_message(
                chat_id,
                "🔕 Розсилку тимчасово вимкнено." if muted else "🔔 Розсилку увімкнено.",
                main_keyboard(bool(sub), muted),
            )
            return

        if command in ("/help", "/?"):
            self._send_help(chat_id)
            return
        if command == "/status":
            self._send_status(chat_id)
            return
        if command == "/latest":
            self._send_latest(chat_id)
            return
        if command in ("/queues", "/graph"):
            self._send_queues(chat_id)
            return
        if command in ("/region", "/myregion"):
            self._send_region_picker(chat_id)
            return
        if command == "/ping":
            self.telegram.send_message(chat_id, "🏓 pong")
            return

        # Admin-only: ручна відправка тестової події.
        if command == "/test" and chat_id in self.config.admin_ids:
            self.store.enqueue_event({
                "kind": "system", "title": "Тест розсилки",
                "text": "Якщо ви бачите це — webhook і розсилка працюють.",
                "priority": "normal",
            })
            self.telegram.send_message(chat_id, "✅ Тестову подію додано в чергу.")
            return

        if text and not command:
            self.telegram.send_message(
                chat_id,
                "Не розумію повідомлення. Напишіть /help, щоб побачити команди.",
                main_keyboard(bool(sub), bool(sub and sub["muted"])),
            )

    def _handle_callback(self, query: Dict[str, Any]) -> None:
        assert self.telegram is not None
        callback_id = str(query.get("id") or "")
        chat_id = self._chat_id(query)
        data = str(query.get("data") or "")
        try:
            message_id = int((query.get("message") or {}).get("message_id") or 0)
        except (TypeError, ValueError):
            message_id = 0
        log(f"callback від {chat_id}: {data}")
        if chat_id is None:
            try:
                self.telegram.answer_callback(callback_id, "Не вдалося визначити чат")
            except TelegramError:
                pass
            return

        try:
            if data == "sub":
                user = query.get("from") or {}
                self.store.add_subscriber(chat_id, str(user.get("username") or ""),
                                          str(user.get("first_name") or ""))
                self.store.set_muted(chat_id, False)
                answer, action = "Ви підписані ✅", "sub"
            elif data == "unsub":
                self.store.remove_subscriber(chat_id)
                answer, action = "Ви відписані", "unsub"
            elif data in ("mute", "unmute"):
                muted = data == "mute"
                if self.store.subscriber(chat_id):
                    self.store.set_muted(chat_id, muted)
                answer = "🔕 Без звуку" if muted else "🔔 Звук увімкнено"
                action = data
            elif data in ("status", "latest", "queues", "help", "qlist",
                          "myregion"):
                answer = ""
                action = data
            elif data.startswith("setregion:"):
                answer = ""
                action = "setregion"
            elif data == "qrefresh":
                answer = "Оновлено"
                action = data
            elif data.startswith("qp:"):
                answer = ""
                action = "qpage"
            elif data.startswith("rp:"):
                answer = ""
                action = "rpage"
            elif data == "rpnoop":
                self.telegram.answer_callback(callback_id)
                return
            elif data.startswith("rfull:") or data.startswith("rchanges:"):
                answer = ""
                action = "region_mode"
            elif data.startswith("rr:"):
                answer = "Оновлено з додатка"
                action = "region_refresh"
            elif data.startswith("r:"):
                answer = ""
                action = "region"
            elif data == "qnoop":
                # Кнопка з номером сторінки — нічого не робимо.
                self.telegram.answer_callback(callback_id)
                return
            else:
                answer, action = "Невідома дія", "unknown"

            self.telegram.answer_callback(callback_id, answer)
            if action == "status":
                self._send_status(chat_id)
            elif action == "latest":
                self._send_latest(chat_id)
            elif action == "queues":
                self._send_queues(chat_id, message_id, 0, bool(message_id))
            elif action == "qrefresh":
                self._send_queues(chat_id, message_id, 0, bool(message_id), fresh=True)
            elif action == "qlist":
                self._send_queues(chat_id, message_id, 0, bool(message_id))
            elif action == "qpage":
                page = 0
                try:
                    page = int(data.split(":", 1)[1])
                except (IndexError, ValueError):
                    pass
                self._send_queues(chat_id, message_id, page, bool(message_id))
            elif action == "region":
                parts = data.split(":")
                slug = parts[1] if len(parts) > 1 else ""
                mode = parts[2] if len(parts) > 2 and parts[2] in ("full", "changes") else "changes"
                # Вибір області бере знімок із БД одразу — без повільного скрейпу.
                self._send_region_detail(chat_id, slug, mode, fresh=False)
            elif action == "region_refresh":
                parts = data.split(":")
                slug = parts[1] if len(parts) > 1 else ""
                mode = parts[2] if len(parts) > 2 and parts[2] in ("full", "changes") else "changes"
                self._send_region_detail(chat_id, slug, mode, fresh=True)
            elif action == "region_mode":
                mode = "full" if data.startswith("rfull:") else "changes"
                slug = data.split(":", 1)[1] if ":" in data else ""
                self._send_region_detail(chat_id, slug, mode)
            elif action == "myregion":
                self._send_region_picker(chat_id, message_id, bool(message_id))
            elif action == "rpage":
                page = 0
                try:
                    page = int(data.split(":", 1)[1])
                except (IndexError, ValueError):
                    pass
                self._send_region_picker(chat_id, message_id, True, page)
            elif action == "setregion":
                slug = data.split(":", 1)[1] if ":" in data else "none"
                self._set_region(chat_id, slug, message_id)
            elif action == "help":
                self._send_help(chat_id)
            elif action in ("sub", "unsub", "mute", "unmute"):
                sub = self.store.subscriber(chat_id)
                self.telegram.send_message(
                    chat_id,
                    f"{answer or 'Готово'}\n\nНалаштування оновлено.",
                    main_keyboard(bool(sub), bool(sub and sub["muted"])),
                )
        except TelegramError as exc:
            log(f"callback: {exc.description}")

    # ---- commands ----------------------------------------------------------

    def _send_help(self, chat_id: int) -> None:
        assert self.telegram is not None
        lines = ["<b>SvitloDash — довідка</b>\n"]
        for command, description in COMMANDS:
            lines.append(f"/{command} — {esc(description)}")
        lines.append("\nПодії приходять автоматично з локального додатка.")
        self.telegram.send_message(chat_id, "\n".join(lines), main_keyboard(True, False))

    def _local_json(self, path: str, timeout: int = 4) -> Optional[Any]:
        try:
            with urllib.request.urlopen(self.api_url + path, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (OSError, ValueError) as exc:
            log(f"Локальний API {path}: {exc}")
            return None

    def _send_status(self, chat_id: int) -> None:
        assert self.telegram is not None
        health = self._local_json("/api/health") or {}
        core = esc(human_time(health.get("core")))
        tomorrow = esc(human_time(health.get("tomorrow")))
        text = (
            "<b>Стан SvitloDash</b>\n"
            f"Додаток: {'🟢 онлайн' if health else '🔴 недоступний'}\n"
            f"Сьогодні: {core}\nЗавтра: {tomorrow}"
        )
        self.telegram.send_message(chat_id, text)

    def _send_latest(self, chat_id: int) -> None:
        assert self.telegram is not None
        rows = self.store.last_events(50)
        # Тестові події діагностики в історію не показуємо.
        test_words = ("тест", "перевірк", "швидкість доставки", "webhook")
        rows = [r for r in rows if not (
            r["kind"] == "system"
            and any(word in str(r["title"] or "").lower() for word in test_words)
        )]
        rows = rows[:5]
        if not rows:
            self.telegram.send_message(chat_id, "Подій поки немає.")
            return
        text = "<b>Останні оновлення</b>\n\n" + "\n\n".join(format_event(r) for r in rows)
        self.telegram.send_message(chat_id, text)

    def _send_queues(self, chat_id: int, message_id: int = 0,
                     page: int = 0, edit: bool = False,
                     fresh: bool = False) -> None:
        assert self.telegram is not None
        path = "/api/queues?refresh=1" if fresh else "/api/queues"
        data = self._local_json(path, timeout=40 if fresh else 4)
        if not data:
            self.telegram.send_message(
                chat_id,
                "Не вдалося отримати черги з додатка. Перевірте, чи він запущений.",
            )
            return
        published = [r for r in (data.get("regions") or []) if r.get("published")]
        text = queues_list_text(data, page)
        markup = queues_keyboard(published, page)
        if edit and message_id:
            self.telegram.edit_message(chat_id, message_id, text, markup)
        else:
            self.telegram.send_message(chat_id, text, markup)

    def _send_region_detail(self, chat_id: int, slug: str, mode: str = "changes",
                            fresh: bool = False) -> None:
        """Зміни або повний графік області. fresh — оновити з сервера додатка."""
        assert self.telegram is not None
        path = "/api/queues?refresh=1" if fresh else "/api/queues"
        data = self._local_json(path, timeout=40 if fresh else 4) or {}
        region = next((r for r in (data.get("regions") or [])
                       if str(r.get("slug") or "") == slug), None)
        if not region:
            self.telegram.send_message(chat_id, "Область не знайдена. Спробуйте /queues")
            return
        has_changes = bool(region.get("changes"))
        toggle = (
            {"text": "📄 Весь графік", "callback_data": f"rfull:{slug}"[:60]}
            if mode == "changes" else
            {"text": "⚡ Зміни", "callback_data": f"rchanges:{slug}"[:60]}
        ) if has_changes else None
        row = [{"text": "◀ До списку", "callback_data": "qlist"}]
        if toggle:
            row.append(toggle)
        row.append({"text": "Оновити", "callback_data": f"rr:{slug}:{mode}"[:60]})
        markup = {"inline_keyboard": [row]}
        self.telegram.send_message(
            chat_id, format_region_detail(region, mode), markup)

    def _send_region_picker(self, chat_id: int, message_id: int = 0,
                            edit: bool = False, page: int = 0) -> None:
        """Inline-вибір області, зміни якої приходитимуть у приватні повідомлення."""
        assert self.telegram is not None
        data = self._local_json("/api/queues") or {}
        regions = [r for r in (data.get("regions") or []) if r.get("slug")]
        sub = self.store.subscriber(chat_id)
        current = str((sub["region"] if sub else None) or "")
        text = (
            "<b>Моя область</b>\n\n"
            + (f"Зараз: <b>{esc(current)}</b>\n" if current else
               "Зараз: <b>усі області</b>\n")
            + "\nОберіть область зі списку — приходитимуть лише її "
              "⚡ зміни та 🗓 графіки на завтра."
        )
        markup = region_picker_keyboard(regions, current or None, page)
        if edit and message_id:
            self.telegram.edit_message(chat_id, message_id, text, markup)
        else:
            self.telegram.send_message(chat_id, text, markup)

    def _set_region(self, chat_id: int, slug: str, message_id: int = 0) -> None:
        assert self.telegram is not None
        name = None
        if slug and slug != "none":
            data = self._local_json("/api/queues") or {}
            region = next((r for r in (data.get("regions") or [])
                           if str(r.get("slug") or "") == slug), None)
            if not region:
                self.telegram.send_message(chat_id, "Область не знайдена.")
                return
            name = str(region.get("name") or slug)
        self.store.set_region(chat_id, name)
        sub = self.store.subscriber(chat_id)
        text = (
            f"✅ Область зафіксована: <b>{esc(name)}</b>\n\n"
            "Приходитимуть лише її ⚡ зміни та 🗓 графіки на завтра."
            if name else
            "🌐 Фільтр знято — приходять ⚡ зміни й 🗓 графіки на завтра по всіх областях."
        )
        markup = main_keyboard(bool(sub), bool(sub and sub["muted"]))
        markup["inline_keyboard"].insert(
            0, [{"text": "Змінити область", "callback_data": "myregion"}]
        )
        if message_id:
            self.telegram.edit_message(chat_id, message_id, text, markup)
        else:
            self.telegram.send_message(chat_id, text, markup)

    # ---- event distribution ------------------------------------------------

    def _process_events(self) -> None:
        assert self.telegram is not None
        for event in self.store.pending_events():
            kind = event["kind"]
            if not self.config.notify.get(kind, True):
                self.store.mark_processed(event["id"])
                continue
            audience = self.store.subscribers()
            text = format_event(event)
            delivered = 0
            for sub in audience:
                chat_id = int(sub["chat_id"])
                if sub["muted"]:
                    continue
                if self.config.regions and event["region"]:
                    if not any(region_matches(event["region"], r)
                               for r in self.config.regions):
                        continue
                if not region_matches(event["region"], sub["region"]):
                    continue
                try:
                    self.telegram.send_message(chat_id, text)
                    self.store.log_delivery(event["id"], chat_id, "ok")
                    delivered += 1
                except TelegramError as exc:
                    self.store.log_delivery(event["id"], chat_id, "error", exc.description)
                    if exc.code == 403:
                        self.store.remove_subscriber(chat_id)
                        log(f"Користувач {chat_id} заблокував бота — прибрано з підписників.")
                    elif exc.retry_after:
                        self.stop_event.wait(min(exc.retry_after, 30))
            self.store.mark_processed(event["id"])
            log(f"Подія #{event['id']} [{kind}] розіслана {delivered} підписникам.")


# ---------------------------------------------------------------------------
# Local webhook receiver (can be embedded into serve.py or run standalone)
# ---------------------------------------------------------------------------

def handle_webhook(payload: Dict[str, Any], data_dir: Path = APP_DIR) -> Dict[str, Any]:
    """Прийняти подію від додатка. Повертає {"queued": bool, "id": int}."""
    store = Store(data_dir / "telegram_bot.sqlite3")
    try:
        queued, event_id = store.enqueue_event(payload)
        return {"queued": queued, "id": event_id}
    finally:
        store.close()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="SvitloDash Telegram Bot (from scratch)")
    parser.add_argument("--data-dir", type=Path, default=APP_DIR)
    parser.add_argument("--api-url", default=os.environ.get("SVITLO_API_URL", DEFAULT_API))
    parser.add_argument("--webhook", action="store_true",
                        help="Одноразово додати подію з JSON на stdin (для тесту).")
    args = parser.parse_args(argv)

    global CONFIG_PATH, DB_PATH, LOG_PATH
    CONFIG_PATH = args.data_dir / "telegram_config.json"
    DB_PATH = args.data_dir / "telegram_bot.sqlite3"
    LOG_PATH = args.data_dir / "telegram_bot.log"

    if args.webhook:
        payload = json.loads(sys.stdin.read() or "{}")
        print(json.dumps(handle_webhook(payload, args.data_dir), ensure_ascii=False))
        return 0

    bot = SvitloBot(args.data_dir, args.api_url)
    signal.signal(signal.SIGINT, bot.stop)
    signal.signal(signal.SIGTERM, bot.stop)
    try:
        bot.run()
    except KeyboardInterrupt:
        bot.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
