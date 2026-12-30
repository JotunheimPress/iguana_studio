"""The Styles screen: every style as a card, and a window for each with what it is for (IMAGE_STYLES_PLAN.md S-9).

It shows one model type at a time, at first the picked model's. Using a style of another type picks a
model of that type too.

The pictures are static/samples/<kind>-<look>-<type>.webp, and samples.json there says how each was made: the files, texts,
settings and seed that ComfyUI wrote into the original picture. Draw a picture again, and its entry is written again with it.
`starter` is the simple version for the look's own subject; `simple` and `ai` are the two for COMPARED.
"""
from __future__ import annotations

import json

import js

from wapyt import message

from ui.common import by_id, copy_text, esc, proxy, spawn, toast
from ui.shell import Modal
from ui.starters import FOR, LOOKS, starter_id
from ui.style_doc import LABELS, TYPES

FILES = {"FLUX.2": "flux2", "Z-Image": "z-image", "FLUX": "flux", "SDXL": "sdxl"}
NAMES = {"FLUX": "FLUX.1"}                       # the page's other lists say FLUX
MODELS = {                                        # what drew the samples: (name, made by, licence, page)
    "flux-2-klein-4b.safetensors": ("FLUX.2 Klein 4B", "Black Forest Labs", "Apache 2.0",
                                    "https://huggingface.co/black-forest-labs/FLUX.2-klein-4B"),
    "z_image_turbo_bf16.safetensors": ("Z-Image Turbo", "Tongyi-MAI", "Apache 2.0",
                                       "https://huggingface.co/Tongyi-MAI/Z-Image-Turbo"),
    "flux1-schnell-Q4_K_S.gguf": ("FLUX.1 schnell, as a 4-bit GGUF", "Black Forest Labs", "Apache 2.0",
                                  "https://huggingface.co/city96/FLUX.1-schnell-gguf"),
    "juggernautXL_ragnarokBy.safetensors": ("Juggernaut XL Ragnarok", "KandooAI and RunDiffusion", "terms on its page",
                                            "https://civitai.com/models/133005?modelVersionId=1759168"),
}

GUIDE = {
    "editorial-portrait": {
        "subject": "a woman in her sixties with short silver hair",
        "summary": "A calm magazine portrait, head and shoulders, with soft light from one side and a plain grey background.",
        "good": "Faces, author and profile pictures, character headshots.",
        "tip": "Say age, hair, expression and what is worn at the neck: nothing else is in the frame. SDXL tends to smooth skin; "
               "FLUX.2 and Z-Image keep the lines in a face."},
    "full-body-fashion": {
        "subject": "a man in his thirties in a long mustard overcoat",
        "summary": "The whole figure, head to toe with shoes, in a bright empty room where the clothes carry the picture.",
        "good": "Outfits, costume and character sheets, anything where the full figure matters.",
        "tip": "Describe the outfit from top to bottom, shoes included. For another place, pick a Setting under Change parts of the style."},
    "street-documentary": {
        "subject": "a flower seller arranging tulips",
        "summary": "An unposed moment on an everyday street, with the surroundings in focus and a little film grain.",
        "good": "People at work, markets, daily life, places with a story.",
        "tip": "Give the person something to do. “Mending a net” works better than “standing in the street”."},
    "film-still": {
        "subject": "a detective waiting beside a parked car at night",
        "summary": "A wide frame from a film: haze, deep shadow, teal against amber.",
        "good": "Night scenes, suspense, science fiction, story moments.",
        "tip": "Name the time of day and one light in the scene, such as a street lamp or a window. It is dark by design; "
               "for a brighter picture, change the Lighting."},
    "golden-landscape": {
        "subject": "a lone oak on a hill above a winding river",
        "summary": "A wide view in low, warm sun, with long shadows, mist far off and sharpness from front to back.",
        "good": "Nature, travel, places and backdrops.",
        "tip": "Name one main thing and what lies behind it. A short subject can be misread here, so Write prompt helps: see What the AI adds."},
    "product-macro": {
        "subject": "a mechanical wristwatch with a leather strap",
        "summary": "One object, close up on plain grey, with soft light that shows what it is made of.",
        "good": "Objects, jewellery, food, props and game items.",
        "tip": "Name the materials: brass, leather, frosted glass. Lettering on the object usually comes out as nonsense."},
    "painted-fantasy": {
        "subject": "an armored knight facing a dragon",
        "summary": "An oil painting on a grand scale: a full figure, a vast landscape, sunbeams through cloud and visible brushwork.",
        "good": "Heroes, monsters, legends, scenes for a game or a story.",
        "tip": "Say who faces what. Avoid words like “book cover” or “poster”: some models then paint a title on it."},
    "anime-key-art": {
        "subject": "a young adult pilot running toward her aircraft",
        "summary": "Bright anime promotional art with clean lines, cel shading, strong color and movement.",
        "good": "Characters in action, cheerful or heroic scenes.",
        "tip": "Name an action, hair and outfit. Characters look young in this style, so say the age when it matters."},
}
COMPARED = [
    ("golden-landscape", "a stone bridge over a mountain river",
     "The biggest difference: from these few words the simple version on SDXL drew a walled stream. The AI's prompt says the bridge arches over the river."),
    ("street-documentary", "an old fisherman mending a net",
     "Both work. The AI moved in closer, and added a place to sit and worn clothes."),
    ("full-body-fashion", "a tall woman in a long red wool coat",
     "Hardly any difference: the style already says most of it."),
]


