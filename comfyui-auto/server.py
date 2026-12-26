"""Iguana Studio's server-side functions, plus the two plain routes that are still HTTP.

Since the pytincture switch-over (PYTINCTURE_PLAN.md Phase 5) the page is `appcode/` and
the server is `service.py`. What lives here:
  * functions the BFFs call — list_checkpoints(), list_loras(), gallery() (the old server
    gallery, read only: a browser can copy it; the gallery itself is the browser's),
    list_prompts()/save_prompt()/delete_prompt() — plain functions, no routes;
  * routes that stay plain HTTP: GET /outputs/{f} (a file of the old gallery) and the
    /debug tools. service.py copies them in front of pytincture's own routes.
The classic page (static/index.html) and its JSON routes (/generate, /job, /checkpoints,
/loras, /gallery, /prompts, /comfy-status) are gone. `python server.py` runs service.py.
"""

import sys
import json
import time
import threading
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import FileResponse

sys.path.insert(0, str(Path(__file__).parent))
import client
import userdata
from workflows import text2img
from workflows.defaults import base_of

app = FastAPI(title="Iguana Studio")

BASE_DIR   = Path(__file__).parent
TEMP_DIR   = BASE_DIR / "temp"
# Durable app data (bind-mounted, so it survives a rebuild): saved prompts, and
# finished outputs until their browser has them (services/held.py). userdata.gallery_dir() is
# where run.py saves, and where the page's outputs were before they moved to the browser.
DATA_DIR   = BASE_DIR / "data"
PROMPTS_FILE = DATA_DIR / "saved-prompts.json"

TEMP_DIR.mkdir(exist_ok=True)
DATA_DIR.mkdir(exist_ok=True)

# What counts as a generated file: what the old gallery lists and serves.
MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4"}

# ── routes ───────────────────────────────────────────────────────────────────

def list_checkpoints():
    """Return installed checkpoints as [{name, base}], sorted alphabetically.

    The base ships with each entry so the frontend can group the picker without
    re-deriving the classification from the filename — see defaults.base_of().
    """
    import requests as req
    try:
        r = req.get(f"{client.COMFY_URL}/object_info/CheckpointLoaderSimple", timeout=5)
        r.raise_for_status()
        names = r.json()["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
        out = [{"name": n, "base": base_of(n)} for n in names]
    except Exception as e:
        return {"checkpoints": [], "error": str(e)}
    # GGUF FLUX diffusion models (models/unet) are pickable too: workflows/flux.py loads
    # a .gguf split, with the shared clip_l/t5xxl/ae files. Kontext is an edit model —
    # it lives in Edit mode, not in the text-to-image picker. Best-effort: no ComfyUI-GGUF
    # node simply means no GGUF entries.
    try:
        r = req.get(f"{client.COMFY_URL}/object_info/UnetLoaderGGUF", timeout=5)
        r.raise_for_status()
        ggufs = r.json()["UnetLoaderGGUF"]["input"]["required"]["unet_name"][0]
        out += [{"name": n, "base": "FLUX"} for n in ggufs
                if base_of(n) == "FLUX" and "kontext" not in n.lower()]
    except Exception:
        pass
    # Z-Image and FLUX.2 diffusion models (models/diffusion_models): UNETLoader lists them,
    # and workflows/zimage.py / flux2.py load them with their text encoder and VAE. Only
    # those names: the same list holds WAN, ACE-Step and others that are no text-to-image
    # model for this picker.
    try:
        r = req.get(f"{client.COMFY_URL}/object_info/UNETLoader", timeout=5)
        r.raise_for_status()
        unets = r.json()["UNETLoader"]["input"]["required"]["unet_name"][0]
        out += [{"name": n, "base": base_of(n)} for n in unets
                if base_of(n) in ("Z-Image", "FLUX.2")]
    except Exception:
        pass
    return {"checkpoints": sorted(out, key=lambda c: c["name"].lower())}


def list_loras():
    """Return LoRA filenames available in ComfyUI, sorted alphabetically.

    Same shape as /checkpoints: ComfyUI reports installed LoRAs as the enum of
    LoraLoader's lora_name input, so the node definition is the inventory.
    """
    import requests as req
    try:
        r = req.get(f"{client.COMFY_URL}/object_info/LoraLoader", timeout=5)
        r.raise_for_status()
        names = r.json()["LoraLoader"]["input"]["required"]["lora_name"][0]
        return {"loras": sorted(names)}
    except Exception as e:
        return {"loras": [], "error": str(e)}


@app.get("/debug/nodes")
def debug_nodes():
    """List all node class names ComfyUI knows about."""
    import requests as req
    try:
        r = req.get(f"{client.COMFY_URL}/object_info", timeout=5)
        return {"nodes": sorted(r.json().keys())}
    except Exception as e:
        return {"error": str(e)}


@app.post("/debug/workflow")
async def debug_workflow(
    task: str = Form(...),
    prompt: str = Form("a test prompt"),
):
    """Dry-run a minimal workflow and return what would be sent + any error."""
    import json
    try:
        if task == "text2img":
            wf = text2img.build(prompt=prompt)
        elif task == "pulid":
            wf = {"error": "pulid needs reference photos — test via the GUI"}
        else:
            wf = {"error": f"use task=text2img for quick test"}
        return {"workflow": wf}
    except Exception as e:
        return {"error": str(e)}


def gallery():
    """Return all output files sorted newest-first. A gallery not made yet is empty."""
    files = []
    d = userdata.gallery_dir()
    if not d.is_dir():
        return files
    from services import meta

    with_settings = meta.names()
    for p in d.iterdir():
        if p.is_file() and p.suffix.lower() in MEDIA_SUFFIXES:
            files.append({"name": p.name, "mtime": p.stat().st_mtime, "size": p.stat().st_size,
                          "meta": p.name in with_settings})
    files.sort(key=lambda x: x["mtime"], reverse=True)
    return files


@app.get("/outputs/{filename}")
def get_output(filename: str):
    # Prevent path traversal — only serve files directly in the gallery folder
    path = userdata.gallery_dir() / Path(filename).name
    if path.suffix.lower() not in MEDIA_SUFFIXES or not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path)


