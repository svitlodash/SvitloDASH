"""Спільний стан прочитаності між пристроями (Windows ↔ Mac по LAN).

Кожен застосунок працює зі своїм локальним сервером і своєю базою, тож
позначки «прочитано» в дашборді (журнал змін, переглянуті області
сьогодні/завтра) самі собою не розходяться по пристроях. Цей модуль —
маленьке спільне сховище цих позначок:

- локально: JSON у DATA_DIR/readstate.json (об'єднання, не заміна);
- між пристроями: один пристрій (зазвичай Windows) слухає LAN
  (SVITLO_HOST=0.0.0.0 у svitlo.local.env), інші ходять до нього як
  до peer (SVITLO_SYNC_PEER_URL=http://<ip>:<port>) з токеном
  SVITLO_SYNC_TOKEN. Без токена/peer усе лишається локальним.

Запис — монотонний: позначка лише додається (або оновлюється її ts),
reader-side злиття робить уже дашборд.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .config import DATA_DIR

STORE_PATH = DATA_DIR / "readstate.json"
KINDS = {"log", "viewed_today", "viewed_tomorrow", "history_cleared"}
RETENTION_SECONDS = 7 * 24 * 3600

_lock = threading.Lock()


def sync_token() -> str:
    return (os.getenv("SVITLO_SYNC_TOKEN") or "").strip()


def peer_url() -> str:
    return (os.getenv("SVITLO_SYNC_PEER_URL") or "").strip().rstrip("/")


def _load_unlocked() -> list[dict[str, Any]]:
    try:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
        marks = data.get("marks") if isinstance(data, dict) else data
        return marks if isinstance(marks, list) else []
    except (OSError, ValueError):
        return []


def _save_unlocked(marks: list[dict[str, Any]]) -> None:
    now = time.time()
    fresh = [m for m in marks if now - float(m.get("ts") or 0) < RETENTION_SECONDS]
    fresh.sort(key=lambda m: (m.get("kind", ""), m.get("key", ""), m.get("date", "")))
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"version": 1, "marks": fresh}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STORE_PATH)


def _sanitize(mark: Any) -> dict[str, Any] | None:
    if not isinstance(mark, dict):
        return None
    kind = str(mark.get("kind") or "")
    key = str(mark.get("key") or "")[:200]
    date = str(mark.get("date") or "")[:16]
    try:
        ts = float(mark.get("ts") or 0)
    except (TypeError, ValueError):
        return None
    if kind not in KINDS or not key or ts <= 0:
        return None
    return {"kind": kind, "key": key, "date": date, "ts": ts}


def load_marks() -> list[dict[str, Any]]:
    with _lock:
        return _load_unlocked()


def merge(marks: Any) -> list[dict[str, Any]]:
    """Об'єднує позначки в локальне сховище; повертає реально нові/оновлені."""
    incoming = [m for m in (_sanitize(x) for x in (marks or [])) if m]
    if not incoming:
        return []
    with _lock:
        store = {(m["kind"], m["key"], m["date"]): m for m in _load_unlocked()}
        changed: list[dict[str, Any]] = []
        for m in incoming:
            ident = (m["kind"], m["key"], m["date"])
            prev = store.get(ident)
            if prev is None or float(prev.get("ts") or 0) < m["ts"]:
                store[ident] = m
                changed.append(m)
        if changed:
            _save_unlocked(list(store.values()))
        return changed


def _request_json(method: str, url: str, body: Any = None) -> Any:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("X-Svitlo-Sync-Token", sync_token())
    req.add_header("Accept", "application/json")
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=6) as resp:
        return json.loads(resp.read().decode("utf-8"))


def push_peer() -> bool:
    """Надіслати наш повний стан піру (якщо налаштовано). Тихо без піру."""
    peer, token = peer_url(), sync_token()
    if not peer or not token:
        return False
    try:
        _request_json("POST", f"{peer}/api/readstate", {"marks": load_marks()})
        return True
    except Exception:  # noqa: BLE001 — peer недоступний: синхронізація потім
        return False


def pull_peer() -> list[dict[str, Any]]:
    """Забрати стан піра, злити локально і повернути об'єднання піру назад.

    Зворотний POST важливий для схеми «Windows — хаб без peer-адреси»:
    Mac опитує Windows, а свої позначки віддає в тому самому обміні.
    """
    peer, token = peer_url(), sync_token()
    if not peer or not token:
        return []
    try:
        remote = _request_json("GET", f"{peer}/api/readstate")
    except Exception:  # noqa: BLE001
        return []
    changed = merge(remote.get("marks") if isinstance(remote, dict) else [])
    try:
        _request_json("POST", f"{peer}/api/readstate", {"marks": load_marks()})
    except Exception:  # noqa: BLE001
        pass
    return changed