def _src(kind: str, look: str, base: str) -> str:
    return f"/istatic/samples/{kind}-{look}-{FILES[base]}.webp"


def type_name(base: str) -> str:
    return NAMES.get(base, base)


def screen_html() -> str:
    return (
        '<div class="ig-page"><div class="ig-hero"><div class="ig-kicker">looks · shots · light</div>'
        '<h1 class="ig-h1 big">Pick a look. <em>Type only the subject.</em></h1>'
        '<p class="ig-lead">A style holds the kind of picture, the shot, the lens, the light and the colors. '
        'You say who or what is in it, and the AI can write the prompt.</p><div class="ig-btns">'
        '<button type="button" class="ig-btn primary" data-sg="new"><i class="mdi mdi-creation-outline"></i>New style</button>'
        '<button type="button" class="ig-btn" data-sg="import"><i class="mdi mdi-upload-outline"></i>Import a style…</button>'
        '<button type="button" class="ig-btn" data-sg="ai"><i class="mdi mdi-compare"></i>What the AI adds</button></div></div>'
        '<div class="ig-pills" id="sg-types" role="group" aria-label="Model type"></div><div id="sg-cards"></div></div>')


def _card(style: dict, mine: bool) -> str:
    look, base = style["look"], style["base"]
    art = (f'<span class="ig-card-letter">{esc(style["name"][:1].upper())}</span>' if mine else
           f'<img src="{_src("starter", look, base)}" alt="">')
    about = ", ".join(p for p in (style["medium"], style["shot"]) if p) if mine else GUIDE[look]["good"]
    return (f'<article class="ig-card"><button type="button" class="ig-card-open" data-sg-open="{esc(style["id"])}" '
            f'aria-label="{esc(style["name"])}"><span class="ig-card-art">{art}</span><span class="ig-card-foot">'
            f'<b>{esc(style["name"])}</b><span>{esc(about)}</span></span></button>'
            f'<button type="button" class="ig-card-pill" data-sg-use="{esc(style["id"])}" '
            f'aria-label="Use {esc(style["name"])}">Use →</button></article>')


def _facts(rows) -> str:
    return "<dl>" + "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in rows if v) + "</dl>"


def _copyable(title: str, text: str) -> str:
    return (f'<div class="sg-copy"><div><b>{esc(title)}</b><button type="button" class="ig-btn small" data-sg-copy '
            f'aria-label="Copy the {esc(title.lower())}"><i class="mdi mdi-content-copy"></i>Copy</button></div><p>{esc(text)}</p></div>')


