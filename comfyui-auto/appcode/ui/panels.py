"""The five modes' control bars — ports of the classic page's ctrl-* sections.

Per-checkpoint tuning is split in two, as on the classic page, so a reload never throws the
user's own numbers away:
  * `_apply_ui()` — architecture only (CFG ↔ Guidance label, negative hidden for FLUX); safe
    on every boot.
  * `_apply_config()` — also stamps the recommended w/h/steps/CFG (from the server,
    services.models); only on an explicit model change, or a first visit with nothing saved.

The checkpoint selects fill asynchronously, so their saved value is restored from the state
blob once the list arrives — and an empty select never overwrites a saved choice.

Every image preview (Refine/Edit/Animate source, Person reference thumbnails) is a data: URL via
FileReader: pytincture's CSP has no `blob:` in img-src, so URL.createObjectURL is blocked.

Animate sends an EMPTY negative on purpose: the server then uses workflows/video.py's
NEGATIVE_VIDEO, which was tuned by measurement not to suppress motion. The classic page sent
the Generate panel's image negative here (a box Animate doesn't even show), overriding it.
"""
from __future__ import annotations

import js
from pyodide.ffi import to_js

from bff.studio import Studio
from ui.common import by_id, esc, load_state, proxy, save_state

BASE_ORDER = ["FLUX.2", "Z-Image", "FLUX", "SDXL", "SD 1.5"]
NUMERIC = {
    "g": ["g-width", "g-height", "g-steps", "g-cfg"],
    "r": ["r-steps", "r-cfg"],
    "p": ["p-width", "p-height", "p-steps", "p-cfg"],
}
# Fields this module persists (shared with the classic page's PERSIST_IDS).
PANEL_IDS = ["g-width", "g-height", "g-steps", "g-cfg", "g-seed",
             "r-denoise", "r-steps", "r-cfg", "r-seed", "neg-prompt",
             "p-width", "p-height", "p-steps", "p-cfg", "p-seed", "p-weight", "p-start", "p-end",
             "k-instruction", "k-guidance", "k-steps", "k-seed",
             "v-motion", "v-length", "v-fps", "v-size", "v-steps", "v-cfg", "v-shift", "v-seed"]
SOURCE_MODES = ("refine", "edit", "animate")
MODE_PREFIX = {"generate": "g", "refine": "r", "person": "p", "edit": "k", "animate": "v"}
MODE_IDS = ("generate", "person", "refine", "edit", "animate")
ASYNC_IDS = ["g-checkpoint", "r-checkpoint", "p-checkpoint"]
# Person runs PuLID-FLUX, which patches FLUX.1 only — its picker lists just that base.
PERSON_BASE = "FLUX"
# Identity sliders: element id -> (label span id, decimals).
SLIDERS = {"r-denoise": ("denoise-val", 2), "k-guidance": ("k-guidance-val", 1),
           "p-weight": ("p-weight-val", 2), "p-start": ("p-start-val", 2),
           "p-end": ("p-end-val", 2)}


def _num(id_, value, mn, mx, step, width):
    return (f'<input type="number" id="{id_}" value="{value}" min="{mn}" max="{mx}" step="{step}"'
            f' style="width:{width}px">')


