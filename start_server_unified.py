#!/usr/bin/env python3
"""Единий скрипт запуска сервера (объединяет serve.py + start_server.sh)."""
import subprocess, sys, os
port = sys.argv[1] if len(sys.argv) > 1 else "5678"
with open("server.log", "a") as log:
    proc = subprocess.Popen(
        [sys.executable, "serve.py", port],
        stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    print(f"Сервер запущен в фоне (PID: {proc.pid})")
    print(f"Порт: {port} | Логи: server.log | URL: http://localhost:{port}/")
    with open(".server.pid", "w") as f: f.write(str(proc.pid))