def _recipe(key: str, r: dict | None) -> str:
    """How one sample was made, whole enough to make it again here or anywhere else."""
    if not r:
        return '<p class="ig-dim">How it was made could not be loaded.</p>'
    name, maker, licence, page = MODELS[r["model"]]
    needs = ", ".join([*r["encoders"], *([r["vae"]] if r["vae"] else [])])
    return (f'<div class="sg-recipe"><p><a href="{esc(page)}" target="_blank" rel="noopener noreferrer">{esc(name)}</a> '
            f'by {esc(maker)} ({esc(licence)})</p>'
            + _facts((("Model file", r["model"]), ("It also needs", needs),
                      ("Settings", f"{r['width']} × {r['height']}, {r['steps']} steps, CFG {r['cfg']:g}, sampler {r['sampler']}, "
                                   f"scheduler {r['scheduler']}"), ("Seed", r["seed"])))
            + _copyable("Prompt", r["prompt"])
            + (_copyable("Negative prompt", r["negative"]) if r["negative"] else
               '<p class="ig-dim">No negative prompt: this model reads none.</p>')
            + f'<button type="button" class="ig-btn" data-sg-recreate="{esc(key)}"><i class="mdi mdi-refresh"></i>Recreate this picture</button></div>')


def _parts(style: dict, subject: str) -> str:
    """Which words of the prompt do what, so that one can be changed and the rest kept."""
    rows = [("Subject", subject)] + [(LABELS[f], v if isinstance(v, str) else ", ".join(v)) for f, v in (
        (f, style[f]) for f in ("medium", "shot", "angle", "setting", "lens", "depth", "film", "lighting", "palette", "mood", "detail"))]
    return ('<details><summary>What each part of the prompt does</summary><p class="ig-dim">Keep them all for the same look. '
            'For your own version, change the subject first, then one part at a time.</p>' + _facts(rows) + "</details>")


def _made_of(s: dict) -> str:
    size = s["settings"]
    parts = [s["medium"], s["shot"], s["angle"], s["lens"], ", ".join(s["lighting"]), ", ".join(s["palette"])]
    return "; ".join(p for p in parts if p) + f". {size['width']} × {size['height']}."


def _window(style: dict, starter: bool, samples: dict) -> str:
    base, more = style["base"], ""
    text = ('<button type="button" class="ig-ibtn ig-x" data-close title="Close" aria-label="Close"><i class="mdi mdi-close"></i></button>'
            f'<div class="ig-kicker">{"Starter" if starter else "Yours"} · for {esc(type_name(base))}</div><h2 class="ig-h1">{esc(style["name"])}</h2>')
    if starter:
        g, look = GUIDE[style["look"]], style["look"]
        others = "".join(f'<button type="button" class="sg-type{" on" if b == base else ""}" data-sg-type="{esc(b)}">'
                         f'<img src="{_src("starter", look, b)}" alt=""><span>{esc(type_name(b))}</span></button>' for b in FOR)
        art = (f'<img class="sg-big" src="{_src("starter", look, base)}" alt="{esc(style["name"])}, drawn by {esc(type_name(base))}">'
               f'<div class="sg-types" role="group" aria-label="The same style for each model type">{others}</div>')
        text += (f'<p class="ig-lead">{esc(g["summary"])}</p>'
                 + _facts((("Good for", g["good"]), ("Tip", g["tip"]))))
        key = f"starter-{look}-{FILES[base]}"
        more = f'<h3>How this picture was made</h3>{_recipe(key, samples.get(key))}{_parts(style, g["subject"])}'
    else:
        art = f'<div class="sg-big sg-letter">{esc(style["name"][:1].upper())}</div>'
        text += _facts((("Made of", _made_of(style)), ("Mood", ", ".join(style["mood"])), ("Details", ", ".join(style["detail"])),
                        ("Kept out", style["negative"])))
    return (f'<div class="sg-window"><div class="sg-art"><div class="sg-stay">{art}</div></div><div class="sg-text">{text}<div class="ig-btns">'
            f'<button type="button" class="ig-btn primary" data-sg-use="{esc(style["id"])}">Use this style</button>'
            f'<button type="button" class="ig-btn" data-sg-edit="{esc(style["id"])}">{"Look inside or copy" if starter else "Edit"}</button>'
            f'</div>{more}</div></div>')