# ── entry point ──────────────────────────────────────────────────────────────


# ── saved prompts ────────────────────────────────────────────────────────────
# A saved prompt is the sidebar: the manual text, the modifier dropdowns, and the
# negative prompt — keyed by a name the user picks. Not the checkpoint, LoRAs or
# sampler numbers: those belong to a mode, and reloading a prompt shouldn't silently
# swap the model out from under it. Stored server-side rather than in localStorage so
# they outlive a cleared browser and are the same in every browser.
# The page decides which field ids exist; the server only bounds sizes and shapes.
_prompts_lock = threading.Lock()
PROMPT_NAME_MAX = 80
PROMPT_FIELD_MAX = 4000
PROMPT_FIELDS_MAX = 40


def _read_prompts() -> list[dict]:
    try:
        data = json.loads(PROMPTS_FILE.read_text())
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_prompts(items: list[dict]) -> None:
    # Atomic: a torn write would lose every saved prompt, not just the new one.
    tmp = PROMPTS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1))
    tmp.replace(PROMPTS_FILE)


def list_prompts():
    """Saved prompts, most recently saved first."""
    return {"prompts": sorted(_read_prompts(), key=lambda p: p.get("saved", 0), reverse=True)}


def save_prompt(body: dict):
    """Save (or overwrite, by name) one prompt: {name, fields: {id: value}}."""
    name = str(body.get("name") or "").strip()
    fields = body.get("fields")
    if not name or len(name) > PROMPT_NAME_MAX:
        raise HTTPException(status_code=400, detail=f"A name is required (up to {PROMPT_NAME_MAX} characters).")
    if not isinstance(fields, dict) or len(fields) > PROMPT_FIELDS_MAX:
        raise HTTPException(status_code=400, detail="fields must be an object of field id → value.")
    clean = {}
    for k, v in fields.items():
        if not isinstance(k, str) or not isinstance(v, str) or len(k) > 40 or len(v) > PROMPT_FIELD_MAX:
            raise HTTPException(status_code=400, detail=f"Bad field: {str(k)[:40]!r}")
        clean[k] = v
    entry = {"name": name, "fields": clean, "saved": time.time()}
    with _prompts_lock:
        items = [p for p in _read_prompts() if p.get("name") != name]
        items.append(entry)
        _write_prompts(items)
    return {"ok": True, "prompt": entry}


def delete_prompt(name: str):
    with _prompts_lock:
        items = _read_prompts()
        kept = [p for p in items if p.get("name") != name]
        if len(kept) == len(items):
            raise HTTPException(status_code=404, detail="No saved prompt by that name.")
        _write_prompts(kept)
    return {"ok": True}


if __name__ == "__main__":
    # Kept for muscle memory: the server is service.py now (pytincture + these routes).
    import runpy

    runpy.run_path(str(BASE_DIR / "service.py"), run_name="__main__")
