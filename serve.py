#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Запуск FastAPI-сервера «Без світла».

    python3 serve.py            # http://localhost:5678
    python3 serve.py 5678
    PORT=5678 python3 serve.py

Перед першим запуском:
    python3 -m pip install -r requirements.txt
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _load_local_env() -> None:
    """Підхоплює svitlo.local.env поруч із serve.py (KEY=VALUE, без залежностей)."""
    for name in ("svitlo.local.env", ".env"):
        try:
            text = (ROOT / name).read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip().strip("'\"")
            if key and key not in os.environ:
                os.environ[key] = val
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEPENDENCIES = ("fastapi", "uvicorn", "apscheduler")


def watch_parent() -> None:
    """Виходимо, якщо помер процес, який нас запустив.

    macOS-додаток запускає сервер своєю дитиною. Якщо додаток закрили
    (або вбили), сервер-«сирота» лишився б тримати порт — і наступний
    запуск падав би з «порт уже зайнятий».
    """
    initial = os.getppid()
    while True:
        time.sleep(5)
        if os.getppid() != initial:
            os._exit(0)


def has_dependencies(python: str = sys.executable) -> bool:
    code = "import " + ", ".join(DEPENDENCIES)
    try:
        return subprocess.run(
            [python, "-c", code],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def bootstrap_venv() -> None:
    """Перший запуск .app: створює .venv поруч із serve.py і ставить залежності."""
    venv_dir = ROOT / ".venv"
    venv_python = venv_dir / "bin" / "python3"

    if not venv_python.exists():
        print("Створюю віртуальне середовище…", file=sys.stderr)
        subprocess.check_call([sys.executable, "-m", "venv", str(venv_dir)])

    if not has_dependencies(str(venv_python)):
        print("Встановлюю FastAPI, uvicorn, APScheduler…", file=sys.stderr)
        subprocess.check_call([
            str(venv_python), "-m", "pip", "install", "-q",
            "-r", str(ROOT / "requirements.txt"),
        ])

    os.execv(str(venv_python), [str(venv_python), str(Path(__file__).resolve()),
                                *sys.argv[1:]])


def main() -> int:
    _load_local_env()
    if not has_dependencies():
        try:
            bootstrap_venv()
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"Не вдалося встановити залежності: {exc}", file=sys.stderr)
            return 1

    try:
        import uvicorn
    except ImportError:
        print(
            "Не знайдено FastAPI/uvicorn.\n"
            "Встановіть залежності:\n"
            "  python3 -m pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 1

    port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.getenv("PORT", "5678"))
    # SVITLO_HOST із svitlo.local.env має пріоритет над HOST оболонки:
    # застосунки ставлять HOST=127.0.0.1, а для LAN-хаба синхронізації
    # прочитаності (0.0.0.0 + SVITLO_SYNC_TOKEN) перевизначити треба саме тут.
    host = os.getenv("SVITLO_HOST") or os.getenv("HOST", "0.0.0.0")
    # reload вимикаємо: у продакшені він не потрібен і дублює фонові задачі
    if os.getenv("SVITLO_WATCH_PARENT") == "1":
        threading.Thread(target=watch_parent, daemon=True).start()
    uvicorn_config = {
        "app": "app.main:app", "host": host, "port": port,
        "log_level": "warning", "access_log": False,
    }
    try:
        import uvloop; uvicorn_config["loop"] = "uvloop"
    except Exception: pass
    try:
        import httptools; uvicorn_config["http"] = "httptools"
    except Exception: pass
    uvicorn.run(**uvicorn_config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