def _ai_window(samples: dict) -> str:
    def recipes(look):
        return "".join(f'<details><summary>{base}, {name}: prompt and settings</summary>{_recipe(key, samples.get(key))}</details>'
                       for base in ("FLUX.2", "SDXL") for kind, name in (("simple", "simple"), ("ai", "written by the AI"))
                       for key in [f"{kind}-{look}-{FILES[base]}"])

    def pair(look, base):
        return "".join(f'<figure><img loading="lazy" src="{_src(kind, look, base)}" alt=""><figcaption>{base}, {name}</figcaption></figure>'
                       for kind, name in (("simple", "simple"), ("ai", "written by the AI")))
    return ('<button type="button" class="ig-ibtn ig-x" data-close title="Close" aria-label="Close"><i class="mdi mdi-close"></i></button>'
            '<div class="ig-pad"><div class="ig-kicker">Write prompt</div><h2 class="ig-h1">What the AI adds</h2>'
            '<p class="ig-lead">The same style, subject and seed: once with the simple version, once with the prompt the AI wrote. '
            'It helps most when a few words can be misread.</p>'
            + "".join(f'<h3>{esc(LOOKS[look]["name"])}: “{esc(subject)}”</h3><p>{esc(text)}</p>'
                      f'<div class="sg-pairs">{pair(look, "FLUX.2")}{pair(look, "SDXL")}</div>{recipes(look)}' for look, subject, text in COMPARED)
            + '<p class="ig-dim">Another model of the same type differs a little.</p></div>')