def panels_html() -> str:
    return (
        '<div class="controls-bar">'
        '<div id="ctrl-generate" class="ctrl-section">'
        '<div class="ctrl-group"><label>Model</label><select id="g-checkpoint"><option value="">Loading…</option></select></div>'
        f'<div class="ctrl-group"><label>Width</label>{_num("g-width", 1024, 256, 2048, 64, 72)}</div>'
        f'<div class="ctrl-group"><label>Height</label>{_num("g-height", 1024, 256, 2048, 64, 72)}</div>'
        f'<div class="ctrl-group"><label>Steps</label>{_num("g-steps", 25, 1, 150, 1, 58)}</div>'
        f'<div class="ctrl-group"><label id="g-cfg-label">CFG</label>{_num("g-cfg", 7, 0.1, 100, 0.5, 58)}</div>'
        f'<div class="ctrl-group"><label>Seed (-1=random)</label>{_num("g-seed", -1, -1, 4294967295, 1, 112)}</div>'
        '<div class="ctrl-group neg-group" id="neg-group"><span class="neg-toggle" id="neg-toggle">▾ Negative prompt</span>'
        '<div id="neg-wrap"><textarea id="neg-prompt" rows="2" placeholder="negative prompt…"></textarea></div></div>'
        '</div>'
        '<div id="ctrl-refine" class="ctrl-section hidden">'
        + _source("refine") +
        '<div class="ctrl-group"><label>Model</label><select id="r-checkpoint"><option value="">Loading…</option></select></div>'
        '<div class="ctrl-group"><label>Denoise <span id="denoise-val">0.65</span></label>'
        '<input type="range" id="r-denoise" min="0.1" max="1.0" step="0.05" value="0.65" class="denoise"></div>'
        f'<div class="ctrl-group"><label>Steps</label>{_num("r-steps", 25, 1, 150, 1, 58)}</div>'
        f'<div class="ctrl-group"><label id="r-cfg-label">CFG</label>{_num("r-cfg", 7, 0.1, 100, 0.5, 58)}</div>'
        f'<div class="ctrl-group"><label>Seed (-1=random)</label>{_num("r-seed", -1, -1, 4294967295, 1, 112)}</div>'
        '</div>'
        # Person (PuLID-FLUX)
        '<div id="ctrl-person" class="ctrl-section hidden">'
        '<div class="ctrl-group"><label>Model</label><select id="p-checkpoint"><option value="">Loading…</option></select></div>'
        f'<div class="ctrl-group"><label>Width</label>{_num("p-width", 1024, 512, 2048, 64, 72)}</div>'
        f'<div class="ctrl-group"><label>Height</label>{_num("p-height", 1024, 512, 2048, 64, 72)}</div>'
        f'<div class="ctrl-group"><label>Steps</label>{_num("p-steps", 20, 1, 60, 1, 58)}</div>'
        f'<div class="ctrl-group"><label id="p-cfg-label">Guidance</label>{_num("p-cfg", 3.5, 1, 10, 0.1, 58)}</div>'
        f'<div class="ctrl-group"><label>Seed (-1=random)</label>{_num("p-seed", -1, -1, 4294967295, 1, 112)}</div>'
        '<div class="ctrl-group" title="How strongly the reference face is imposed. 0.8–1.0 for a close likeness; lower lets the prompt change more.">'
        '<label>Likeness <span id="p-weight-val">1.00</span></label>'
        '<input type="range" id="p-weight" min="0" max="1.5" step="0.05" value="1.0" class="slider"></div>'
        '<div class="ctrl-group" title="When during sampling the identity switches on. Starting later (0.1–0.3) leaves the pose, framing and style to the prompt.">'
        '<label>Identity from <span id="p-start-val">0.00</span></label>'
        '<input type="range" id="p-start" min="0" max="0.9" step="0.05" value="0" class="slider"></div>'
        '<div class="ctrl-group" title="When the identity switches off again. Below 1.0 lets the final steps refine freely.">'
        '<label>until <span id="p-end-val">1.00</span></label>'
        '<input type="range" id="p-end" min="0.1" max="1" step="0.05" value="1" class="slider"></div>'
        '<div class="ctrl-group"><label>Reference photos</label>'
        '<div class="dropzone" id="person-dropzone"><div class="icon">📷</div><p>Click or drag photos</p></div>'
        '<input type="file" id="person-upload-input" multiple accept="image/*" hidden></div>'
        '<div class="ctrl-group hidden" id="person-thumbs-col"><label>Loaded (<span id="person-count">0</span>)'
        ' — click to remove</label><div class="thumb-strip" id="person-thumbs"></div></div>'
        '<div class="ctrl-group"><label class="tip-label">Tip</label><span class="tip">'
        'One clear, front-facing photo is enough; a few varied ones help. Describe the scene, '
        'not the face — the face comes from the photos.</span></div>'
        '</div>'
        # Edit (Flux Kontext)
        '<div id="ctrl-edit" class="ctrl-section hidden">'
        + _source("edit") +
        '<div class="ctrl-group grow"><label>Instruction</label><textarea id="k-instruction" rows="2" '
        'placeholder="change the background to a snowy mountain…"></textarea></div>'
        '<div class="ctrl-group"><label>Guidance <span id="k-guidance-val">2.5</span></label>'
        '<input type="range" id="k-guidance" min="1.0" max="5.0" step="0.1" value="2.5" class="slider"></div>'
        f'<div class="ctrl-group"><label>Steps</label>{_num("k-steps", 20, 1, 60, 1, 58)}</div>'
        f'<div class="ctrl-group"><label>Seed (-1=random)</label>{_num("k-seed", -1, -1, 4294967295, 1, 112)}</div>'
        '</div>'
        # Animate (WAN 2.2 TI2V 5B)
        '<div id="ctrl-animate" class="ctrl-section hidden">'
        + _source("animate") +
        '<div class="ctrl-group grow"><label>Motion</label><textarea id="v-motion" rows="2" '
        'placeholder="she raises her right hand and touches her shoulder…"></textarea></div>'
        '<div class="ctrl-group"><label>Length <span id="v-length-val">81f · 3.4s</span></label>'
        f'{_num("v-length", 81, 5, 121, 4, 64)}</div>'
        f'<div class="ctrl-group"><label>FPS</label>{_num("v-fps", 24, 1, 60, 1, 58)}</div>'
        '<div class="ctrl-group"><label>Size</label><select id="v-size">'
        '<option value="1280x704" selected>1280×704 (native)</option><option value="960x544">960×544</option>'
        '<option value="704x1280">704×1280 (portrait)</option><option value="640x640">640×640</option></select></div>'
        f'<div class="ctrl-group"><label>Steps</label>{_num("v-steps", 30, 1, 80, 1, 58)}</div>'
        f'<div class="ctrl-group"><label>CFG</label>{_num("v-cfg", 5, 0.1, 20, 0.5, 58)}</div>'
        f'<div class="ctrl-group"><label>Shift</label>{_num("v-shift", 8, 1, 20, 0.5, 58)}</div>'
        f'<div class="ctrl-group"><label>Seed (-1=random)</label>{_num("v-seed", -1, -1, 4294967295, 1, 112)}</div>'
        '</div>'
        '</div>')


