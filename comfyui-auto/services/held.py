"""Finished outputs, held until the browser that asked for them has saved them.

The gallery is the user's own computer (BROWSER_GALLERY_PLAN.md); the server only passes
outputs on. Each job has a folder, ``data/held/<job id>/``: its files, and ``job.json``, written
last, so a folder without one is a job still running, or one a restart cut off::

    {"v": 1, "finished": 1766500000.0, "files": [{"name", "type", "size"}], "meta": {...} | null}

On disk, not in memory: a restart loses no finished work. The browser says when it has
everything (`collect`); what nobody collects goes after HOLD_SECONDS. The job id is a random
UUID that only the page that started the job has, and nothing here lists ids.
"""
from __future__ import annotations

import json
import secrets
import shutil
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "data" / "held"
RECORD = "job.json"
VERSION = 1
HOLD_SECONDS = 24 * 3600
SWEEP_SECONDS = 15 * 60
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
         ".webp": "image/webp", ".mp4": "video/mp4"}


def _folder(job_id: str) -> Path | None:
    """The job's folder, or None if that isn't a job id: no other name reaches the disk."""
    import uuid

    try:
        ok = str(uuid.UUID(job_id)) == job_id
    except (ValueError, AttributeError, TypeError):
        ok = False
    return ROOT / job_id if ok else None


def open_folder(job_id: str) -> Path:
    """An empty folder for a job's outputs."""
    d = _folder(job_id)
    if d is None:
        raise ValueError("not a job id")
    d.mkdir(parents=True, exist_ok=True)
    return d


def namer(task: str):
    """ComfyUI's file name → ours: ``<task>-<yyyymmdd-hhmmss>-<4 hex>.<ext>``. ComfyUI's own
    counter restarts when its folder is emptied, and would then reuse an older image's name."""
    stamp, used = time.strftime("%Y%m%d-%H%M%S"), set()

    def rename(name: str) -> str:
        while True:
            new = f"{task}-{stamp}-{secrets.token_hex(2)}{Path(name).suffix.lower()}"
            if new not in used:
                used.add(new)
                return new
    return rename


def finish(job_id: str, paths: list[Path], meta: dict | None) -> list[dict]:
    """Record a finished job. From here on it can be collected. Returns its files."""
    d = _folder(job_id)
    files = [{"name": p.name, "type": TYPES.get(p.suffix.lower(), "application/octet-stream"),
              "size": p.stat().st_size} for p in paths]
    tmp = d / (RECORD + ".tmp")
    tmp.write_text(json.dumps({"v": VERSION, "finished": time.time(), "files": files, "meta": meta},
                              ensure_ascii=False), encoding="utf-8")
    tmp.replace(d / RECORD)
    return files


def read(job_id: str) -> dict | None:
    """A held job's record, or None: unknown, not finished, collected or expired."""
    d = _folder(job_id)
    if d is None:
        return None
    try:
        rec = json.loads((d / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) and isinstance(rec.get("files"), list) else None


def file(job_id: str, name: str) -> tuple[Path, str] | None:
    """(path, type) of one of a held job's files. Only names in its record exist."""
    for f in (read(job_id) or {}).get("files", []):
        if f["name"] == name:
            p = _folder(job_id) / name
            return (p, f["type"]) if p.is_file() else None
    return None


def drop(job_id: str) -> None:
    """Delete a job's folder, if there is one. The record goes first: cut off halfway, what
    is left is an unfinished folder, never a finished job with files missing."""
    d = _folder(job_id)
    if d is not None and d.is_dir():
        (d / RECORD).unlink(missing_ok=True)
        shutil.rmtree(d, ignore_errors=True)


def sweep(at_start: bool = False, now: float | None = None) -> list[str]:
    """Delete what nobody collected in time; returns those job ids. `at_start` also deletes
    folders without a record, which is only right when no job can be running."""
    now, gone = time.time() if now is None else now, []
    try:
        folders = [d for d in ROOT.iterdir() if d.is_dir() and _folder(d.name)]
    except OSError:
        return gone
    for d in folders:
        rec = read(d.name)
        if rec is None:
            expired = at_start
        else:
            expired = now - float(rec.get("finished") or 0) >= HOLD_SECONDS
        if expired:
            drop(d.name)
            gone.append(d.name)
    return gone


def start_sweeper(on_expired=None) -> None:
    """Sweep now, then every SWEEP_SECONDS. Only from the server's own start: service.py is
    also imported a second time, by the BFF, while jobs are running."""
    sweep(at_start=True)

    def loop():
        while True:
            time.sleep(SWEEP_SECONDS)
            try:
                gone = sweep()
                if on_expired:
                    on_expired(gone)
            except Exception as e:                      # noqa: BLE001 - try again next time
                print(f"  (could not clear old outputs: {e})")

    threading.Thread(target=loop, name="held-sweep", daemon=True).start()
