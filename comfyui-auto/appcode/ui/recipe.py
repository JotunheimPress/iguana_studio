"""What a ComfyUI graph was told to make: files, texts and sampler settings.

Used by the server for every new job (services/jobs.py puts it in the saved settings as `made`) and by
the page for pictures from before that: ComfyUI writes the graph into each PNG. Nothing here may need
a browser.
"""
from __future__ import annotations

import json
import struct

PNG = b"\x89PNG\r\n\x1a\n"
HEAD_BYTES = 1 << 20                              # the graph comes before the picture's own data
OTHER_FILES = ("pulid_file",)


def _inputs(graph: dict, *keys: str) -> list:
    return [n["inputs"][k] for n in graph.values() for k in keys
            if isinstance(n["inputs"].get(k), (str, int, float)) and n["inputs"][k] != ""]


def _said(graph: dict, side: str) -> str | None:
    """The text on the sampler's `side` ("positive" or "negative"), wherever it passes through."""
    node = next((n for n in graph.values() if isinstance(n["inputs"].get(side), list)
                 and ("latent_image" in n["inputs"] or n["class_type"] == "CFGGuider")), None)
    for _ in range(20):
        if node is None:
            return None
        inputs = node["inputs"]
        if node["class_type"] == "ConditioningZeroOut":
            return ""
        for key in ("text", "text_g", "t5xxl"):
            if isinstance(inputs.get(key), str):
                return inputs[key]
        ref = inputs.get(side) if isinstance(inputs.get(side), list) else inputs.get("conditioning")
        node = graph.get(str(ref[0])) if isinstance(ref, list) and ref else None
    return None


def read(graph) -> dict:
    """{"model", "encoders", "vae", "others", "prompt", "negative", "steps", "cfg", "sampler", "scheduler", "seed", "width",
    "height", "loras"}, without what the graph doesn't say. {} for what is no graph."""
    if not isinstance(graph, dict):
        return {}
    graph = {str(k): n for k, n in graph.items() if isinstance(n, dict) and isinstance(n.get("inputs"), dict) and n.get("class_type")}
    if not graph:
        return {}
    samplers = {k: n for k, n in graph.items() if "latent_image" in n["inputs"] or n["class_type"] in (
        "CFGGuider", "KSamplerSelect", "RandomNoise", "Flux2Scheduler")}

    def first(values):
        return values[0] if values else None
    empty = {k: n for k, n in graph.items() if n["class_type"].startswith("Empty")}
    out = {
        "model": first(_inputs(graph, "unet_name", "ckpt_name")),
        "encoders": _inputs(graph, "clip_name", "clip_name1", "clip_name2"),
        "vae": first(_inputs(graph, "vae_name")),
        "others": _inputs(graph, *OTHER_FILES),
        "loras": [{"name": n["inputs"]["lora_name"], "strength": n["inputs"].get("strength_model", 1)} for n in graph.values()
                  if isinstance(n["inputs"].get("lora_name"), str)],
        "prompt": _said(graph, "positive"), "negative": _said(graph, "negative"),
        "steps": first(_inputs(samplers, "steps")),
        "cfg": first(_inputs(graph, "guidance") or _inputs(samplers, "cfg")),
        "sampler": first(_inputs(samplers, "sampler_name")),
        "scheduler": first(_inputs(samplers, "scheduler")) or ("flux2" if any(
            n["class_type"] == "Flux2Scheduler" for n in graph.values()) else None),
        "seed": first(_inputs(samplers, "seed", "noise_seed")),
        "width": first(_inputs(empty, "width")), "height": first(_inputs(empty, "height")),
    }
    return {k: v for k, v in out.items() if v is not None and v != []}


def from_png(head: bytes) -> dict:
    """`read` for the graph in a PNG's first bytes, and the picture's own size."""
    if head[:8] != PNG or len(head) < 24:
        return {}
    width, height = struct.unpack(">II", head[16:24])
    at, made = 8, {}
    while at + 8 <= len(head):
        size, kind = struct.unpack(">I4s", head[at:at + 8])
        data = head[at + 8:at + 8 + size]
        if kind == b"IDAT":
            break
        if kind == b"tEXt" and data.startswith(b"prompt\0") and len(data) == size:
            try:
                made = read(json.loads(data[7:].decode("latin-1")))
            except ValueError:
                pass
            break
        at += size + 12
    return {**made, "width": width, "height": height}