def ids_for(mode: str) -> list[str]:
    """Every control a mode owns: its model picker first, then its PANEL_IDS, and the
    negative box for the two modes that show it."""
    prefix = MODE_PREFIX[mode]
    ids = [i for i in PANEL_IDS if i.startswith(prefix + "-")]
    if f"{prefix}-checkpoint" in ASYNC_IDS:
        ids.insert(0, f"{prefix}-checkpoint")
    if mode in ("generate", "refine"):
        ids.append("neg-prompt")
    return ids


def _source(prefix: str) -> str:
    return ('<div class="ctrl-group"><label>Source image</label><div class="src-pick">'
            f'<div class="refine-placeholder" id="{prefix}-placeholder" title="Click to upload">+</div>'
            f'<img id="{prefix}-thumb" class="refine-thumb hidden" alt="source" title="Click to change">'
            f'<input type="file" id="{prefix}-upload-input" accept="image/*" hidden>'
            f'<span id="{prefix}-name" class="src-name"></span></div></div>')


def snap_length(raw, fps) -> tuple[int, str]:
    """Mirror of workflows/video.clamp_length() for the label: 4n+1 within 5–121, rounded down."""
    try:
        n = int(float(raw))
    except (TypeError, ValueError):
        n = 81
    try:
        f = max(int(float(fps)), 1)
    except (TypeError, ValueError):
        f = 24
    n = ((max(5, min(n, 121)) - 1) // 4) * 4 + 1
    return n, f"{n}f · {n / f:.1f}s"


def _read_data_url(file, on_done) -> None:
    reader = js.FileReader.new()
    reader.onload = proxy(lambda _e: on_done(str(reader.result)))
    reader.readAsDataURL(file)


class Panels:
    def __init__(self, on_prompt_change=None) -> None:
        self.ckpts: dict[str, dict] = {}       # name -> {base, config}
        self.sources: dict = {m: None for m in SOURCE_MODES}   # mode -> picked JS File
        self.person_files: list = []           # JS Files, in the order added
        self.default_negative = ""
        self.on_prompt_change = on_prompt_change or (lambda: None)
        self.on_model = lambda: None           # Generate's model was changed by the user
        self.show_negative = True              # off while an image style has its own box

    @property
    def refine_file(self):
        return self.sources["refine"]

    def mount(self) -> None:
        state = load_state()
        for fid in PANEL_IDS:
            if fid in state and by_id(fid):
                by_id(fid).value = str(state[fid])
        for sid in SLIDERS:
            self._slider_label(sid)
        self._length_label()
        bar = by_id("ctrl-generate").parentElement
        bar.addEventListener("input", proxy(self._on_input))
        bar.addEventListener("change", proxy(self._on_change))
        by_id("neg-toggle").addEventListener("click", proxy(
            lambda e: by_id("neg-wrap").classList.toggle("open")))
        for mode in SOURCE_MODES:
            self._wire_source(mode)
        dz = by_id("person-dropzone")
        dz.addEventListener("click", proxy(lambda e: by_id("person-upload-input").click()))
        dz.addEventListener("dragover", proxy(self._on_dragover))
        dz.addEventListener("dragleave", proxy(lambda e: dz.classList.remove("drag")))
        dz.addEventListener("drop", proxy(self._on_drop))
        by_id("person-upload-input").addEventListener("change", proxy(
            lambda e: self._add_person(by_id("person-upload-input").files)))
        by_id("person-thumbs").addEventListener("click", proxy(self._on_thumb))

    def show(self, mode: str) -> None:
        for m in MODE_IDS:
            by_id(f"ctrl-{m}").classList.toggle("hidden", mode != m)

    # --- persistence ---------------------------------------------------------------------
    def _on_input(self, ev) -> None:
        tid = str(ev.target.id)
        if tid in SLIDERS:
            self._slider_label(tid)
        elif tid in ("v-length", "v-fps"):
            self._length_label()
        if tid in PANEL_IDS:
            save_state({tid: str(ev.target.value)})
        if tid in ("k-instruction", "v-motion"):
            self.on_prompt_change()              # these ARE the prompt in Edit/Animate

    def _slider_label(self, sid: str) -> None:
        label, places = SLIDERS[sid]
        by_id(label).textContent = f"{float(by_id(sid).value):.{places}f}"

    def _length_label(self) -> None:
        _, text = snap_length(by_id("v-length").value, by_id("v-fps").value)
        by_id("v-length-val").textContent = text

    def _on_change(self, ev) -> None:
        tid = str(ev.target.id)
        if tid in ASYNC_IDS and str(ev.target.value):
            save_state({tid: str(ev.target.value)})
            self._apply_config(str(ev.target.value), tid[0])      # explicit change
            if tid == "g-checkpoint":
                self.on_model()
        elif tid in PANEL_IDS:
            save_state({tid: str(ev.target.value)})

    # --- checkpoints -------------------------------------------------------------------
    async def load_checkpoints(self) -> None:
        r = await Studio().checkpoints_async()
        cps = (r or {}).get("checkpoints") or []
        self.ckpts = {c["name"]: c for c in cps}
        self.default_negative = str((r or {}).get("negative") or "")
        neg = by_id("neg-prompt")
        state = load_state()
        if "neg-prompt" not in state and not str(neg.value) and self.default_negative:
            neg.value = self.default_negative
        seen = {c["base"] for c in cps}
        order = [b for b in BASE_ORDER if b in seen] + sorted(seen - set(BASE_ORDER))
        html = "".join(
            f'<optgroup label="{esc(base)}">' + "".join(
                f'<option value="{esc(c["name"])}">{esc(_label(c["name"]))}</option>'
                for c in cps if c["base"] == base) + "</optgroup>"
            for base in order) or '<option value="">ComfyUI offline</option>'
        for sid in ("g-checkpoint", "r-checkpoint"):
            sel = by_id(sid)
            sel.innerHTML = html
            if state.get(sid) in self.ckpts:
                sel.value = state[sid]
        self._fill_person(cps, state)
        for sid, prefix in (("g-checkpoint", "g"), ("r-checkpoint", "r"), ("p-checkpoint", "p")):
            ckpt = str(by_id(sid).value)
            if all(str(state.get(f, "")) != "" for f in NUMERIC[prefix]):
                self._apply_ui(ckpt, prefix)
            else:
                self._apply_config(ckpt, prefix)

    def _fill_person(self, cps: list, state: dict) -> None:
        """Person's picker: FLUX.1 models only, dev first (PuLID was trained on it)."""
        flux = sorted((c["name"] for c in cps if c["base"] == PERSON_BASE),
                      key=lambda n: ("dev" not in n.lower(), n.lower()))
        sel = by_id("p-checkpoint")
        sel.innerHTML = "".join(f'<option value="{esc(n)}">{esc(_label(n))}</option>'
                                for n in flux) or '<option value="">No FLUX.1 model installed</option>'
        if state.get("p-checkpoint") in flux:
            sel.value = state["p-checkpoint"]

    def base_of(self, ckpt: str) -> str:
        c = self.ckpts.get(ckpt)
        if c:
            return c["base"]
        low = ckpt.lower()
        if "flux2" in low or "flux-2" in low or "flux.2" in low or "flux_2" in low:
            return "FLUX.2"
        if "z_image" in low or "zimage" in low or "z-image" in low:
            return "Z-Image"
        return "FLUX" if "flux" in low else "SDXL" if "xl" in low else "SD 1.5"

    def first_of(self, base: str) -> str:
        """Generate's first model of this type, or "" when there is none."""
        return next((n for n in (str(o.value) for o in by_id("g-checkpoint").options) if n and self.base_of(n) == base), "")

    def pick_type(self, base: str) -> str:
        """Pick `first_of`, as the user would. Its name, or "" when there is none."""
        sel, name = by_id("g-checkpoint"), self.first_of(base)
        if name:
            sel.value = name
            save_state({"g-checkpoint": name})
            self._apply_config(name, "g")
            self.on_model()
        return name

    def reads_negative(self, ckpt: str) -> bool:
        """FLUX never takes a negative; others say so in their config (Z-Image Turbo, FLUX.2 Dev
        and Klein distilled)."""
        conf = (self.ckpts.get(ckpt) or {}).get("config") or {}
        return self.base_of(ckpt) != "FLUX" and conf.get("neg") is not False

    def own_negative(self, shown: bool) -> None:
        self.show_negative = shown
        self._apply_ui(str(by_id("g-checkpoint").value), "g")

    def put(self, values: dict) -> None:
        """Set controls to these values, and remember them."""
        values = {k: str(v) for k, v in values.items()}
        for k, v in values.items():
            by_id(k).value = v
        save_state(values)

    def _apply_ui(self, ckpt: str, prefix: str) -> None:
        flux = self.base_of(ckpt) == "FLUX"
        conf = (self.ckpts.get(ckpt) or {}).get("config") or {}
        by_id(f"{prefix}-cfg-label").textContent = (
            "Guidance" if flux else conf.get("cfg_label") or "CFG")
        if prefix == "g":
            by_id("neg-group").classList.toggle("hidden", not (self.show_negative and self.reads_negative(ckpt)))

    def _apply_config(self, ckpt: str, prefix: str) -> None:
        self._apply_ui(ckpt, prefix)
        conf = (self.ckpts.get(ckpt) or {}).get("config")
        if not conf:
            return
        if prefix in ("g", "p"):
            values = {f"{prefix}-width": conf["w"], f"{prefix}-height": conf["h"],
                      f"{prefix}-steps": conf["steps"], f"{prefix}-cfg": conf["cfg"]}
        else:
            values = {"r-steps": conf["steps"], "r-cfg": conf["cfg"]}
        for fid, v in values.items():
            by_id(fid).value = str(v)
        save_state({k: str(v) for k, v in values.items()})

    # --- single-image sources (Refine / Edit / Animate) -----------------------------------
    def _wire_source(self, mode: str) -> None:
        pick = proxy(lambda e: by_id(f"{mode}-upload-input").click())
        by_id(f"{mode}-placeholder").addEventListener("click", pick)
        by_id(f"{mode}-thumb").addEventListener("click", pick)
        by_id(f"{mode}-upload-input").addEventListener("change", proxy(lambda e: self._on_source(mode)))

    def set_source(self, mode: str, name: str, blob) -> None:
        """Gallery → Refine/Edit/Animate: an image of the user's, uploaded like a picked file."""
        by_id(f"{mode}-upload-input").value = ""
        self._use_source(mode, js.File.new(to_js([blob]), name, to_js(
            {"type": str(blob.type)}, dict_converter=js.Object.fromEntries)))

    def _on_source(self, mode: str) -> None:
        files = by_id(f"{mode}-upload-input").files
        if not files.length:
            return
        self._use_source(mode, files.item(0))

    def _use_source(self, mode: str, f) -> None:
        self.sources[mode] = f
        by_id(f"{mode}-name").textContent = str(f.name)

        def show(url):
            img = by_id(f"{mode}-thumb")
            img.src = url
            img.classList.remove("hidden")
            by_id(f"{mode}-placeholder").classList.add("hidden")

        _read_data_url(f, show)

    # --- Person reference photos -----------------------------------------------------------
    def _on_dragover(self, ev) -> None:
        ev.preventDefault()
        by_id("person-dropzone").classList.add("drag")

    def _on_drop(self, ev) -> None:
        ev.preventDefault()
        by_id("person-dropzone").classList.remove("drag")
        self._add_person(ev.dataTransfer.files)

    def _add_person(self, files) -> None:
        for i in range(files.length):
            f = files.item(i)
            if str(f.type).startswith("image/"):
                self.person_files.append({"file": f, "url": ""})
        by_id("person-upload-input").value = ""          # same file can be added again
        self._render_person()
        for entry in self.person_files:
            if not entry["url"]:
                _read_data_url(entry["file"], lambda url, e=entry: self._thumb_ready(e, url))

    def _thumb_ready(self, entry, url) -> None:
        entry["url"] = url
        self._render_person()

    def _render_person(self) -> None:
        by_id("person-thumbs").innerHTML = "".join(
            f'<img data-i="{i}" src="{esc(e["url"])}" title="Click to remove" alt="">'
            if e["url"] else f'<span class="thumb-wait" data-i="{i}"></span>'
            for i, e in enumerate(self.person_files))
        by_id("person-count").textContent = str(len(self.person_files))
        by_id("person-thumbs-col").classList.toggle("hidden", not self.person_files)

    def _on_thumb(self, ev) -> None:
        i = ev.target.getAttribute("data-i")
        if i is not None and str(i).isdigit():
            self.person_files.pop(int(i))
            self._render_person()

    def files_for(self, mode: str) -> list:
        """The JS Files a mode uploads, in order."""
        if mode == "person":
            return [e["file"] for e in self.person_files]
        f = self.sources.get(mode)
        return [f] if f else []

    # --- reuse settings -----------------------------------------------------------------
    def values(self, mode: str) -> dict:
        """The mode's controls as they stand, saved with its outputs."""
        return {i: str(by_id(i).value or "") for i in ids_for(mode)}

    def apply(self, mode: str, values: dict, seed=None) -> list[str]:
        """Put saved values back into a mode's controls; `seed` (the one actually used)
        replaces a saved -1. Returns notes about anything that could not be restored.

        A model or option that is no longer offered leaves the control as it is. The
        numbers are the saved ones, so only `_apply_ui` runs (labels, negative box) —
        `_apply_config` would stamp the model's recommended numbers over them."""
        prefix, notes, patch = MODE_PREFIX[mode], [], {}
        for i in ids_for(mode):
            el = by_id(i)
            if i not in values or not el:
                continue
            want, was = str(values[i]), str(el.value)
            el.value = want
            if el.tagName == "SELECT" and str(el.value) != want:
                el.value = was
                if i in ASYNC_IDS and want:
                    notes.append(f"{_label(want)} is not installed, so the model was left as it is.")
                continue
            patch[i] = str(el.value)
        if seed is not None and by_id(f"{prefix}-seed"):
            by_id(f"{prefix}-seed").value = str(seed)
            patch[f"{prefix}-seed"] = str(seed)
        if f"{prefix}-checkpoint" in ASYNC_IDS:
            self._apply_ui(str(by_id(f"{prefix}-checkpoint").value), prefix)
        for sid in SLIDERS:
            if sid in patch:
                self._slider_label(sid)
        if mode == "animate":
            self._length_label()
        save_state(patch)
        return notes

    # --- what a mode sends ------------------------------------------------------------
    def fields(self, mode: str) -> dict:
        def val(i):
            return str(by_id(i).value or "")
        neg = val("neg-prompt").strip()
        if mode == "generate":
            return {"negative": neg, "checkpoint": val("g-checkpoint"), "width": val("g-width"),
                    "height": val("g-height"), "steps": val("g-steps"), "cfg": val("g-cfg"),
                    "seed": val("g-seed")}
        if mode == "refine":
            return {"negative": neg, "checkpoint": val("r-checkpoint"), "denoise": val("r-denoise"),
                    "steps": val("r-steps"), "cfg": val("r-cfg"), "seed": val("r-seed")}
        if mode == "person":
            # FLUX takes no negative; `cfg` carries guidance, as for FLUX in Generate.
            return {"checkpoint": val("p-checkpoint"), "width": val("p-width"),
                    "height": val("p-height"), "steps": val("p-steps"), "cfg": val("p-cfg"),
                    "seed": val("p-seed"), "weight": val("p-weight"),
                    "start_at": val("p-start"), "end_at": val("p-end")}
        if mode == "edit":
            # Guidance rides on `cfg` (the server's convention); sampler CFG is pinned to 1.
            return {"cfg": val("k-guidance"), "steps": val("k-steps"), "seed": val("k-seed")}
        if mode == "animate":
            w, _, h = val("v-size").partition("x")
            length, _ = snap_length(val("v-length"), val("v-fps"))
            return {"negative": "", "width": w, "height": h, "length": length, "fps": val("v-fps"),
                    "steps": val("v-steps"), "cfg": val("v-cfg"), "shift": val("v-shift"),
                    "seed": val("v-seed")}
        return {}


def _label(filename: str) -> str:
    import re

    return re.sub(r"[_-]+", " ", re.sub(r"\.(safetensors|ckpt|pt|bin|gguf)$", "", filename, flags=re.I))
