"""The jobs this browser is still waiting for: localStorage ``iguana.jobs``.

``[{id, started, seen}]``, shared by every tab, so an output reaches the gallery even if the tab
that asked for it is gone. `seen` is the last sign of life of the tab following the job; one
that has gone quiet (or closed, which clears it) leaves the job to whichever tab looks next.
An id leaves the list when its outputs are saved, or when there will be none.
"""
from __future__ import annotations

import json
import time
import uuid

import js

KEY = "iguana.jobs"
BROWSER = "iguana.browser"
QUIET = 15                       # seconds; the progress stream speaks every 5


def _load() -> list[dict]:
    try:
        data = json.loads(js.localStorage.getItem(KEY) or "[]")
        return [e for e in data if isinstance(e, dict) and e.get("id")] if isinstance(data, list) else []
    except Exception:  # noqa: BLE001 - no storage, or not ours
        return []


def _save(entries: list[dict]) -> None:
    try:
        js.localStorage.setItem(KEY, json.dumps(entries))
    except Exception:  # noqa: BLE001 - no storage: this tab still follows its own job
        pass


_unsaved = ""


def browser_id() -> str:
    """This browser's random id, made once. The server finds the browser's jobs by it, so it is
    as secret as a job id. Without storage it lasts as long as the page."""
    global _unsaved
    try:
        found = js.localStorage.getItem(BROWSER)
        if found:
            return str(found)
        js.localStorage.setItem(BROWSER, _unsaved or str(uuid.uuid4()))
        return str(js.localStorage.getItem(BROWSER))
    except Exception:  # noqa: BLE001 - no storage
        _unsaved = _unsaved or str(uuid.uuid4())
        return _unsaved


def orphans() -> list[str]:
    """Jobs no tab is following, oldest first."""
    now = time.time()
    return [e["id"] for e in _load() if now - float(e.get("seen") or 0) > QUIET]


def known(job_id: str) -> bool:
    return any(e["id"] == job_id for e in _load())


def touch(job_id: str) -> None:
    """This tab has the job in hand (adds it if it is new)."""
    entries, now = _load(), time.time()
    for e in entries:
        if e["id"] == job_id:
            e["seen"] = now
            break
    else:
        entries.append({"id": job_id, "started": now, "seen": now})
    _save(entries)


def let_go(job_id: str) -> None:
    """Not finished with, but nobody is on it now."""
    entries = _load()
    for e in entries:
        if e["id"] == job_id:
            e["seen"] = 0
    _save(entries)


def forget(job_id: str) -> None:
    _save([e for e in _load() if e["id"] != job_id])
