"""What ran and who asked for it: one JSON line when a job starts and one when it ends, in
`data/jobs.log` and in the container's log. Never the prompt, the file names or the pictures.

`by` is services.who's name, "" for a request with none. The page is never shown this.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "jobs.log"
MAX_BYTES = 1024 * 1024                      # then it becomes jobs.log.1, and the one before that goes
SIZES = ("width", "height", "length", "steps")
_LOCK = threading.Lock()


def note(event: str, job_id: str, task: str, by: str = "", params: dict | None = None, **more) -> None:
    """Never raises: a full disk must not cost anyone their job."""
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, "job": job_id, "task": task, "by": by,
           **{k: params[k] for k in SIZES if params and k in params}, **more}
    line = json.dumps(row)
    print(f"job {line}", flush=True)
    try:
        with _LOCK:
            PATH.parent.mkdir(parents=True, exist_ok=True)
            if PATH.exists() and PATH.stat().st_size > MAX_BYTES:
                PATH.replace(PATH.with_name(PATH.name + ".1"))
            with open(PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError as exc:
        print(f"  (the job log could not be written: {exc})")
