"""The style guide: what each starter is for, with a picture for each model type (IMAGE_STYLES_PLAN.md S-9).

The pictures are static/samples/<kind>-<look>-<type>.webp, all drawn from SEED with the models in DRAWN_WITH:
`starter` is the simple version for the look's own subject; `simple` and `ai` are the two for COMPARED.
"""
from __future__ import annotations

import js

from ui.common import by_id, esc, page_inert, proxy, toast
from ui.starters import FOR, LOOKS, starter_id

FILES = {"FLUX.2": "flux2", "Z-Image": "z-image", "FLUX": "flux", "SDXL": "sdxl"}
NAMES = {"FLUX": "FLUX.1"}                       # the page's other lists say FLUX
DRAWN_WITH = "FLUX.2 Klein 4B, Z-Image Turbo, FLUX.1 schnell and Juggernaut XL"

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
        "tip": "Name one main thing and what lies behind it. A short subject can be misread here, so Write prompt helps: see the bridge below."},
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


def _picture(kind: str, look: str, base: str, label: str, mark: bool = False) -> str:
    src = f"/istatic/samples/{kind}-{look}-{FILES[base]}.webp"
    alt = f"{LOOKS[look]['name']}, {label}"
    w, h = LOOKS[look]["size"]                   # holds its place until it is loaded
    return (f'<figure class="sg-pic{" sg-mine" if mark else ""}" data-base="{esc(base)}"><a href="{src}" target="_blank" rel="noopener">'
            f'<img loading="lazy" width="{w}" height="{h}" src="{src}" alt="{esc(alt)}"></a><figcaption>{esc(label)}</figcaption></figure>')


def _look(look: str) -> str:
    g, d = GUIDE[look], LOOKS[look]
    made_of = "; ".join(p for p in (d["shot"], d.get("lens", ""), ", ".join(d["lighting"])) if p)
    w, h = d["size"]
    return (
        f'<section class="sg-look" id="sg-{look}"><div class="sg-head"><h3>{esc(d["name"])}</h3>'
        f'<button class="se-btn" data-sg-use="{look}">Use this style</button></div><p class="sg-summary">{esc(g["summary"])}</p>'
        f'<div class="sg-pics">{"".join(_picture("starter", look, b, NAMES.get(b, b)) for b in FOR)}</div>'
        f'<dl><dt>Good for</dt><dd>{esc(g["good"])}</dd><dt>Tip</dt><dd>{esc(g["tip"])}</dd>'
        f'<dt>Made of</dt><dd>{esc(made_of)}. {w} × {h}.</dd><dt>Subject typed</dt><dd>{esc(g["subject"])}</dd></dl></section>')


def _compared(look: str, subject: str, text: str) -> str:
    pics = "".join(_picture(kind, look, base, f"{base}, {name}") for base in ("FLUX.2", "SDXL")
                   for kind, name in (("simple", "simple"), ("ai", "written by the AI")))
    return f'<h4>{esc(LOOKS[look]["name"])}: “{esc(subject)}”</h4><p>{esc(text)}</p><div class="sg-pics">{pics}</div>'


def _html() -> str:
    jump = "".join(f'<button class="sg-jump" data-sg-to="sg-{k}">{esc(d["name"])}</button>' for k, d in LOOKS.items())
    return (
        '<div class="se-panel sg-panel" role="dialog" aria-modal="true" aria-labelledby="sg-title">'
        '<div class="se-top"><h2 id="sg-title">Style guide</h2><span class="se-base" id="sg-base"></span>'
        '<button class="iv-btn iv-close" id="sg-close" title="Close" aria-label="Close">✕</button></div>'
        f'<div class="sg-nav">{jump}<button class="sg-jump" data-sg-to="sg-ai">What Write prompt adds</button></div>'
        '<div class="se-body" id="sg-body"><p class="sg-intro">A style is the look; you type only the subject. These are the starters, '
        f'each drawn from the short subject under it. The models were {esc(DRAWN_WITH)}; another model of the same type differs a little. '
        'Click a picture to see it larger.</p>'
        + "".join(map(_look, LOOKS)) +
        '<section class="sg-look" id="sg-ai"><h3>What Write prompt adds</h3><p class="sg-summary">The same style, subject and seed, with the '
        'simple version and with the prompt the AI wrote. It helps most when a few words can be misread.</p>'
        + "".join(_compared(*c) for c in COMPARED) + '</section></div></div>')


class StyleGuide:
    def __init__(self, styles) -> None:
        self.styles, self.back_to, self.el = styles, None, None

    def mount(self) -> None:
        self.styles.on_guide = self.open

    def _build(self) -> None:
        """On the first opening: nobody else needs its pictures."""
        self.el = js.document.createElement("div")
        self.el.id, self.el.className, self.el.hidden = "sg", "se", True
        self.el.innerHTML = _html()
        js.document.body.appendChild(self.el)
        self.el.addEventListener("click", proxy(self._on_click))
        js.document.addEventListener("keydown", proxy(
            lambda e: self.close() if e.key == "Escape" and not self.el.hidden else None))

    def open(self) -> None:
        if not self.el:
            self._build()
        base, style = self.styles.base(), self.styles.style
        self.back_to = js.document.activeElement
        self.el.hidden = False
        page_inert(True)
        by_id("sg-base").textContent = (f"your model is {NAMES.get(base, base)}" if base in FOR else
                                        f"there are no starters for {base}" if base else "")
        for pic in self.el.querySelectorAll(".sg-look:not(#sg-ai) .sg-pic"):
            pic.classList.toggle("sg-mine", str(pic.getAttribute("data-base")) == base)
        for btn in self.el.querySelectorAll("[data-sg-use]"):
            btn.disabled = base not in FOR
        look = style["look"] if style and style["id"] in self.styles.starters else ""
        if look:                                 # start at the one in use
            by_id("sg-" + look).scrollIntoView()
        else:
            by_id("sg-body").scrollTop = 0
        by_id("sg-close").focus()

    def close(self) -> None:
        self.el.hidden = True
        page_inert(False)
        if self.back_to:
            self.back_to.focus()

    def _on_click(self, ev) -> None:
        if ev.target.closest("#sg-close"):
            self.close()
            return
        to, use = ev.target.closest("[data-sg-to]"), ev.target.closest("[data-sg-use]")
        if to:
            by_id(str(to.getAttribute("data-sg-to"))).scrollIntoView()
        elif use:
            look = str(use.getAttribute("data-sg-use"))
            self.close()
            self.styles.offered = None
            self.styles.pick(self.styles.find(starter_id(look, self.styles.base())))
            toast(f"{LOOKS[look]['name']} is picked. Type a subject.")
            by_id("f-extra").focus()
