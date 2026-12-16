#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LAN-оновлення папки update/ між пристроями без запущеного застосунку.

Використання (на кожному пристрої папка update/ — локальна тека оновлення):

    # На пристрої-джерелі (набір змін уже лежить у його update/):
    python3 lan_update.py serve                 # http://0.0.0.0:5681
    python3 lan_update.py serve --port 5678     # або на порту застосунку

    # На пристрої-приймачі (своя папка update/ у проєкті):
    python3 lan_update.py sync http://192.168.1.50:5681
    python3 lan_update.py sync http://192.168.1.50:5681 --dry-run   # лише показати різницю

Токен: спільний SVITLO_SYNC_TOKEN (env або --token); той самий, що стоїть
у svitlo.local.env застосунку. Без токена працює лише якщо його не задано
ні на хабі, ні тут. Адреса піра за замовчуванням — SVITLO_SYNC_PEER_URL.

Синхронізуються лише файли з allowlist (app/lansync.py); дані, БД, кеш
і секрети не чіпаються, замінені файли зберігаються в updates/lan-backup-*.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import lansync  # noqa: E402


def _token(args: argparse.Namespace) -> str:
    return (getattr(args, "token", "") or os.getenv("SVITLO_SYNC_TOKEN") or "").strip()


def _human(n: int) -> str:
    if n < 1024:
        return f"{n} Б"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} КБ"
    return f"{n / 1048576:.2f} МБ"


def _print_plan(summary: dict) -> None:
    ver = summary.get("peerVersion") or "невідома"
    sha = summary.get("peerGitSha") or ""
    print(f"Пір: версія {ver}" + (f", коміт {str(sha)[:12]}" if sha else ""))
    for label, key in (("Змінилися", "changed"), ("Нові", "added"), ("Видаляються (немає в піра)", "removed")):
        items = summary.get(key) or []
        if items:
            print(f"{label} ({len(items)}):")
            for rel in items:
                print(f"  {rel}")
    print(f"Без змін: {summary.get('unchanged', 0)} файлів; "
          f"до завантаження ~{_human(int(summary.get('bytes') or 0))}")


class Handler(BaseHTTPRequestHandler):
    root = ROOT
    token = ""

    def log_message(self, fmt, *args):  # тихо
        pass

    def _check_token(self) -> bool:
        if not self.token:
            return True
        if self.path.startswith("/api/health"):
            return True
        given = self.headers.get(lansync.TOKEN_HEADER) or ""
        if given != self.token:
            self._json({"detail": "sync token required"}, 401)
            return False
        return True

    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self._json({"ok": True})
            return
        if parsed.path == "/api/lan/discover-info":
            import socket as _socket
            self._json({
                "app": "SvitloDash",
                "version": lansync.read_stamp_version(self.root) or None,
                "hostname": _socket.gethostname(),
                "port": self.server.server_port,
                "hasToken": bool(self.token),
                "cli": True,
            })
            return
        if not self._check_token():
            return
        if parsed.path == lansync.MANIFEST_PATH:
            self._json(lansync.build_manifest(self.root))
            return
        if parsed.path == lansync.FILE_PATH:
            rel = (parse_qs(parsed.query).get("path") or [""])[0]
            try:
                target = lansync.resolve_peer_file(self.root, rel)
                data = target.read_bytes()
            except lansync.LansyncError as exc:
                self._json({"detail": str(exc)}, 404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._json({"detail": "not found"}, 404)


def cmd_serve(args: argparse.Namespace) -> int:
    Handler.root = Path(args.root).resolve()
    Handler.token = _token(args)
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    print(f"LAN-хаб оновлень: http://{args.bind}:{args.port}  (тека {Handler.root})")
    print("На приймачі: python3 lan_update.py sync http://<IP-цього-пристрою>:"
          f"{args.port}" + (" --token ***" if Handler.token else ""))
    print("Ctrl+C — зупинити")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    peer = args.peer_url or os.getenv("SVITLO_SYNC_PEER_URL") or ""
    root = Path(args.root).resolve()
    token = _token(args)
    try:
        summary = lansync.apply_sync(root, peer, token, dry_run=args.dry_run)
    except lansync.LansyncError as exc:
        print(f"Помилка: {exc}", file=sys.stderr)
        return 2
    _print_plan(summary)
    if args.dry_run:
        print("Dry-run: файли не змінювалися.")
        return 0
    downloaded = summary.get("downloaded") or []
    deleted = summary.get("deleted") or []
    print(f"Завантажено файлів: {len(downloaded)} ({_human(int(summary.get('downloadedBytes') or 0))}), "
          f"видалено: {len(deleted)}")
    if summary.get("backupDir"):
        print(f"Резервні копії замінених файлів: {summary['backupDir']}")
    if downloaded or deleted:
        print("Готово. Перезапустіть застосунок, щоб він підхопив нові файли.")
    else:
        print("Файли вже однакові з піром — оновлення не потрібне.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=str(ROOT), help="локальна тека update/ (типово — ця папка)")
    parser.add_argument("--token", default="", help="SVITLO_SYNC_TOKEN (типово — з env)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_serve = sub.add_parser("serve", help="віддавати файли цієї update/ по LAN")
    p_serve.add_argument("--bind", default="0.0.0.0")
    p_serve.add_argument("--port", type=int, default=5681)
    p_serve.set_defaults(func=cmd_serve)
    p_sync = sub.add_parser("sync", help="забрати змінені файли з піра в цю update/")
    p_sync.add_argument("peer_url", nargs="?", default="")
    p_sync.add_argument("--dry-run", action="store_true")
    p_sync.set_defaults(func=cmd_sync)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
