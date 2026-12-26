"""Iguana Studio's server-side functions, plus the two plain routes that are still HTTP.

Since the pytincture switch-over (PYTINCTURE_PLAN.md Phase 5) the page is `appcode/` and
the server is `service.py`. What lives here:
  * functions the BFFs call — list_checkpoints(), list_loras(), gallery() (the old server
    gallery, read only: a browser can copy it; the gallery itself is the browser's),
    list_prompts() (the old saved prompts, read only) — plain functions, no routes;
  * routes that stay plain HTTP: GET /outputs/{f} (a file of the old gallery) and the
    /debug tools. service.py copies them in front of pytincture's own routes.
The classic page (static/index.html) and its JSON routes (/generate, /job, /checkpoints,
/loras, /gallery, /prompts, /comfy-status) are gone. `python server.py` runs service.py.
"""

import sys
import json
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
# Durable app data (bind-mounted, so it survives a rebuild): the old saved prompts, and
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


# ── the old saved prompts ────────────────────────────────────────────────────
# Prompts are kept by the browser now (appcode/static/store.js). These are the ones saved on the
# server before that: read only, for a browser to copy.
def _read_prompts() -> list[dict]:
    try:
        data = json.loads(PROMPTS_FILE.read_text())
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def list_prompts():
    """Saved prompts, most recently saved first."""
    return {"prompts": sorted(_read_prompts(), key=lambda p: p.get("saved", 0), reverse=True)}


if __name__ == "__main__":
    # Kept for muscle memory: the server is service.py now (pytincture + these routes).
    import runpy

    runpy.run_path(str(BASE_DIR / "service.py"), run_name="__main__")
