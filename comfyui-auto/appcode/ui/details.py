"""How a picture was made, whole enough to make it again: for the gallery's files and the styles' samples."""
from __future__ import annotations

import js

from ui.common import esc, proxy
from ui.shell import MODES, Modal

MODELS = {                                        # models with a page to point at: (name, made by, licence, page)
    "flux-2-klein-4b.safetensors": ("FLUX.2 Klein 4B", "Black Forest Labs", "Apache 2.0",
                                    "https://huggingface.co/black-forest-labs/FLUX.2-klein-4B"),
    "z_image_turbo_bf16.safetensors": ("Z-Image Turbo", "Tongyi-MAI", "Apache 2.0",
                                       "https://huggingface.co/Tongyi-MAI/Z-Image-Turbo"),
    "flux1-schnell-Q4_K_S.gguf": ("FLUX.1 schnell, as a 4-bit GGUF", "Black Forest Labs", "Apache 2.0",
                                  "https://huggingface.co/city96/FLUX.1-schnell-gguf"),
    "juggernautXL_ragnarokBy.safetensors": ("Juggernaut XL Ragnarok", "KandooAI and RunDiffusion", "terms on its page",
                                            "https://civitai.com/models/133005?modelVersionId=1759168"),
}
TEXT_NAMES = {"kontext": "Instruction", "img2vid": "Motion"}


def facts(rows) -> str:
    return "<dl>" + "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in rows if v not in (None, "")) + "</dl>"


def copyable(title: str, text) -> str:
    """ui/common.py's `copy_text` belongs on [data-sg-copy]."""
    return (f'<div class="sg-copy"><div><b>{esc(title)}</b><button type="button" class="ig-btn small" data-sg-copy '
            f'aria-label="Copy the {esc(title.lower())}"><i class="mdi mdi-content-copy"></i>Copy</button></div><p>{esc(text)}</p></div>')


def _num(v) -> str:
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


def _settings(r: dict) -> str:
    guidance = r.get("task") in ("kontext", "pulid") or "flux1" in str(r.get("model") or "").lower()
    parts = [f"{r['width']} × {r['height']}" if r.get("width") and r.get("height") else ""]
    for key, words in (("length", "{} frames"), ("fps", "{} fps"), ("steps", "{} steps"), ("cfg", "guidance {}" if guidance else "CFG {}"),
                       ("denoise", "denoise {}"), ("shift", "shift {}"), ("weight", "likeness {}"), ("start_at", "identity from {}"),
                       ("end_at", "until {}"), ("sampler", "sampler {}"), ("scheduler", "scheduler {}")):
        if r.get(key) is not None:
            parts.append(words.format(_num(r[key])))
    return ", ".join(p for p in parts if p)


def made_html(r: dict) -> str:
    """The recipe: `ui/recipe.py`'s fields, with those of the saved settings."""
    model = str(r.get("model") or "")
    head = ""
    if model in MODELS:
        name, maker, licence, page = MODELS[model]
        head = (f'<p><a href="{esc(page)}" target="_blank" rel="noopener noreferrer">{esc(name)}</a> '
                f'by {esc(maker)} ({esc(licence)})</p>')
    needs = [*(r.get("encoders") or []), *([r["vae"]] if r.get("vae") else []), *(r.get("others") or [])]
    loras = ", ".join(f"{e['name']} ({_num(e['strength'])})" for e in r.get("loras") or [])
    text = copyable(TEXT_NAMES.get(r.get("task"), "Prompt"), r["prompt"]) if r.get("prompt") else ""
    if r.get("negative"):
        text += copyable("Negative prompt", r["negative"])
    elif "negative" in r:
        text += '<p class="ig-dim">No negative prompt was used.</p>'
    return ('<div class="sg-recipe">' + head
            + facts((("Model file", model), ("It also needs", ", ".join(needs)), ("LoRAs", loras), ("Settings", _settings(r))))
            + (copyable("Seed", r["seed"]) if r.get("seed") is not None else "") + text + "</div>")


def open_details(name: str, url: str, video: bool, meta: dict | None, made: dict, style: str, on_act, on_close) -> Modal:
    """The window for one of the gallery's files. `on_act(button)` for a copy or a "use again" button."""
    meta = meta or {}
    settings = meta.get("settings") or {}
    r = {**made, **{k: v for k, v in settings.items() if v not in (None, "", [])}, "task": meta.get("task")}
    if "negative" in made:                       # as it was sent: an empty box can mean the usual negative
        r["negative"] = made["negative"]
    r["model"] = made.get("model") or settings.get("checkpoint")
    ui = meta.get("ui") or {}
    mode, values = str(ui.get("mode") or ""), ui.get("values") or {}
    when = str(js.Date.new(meta["created"] * 1000).toLocaleString()) if meta.get("created") else ""
    media = (f'<video class="sg-big" src="{esc(url)}" controls loop muted></video>' if video else
             f'<img class="sg-big" src="{esc(url)}" alt="">')
    again = "" if mode not in MODES else (
        '<h3>Make more like it</h3><p class="ig-dim">With the same seed, a changed prompt gives a related picture. '
        'A new seed starts afresh with the same settings.</p><div class="ig-btns">'
        '<button type="button" class="ig-btn primary" data-again="same">Use again, same seed</button>'
        '<button type="button" class="ig-btn" data-again="new">Use again, new seed</button></div>')
    subject = values.get("f-extra") if style else ""
    known = any(r.get(k) for k in ("model", "prompt", "seed"))
    html = ('<div class="sg-window"><div class="sg-art"><div class="sg-stay">' + media + '</div></div><div class="sg-text">'
            '<button type="button" class="ig-ibtn ig-x" data-close title="Close" aria-label="Close"><i class="mdi mdi-close"></i></button>'
            f'<div class="ig-kicker">{esc(" · ".join(p for p in (MODES[mode][0] if mode in MODES else "", when) if p) or "Gallery")}</div>'
            f'<h2 class="ig-h1">How this was made</h2><p class="ig-dim sg-file">{esc(name)}</p>'
            + (facts((("Image style", style), ("Subject", subject))) if style else "")
            + (made_html(r) if known else '<p>Nothing about how it was made was saved with this file.</p>') + again + "</div></div>")
    modal = Modal(html, "How this was made", "wide", on_close)
    modal.panel.addEventListener("click", proxy(lambda e: on_act(e.target.closest("[data-sg-copy], [data-again]"))))
    return modal
