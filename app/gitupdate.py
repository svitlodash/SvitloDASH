"""Оновлення файлів застосунку з GitHub (лише змінені файли).

Порівнює локальні файли з деревом GitHub-репозиторію (git blob SHA1),
завантажує тільки нові/змінені, перевіряє цілісність, робить резервну
копію перед заміною і застосовує атомарно. Прогрес читається по job_id.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import lansync

REPO_DEFAULT = "svitlodash/SvitloDASH"
BRANCH_DEFAULT = "main"
# Які префікси з репо відповідають локальній теці сервера (ROOT).
# Репо має структуру: update/<server files>, Windows 11/..., macOS-swift/...
# Ми оновлюємо лише серверну частину (те, що у lansync allowlist).
REPO_PREFIX = "update/"

_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


class GitUpdateError(RuntimeError):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


def _headers(token: str = "") -> dict[str, str]:
    h = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "SvitloDash-Updater",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    tok = (token or os.getenv("GITHUB_TOKEN") or os.getenv("SVITLO_GITHUB_TOKEN") or "").strip()
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return h


def _get_json(url: str, token: str = "", timeout: float = 20.0) -> Any:
    req = urllib.request.Request(url, headers=_headers(token))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="ignore")[:300]
        except Exception:
            pass
        if e.code == 403 and "rate limit" in body.lower():
            raise GitUpdateError("Ліміт GitHub API вичерпано. Спробуйте пізніше.", True) from e
        if e.code == 404:
            raise GitUpdateError("Репозиторій або гілку не знайдено (404).", False) from e
        raise GitUpdateError(f"GitHub API помилка {e.code}.", True) from e
    except Exception as e:  # noqa: BLE001
        raise GitUpdateError(f"Не вдалося звʼязатися з GitHub: {e}", True) from e


def _get_bytes(url: str, token: str = "", timeout: float = 60.0) -> bytes:
    req = urllib.request.Request(url, headers=_headers(token))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception as e:  # noqa: BLE001
        raise GitUpdateError(f"Не вдалося завантажити файл: {e}", True) from e


def git_blob_hash(data: bytes, algo: str = "sha1") -> str:
    h = hashlib.new(algo)
    h.update(b"blob " + str(len(data)).encode() + b"\0" + data)
    return h.hexdigest()


def git_blob_sha1(data: bytes) -> str:
    # Backward-compat name; actual algo chosen by caller when comparing.
    return git_blob_hash(data, "sha1")


def _hash_for_remote(data: bytes, remote_sha: str) -> str:
    algo = "sha256" if len((remote_sha or "").strip()) == 64 else "sha1"
    return git_blob_hash(data, algo)


def local_blob_sha1(path: Path) -> str:
    return git_blob_sha1(path.read_bytes())


def _local_map(root: Path) -> dict[str, dict[str, Any]]:
    """rel_path -> {sha1,sha256,size} для керованих файлів."""
    out: dict[str, dict[str, Any]] = {}
    for rel in lansync.iter_allowed_files(Path(root)):
        p = Path(root) / rel
        try:
            data = p.read_bytes()
        except OSError:
            continue
        out[rel] = {
            "sha1": git_blob_hash(data, "sha1"),
            "sha256": git_blob_hash(data, "sha256"),
            "size": len(data),
        }
    return out


def _local_matches(remote_sha: str, loc: dict[str, Any]) -> bool:
    algo = "sha256" if len((remote_sha or "").strip()) == 64 else "sha1"
    return str(loc.get(algo) or "") == remote_sha


def _remote_map(repo: str, branch: str, token: str = "") -> tuple[str, dict[str, dict[str, Any]]]:
    """Return (commit_sha, rel_path -> {sha1,size,repo_path}) for allowed server files.

    Supports two repo layouts: files at repo root (serve.py, app/...) or under update/ prefix."""
    ref = _get_json(f"https://api.github.com/repos/{repo}/commits/{branch}", token)
    sha = str((ref or {}).get("sha") or "")
    if not sha:
        raise GitUpdateError("Не вдалося отримати останній коміт гілки.", True)
    tree = _get_json(f"https://api.github.com/repos/{repo}/git/trees/{sha}?recursive=1", token)
    if not isinstance(tree, dict) or "tree" not in tree:
        raise GitUpdateError("Не вдалося прочитати дерево файлів репозиторію.", True)
    out: dict[str, dict[str, Any]] = {}
    for item in tree.get("tree") or []:
        if not isinstance(item, dict) or item.get("type") != "blob":
            continue
        pth = str(item.get("path") or "")
        rel = None
        # Variant 1: files under update/ (old layout)
        if pth.startswith(REPO_PREFIX):
            cand = pth[len(REPO_PREFIX):]
            if lansync.is_allowed(cand):
                rel = cand
        # Variant 2: files at repo root (current layout)
        if rel is None and lansync.is_allowed(pth):
            rel = pth
        if not rel:
            continue
        # do not overwrite if already found
        if rel in out:
            continue
        out[rel] = {
            "sha1": str(item.get("sha") or ""),
            "size": int(item.get("size") or 0),
            "repo_path": pth,
        }
    return sha, out


def plan_update(root: Path, repo: str = REPO_DEFAULT, branch: str = BRANCH_DEFAULT, token: str = "") -> dict[str, Any]:
    local = _local_map(root)
    remote_sha, remote = _remote_map(repo, branch, token)
    changed: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    removed: list[str] = []
    download_bytes = 0
    for rel, meta in remote.items():
        loc = local.get(rel)
        if loc is None:
            added.append({"path": rel, "size": meta["size"], "sha1": meta["sha1"]})
            download_bytes += meta["size"]
        elif not _local_matches(meta["sha1"], loc):
            changed.append({"path": rel, "size": meta["size"], "oldSize": loc["size"], "sha1": meta["sha1"]})
            download_bytes += meta["size"]
    for rel in local:
        if rel not in remote:
            removed.append(rel)
    changed.sort(key=lambda x: x["path"])
    added.sort(key=lambda x: x["path"])
    removed.sort()
    local_ver = _read_local_version(root)
    remote_ver = _read_remote_version(repo, remote_sha, token)
    return {
        "ok": True,
        "repo": repo,
        "branch": branch,
        "remoteSha": remote_sha,
        "remoteShort": remote_sha[:7],
        "localVersion": local_ver,
        "remoteVersion": remote_ver,
        "changed": changed,
        "added": added,
        "removed": removed,
        "totalFiles": len(changed) + len(added) + len(removed),
        "downloadBytes": download_bytes,
        "upToDate": (len(changed) + len(added) + len(removed)) == 0,
    }


def _read_local_version(root: Path) -> str:
    try:
        t = (root / "static" / "dashboard.html").read_text(encoding="utf-8", errors="ignore")[:65536]
        import re
        m = re.search(r"app-version:\s*(\d+\.\d+\.\d+)", t)
        return m.group(1) if m else ""
    except Exception:
        return ""


def _read_remote_version(repo: str, sha: str, token: str = "") -> str:
    # читаємо лише dashboard.html (raw) перші 64KB — дешево
    url = f"https://raw.githubusercontent.com/{repo}/{sha}/update/static/dashboard.html"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SvitloDash-Updater", "Range": "bytes=0-65535"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            t = resp.read().decode("utf-8", errors="ignore")
        import re
        m = re.search(r"app-version:\s*(\d+\.\d+\.\d+)", t)
        return m.group(1) if m else ""
    except Exception:
        return ""


def _new_job(plan: dict[str, Any]) -> str:
    jid = "gu_" + hashlib.sha256(f"{time.time()}:{os.getpid()}:{id(plan)}".encode()).hexdigest()[:16]
    job = {
        "id": jid,
        "state": "running",  # running|done|error
        "phase": "prepare",  # prepare|download|verify|backup|apply|cleanup|done|error
        "message": "Підготовка…",
        "currentFile": "",
        "doneFiles": 0,
        "totalFiles": int(plan.get("totalFiles") or 0),
        "downloadedBytes": 0,
        "totalBytes": int(plan.get("downloadBytes") or 0),
        "percent": 0,
        "error": None,
        "result": None,
        "startedAt": time.time(),
        "finishedAt": None,
    }
    with _jobs_lock:
        _jobs[jid] = job
    return jid


def get_job(jid: str) -> dict[str, Any] | None:
    with _jobs_lock:
        job = _jobs.get(jid)
        return dict(job) if job else None


def _set_job(jid: str, **kw: Any) -> None:
    with _jobs_lock:
        job = _jobs.get(jid)
        if not job:
            return
        job.update(kw)
        total = int(job.get("totalFiles") or 0)
        done = int(job.get("doneFiles") or 0)
        phase = job.get("phase")
        # прогрес: download/apply займають основну частину
        if phase in ("prepare",):
            pct = 2
        elif phase in ("download", "verify"):
            pct = 5 + int(70 * done / total) if total else 70
        elif phase in ("backup", "apply"):
            pct = 75 + int(20 * done / total) if total else 90
        elif phase in ("cleanup", "done"):
            pct = 100
        else:
            pct = int(job.get("percent") or 0)
        job["percent"] = max(0, min(100, pct))


def start_apply(root: Path, plan: dict[str, Any], token: str = "") -> str:
    jid = _new_job(plan)
    t = threading.Thread(target=_run_apply, args=(jid, root, plan, token), daemon=True)
    t.start()
    return jid


def _run_apply(jid: str, root: Path, plan: dict[str, Any], token: str) -> None:
    repo = str(plan.get("repo") or REPO_DEFAULT)
    sha = str(plan.get("remoteSha") or "")
    if not sha:
        _set_job(jid, state="error", phase="error", message="Немає SHA коміту.", error="missing sha", finishedAt=time.time())
        return
    to_download = list(plan.get("changed") or []) + list(plan.get("added") or [])
    to_remove = list(plan.get("removed") or [])
    backup_dir = root / "updates" / f"git-backup-{time.strftime('%Y%m%d-%H%M%S')}-{sha[:7]}"
    downloaded: list[tuple[str, Path, bytes, str]] = []  # (rel, tmp_path, data, expected_sha1)
    applied: list[str] = []
    removed: list[str] = []
    try:
        _set_job(jid, phase="download", message="Завантаження змінених файлів…", doneFiles=0, totalFiles=len(to_download))
        tmp_root = Path(os.path.join(tempfile_dir(root), f"gitupd-{jid}"))
        tmp_root.mkdir(parents=True, exist_ok=True)
        dl_bytes = 0
        for i, item in enumerate(to_download, 1):
            rel = str(item["path"])
            repo_path = REPO_PREFIX + rel
            _set_job(jid, phase="download", currentFile=rel, doneFiles=i - 1,
                     message=f"Завантаження: {rel}", downloadedBytes=dl_bytes)
            # raw.githubusercontent.com — без base64, зручно для бінарних/великих
            raw_url = f"https://raw.githubusercontent.com/{repo}/{sha}/{repo_path}"
            data = _get_bytes(raw_url, token=token, timeout=60.0)
            dl_bytes += len(data)
            # verify hash (git blob sha1/sha256 depending on remote)
            expected = str(item.get("sha1") or "")
            actual = _hash_for_remote(data, expected) if expected else git_blob_hash(data, "sha256")
            tmp = tmp_root / (hashlib.sha256(rel.encode()).hexdigest() + ".tmp")
            tmp.write_bytes(data)
            downloaded.append((rel, tmp, data, actual))
            _set_job(jid, doneFiles=i, downloadedBytes=dl_bytes, currentFile=rel,
                     message=f"Завантажено {i}/{len(to_download)}: {rel}")

        _set_job(jid, phase="verify", message="Перевірка цілісності…", currentFile="", doneFiles=len(to_download))
        expected_sizes = {str(x["path"]): int(x.get("size") or 0) for x in to_download}
        expected_sha1 = {str(x["path"]): str(x.get("sha1") or "") for x in to_download}
        for rel, _tmp, data, actual in downloaded:
            exp = expected_sizes.get(rel)
            if exp is not None and exp != len(data):
                raise GitUpdateError(f"Розмір файлу не збігається: {rel}", True)
            exp_sha = expected_sha1.get(rel) or ""
            if exp_sha and actual != exp_sha:
                raise GitUpdateError(f"Контрольна сума не збігається: {rel}", True)

        _set_job(jid, phase="backup", message="Створення резервної копії…", doneFiles=0, totalFiles=len(to_download) + len(to_remove))
        backup_dir.mkdir(parents=True, exist_ok=True)
        backed = 0
        for rel, _tmp, _data, _actual in downloaded:
            dst = (root / rel)
            if dst.is_file():
                b = backup_dir / rel
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, b)
            backed += 1
            _set_job(jid, phase="backup", doneFiles=backed, currentFile=rel, message=f"Резервна копія: {rel}")
        for rel in to_remove:
            dst = (root / rel)
            if dst.is_file():
                b = backup_dir / rel
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, b)
            backed += 1
            _set_job(jid, phase="backup", doneFiles=backed, currentFile=rel, message=f"Резервна копія: {rel}")

        _set_job(jid, phase="apply", message="Застосування оновлення…", doneFiles=0, totalFiles=len(to_download) + len(to_remove))
        done_apply = 0
        for rel, _tmp, data, _actual in downloaded:
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp_write = dst.with_suffix(dst.suffix + ".tmp")
            tmp_write.write_bytes(data)
            os.replace(tmp_write, dst)
            applied.append(rel)
            done_apply += 1
            _set_job(jid, phase="apply", doneFiles=done_apply, currentFile=rel, message=f"Застосовано: {rel}")
        for rel in to_remove:
            dst = root / rel
            if dst.is_file():
                dst.unlink()
                removed.append(rel)
            done_apply += 1
            _set_job(jid, phase="apply", doneFiles=done_apply, currentFile=rel, message=f"Видалено: {rel}")

        # маркер
        local_ver = _read_local_version(root)
        try:
            (root / ".git-update-marker").write_text(f"{sha}|{local_ver}", encoding="utf-8")
        except Exception:
            pass

        _set_job(jid, phase="cleanup", message="Завершення…", currentFile="")
        try:
            shutil.rmtree(tmp_root, ignore_errors=True)
        except Exception:
            pass

        _set_job(jid, state="done", phase="done", message="Оновлення успішно встановлено.",
                 currentFile="", doneFiles=len(to_download) + len(to_remove),
                 totalFiles=len(to_download) + len(to_remove),
                 percent=100, finishedAt=time.time(),
                 result={"applied": applied, "removed": removed, "backupDir": str(backup_dir),
                         "remoteSha": sha, "remoteShort": sha[:7], "version": local_ver})
    except Exception as e:  # noqa: BLE001
        # rollback
        try:
            if backup_dir.is_dir():
                for rel in applied:
                    b = backup_dir / rel
                    dst = root / rel
                    if b.is_file():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(b, dst)
                for rel in removed:
                    b = backup_dir / rel
                    dst = root / rel
                    if b.is_file():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(b, dst)
        except Exception:
            pass
        msg = str(e) if str(e) else "Невідома помилка"
        _set_job(jid, state="error", phase="error", message=f"Помилка: {msg}",
                 error=msg, finishedAt=time.time(), currentFile="")


def tempfile_dir(root: Path) -> str:
    d = root / "updates" / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)
