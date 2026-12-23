"""What each output was made with: ``<gallery>/.meta/<file>.json``, one per output.

Written when a job finishes, read by "Reuse settings" and the viewer's settings line,
deleted with its output. It sits in the user's gallery folder, not in ``data/`` with the
thumbnails: a thumbnail can be made again, the settings of an image cannot. ``.meta`` is a
folder, and the gallery lists files only, so it never shows up as an output.

A record::

    {"v": 1, "task": "text2img", "created": 1766500000.0,
     "settings": {...},   # what the server ran with; "seed" is the seed actually used
     "ui": {"mode": "generate", "values": {id: value}, "loras": [...]}}

``ui`` is the page's own control values. The page decides which ids exist, as it does for
saved prompts; the server only bounds sizes and shapes (`clean_ui`).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import userdata

DIR = ".meta"
VERSION = 1
MAX_BYTES = 256 * 1024          # a record is ~1 KB; anything far past that is not ours
UI_VALUES_MAX = 80
UI_KEY_MAX = 40
UI_VALUE_MAX = 4000
UI_LORAS_MAX = 32

# The fields each task actually uses, out of the one form the page sends for all of them.
TASK_FIELDS = {
    "text2img": ("prompt", "negative", "checkpoint", "width", "height", "steps", "cfg", "seed", "loras"),
    "img2img": ("prompt", "negative", "checkpoint", "denoise", "steps", "cfg", "seed", "loras"),
    "pulid": ("prompt", "checkpoint", "width", "height", "steps", "cfg", "seed",
              "weight", "start_at", "end_at", "loras"),
    "kontext": ("prompt", "cfg", "steps", "seed"),
    "img2vid": ("prompt", "negative", "width", "height", "length", "fps", "steps", "cfg", "shift", "seed"),
    "video": ("prompt", "negative", "width", "height", "length", "fps", "steps", "cfg", "shift", "seed"),
}


def clean_ui(ui) -> dict:
    """The page's control values, bounded. Anything of the wrong shape is dropped, not
    refused: the settings are a nicety and must never fail a job."""
    if not isinstance(ui, dict):
        return {}
    out: dict = {"mode": str(ui.get("mode") or "")[:UI_KEY_MAX], "values": {}}
    values = ui.get("values")
    if isinstance(values, dict):
        for k, v in list(values.items())[:UI_VALUES_MAX]:
            if isinstance(k, str) and len(k) <= UI_KEY_MAX and isinstance(v, (str, int, float)):
                out["values"][k] = str(v)[:UI_VALUE_MAX]
    loras = ui.get("loras")
    if isinstance(loras, list):
        out["loras"] = []
        for e in loras[:UI_LORAS_MAX]:
            try:
                out["loras"].append({"name": str(e["name"])[:300], "strength": float(e["strength"])})
            except (KeyError, TypeError, ValueError):
                continue
    return out


def record(task: str, fields: dict, ui=None) -> dict:
    keys = TASK_FIELDS.get(task, ())
    return {"v": VERSION, "task": task, "created": time.time(),
            "settings": {k: fields[k] for k in keys if k in fields},
            "ui": clean_ui(ui)}


def _dir() -> Path:
    return userdata.gallery_dir() / DIR


def _file(name: str) -> Path:
    # Path(name).name: a crafted name can't reach outside the folder (as for /outputs/).
    return _dir() / (Path(name).name + ".json")


def write(name: str, rec: dict) -> None:
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    dst = _file(name)
    tmp = dst.with_name(f"{dst.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    tmp.replace(dst)


def read(name: str) -> dict | None:
    """The record for an output still in the gallery, or None."""
    if not name or not (userdata.gallery_dir() / Path(name).name).is_file():
        return None
    p = _file(name)
    try:
        if p.stat().st_size > MAX_BYTES:
            return None
        rec = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def delete(name: str) -> None:
    _file(name).unlink(missing_ok=True)


def names() -> set[str]:
    """The outputs that have a record (one directory listing, for the gallery's flag)."""
    try:
        return {p.name[:-5] for p in _dir().iterdir() if p.name.endswith(".json")}
    except OSError:
        return set()
