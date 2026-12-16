"""Оновлення файлів застосунку по локальній мережі (LAN) між Mac і Windows.

Ідея: у кожного пристрою є своя локальна тека сервера — у репозиторії це
спільна папка ``update/``, у встановленому застосунку — його робоча копія
сервера (``%APPDATA%\\svitlo-win\\server`` на Windows, ``BezSvitla`` на Mac).
Один пристрій (хаб) віддає маніфест своїх файлів (шлях + SHA-256 + розмір),
інший порівнює його зі своїми файлами, знаходить змінені/нові/видалені
і перекачує лише різницю по LAN, записуючи її у свою теку.

Що синхронізується (allowlist, однаковий для Mac і Windows):
  - кореневі ``*.py`` сервера та ``requirements.txt``;
  - пакет ``app/**/*.py``;
  - уся ``static/`` (дашборд, шрифти, герби, sw.js, іконки);
  - ``data/seed/**`` і ``data/queue_labels.json``.

Що НІКОЛИ не чіпається: БД і кеш (``data/*.db``, ``cache/``), секрети
(``svitlo.local.env``, ``telegram_config.json``), логи, ``.venv``/``vendor``
(платформні залежності), позначки прочитаності.

Запис — атомарний (тимчасовий файл + ``os.replace``), перед заміною/видаленням
файлу його копія кладеться в ``updates/lan-backup-<штамп>/`` у локальній теці
сервера. Після успішної синхронізації пишеться ``.lan-update-marker``
(``<sha>|<версія>`` піра) — стартові копіювання оболонок (Electron/Swift)
за цим маркером не затирають застосовані файли копією з бандла.

Окремий шар — «Перевірити оновлення»: порівняння маніфестів нічого не
завантажує і не копіює, а його результат (час останньої успішної перевірки,
список змін із часом останньої зміни файлів і стан документації) пишеться
в ``updates/lan-check-state.json`` (течка ``updates/`` із синхронізації
виключена). Якщо знайдено зміни в коді на іншому ПК, документація за
відповідністю змінених файлів позначається такою, що потребує оновлення,
доки користувач не підтвердить її актуальність (``acknowledge_docs``);
самі файли документації механізм ніколи не змінює.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from urllib.parse import urlparse
from pathlib import Path

ROOT_FILES = {
    "serve.py",
    "bezsvitla_api.py",
    "emergency_api.py",
    "telegram_bot.py",
    "telegram_gpv.py",
    "lan_update.py",
    "requirements.txt",
}
# Каталоги, чиї файли входять до синхронізації цілком (крім винятків нижче).
SYNC_DIRS = ("static", "app", "data/seed")
SYNC_SINGLE = {"data/queue_labels.json"}
EXCLUDED_NAMES = {"__pycache__", ".venv", "vendor", "cache", "updates", ".git",
                  "build", "dist", "node_modules", ".pytest_cache"}
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".db", ".db-shm", ".db-wal", ".log", ".tmp")
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_MANIFEST_FILES = 5000
MANIFEST_PATH = "/api/lan-update/manifest"
FILE_PATH = "/api/lan-update/file"
TOKEN_HEADER = "X-Svitlo-Sync-Token"


class LansyncError(RuntimeError):
    """Помилка LAN-синхронізації з людським повідомленням для UI."""


def _posix_rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def is_allowed(rel: str) -> bool:
    """Чи входить відносний шлях (posix) до множини синхронізованих файлів."""
    rel = rel.replace("\\", "/").strip("/")
    if not rel or rel.startswith("../") or "/../" in rel or rel == "..":
        return False
    parts = rel.split("/")
    if any(p in EXCLUDED_NAMES for p in parts):
        return False
    if any(rel.endswith(s) for s in EXCLUDED_SUFFIXES):
        return False
    if "/" not in rel:
        return rel in ROOT_FILES
    if rel in SYNC_SINGLE:
        return True
    for d in SYNC_DIRS:
        if rel == d or rel.startswith(d + "/"):
            if d == "app" and not rel.endswith(".py"):
                return False
            return True
    return False


def iter_allowed_files(root: Path) -> list[str]:
    """Відносні шляхи всіх дозволених файлів у теці сервера (posix, сорт)."""
    root = Path(root)
    found: list[str] = []
    if not root.is_dir():
        return found
    for p in root.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        rel = _posix_rel(root, p)
        if is_allowed(rel):
            found.append(rel)
    return sorted(found)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def local_hashes(root: Path) -> dict[str, dict]:
    root = Path(root)
    out: dict[str, dict] = {}
    for rel in iter_allowed_files(root):
        p = root / rel
        try:
            st = p.stat()
            out[rel] = {"sha256": _sha256_file(p), "size": st.st_size,
                        "mtime": int(st.st_mtime)}
        except OSError:
            continue
    return out


def read_marker_version(root: Path) -> tuple[str, str]:
    """(sha, версія) з .lan-update-marker / .git-update-marker, або ("", "")."""
    for name in (".lan-update-marker", ".git-update-marker"):
        try:
            raw = (Path(root) / name).read_text(encoding="utf-8").strip()
        except OSError:
            continue
        sha, _, ver = raw.partition("|")
        if sha.strip() or ver.strip():
            return sha.strip(), ver.strip()
    return "", ""


def read_stamp_version(root: Path) -> str:
    """Версія зі штампа ``app-version:`` у dashboard.html (як у main.py)."""
    for cand in (Path(root) / "static" / "dashboard.html", Path(root) / "dashboard.html"):
        try:
            with cand.open(encoding="utf-8", errors="ignore") as fh:
                m = re.search(r"app-version:\s*(\d+\.\d+\.\d+)", fh.read(65536))
            if m:
                return m.group(1)
        except OSError:
            continue
    return ""


def build_manifest(root: Path) -> dict:
    """Маніфест файлів локальної теки сервера для піра."""
    root = Path(root)
    sha, marker_ver = read_marker_version(root)
    version = read_stamp_version(root) or marker_ver
    files = [
        {"path": rel, "sha256": info["sha256"], "size": info["size"],
         "mtime": info.get("mtime")}
        for rel, info in local_hashes(root).items()
    ]
    return {
        "version": version or None,
        "gitSha": sha or None,
        "generatedAt": int(time.time()),
        "files": files,
    }


def _entry_mtime(entry: dict | None) -> int | None:
    if not entry:
        return None
    try:
        mtime = entry.get("mtime")
        return int(mtime) if mtime is not None else None
    except (TypeError, ValueError):
        return None


def compare(local: dict[str, dict], remote_files: list[dict]) -> dict:
    """Різниця між локальними хешами та файлами маніфесту піра.

    ``details`` — по файлу: статус (changed/added/removed), розмір, SHA-256
    і час останньої зміни (mtime; для видалених — локальної копії).
    ``lastModifiedAt`` — найновіший такий час серед змін, або None.
    """
    remote = {e["path"]: e for e in remote_files}
    changed, added, removed = [], [], []
    details: list[dict] = []
    unchanged = 0
    total_bytes = 0
    for rel, entry in remote.items():
        cur = local.get(rel)
        if cur is None:
            added.append(rel)
            total_bytes += int(entry.get("size") or 0)
            details.append({
                "path": rel, "status": "added",
                "size": int(entry.get("size") or 0),
                "sha256": entry.get("sha256"),
                "modifiedAt": _entry_mtime(entry),
                "localModifiedAt": None,
                "remoteModifiedAt": _entry_mtime(entry),
            })
        elif cur["sha256"] != entry.get("sha256"):
            changed.append(rel)
            total_bytes += int(entry.get("size") or 0)
            details.append({
                "path": rel, "status": "changed",
                "size": int(entry.get("size") or 0),
                "sha256": entry.get("sha256"),
                "modifiedAt": _entry_mtime(entry),
                "localModifiedAt": _entry_mtime(cur),
                "remoteModifiedAt": _entry_mtime(entry),
            })
        else:
            unchanged += 1
    for rel, cur in local.items():
        if rel not in remote:
            removed.append(rel)
            details.append({
                "path": rel, "status": "removed",
                "size": int(cur.get("size") or 0),
                "sha256": cur.get("sha256"),
                "modifiedAt": _entry_mtime(cur),
                "localModifiedAt": _entry_mtime(cur),
                "remoteModifiedAt": None,
            })
    details.sort(key=lambda d: d["path"])
    mtimes = [d["modifiedAt"] for d in details if d["modifiedAt"] is not None]
    size_of = {e["path"]: int(e.get("size") or 0) for e in remote_files}
    return {
        "changed": sorted(changed),
        "added": sorted(added),
        "removed": sorted(removed),
        "unchanged": unchanged,
        "bytes": total_bytes,
        "sizes": size_of,
        "details": details,
        "lastModifiedAt": max(mtimes) if mtimes else None,
    }


def _validate_manifest(data) -> list[dict]:
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        raise LansyncError("Пір повернув невалідний маніфест файлів")
    files = data["files"]
    if len(files) > MAX_MANIFEST_FILES:
        raise LansyncError("Маніфест піра занадто великий")
    out: list[dict] = []
    seen: set[str] = set()
    for e in files:
        if not isinstance(e, dict):
            raise LansyncError("Пір повернув невалідний запис у маніфесті")
        rel = str(e.get("path") or "").replace("\\", "/").strip("/")
        sha = str(e.get("sha256") or "").strip().lower()
        try:
            size = int(e.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if not is_allowed(rel):
            raise LansyncError(f"Пір пропонує файл поза дозволеною текою: {rel!r}")
        if rel in seen:
            continue
        if not re.fullmatch(r"[0-9a-f]{64}", sha) or size < 0 or size > MAX_FILE_BYTES:
            raise LansyncError(f"Невалідні хеш/розмір для {rel}")
        # mtime необовʼязковий (старі піри його не шлють) і ніколи не
        # відхиляє маніфест: неправильне значення просто ігноруємо.
        mtime = None
        try:
            raw_mtime = e.get("mtime")
            if raw_mtime is not None and 0 <= int(raw_mtime) <= 4102444800:
                mtime = int(raw_mtime)
        except (TypeError, ValueError):
            mtime = None
        seen.add(rel)
        out.append({"path": rel, "sha256": sha, "size": size, "mtime": mtime})
    return out


def resolve_peer_file(root: Path, rel: str) -> Path:
    """Шлях файлу всередині root для віддачі піру; 404 — поза allowlist."""
    rel = rel.replace("\\", "/").strip("/")
    if not is_allowed(rel):
        raise LansyncError(f"Файл не входить до синхронізації: {rel!r}")
    root = Path(root).resolve()
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        raise LansyncError("Шлях виходить за межі теки сервера")
    if not target.is_file():
        raise LansyncError(f"Немає файлу {rel}")
    return target


def normalize_peer_url(peer_url: str) -> str:
    url = (peer_url or "").strip().rstrip("/")
    if not url:
        raise LansyncError(
            "Не вказано адресу другого пристрою. Впишіть її у вікні LAN-оновлення "
            "або задайте SVITLO_SYNC_PEER_URL у svitlo.local.env")
    if not re.match(r"^https?://[^/\s]+(:\d+)?(/.*)?$", url):
        raise LansyncError(f"Невалідна адреса пристрою: {url!r} "
                           "(очікується http://192.168.x.x:5678)")
    return url


def _request(peer: str, path: str, token: str, timeout: float = 15,
             method: str = "GET", body=None, retries: int = 0) -> bytes:
    """HTTP-запит до піра з необовʼязковими повторними спробами.

    Повторюються лише мережеві помилки (недоступний ПК, час очікування) —
    із зростаючою паузою; HTTP-помилки (зокрема 401) не повторюємо.
    """
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "User-Agent": "SvitloDash-LanSync",
        TOKEN_HEADER: token or "",
        "Accept": "application/json, */*",
    }
    if data:
        headers["Content-Type"] = "application/json"
    for attempt in range(max(0, retries) + 1):
        req = urllib.request.Request(peer + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise LansyncError(
                    "Пір відхилив запит (401): токен синхронізації не збігається. "
                    "Задайте однаковий SVITLO_SYNC_TOKEN на обох пристроях") from exc
            raise LansyncError(f"Пір відповів HTTP {exc.code} на {path}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            if attempt < retries:
                time.sleep(0.7 * (2 ** attempt))
                continue
            tries = f" після {attempt + 1} спроб" if attempt else ""
            raise LansyncError(
                f"Не вдалося підключитися до {peer} по локальній мережі"
                f"{tries} ({exc}). Перевірте адресу, чи запущено застосунок/хаб на "
                "другому пристрої і чи дозволено порт у фаєрволі") from exc


def fetch_plan(local_root: Path, peer_url: str, token: str,
               retries: int = 2) -> tuple[dict, dict]:
    """(маніфест піра, план) порівняно з локальною текою.

    Лише читає маніфест і рахує хеші локальних файлів — нічого не
    завантажує, не копіює і не видаляє. Мережеві помилки повторюються
    (за замовчуванням 3 спроби загалом).
    """
    peer = normalize_peer_url(peer_url)
    raw = _request(peer, MANIFEST_PATH, token, retries=retries)
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise LansyncError("Пір повернув невалідний маніфест файлів") from exc
    files = _validate_manifest(manifest)
    manifest = {**manifest, "files": files}
    plan = compare(local_hashes(Path(local_root)), files)
    return manifest, plan


def plan_summary(manifest: dict, plan: dict) -> dict:
    return {
        "peerVersion": manifest.get("version"),
        "peerGitSha": manifest.get("gitSha"),
        "changed": plan["changed"],
        "added": plan["added"],
        "removed": plan["removed"],
        "unchanged": plan["unchanged"],
        "bytes": plan["bytes"],
        "totalChanged": len(plan["changed"]) + len(plan["added"]) + len(plan["removed"]),
        "details": plan.get("details", []),
        "lastModifiedAt": plan.get("lastModifiedAt"),
    }


def _atomic_write(dst: Path, data: bytes, sha256: str) -> None:
    if hashlib.sha256(data).hexdigest() != sha256:
        raise LansyncError(f"Контрольна сума не збігається для {dst.name} — файл не записано")
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".lan-tmp-", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def apply_sync(local_root: Path, peer_url: str, token: str, *,
               dry_run: bool = False) -> dict:
    """Завантажити з піра змінені файли в локальну теку сервера.

    Повертає підсумок: plan_summary + downloaded/deleted/bytes/backupDir.
    """
    local_root = Path(local_root)
    manifest, plan = fetch_plan(local_root, peer_url, token)
    summary = plan_summary(manifest, plan)
    summary.update({"downloaded": [], "deleted": [], "backupDir": None, "dryRun": dry_run})
    if dry_run:
        return summary

    peer = normalize_peer_url(peer_url)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_root = local_root / "updates" / f"lan-backup-{stamp}"

    def backup(rel: str) -> None:
        src = local_root / rel
        if src.is_file():
            dst = backup_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    by_path = {e["path"]: e for e in manifest["files"]}
    for rel in plan["changed"] + plan["added"]:
        entry = by_path[rel]
        from urllib.parse import quote
        data = _request(peer, f"{FILE_PATH}?path={quote(rel)}", token, timeout=60, retries=1)
        if len(data) > MAX_FILE_BYTES:
            raise LansyncError(f"Файл {rel} занадто великий ({len(data)} байт)")
        backup(rel)
        _atomic_write(local_root / rel, data, entry["sha256"])
        summary["downloaded"].append(rel)

    for rel in plan["removed"]:
        backup(rel)
        try:
            (local_root / rel).unlink()
        except FileNotFoundError:
            continue
        summary["deleted"].append(rel)

    # Mac/Swift тримає копію дашборда ще й у корені теки даних; сервер
    # віддає static/, але дзеркалимо синхронно, щоб обидві копії не розходились.
    root_dash = local_root / "dashboard.html"
    static_dash = local_root / "static" / "dashboard.html"
    if root_dash.is_file() and static_dash.is_file():
        backup("dashboard.html")
        shutil.copy2(static_dash, root_dash)

    marker = "{}|{}".format(manifest.get("gitSha") or "", manifest.get("version") or "")
    if marker.strip("|"):
        (local_root / ".lan-update-marker").write_text(marker, encoding="utf-8")
    summary["backupDir"] = str(backup_root) if backup_root.is_dir() else None
    summary["downloadedBytes"] = sum(by_path[r]["size"] for r in summary["downloaded"])
    return summary


# --------------------------------------------------------------------------
# Перевірка оновлень: стан останньої перевірки та документація
# --------------------------------------------------------------------------
DOCS_NOTIFICATION = (
    "Виявлено зміни в коді на іншому комп'ютері. "
    "Необхідно перевірити та оновити документацію проєкту"
)
CHECK_STATE_PATH = "updates/lan-check-state.json"
_check_state_lock = threading.Lock()

# Які документи переглянути після змін у файлах серверної теки (шляхи
# відносно кореня репозиторію). Правила — від специфічного до загального:
# перше спрацьоване правило для файлу перемагає.
DOC_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("app/lansync.py", "lan_update.py"), ("README.md", "update/README.md")),
    (("app/main.py", "app/config.py", "app/readstate.py"),
     ("update/README.md", "README.md")),
    (("app/services.py", "app/db.py", "app/events.py", "app/firebase_sync.py"),
     ("update/README.md", "README.md")),
    (("serve.py", "requirements.txt"), ("update/README.md", "README.md")),
    (("bezsvitla_api.py", "emergency_api.py", "telegram_bot.py", "telegram_gpv.py"),
     ("update/README.md", "README.md")),
    (("static/dashboard.html", "static/sw.js", "static/manifest.webmanifest"),
     ("update/README.md", "README.md")),
    (("data/seed/", "data/queue_labels.json"), ("update/README.md",)),
    (("static/",), ("update/README.md",)),
    (("app/",), ("update/README.md", "README.md")),
)
DOC_FALLBACK = ("README.md", "update/README.md")


def docs_for_files(paths) -> list[str]:
    """Документи проєкту, які можуть стосуватися змінених файлів."""
    out: list[str] = []
    for raw in paths or []:
        rel = str(raw).replace("\\", "/").strip("/")
        if not rel:
            continue
        docs = DOC_FALLBACK
        for prefixes, rule_docs in DOC_RULES:
            if any(rel == p or rel.startswith(p) for p in prefixes):
                docs = rule_docs
                break
        for doc in docs:
            if doc not in out:
                out.append(doc)
    return out


def check_state_path(root: Path) -> Path:
    return Path(root) / CHECK_STATE_PATH


def _empty_diff() -> dict:
    return {"changed": [], "added": [], "removed": [], "unchanged": 0,
            "bytes": 0, "totalChanged": 0, "details": [], "lastModifiedAt": None}


def _empty_check_state() -> dict:
    return {
        "version": 1,
        "lastCheckAt": None,       # остання УСПІШНА перевірка (epoch с)
        "lastAttemptAt": None,     # остання спроба (успішна чи ні)
        "lastError": None,
        "peerUrl": None,
        "peerVersion": None,
        "peerGitSha": None,
        "lastModifiedAt": None,    # найновіша зміна серед виявлених
        "changes": _empty_diff(),  # різниця останньої перевірки
        "pendingDocs": None,       # знімок змін, що ще чекають на оновлення доків
        "docsAcknowledgedAt": None,
        "docsAcknowledgedFingerprint": None,
    }


def _load_check_state(root: Path) -> dict:
    state = _empty_check_state()
    try:
        raw = json.loads(check_state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if isinstance(raw, dict):
        state.update({k: v for k, v in raw.items() if k in state})
    return state


def _save_check_state(root: Path, state: dict) -> None:
    path = check_state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / (path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _diff_fingerprint(diff: dict) -> str:
    """Відбиток набору змін: та сама перевірка дає той самий відбиток."""
    rows = []
    for d in diff.get("details") or []:
        rows.append([d.get("path"), d.get("status"), d.get("sha256")])
    if not rows:
        for status in ("changed", "added", "removed"):
            rows.extend([[p, status, None] for p in diff.get(status) or []])
    rows.sort(key=lambda r: (str(r[0]), str(r[1])))
    payload = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _check_state_view(state: dict) -> dict:
    """Плоский вигляд стану для API/UI (без сирого сховища)."""
    pending = state.get("pendingDocs") or {}
    ack_fp = state.get("docsAcknowledgedFingerprint")
    fingerprint = pending.get("fingerprint")
    needs = bool(fingerprint and fingerprint != ack_fp)
    acknowledged = bool(state.get("docsAcknowledgedAt") or ack_fp)
    return {
        "lastCheckAt": state.get("lastCheckAt"),
        "lastAttemptAt": state.get("lastAttemptAt"),
        "lastError": state.get("lastError"),
        "peerUrl": state.get("peerUrl"),
        "peerVersion": state.get("peerVersion"),
        "peerGitSha": state.get("peerGitSha"),
        "lastModifiedAt": pending.get("lastModifiedAt", state.get("lastModifiedAt")),
        "changes": state.get("changes") or _empty_diff(),
        "docsStatus": "needs-update" if needs else (
            "up-to-date" if acknowledged else "unknown"),
        "docsNeedsUpdate": needs,
        "docsNeedingUpdate": list(pending.get("docs") or []) if needs else [],
        "docsPending": list(pending.get("docs") or []),
        "docsChanges": {
            "changed": list(pending.get("changed") or []),
            "added": list(pending.get("added") or []),
            "removed": list(pending.get("removed") or []),
            "totalChanged": int(pending.get("totalChanged") or 0),
            "details": list(pending.get("details") or []),
            "lastModifiedAt": pending.get("lastModifiedAt"),
        } if pending else _empty_diff(),
        "docsFingerprint": fingerprint,
        "docsAcknowledgedAt": state.get("docsAcknowledgedAt"),
        "docsAcknowledgedFingerprint": ack_fp,
        "docsNotification": DOCS_NOTIFICATION if needs else None,
    }


def check_state_view(root: Path) -> dict:
    """Стан останньої перевірки оновлень (лише читання, без мережі)."""
    with _check_state_lock:
        return _check_state_view(_load_check_state(root))


def record_check(root: Path, summary: dict, peer_url: str | None = None) -> dict:
    """Зберегти результат успішної перевірки та повернути вигляд стану.

    Якщо знайдено зміни — відповідна документація стає «потребує оновлення»
    (крім випадку, коли саме цей набір змін користувач уже підтвердив).
    Чиста перевірка (без різниці) НЕ скидає прапор документації: код тепер
    однаковий, але документацію від того актуальнішою не стало.
    """
    now = int(time.time())
    diff = {
        "changed": list(summary.get("changed") or []),
        "added": list(summary.get("added") or []),
        "removed": list(summary.get("removed") or []),
        "unchanged": int(summary.get("unchanged") or 0),
        "bytes": int(summary.get("bytes") or 0),
        "totalChanged": int(summary.get("totalChanged") or 0),
        "details": list(summary.get("details") or []),
        "lastModifiedAt": summary.get("lastModifiedAt"),
    }
    with _check_state_lock:
        state = _load_check_state(root)
        state.update({
            "lastCheckAt": now,
            "lastAttemptAt": now,
            "lastError": None,
            "peerUrl": peer_url or state.get("peerUrl"),
            "peerVersion": summary.get("peerVersion") or state.get("peerVersion"),
            "peerGitSha": summary.get("peerGitSha") or state.get("peerGitSha"),
            "changes": diff,
        })
        if diff["totalChanged"] > 0:
            fingerprint = _diff_fingerprint(diff)
            state["lastModifiedAt"] = diff["lastModifiedAt"]
            state["pendingDocs"] = {
                "docs": docs_for_files(
                    diff["changed"] + diff["added"] + diff["removed"]),
                "fingerprint": fingerprint,
                "changed": diff["changed"],
                "added": diff["added"],
                "removed": diff["removed"],
                "details": diff["details"],
                "totalChanged": diff["totalChanged"],
                "lastModifiedAt": diff["lastModifiedAt"],
                "detectedAt": now,
            }
        _save_check_state(root, state)
        return _check_state_view(state)


def record_check_failure(root: Path, peer_url: str | None, error: str) -> dict:
    """Позначити невдалу спробу, не затираючи останню успішну перевірку."""
    now = int(time.time())
    with _check_state_lock:
        state = _load_check_state(root)
        state["lastAttemptAt"] = now
        state["lastError"] = str(error or "")[:500] or None
        if peer_url:
            state["peerUrl"] = peer_url
        _save_check_state(root, state)
        return _check_state_view(state)


def acknowledge_docs(root: Path) -> dict:
    """Користувач оновив документацію — позначити її як актуальну.

    Діє на поточний набір виявлених змін (pendingDocs); нові зміни з іншим
    відбитком прапор знову піднімуть.
    """
    now = int(time.time())
    with _check_state_lock:
        state = _load_check_state(root)
        pending = state.get("pendingDocs") or {}
        fingerprint = pending.get("fingerprint")
        if not fingerprint and int((state.get("changes") or {}).get("totalChanged") or 0) > 0:
            fingerprint = _diff_fingerprint(state.get("changes") or {})
        if fingerprint:
            state["docsAcknowledgedFingerprint"] = fingerprint
        state["docsAcknowledgedAt"] = now
        _save_check_state(root, state)
        return _check_state_view(state)


# --------------------------------------------------------------------------
# Пошук пристроїв у локальній мережі та підключення з підтвердженням
# --------------------------------------------------------------------------
DISCOVER_PATH = "/api/lan/discover-info"
PAIR_TTL_SECONDS = 120
_pair_lock = threading.Lock()
_pair_state: dict | None = None


def local_ipv4s() -> list[str]:
    """Власні LAN-IPv4 цього пристрою (без loopback)."""
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ips.append(str(s.getsockname()[0]))
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            if ip not in ips:
                ips.append(ip)
    except (OSError, UnicodeError):
        pass
    return [ip for ip in ips if not ip.startswith("127.")]


def _probe_discover(ip: str, port: int) -> dict | None:
    req = urllib.request.Request(
        f"http://{ip}:{port}{DISCOVER_PATH}",
        headers={"User-Agent": "SvitloDash-Discovery", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 — не наш застосунок або недоступний
        return None
    if not isinstance(data, dict) or data.get("app") != "SvitloDash":
        return None
    return {
        "ip": ip,
        "port": port,
        "url": f"http://{ip}:{port}",
        "hostname": data.get("hostname") or ip,
        "version": data.get("version"),
        "hasToken": bool(data.get("hasToken")),
        "cli": bool(data.get("cli")),
    }


def discover_devices(networks: list[str] | None = None,
                     ports: tuple[int, ...] = (5678, 5681),
                     exclude_ips: set[str] | None = None) -> list[dict]:
    """Сканує локальні підмережі /24 і знаходить запущені копії SvitloDash.

    За замовчуванням — підмережі власних LAN-адрес; себе з результатів
    прибираємо. Публічними лишаються лише імʼя хоста/версія (discover-info) —
    токенів і даних тут немає.
    """
    exclude = set(local_ipv4s()) if exclude_ips is None else set(exclude_ips)
    nets: list[ipaddress.IPv4Network] = []
    if networks:
        for n in networks:
            try:
                nets.append(ipaddress.IPv4Network(n, strict=False))
            except ValueError:
                continue
    else:
        for ip in local_ipv4s():
            try:
                nets.append(ipaddress.IPv4Network(f"{ip}/24", strict=False))
            except ValueError:
                continue
    targets: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    for net in nets:
        for ip in net.hosts():
            s = str(ip)
            if s in exclude:
                continue
            for port in ports:
                if (s, port) not in seen:
                    seen.add((s, port))
                    targets.append((s, port))

    def _open(target: tuple[str, int]) -> tuple[str, int] | None:
        ip, port = target
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.45)
        try:
            return target if sock.connect_ex((ip, port)) == 0 else None
        except OSError:
            return None
        finally:
            sock.close()

    devices: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=80) as ex:
        for hit in ex.map(_open, targets):
            if hit:
                dev = _probe_discover(*hit)
                if dev:
                    devices.append(dev)
    devices.sort(key=lambda d: (d["ip"], d["port"]))
    return devices


def persist_sync_env(root: Path, peer_url: str | None = None,
                     token: str | None = None, peer_name: str | None = None) -> None:
    """Зберігає peer-URL/токен/імʼя піра у svitlo.local.env і застосовує одразу."""
    updates: dict[str, str] = {}
    if peer_url:
        updates["SVITLO_SYNC_PEER_URL"] = peer_url
    if token:
        updates["SVITLO_SYNC_TOKEN"] = token
    if peer_name:
        updates["SVITLO_SYNC_PEER_NAME"] = peer_name
    if not updates:
        return
    for key, val in updates.items():
        os.environ[key] = val
    path = Path(root) / "svitlo.local.env"
    lines: list[str] = []
    if path.is_file():
        lines = path.read_text(encoding="utf-8").splitlines()
    for key, val in updates.items():
        for i, line in enumerate(lines):
            if line.strip().startswith(f"{key}="):
                lines[i] = f"{key}={val}"
                break
        else:
            lines.append(f"{key}={val}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def ensure_sync_token(root: Path) -> str:
    """Токен цього пристрою; якщо не задано — генерує і зберігає для пари."""
    token = (os.getenv("SVITLO_SYNC_TOKEN") or "").strip()
    if token:
        return token
    token = secrets.token_hex(16)
    persist_sync_env(root, token=token)
    return token


def new_pair_code() -> str:
    return f"{secrets.randbelow(900000) + 100000:06d}"


def _pair_prune_locked() -> None:
    global _pair_state
    if _pair_state and time.time() > _pair_state["expiresAt"]:
        _pair_state = None


def pair_create(code: str, from_ip: str, from_name: str, from_port: int) -> dict:
    """Приймає запит на підключення (endpoint доступний без токена)."""
    global _pair_state
    with _pair_lock:
        _pair_prune_locked()
        if _pair_state and _pair_state["fromIp"] != from_ip:
            raise LansyncError(
                "На цьому пристрої вже очікується підтвердження іншого запиту "
                "на підключення — дочекайтеся його завершення")
        _pair_state = {
            "code": code,
            "fromIp": from_ip,
            "fromName": from_name or from_ip,
            "fromPort": int(from_port or 5678),
            "expiresAt": time.time() + PAIR_TTL_SECONDS,
            "status": "pending",
            "token": None,
        }
        return dict(_pair_state)


def pair_pending() -> dict | None:
    with _pair_lock:
        _pair_prune_locked()
        if not _pair_state or _pair_state["status"] != "pending":
            return None
        return {
            "code": _pair_state["code"],
            "fromIp": _pair_state["fromIp"],
            "fromName": _pair_state["fromName"],
            "fromPort": _pair_state["fromPort"],
            "expiresIn": max(1, int(_pair_state["expiresAt"] - time.time())),
        }


def pair_respond(code: str, approve: bool, token: str | None = None) -> dict:
    """Підтвердження/відхилення запиту користувачем цього пристрою."""
    global _pair_state
    with _pair_lock:
        _pair_prune_locked()
        if not _pair_state or _pair_state["code"] != str(code or ""):
            raise LansyncError("Запит на підключення вже недійсний або застарів")
        if not approve:
            _pair_state = None
            return {"status": "rejected"}
        _pair_state["status"] = "approved"
        _pair_state["token"] = token
        return dict(_pair_state)


def pair_status(code: str) -> dict:
    with _pair_lock:
        _pair_prune_locked()
        if not _pair_state or _pair_state["code"] != str(code or ""):
            return {"status": "unknown"}
        if _pair_state["status"] == "approved":
            return {"status": "approved", "token": _pair_state["token"]}
        return {"status": "pending"}


def pair_clear() -> None:
    global _pair_state
    with _pair_lock:
        _pair_state = None


def _request_json(peer: str, path: str, token: str, body=None,
                  timeout: float = 6) -> dict:
    raw = _request(peer, path, token, timeout=timeout, method="POST", body=body or {})
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise LansyncError("Пір повернув невалідну відповідь") from exc
    if isinstance(data, dict) and data.get("detail"):
        raise LansyncError(str(data["detail"]))
    return data if isinstance(data, dict) else {}


def send_pair_request(peer_url: str, code: str, from_ip: str,
                      from_name: str, from_port: int) -> dict:
    """Ініціатор → піру: запит із кодом (без токена, токену ще немає)."""
    return _request_json(normalize_peer_url(peer_url), "/api/lan-update/pair-request", "", {
        "code": code, "fromIp": from_ip, "fromName": from_name, "fromPort": from_port,
    })


def fetch_pair_status(peer_url: str, code: str) -> dict:
    return _request_json(normalize_peer_url(peer_url), "/api/lan-update/pair-status", "",
                         {"code": code})


def notify_pair_complete(peer_url: str, token: str, peer_ip: str,
                         peer_port: int = 5678, peer_name: str | None = None) -> None:
    """Ініціатор → піру після отримання спільного токена: «я твій peer.»"""
    _request_json(normalize_peer_url(peer_url), "/api/lan-update/pair-complete", token,
                  {"peerIp": peer_ip, "peerPort": peer_port, "peerName": peer_name or ""},
                  timeout=6)


def peer_name() -> str:
    """Імʼя підключеного пристрою з env (зберігається при pairing)."""
    return (os.getenv("SVITLO_SYNC_PEER_NAME") or "").strip()


def peer_host(peer_url: str) -> str:
    """Хост (IP або імʼя) із peer-URL — запасний підпис, коли імені ще нема."""
    try:
        return urlparse(peer_url or "").hostname or ""
    except ValueError:
        return ""


def probe_peer_info(peer_url: str) -> dict | None:
    """Живий опис піра через публічний discover-info (імʼя, версія)."""
    if not peer_url:
        return None
    parsed = urlparse(peer_url)
    host = parsed.hostname or ""
    if not host:
        return None
    return _probe_discover(host, parsed.port or 5678)


def ping_peer(peer_url: str) -> dict:
    """Перевірка доступності ПК за адресою ``http://<ip>:<port>``.

    Одна публічна проба discover-info (без токена й без завантаження
    файлів): відповідає словником із ``online``/``latencyMs`` навіть
    коли пристрій недоступний, а не винятком.
    """
    peer = normalize_peer_url(peer_url)
    parsed = urlparse(peer)
    start = time.monotonic()
    info = _probe_discover(parsed.hostname or "", parsed.port or 5678)
    latency = int((time.monotonic() - start) * 1000)
    return {
        "online": info is not None,
        "latencyMs": latency if info else None,
        "url": peer,
        "hostname": (info or {}).get("hostname") if info else None,
        "version": (info or {}).get("version") if info else None,
        "cli": bool(info and info.get("cli")),
    }
