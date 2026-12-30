"""Making, changing and copying an image style (IMAGE_STYLES_PLAN.md S-5).

One panel over the page with two faces: "New style", which asks for a description and has the text
model write a draft, and the editor. A draft is unsaved until Save. Starters open read-only.
"""
from __future__ import annotations

import json
import re

import js
from pyodide.ffi import to_js

from wapyt import message

from bff.writer import Writer
from ui.common import by_id, esc, page_inert, proxy, spawn, toast
from ui.gallery import save_as
from ui.store import StoreError, store
from ui.style_doc import (LABELS, LIST_FIELDS, NEGATIVE_MAX, SIZE_MAX, SIZE_MIN, SIZE_STEP, TEXT_FIELDS, TYPES,
                          StyleError, blank, check, new_id)
from ui.styles import ask

HINTS = {
    "medium": "street documentary photograph, oil painting, anime key visual…",
    "shot": "extreme close-up, head and shoulders, full body shot, wide establishing shot…",
    "angle": "eye level, low angle, overhead…", "lens": "35mm lens, 100mm macro lens…",
    "depth": "shallow depth of field, deep focus…", "film": "fine 35mm grain, visible brushwork…",
    "setting": "a plain studio backdrop, an everyday city street…",
    "lighting": "soft window light, rim light", "palette": "muted neutrals, one red accent",
    "mood": "quiet, tense", "detail": "worn surfaces, natural skin texture",
    "negative": "illustration, 3D render, cropped",
}
GROUPS = [("Picture", ("medium", "shot", "angle", "setting")), ("Camera and finish", ("lens", "depth", "film")),
          ("Light and feeling", ("lighting", "palette", "mood", "detail"))]
NUMBERS = ("width", "height", "steps", "cfg")


def _field(f: str) -> str:
    more = ' <span class="se-hint">separate with commas</span>' if f in LIST_FIELDS else ""
    return (f'<label class="se-field"><span>{esc(LABELS[f])}{more}</span>'
            f'<input type="text" id="se-{f}" placeholder="{esc(HINTS.get(f, ""))}" autocomplete="off"></label>')


def _number(f: str, attrs: str) -> str:
    return (f'<label class="se-field"><span>{esc(LABELS[f])}</span>'
            f'<input type="number" id="se-{f}" {attrs}></label>')


def _html() -> str:
    size = f'min="{SIZE_MIN}" max="{SIZE_MAX}" step="{SIZE_STEP}"'
    groups = "".join(f'<fieldset><legend>{title}</legend><div class="se-grid">{"".join(map(_field, fields))}</div></fieldset>'
                     for title, fields in GROUPS)
    return (
        '<div class="ig-modal se-panel" role="dialog" aria-modal="true" aria-labelledby="se-title">'
        '<div class="se-top"><h2 id="se-title"></h2><span class="se-base" id="se-base"></span>'
        '<button type="button" class="ig-ibtn" data-se="close" title="Close" aria-label="Close"><i class="mdi mdi-close"></i></button></div>'
        # New style
        '<div class="se-body" id="se-new"><label class="se-field"><span>Describe the look, not the subject</span>'
        '<textarea id="se-describe" rows="5" maxlength="2000" placeholder="Grainy 1970s street photo, full body, wide lens, '
        'hard afternoon sun, faded colors"></textarea></label><p class="se-note" id="se-new-note"></p></div>'
        # The editor
        '<div class="se-body" id="se-edit"><p class="se-note" id="se-note"></p>'
        '<label class="se-field"><span>Name</span><input type="text" id="se-name" maxlength="60" autocomplete="off"></label>'
        + groups +
        f'<fieldset><legend>{esc(LABELS["negative"])}</legend><label class="se-field"><span id="se-neg-note"></span>'
        f'<textarea id="se-negative" rows="2" maxlength="{NEGATIVE_MAX}" placeholder="{esc(HINTS["negative"])}" '
        f'aria-label="{esc(LABELS["negative"])}"></textarea></label></fieldset>'
        '<fieldset><legend>Size and settings</legend><div class="se-grid se-numbers">'
        + _number("width", size) + _number("height", size) + _number("steps", 'min="1" max="150" step="1"')
        + _number("cfg", 'min="0.1" max="100" step="0.1"') +
        '</div><p class="se-note" id="se-made"></p>'
        '<button class="ig-btn" data-se="current" id="se-current">Use the current size and settings</button></fieldset></div>'
        '<div class="se-error" id="se-error" role="alert"></div>'
        '<div class="se-foot" id="se-new-foot"><button class="ig-btn" data-se="blank">Start blank</button><span class="se-gap"></span>'
        '<button class="ig-btn hidden" data-se="stop" id="se-stop">Stop waiting</button>'
        '<button class="ig-btn primary" data-se="make" id="se-make">Write it with AI</button></div>'
        '<div class="se-foot" id="se-edit-foot"><button class="ig-btn danger" data-se="delete" id="se-delete">Delete</button>'
        '<button class="ig-btn" data-se="file">Save as file</button>'
        '<span class="se-gap"></span><select id="se-to" title="Copy this style to another model type"></select>'
        '<button class="ig-btn" data-se="copy" id="se-copy">Copy</button>'
        '<button class="ig-btn primary" data-se="save" id="se-save">Save</button></div></div>')