class StylesScreen:
    def __init__(self, styles, panels, on_use, recreate) -> None:
        self.styles, self.panels = styles, panels
        self.recreate_with = recreate            # async (name, values, seed, what to say): fills the form
        self.samples: dict[str, dict] = {}       # samples.json, read when a window first needs it
        self.on_use = on_use                     # to Generate, once a style is picked
        self.base = ""                           # the model type shown
        self.chosen = False                      # by the user; until then it follows the picked model
        self.modal: Modal | None = None
        self.shown = False

    def mount(self) -> None:
        by_id("sg-cards").parentElement.addEventListener("click", proxy(self._on_click))
        self.styles.on_change = self.render

    def show(self, on: bool) -> None:
        if on and not self.shown:
            self.chosen = False
        self.shown = on
        if on:
            spawn(self._load(), "sample recipes")
        self.render()
        if not on and self.modal:
            self.modal.close()

    def render(self) -> None:
        if not self.shown:
            return
        own = self.styles.mine.values()
        types = [b for b in TYPES if b in FOR or b == self.styles.base() or any(s["base"] == b for s in own)]
        if not self.chosen and self.styles.base():
            self.base = self.styles.base()
        if self.base not in types:
            self.base = types[0]
        by_id("sg-types").innerHTML = "".join(
            f'<button type="button" class="ig-pill{" on" if b == self.base else ""}" data-sg-type="{esc(b)}">{esc(type_name(b))}'
            f'{" · your model" if b == self.styles.base() else ""}</button>' for b in types)

        def section(title, styles, mine):
            return (f'<div class="ig-section-h"><h2>{title}</h2><span>{len(styles)}</span></div>'
                    f'<div class="ig-grid">{"".join(_card(s, mine) for s in styles)}</div>') if styles else ""
        html = (section("Yours", [s for s in own if s["base"] == self.base], True)
                + section("Starters", [s for s in self.styles.starters.values() if s["base"] == self.base], False))
        by_id("sg-cards").innerHTML = html or (
            f'<div class="ig-empty">There are no starters for {esc(type_name(self.base))}. Make a style of your own, or pick another model type.</div>')

    def _on_click(self, ev) -> None:
        def hit(name):
            el = ev.target.closest(f"[{name}]")
            return str(el.getAttribute(name)) if el else ""
        act = hit("data-sg")
        if act == "new":
            spawn(self.styles.new(self.base), "new style")
        elif act == "import":
            by_id("import-input").click()
        elif act == "ai":
            spawn(self.compare(), "what the AI adds")
        elif hit("data-sg-type"):
            self.base, self.chosen = hit("data-sg-type"), True
            self.render()
        elif hit("data-sg-use"):
            spawn(self.use(hit("data-sg-use")), "use style")
        elif hit("data-sg-open"):
            spawn(self.open(self.styles.find(hit("data-sg-open"))), "open style")

    async def _load(self) -> None:
        if not self.samples:
            try:
                r = await js.fetch("/istatic/samples/samples.json")
                self.samples = json.loads(str(await r.text())) if r.ok else {}
            except Exception as exc:  # noqa: BLE001 - the window says so, and the next one asks again
                js.console.warn(f"[iguana] samples.json: {exc}")

    async def _ready(self) -> bool:
        """May a window open now? Not a second one, and not once the screen was left while the recipes came."""
        await self._load()
        return self.shown and not (self.modal and self.modal.is_open)

    async def compare(self) -> None:
        if not await self._ready():
            return
        self.modal = Modal(_ai_window(self.samples), "What the AI adds", "wide")
        self.modal.panel.addEventListener("click", proxy(lambda e: self._in_window(e, "")))

    async def open(self, style: dict | None) -> None:
        """The style's own window."""
        if not style or not await self._ready():
            return
        self.modal = Modal(_window(style, style["id"] in self.styles.starters, self.samples), style["name"], "wide")
        self.modal.panel.addEventListener("click", proxy(lambda e, look=style["look"]: self._in_window(e, look)))

    def _in_window(self, ev, look: str) -> None:
        kind, use, edit, copy, again = (ev.target.closest(f"[data-sg-{n}]") for n in ("type", "use", "edit", "copy", "recreate"))
        if kind:                                 # the same look for another model type, in the same window
            self.base, self.chosen = str(kind.getAttribute("data-sg-type")), True
            self.render()
            self.modal.panel.innerHTML = _window(self.styles.find(starter_id(look, self.base)), True, self.samples)
        elif use:
            spawn(self.use(str(use.getAttribute("data-sg-use"))), "use style")
        elif edit:
            style = self.styles.find(str(edit.getAttribute("data-sg-edit")))
            self.modal.close()
            if style:
                self.styles.on_edit(style)

        elif copy:
            spawn(copy_text(str(copy.closest(".sg-copy").querySelector("p").textContent)), "copy")
        elif again:
            spawn(self.recreate(str(again.getAttribute("data-sg-recreate"))), "recreate")

    async def recreate(self, key: str) -> None:
        """Fill Generate's form with everything a sample was made with; the user presses Generate."""
        r, (kind, rest) = self.samples[key], key.split("-", 1)
        base = next(b for b in FOR if rest.endswith("-" + FILES[b]))
        look = rest.removesuffix("-" + FILES[base])
        subject = GUIDE[look]["subject"] if kind == "starter" else next(s for n, s, _ in COMPARED if n == look)
        title = LOOKS[look]["name"]
        if not self.styles.base():
            await message.alert("The models aren't here yet. Is ComfyUI running? The top bar says.", title=title)
            return
        by = "ai" if kind == "ai" else "simple"
        values = {"f-extra": subject, "st-style": starter_id(look, base), "st-prompt": r["prompt"], "st-negative": r["negative"],
                  "st-by": by, "st-neg-by": by, "g-width": r["width"], "g-height": r["height"]}
        said = "The form is as it was for this picture. Press Generate to draw it; a seed of -1 gives new ones."
        if r["model"] in self.panels.ckpts:
            values |= {"g-checkpoint": r["model"], "g-steps": r["steps"], "g-cfg": r["cfg"]}
        else:                                    # its steps and CFG would be wrong for another one
            name = self.panels.first_of(base)
            if not name:
                await message.alert(f"This picture needs a model for {type_name(base)}, and none is installed.", title=title)
                return
            conf = self.panels.ckpts[name].get("config") or {}
            values |= {"g-checkpoint": name} | {f"g-{k}": conf[k] for k in ("steps", "cfg") if k in conf}
            said = f"{MODELS[r['model']][0]} isn't installed, so {name.rsplit('.', 1)[0]} is picked: expect a different picture."
        self.modal.close()
        await self.recreate_with(f"the sample “{title}”", values, r["seed"], said)

    async def use(self, style_id: str) -> None:
        style, note = self.styles.find(style_id), ""
        if not style:
            return
        if not self.styles.base():
            await message.alert("The models aren't here yet. Is ComfyUI running? The top bar says.", title=style["name"])
            return
        if style["base"] != self.styles.base():
            name = self.panels.pick_type(style["base"])
            if not name:
                await message.alert(f"This style is for {type_name(style['base'])}, and no model of that type is installed.",
                                    title=style["name"])
                return
            note = f" The model is now {name.rsplit('.', 1)[0]}."
        if self.modal:
            self.modal.close()
        self.styles.offered = None
        self.styles.pick(style)
        self.on_use()
        toast(f"{style['name']} is picked.{note} Type a subject.")
        by_id("f-extra").focus()
