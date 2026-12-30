"""The jobs waiting for their turn: whose turn it is, and what of them is on disk.

Each job added has a folder until it ends, ``data/queue/<job id>/``: its source images and
``job.json``, written last, so a folder without one is a job that was never fully added::

    {"v": 1, "id", "person", "browser", "by", "task", "params", "record", "images": [name],
     "added": 1766500000.0, "state": "waiting" | "running", "prompt_id": null}

On disk so that a restart loses no waiting job. It holds prompts and photos, so only the server's
own user can read it, and it goes as soon as the job ends. `person` (who takes turns) and
`browser` (whose page shows the job) never go in a log. Only services/jobs.py uses this.
"""
from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "data" / "queue"
RECORD = "job.json"
VERSION = 1


def order(waiting: list[dict], last_started: dict[str, float]) -> list[str]:
    """The ids of `waiting` in the order they will run if nobody adds anything: one job per
    person in turn. Next is whoever has gone longest since a job of theirs started, someone who
    never had one first; ties go to the oldest job. `waiting` is in the order jobs were added.
    """
    lines: dict[str, list[tuple[int, str]]] = {}
    for n, entry in enumerate(waiting):
        lines.setdefault(entry["person"], []).append((n, entry["id"]))
    # Turns after the first are later than any that was really taken.
    turn = {p: (0, last_started.get(p, 0.0)) for p in lines}
    out: list[str] = []
    while lines:
        person = min(lines, key=lambda p: (turn[p], lines[p][0][0]))
        out.append(lines[person].pop(0)[1])
        turn[person] = (1, float(len(out)))
        if not lines[person]:
            del lines[person]
    return out


def _folder(job_id: str) -> Path:
    """The job's folder. No other name than a job id reaches the disk."""
    if str(uuid.UUID(job_id)) != job_id:
        raise ValueError("not a job id")
    return ROOT / job_id


def _write(entry: dict) -> None:
    d = _folder(entry["id"])
    tmp = d / (RECORD + ".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump({"v": VERSION, **entry}, f, ensure_ascii=False)
    tmp.replace(d / RECORD)


def add(entry: dict, images: list[Path]) -> dict:
    """Keep a job until it ends. Its images are moved in. Returns the entry with their names.
    Raises OSError when it can't be written, and then leaves nothing behind."""
    d = _folder(entry["id"])
    try:
        ROOT.mkdir(parents=True, exist_ok=True)
        d.mkdir(mode=0o700)
        names = []
        for n, src in enumerate(images):
            name = f"{n}{Path(src).suffix.lower()}"
            shutil.move(src, d / name)                  # temp/ may be on another file system
            (d / name).chmod(0o600)
            names.append(name)
        entry = {**entry, "images": names, "state": "waiting", "prompt_id": None}
        _write(entry)
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    return entry


def images(entry: dict) -> list[Path]:
    return [_folder(entry["id"]) / name for name in entry["images"]]


def mark_running(entry: dict) -> None:
    """Before ComfyUI hears of it: a job cut off from here on is not run again."""
    entry["state"] = "running"
    _write(entry)


def set_prompt(entry: dict, prompt_id: str) -> None:
    """ComfyUI's id for the job, to stop it there if the server restarts meanwhile."""
    entry["prompt_id"] = prompt_id
    _write(entry)


def drop(job_id: str) -> None:
    """The job has ended: its prompt and images go. The record goes first, so a job cut off
    halfway through this never comes back without its images."""
    d = _folder(job_id)
    if d.is_dir():
        (d / RECORD).unlink(missing_ok=True)
        shutil.rmtree(d, ignore_errors=True)


def _read(d: Path) -> dict | None:
    try:
        entry = json.loads((d / RECORD).read_text(encoding="utf-8"))
        ok = (entry["v"] == VERSION and entry["id"] == d.name and entry["state"] in ("waiting", "running")
              and all(isinstance(entry[k], str) for k in ("person", "browser", "by", "task"))
              and isinstance(entry["params"], dict) and isinstance(entry["added"], (int, float))
              and all(Path(n).name == n and (d / n).is_file() for n in entry["images"]))
        entry["prompt_id"], entry["record"]             # KeyError if missing
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return entry if ok else None


def load() -> list[dict]:
    """Every job kept, oldest first. What can't be read is deleted. Only for the server's start."""
    out = []
    try:
        folders = [d for d in ROOT.iterdir() if d.is_dir()]
    except OSError:
        return out
    for d in folders:
        try:
            _folder(d.name)
        except ValueError:
            continue                                    # not ours
        entry = _read(d)
        if entry is None:
            print(f"  (a waiting job could not be read and is gone: {d.name})")
            shutil.rmtree(d, ignore_errors=True)
        else:
            out.append(entry)
    return sorted(out, key=lambda e: e["added"])