class StyleEditor:
    def __init__(self, styles, panels) -> None:
        self.styles, self.panels = styles, panels
        self.style: dict | None = None           # what is in the editor; None on "New style"
        self.first = ""                          # its fields when it opened, to tell a change
        self.draft = self.fixed = False          # never saved; a starter
        self.waiting = self.asked = 0
        self.base = ""
        self.back_to = None

    def mount(self) -> None:
        self.el = js.document.createElement("div")
        self.el.id, self.el.className, self.el.hidden = "se", "ig-modal-veil", True
        self.el.innerHTML = _html()
        js.document.body.appendChild(self.el)
        self.el.addEventListener("click", proxy(self._on_click))
        self.el.addEventListener("input", proxy(lambda e: self._error("")))
        js.document.addEventListener("keydown", proxy(self._on_key))
        js.window.addEventListener("beforeunload", proxy(lambda e: e.preventDefault() if self.changed() else None))
        self.styles.on_new, self.styles.on_edit = self.open_new, self.open_style

    # --- opening and closing ------------------------------------------------------------
    @property
    def is_open(self) -> bool:
        return not self.el.hidden

    def _open(self, face: str) -> None:
        if not self.is_open:
            self.back_to = js.document.activeElement
        self.el.hidden = False
        page_inert(True)
        for f in ("new", "edit"):
            by_id("se-" + f).classList.toggle("hidden", f != face)
            by_id(f"se-{f}-foot").classList.toggle("hidden", f != face)
        self._error("")
        by_id("se-base").textContent = "for " + self.base

    def open_new(self, base: str) -> None:
        self.style, self.base = None, base
        self._open("new")
        by_id("se-title").textContent = "New style"
        by_id("se-describe").value = ""
        self._draw_new()
        by_id("se-describe").focus()

    def _draw_new(self) -> None:
        model, wait = self.styles.model, bool(self.waiting)
        by_id("se-make").disabled = wait or not model["running"]
        by_id("se-make").textContent = "Writing…" if wait else "Write it with AI"
        by_id("se-stop").classList.toggle("hidden", not wait)
        by_id("se-new-note").textContent = (
            "The AI writes a draft you can change before saving. The subject comes later, each time you use the style."
            if model["running"] else f"{model['why']} You can start blank.")

    def open_style(self, style: dict, draft: bool = False, note: str = "") -> None:
        self.style, self.base, self.draft = style, style["base"], draft
        self.fixed = style["id"] in self.styles.starters
        self._open("edit")
        by_id("se-title").textContent = "New style" if draft else "Starter style" if self.fixed else "Edit style"
        by_id("se-note").textContent = ("Starters can't be changed. Copy one to make it yours." if self.fixed else note)
        for f in ("name", "negative", *TEXT_FIELDS):
            by_id("se-" + f).value = style[f]
        for f in LIST_FIELDS:
            by_id("se-" + f).value = ", ".join(style[f])
        for f in NUMBERS:
            v = style["settings"][f]
            by_id("se-" + f).value = "" if v is None else str(v)
        by_id("se-edit").setAttribute("data-made", style["settings"]["checkpoint"])
        by_id("se-neg-note").textContent = (
            "FLUX.1 models don't read a negative prompt, so this is not used." if self.base == "FLUX" else
            "Models that read none leave this out." if self.base in ("FLUX.2", "Z-Image") else
            "Terms for what would spoil this look. Common faults are added by themselves.")
        for i in ("se-save", "se-delete", "se-current"):
            by_id(i).classList.toggle("hidden", self.fixed or (i == "se-delete" and draft))
        by_id("se-to").innerHTML = "".join(
            f'<option value="{esc(b)}">{"as another " if b == self.base else "for "}{esc(b)}{" style" if b == self.base else ""}</option>'
            for b in [self.base, *(b for b in TYPES if b != self.base)])
        self._draw_made()
        self._draw_wait()
        self.first = self._raw()
        by_id("se-edit").scrollTop = 0
        by_id("se-copy" if self.fixed else "se-name").focus()

    def _draw_made(self) -> None:
        made = str(by_id("se-edit").getAttribute("data-made") or "")
        by_id("se-made").textContent = (
            f"Steps and CFG are used only with {made}. The size always is." if made else
            "The size is always used. Steps and CFG are used only once they are tied to a model file, with the button below.")
        by_id("se-current").disabled = self.styles.base() != self.base

    def changed(self) -> bool:
        """Is there anything here that closing would lose?"""
        if not self.is_open or self.fixed and self.style:
            return False
        if self.style is None:
            return bool(str(by_id("se-describe").value or "").strip())
        return self.draft or self._raw() != self.first

    async def close(self) -> None:
        if self.changed() and not await message.confirm(
                "Close without saving this style?" if self.style else "Close and lose the description?",
                title="Image style", ok_text="Close", danger=True):
            return
        self._shut()

    def _shut(self) -> None:
        self.waiting, self.el.hidden, self.style = 0, True, None
        page_inert(False)
        if self.back_to:
            self.back_to.focus()

    # --- the fields ---------------------------------------------------------------------
    def _raw(self) -> str:
        return json.dumps([str(by_id("se-" + f).value or "") for f in ("name", "negative", *TEXT_FIELDS, *LIST_FIELDS, *NUMBERS)]
                          + [str(by_id("se-edit").getAttribute("data-made") or "")])

    def _read(self) -> dict | None:
        """The style as the fields stand, or None after showing what is wrong with it."""
        def val(f):
            return str(by_id("se-" + f).value or "").strip()
        if self.fixed:
            return self.style
        try:
            return check({**self.style, "name": val("name"), "negative": val("negative"),
                          **{f: val(f) for f in TEXT_FIELDS}, **{f: val(f).split(",") for f in LIST_FIELDS},
                          "settings": {**{f: val(f) or None for f in NUMBERS},
                                       "checkpoint": str(by_id("se-edit").getAttribute("data-made") or "")}})
        except StyleError as exc:
            self._error(str(exc))
            el = by_id("se-" + exc.field)
            if el:
                el.focus()
            return None

    def _error(self, text: str) -> None:
        by_id("se-error").textContent = text

    # --- actions -------------------------------------------------------------------------
    def _on_key(self, ev) -> None:
        if ev.key == "Escape" and self.is_open and not js.document.querySelector(".wapyt-msg-overlay"):
            spawn(self.close(), "close style")

    def _on_click(self, ev) -> None:
        btn = ev.target.closest("[data-se]")
        if not btn:
            return
        act = str(btn.getAttribute("data-se"))
        if act == "blank":
            self.waiting = 0                     # an answer on its way must not replace what is typed now
            self.open_style(blank(self.base), draft=True)
        elif act == "current":
            self._current()
        elif act == "stop":
            self.waiting = 0
            self._draw_new()
        else:
            spawn({"close": self.close, "make": self.make, "save": self.save, "copy": self.copy,
                   "delete": self.delete, "file": self.to_file}[act](), act + " style")

    async def _wait(self, stream, draw) -> dict | None:
        """The answer, or None when it is no longer wanted."""
        self.asked += 1
        mine = self.waiting = self.asked
        self._error("")
        draw()
        r = await ask(stream)
        if self.waiting != mine:
            return None
        self.waiting = 0
        draw()
        if not r.get("ok"):
            self._error(str(r.get("error") or "Nothing was written."))
            return None
        return r

    async def make(self) -> None:
        text = str(by_id("se-describe").value or "").strip()
        if self.waiting:
            return
        if not text:
            self._error("Describe the look first.")
            by_id("se-describe").focus()
            return
        r = await self._wait(Writer().make(text, self.base), self._draw_new)
        if r:
            self.open_style(r["style"], draft=True, note="This is the AI's draft. Change what you like, then save it.")

    def _draw_wait(self) -> None:
        for i in ("se-copy", "se-save", "se-to"):
            by_id(i).disabled = bool(self.waiting)
        # What would be typed now is in neither the style nor the copy.
        for el in by_id("se-edit").querySelectorAll("input, textarea"):
            el.disabled = self.fixed or bool(self.waiting)
        by_id("se-current").disabled = bool(self.waiting) or self.styles.base() != self.base
        by_id("se-copy").textContent = "Copying…" if self.waiting else "Copy"

    async def copy(self) -> None:
        style, base = self._read(), str(by_id("se-to").value)
        if not style or self.waiting:
            return
        if self.changed() and not self.draft and not await message.confirm(
                "Your changes go into the copy. The style itself stays as it was saved.", title="Copy style", ok_text="Copy"):
            return
        if base == style["base"]:
            name = style["name"][:55] + " copy"
            self.open_style({**style, "id": new_id(), "look": "", "name": name}, draft=True, note="This is a copy. Save it to keep it.")
            return
        if self.draft and not await message.confirm(
                "This draft isn't saved. Copy it, and let the draft go?", title="Copy style", ok_text="Copy"):
            return
        r = await self._wait(Writer().adapt(style, base), self._draw_wait)
        if r:
            self.open_style(r["style"], draft=True, note=f"This is a copy for {base}. {r.get('note') or 'The AI reworded it.'} Save it to keep it.")

    async def save(self) -> None:
        style = self._read()
        if not style or self.waiting:
            return
        try:
            await store.save_style(style)
        except StoreError as exc:
            self._error(f"Could not save the style: {exc}")
            return
        picked = self.styles.style
        use = self.draft or bool(picked) and picked["id"] == style["id"]     # else Generate keeps what it has
        self._shut()
        await self.styles.load()
        if style["base"] == self.styles.base():
            if use:
                self.styles.pick(self.styles.find(style["id"]))
            toast(f"Saved “{style['name']}”.")
        else:
            toast(f"Saved “{style['name']}”. It is in the list when a {style['base']} model is picked.", timeout_ms=7000)

    async def delete(self) -> None:
        if not self.style or not await message.confirm(
                f"Delete the style “{self.style['name']}”? Pictures made with it stay.", title="Delete style", ok_text="Delete", danger=True):
            return
        try:
            await store.remove_style(self.style["id"])
        except StoreError as exc:
            self._error(f"Could not delete the style: {exc}")
            return
        self._shut()
        await self.styles.load()

    async def to_file(self) -> None:
        style = self._read()
        if not style:
            return
        # A starter's id stays its own; an imported file is a style of the user's.
        doc = {**style, "id": new_id(), "look": ""} if self.fixed else style
        blob = js.Blob.new(to_js([json.dumps(doc, indent=1, ensure_ascii=False)]),
                           to_js({"type": "application/json"}, dict_converter=js.Object.fromEntries))
        url = str(js.URL.createObjectURL(blob))
        name = re.sub(r"[^\w-]+", "-", f"{style['name']} {style['base']}").strip("-").lower() or "style"
        save_as(f"{name}.iguana-style.json", url)
        js.setTimeout(proxy(lambda: store.release(url)), 60_000)

    def _current(self) -> None:
        for f in NUMBERS:
            by_id("se-" + f).value = str(by_id("g-" + f).value)
        by_id("se-edit").setAttribute("data-made", self.styles.checkpoint())
        self._draw_made()
