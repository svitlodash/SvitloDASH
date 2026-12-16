"""Шина подій у реальному часі (Server-Sent Events).

Дашборд (і будь-який інший клієнт) підключається до `GET /api/events` і
отримує повідомлення одразу, коли вони стаються: зміна графіка, новий
графік на завтра, аварійне відключення, нагадування про чергу.

Подія живе у пам'яті (кільце останніх `BUFFER_SIZE` штук) — це швидкий
канал, а не журнал: повна історія лише в SQLite (`snapshots`, `outage_facts`).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

log = logging.getLogger("svitlo.events")

# Скільки останніх подій тримати в кільці (для /api/events/log та replay).
BUFFER_SIZE = int(__import__("os").getenv("SVITLO_EVENTS_BUFFER", "200"))
# Раз на стільки секунд надсилаємо порожній рядок, щоб з'єднання не
# закривав проксі/браузер і клієнт бачив, що потік живий.
HEARTBEAT_SECONDS = int(__import__("os").getenv("SVITLO_EVENTS_HEARTBEAT", "15"))
# Скільки секунд пам'ятати dedupe_key, щоб одна зміна не приходила двічі.
DEDUPE_TTL = 60 * 60 * 6

_buffer: deque[dict[str, Any]] = deque(maxlen=BUFFER_SIZE)
_subscribers: set[asyncio.Queue] = set()
_dedupe: dict[str, float] = {}
_seq = 0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _prune_dedupe() -> None:
    if len(_dedupe) < 512:
        return
    cutoff = time.monotonic() - DEDUPE_TTL
    for key in [k for k, ts in _dedupe.items() if ts < cutoff]:
        _dedupe.pop(key, None)


def publish(kind: str, title: str, text: str = "", *,
            region: str | None = None, url: str | None = None,
            priority: str = "normal", dedupe_key: str | None = None,
            data: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Публікує подію. Повертає None, якщо така вже була (dedupe)."""
    global _seq

    if dedupe_key:
        now = time.monotonic()
        if now - _dedupe.get(dedupe_key, -1e9) < DEDUPE_TTL:
            return None
        _dedupe[dedupe_key] = now
        _prune_dedupe()

    _seq += 1
    event: dict[str, Any] = {
        "id": _seq,
        "kind": kind,
        "title": title,
        "text": text,
        "priority": priority,
        "at": _now_iso(),
    }
    if region:
        event["region"] = region
    if url:
        event["url"] = url
    if data:
        event["data"] = data

    _buffer.append(event)

    for queue in list(_subscribers):
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:  # клієнт відстає — пропускаємо, не блокуємо
            pass
    return event


def recent(limit: int = 50) -> list[dict[str, Any]]:
    """Останні події, новіші першими."""
    items = list(_buffer)
    items.reverse()
    return items[: max(1, min(limit, BUFFER_SIZE))]


def _sse(payload: dict[str, Any], event: str | None = None) -> str:
    head = f"event: {event}\n" if event else ""
    return f"{head}data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def sse_response():
    """StreamingResponse з потоком подій для одного клієнта."""
    from fastapi.responses import StreamingResponse

    queue: asyncio.Queue = asyncio.Queue(maxsize=200)
    _subscribers.add(queue)

    async def generate():
        try:
            yield _sse({
                "kind": "hello",
                "at": _now_iso(),
                "heartbeat": HEARTBEAT_SECONDS,
                "buffer": len(_buffer),
            })
            while True:
                try:
                    event = await asyncio.wait_for(
                        queue.get(), timeout=HEARTBEAT_SECONDS)
                except asyncio.TimeoutError:
                    # Коментарі SSE нічого не роблять у клієнта, але
                    # тримають з'єднання відкритим у проксі.
                    yield ": ping\n\n"
                    continue
                yield _sse(event)
        finally:
            _subscribers.discard(queue)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
