"""Automatic push of available outage schedules to Firebase Realtime Database.

Дані з консолі Firebase: https://console.firebase.google.com/u/0/project/svitlo-98c4e/config/env/firebase
(секція Realtime Database — шляхи на кшталт /svitlo/core/today).

Після успішного оновлення кожного джерела ми автоматично публікуємо
активний знімок у Firebase, щоб доступні графіки були доступні з консолі
або з інших клієнтів (web / mobile) без повторних скрейпів.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any

FIREBASE_API_KEY = os.getenv("FIREBASE_API_KEY", "")
FIREBASE_PROJECT_ID = os.getenv("FIREBASE_PROJECT_ID", "svitlo-98c4e")
FIREBASE_DATABASE_URL = (
    os.getenv("FIREBASE_DATABASE_URL", f"https://{FIREBASE_PROJECT_ID}-default-rtdb.firebaseio.com")
).rstrip("/")
FIREBASE_APP_ID = os.getenv("FIREBASE_APP_ID", "")
FIREBASE_AUTH_DOMAIN = os.getenv("FIREBASE_AUTH_DOMAIN", f"{FIREBASE_PROJECT_ID}.firebaseapp.com")
FIREBASE_MEASUREMENT_ID = os.getenv("FIREBASE_MEASUREMENT_ID", "")

PUSH_ENABLED = os.getenv("FIREBASE_PUSH_ENABLED", "1").lower() not in ("0", "false", "no")
PATH_PREFIX = os.getenv("FIREBASE_PATH_PREFIX", "Groups")

_TOKEN_LOCK = threading.Lock()
_cached_token: str | None = None
_token_expires_at: float = 0.0


def firebase_enabled() -> bool:
    """Чи налашовано Firebase і чи дозволено автоматичний push."""
    return bool(FIREBASE_API_KEY) and bool(FIREBASE_DATABASE_URL) and PUSH_ENABLED


def _get_id_token() -> str | None:
    """Отримує анонімний ID token через Identity Toolkit → RTDB auth."""
    global _cached_token, _token_expires_at
    now = time.monotonic()
    if _cached_token and now < _token_expires_at - 60:
        return _cached_token
    if not FIREBASE_API_KEY:
        return None
    url = f"https://identitytoolkit.googleapis.com/v1/accounts:signInAnonymously?key={FIREBASE_API_KEY}"
    body = json.dumps({"returnSecureToken": True}).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    token = data.get("idToken")
    if not token:
        return None
    with _token_lock:
        _cached_token = token
        _token_expires_at = now + max(60, int(data.get("expiresIn") or 3600) - 60)
    return token


def push(source: str, day: str, payload: dict[str, Any]) -> bool:
    """Публікує знімок у Firebase RTDB: /svitlo/{source}/{day}."""
    if not firebase_enabled():
        return False
    token = _get_id_token()
    if not token:
        return False
    url = f"{FIREBASE_DATABASE_URL}/{PATH_PREFIX}/{source}/{day}.json?auth={token}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="PUT",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status in (200, 204)
    except Exception:  # noqa: BLE001
        return False


def push_available() -> list[dict[str, Any]]:
    """Публікує всі доступні знімки (джерела/дні зі свіжими даними)."""
    from .db import latest_snapshot

    pushed: list[dict[str, Any]] = []
    targets: list[tuple[str, str]] = [
        ("core", "today"),
        ("core", "tomorrow"),
        ("cek", "today"),
        ("cek", "tomorrow"),
        ("yasno", "today"),
        ("alerts", "today"),
        ("alertsq", "today"),
        ("alertsq", "tomorrow"),
        ("emerg", "today"),
    ]
    for source, day in targets:
        payload = latest_snapshot(source, day)
        if not isinstance(payload, dict):
            continue
        if push(source, day, payload):
            pushed.append({"source": source, "day": day, "ok": True})
    return pushed
