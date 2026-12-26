"""Delete ComfyUI's copy of a video once it is downloaded (see workflows/scratch.py).

run-podman.sh mounts ComfyUI's `output/iguana` folder, and only that, at IGUANA_COMFY_VIDEOS. When it
is not set (ComfyUI on another machine, or a host run) the copy stays. Never raises: the video itself
is safe by then, and a file left behind is no reason to fail the job.
"""
from __future__ import annotations

import os
from pathlib import Path

from workflows.scratch import VIDEO_FOLDER


def discard(item: dict, job_id: str) -> bool:
    """`item`: the {filename, subfolder, type} ComfyUI reported. Only this job's own file goes."""
    root = os.environ.get("IGUANA_COMFY_VIDEOS")
    name = str(item.get("filename") or "")
    if not root or item.get("type") != "output" or item.get("subfolder") != VIDEO_FOLDER:
        return False
    if name != Path(name).name or not job_id or not name.startswith(job_id):
        return False
    try:
        (Path(root) / name).unlink()
        return True
    except OSError as exc:
        print(f"  (ComfyUI's copy of {name} was not deleted: {exc})")
        return False
