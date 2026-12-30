"""Image styles in the prompt rail, for Generate (IMAGE_STYLES_PLAN.md S-4).

With a style picked, the rail's text box is the subject, and under it are the prompt and the negative
that will be sent, exactly as they stand (D-5). Each is one of:
  simple  the fixed template's text, following every change
  ai      written by the text model        you  written or changed by the user
The last two stay until "Write again" or "Use the simple version"; a note says when what they were
written for has changed. With no style the rail is as it always was.
"""
from __future__ import annotations

import json

import js

from wapyt import message

from bff.writer import Writer
from ui.common import by_id, esc, load_state, proxy, save_state, spawn, toast
from ui.starters import starters
from ui.store import StoreError, store
from ui.style_doc import TYPES, compile as compile_simple, is_pony, join_negative, one_line, overrides

STATE = ("st-style", "st-prompt", "st-negative", "st-by", "st-neg-by", "st-for")
# What a picture remembers of them, for Reuse settings.
KEPT = ("st-style", "st-prompt", "st-negative", "st-by", "st-neg-by")


def picker_html() -> str:
    return ('<div id="st-pick" class="hidden"><div class="section-label sb-head">Image style'
            '<button class="st-link" id="st-guide" title="Every style, with samples and what it is good for">Browse styles</button></div>'
            '<div class="saved-row"><select id="st-style" title="The look of the picture; you write the subject">'
            '<option value="">None</option></select>'
            '<button id="st-edit" title="Look at this style, or change it" disabled>Edit</button>'
            '<button id="st-new" title="Make a style, from a description or blank">New</button></div>'
            '<div class="st-offer hidden" id="st-offer"></div></div>')


def boxes_html() -> str:
    return ('<div id="st-boxes" class="hidden">'
            '<div class="st-row"><button class="st-write" id="st-write">Write prompt</button>'
            '<button class="st-link hidden" id="st-stop">Stop waiting</button></div>'
            '<div class="st-note" id="st-note" role="status"></div>'
            '<div class="section-label sb-head">Prompt'
            '<button class="st-link hidden" id="st-simple" title="Join the subject and the style without the AI">'
            'Use the simple version</button></div>'
            '<textarea class="extra-prompt st-prompt" id="st-prompt" rows="7" maxlength="4000" '
            'placeholder="Type a subject above. The prompt made from it and the style appears here."></textarea>'
            '<div id="st-neg-group"><div class="section-label">Negative prompt</div>'
            '<textarea class="extra-prompt st-negative" id="st-negative" rows="3" maxlength="1500" '
            'placeholder="What to keep out of the picture"></textarea></div></div>')


async def ask(stream) -> dict:
    """The one answer of a bff/writer.py stream."""
    try:
        async for m in stream:
            if m.get("type") == "done":
                return m
    except Exception as exc:  # noqa: BLE001 - the connection
        js.console.warn(f"[iguana] writing stopped: {exc}")
    return {"ok": False, "error": "The connection to the server was lost."}


class Styles:
    def __init__(self, sidebar, panels, get_mode) -> None:
        self.sidebar, self.panels, self.get_mode = sidebar, panels, get_mode
        self.starters = {s["id"]: s for s in starters()}
        self.mine: dict[str, dict] = {}
        self.damaged = self.unread = False       # the store can't be read: what is here stays
        self.wanted = ""                         # last visit's style, until the store has it
        self.said_for = ""
        self.style: dict | None = None
        self.by = {"prompt": "simple", "negative": "simple"}
        self.made_for = ""                       # what the ai/you text was written for
        self.said = ""                           # about the last answer
        self.writing = 0                         # which request is awaited; 0 is none
        self.asked = 0
        self.model = {"running": False, "why": ""}
        self.started = False                     # the models and the styles are known
        self.offered: dict | None = None         # a style of another type, to copy
        self.on_new = lambda base: None          # ui/style_editor.py
        self.on_edit = lambda style: None
        self.on_guide = lambda: None             # to the Styles screen
        self.on_change = lambda: None            # ui/style_guide.py: the styles or the model changed

    # --- wiring -----------------------------------------------------------------------
    def mount(self) -> None:
        by_id("st-style").addEventListener("change", proxy(self._on_pick))
        by_id("st-prompt").addEventListener("input", proxy(lambda e: self._typed("prompt")))
        by_id("st-negative").addEventListener("input", proxy(lambda e: self._typed("negative")))
        by_id("st-write").addEventListener("click", proxy(lambda e: spawn(self.write(), "write prompt")))
        by_id("st-stop").addEventListener("click", proxy(lambda e: self.stop()))
        by_id("st-simple").addEventListener("click", proxy(lambda e: spawn(self.simple(), "simple prompt")))
        by_id("st-offer").addEventListener("click", proxy(self._on_offer))
        by_id("st-guide").addEventListener("click", proxy(lambda e: self.on_guide()))
        by_id("st-new").addEventListener("click", proxy(lambda e: spawn(self.new(self.base()), "new style")))
        by_id("st-edit").addEventListener("click", proxy(lambda e: self.on_edit(self.style) if self.style else None))
        by_id("mods-toggle").addEventListener("click", proxy(self._toggle_mods))
        self.sidebar.after = self.follow
        self.panels.on_model = self.model_changed

    async def start(self) -> None:
        """After the models and the store's styles were read: put back what was here."""
        self.started = True
        self.wanted = str(load_state().get("st-style") or "")
        self._restore()
        self._draw_picker()
        self.show()
        await self.check_model()

    def _restore(self) -> None:
        state, style = load_state(), self.find(self.wanted)
        if style or not self.unread:
            self.wanted = ""
        if style and style["base"] == self.base():
            self.style = style
            self._put(state)
            self.made_for = str(state.get("st-for") or "")

    async def check_model(self) -> None:
        """Whether the text model is there. Asked at the start, and now and then while it isn't."""
        try:
            r = await Writer().status_async()
            self.model = {"running": bool(r.get("running")), "why": str(r.get("why") or "")}
        except Exception:  # noqa: BLE001 - asked again
            self.model = {"running": False, "why": "The server can't be reached."}
        self._draw()

    def tick(self) -> None:
        if self.started and self.active and not self.model["running"]:
            spawn(self.check_model(), "text model status")

    async def load(self) -> int:
        """Read the user's own styles again; how many there are. Also after a change in another tab."""
        try:
            mine = {s["id"]: s for s in await store.styles()}
            # Between choosing a folder and the end of the move, some are still in the browser.
            self.unread = bool(await store.left_in_browser())
            self.mine, self.damaged = {**self.mine, **mine} if self.unread else mine, False
        except StoreError as exc:                # e.g. the folder waits for permission: not a reason to drop them
            self.unread = True
            if exc.code == "damaged" and not self.damaged:
                self.damaged = True
                toast(f"Your image styles could not be read: {exc}", kind="error", timeout_ms=9000)
        if self.started:
            if self.wanted and not self.style:
                self._restore()
                self.show()
            if self.style and self.style["id"] not in self.starters:
                now = self.mine.get(self.style["id"])
                if now is None or now["base"] != self.style["base"]:
                    self.pick(None)
                elif now != self.style:
                    self.style = now
                    self.follow()
            self._draw_picker()
        self.on_change()
        return len(self.mine)

    async def new(self, base: str) -> None:
        if base not in TYPES:
            await message.alert("Pick a model first: a style is made for one type of model.", title="New style")
            return
        if not self.model["running"]:
            await self.check_model()
        self.on_new(base)

    # --- which style --------------------------------------------------------------------
    def base(self) -> str:
        """The picked model's type; "" before the models are known."""
        return self.panels.base_of(self.checkpoint()) if self.checkpoint() else ""

    @staticmethod
    def checkpoint() -> str:
        return str(by_id("g-checkpoint").value or "")

    def find(self, style_id) -> dict | None:
        return self.starters.get(str(style_id or "")) or self.mine.get(str(style_id or ""))

    @property
    def active(self) -> bool:
        return bool(self.style) and self.get_mode() == "generate"

    def _draw_picker(self) -> None:
        base, sel = self.base(), by_id("st-style")

        def group(label, styles):
            inner = "".join(f'<option value="{esc(s["id"])}">{esc(s["name"])}</option>'
                            for s in styles if s["base"] == base)
            return f'<optgroup label="{label}">{inner}</optgroup>' if inner else ""
        html = ('<option value="">None</option>' + group("Yours", self.mine.values())
                + group("Starters", self.starters.values()))
        if html != getattr(self, "_drawn", None):     # it may be open
            sel.innerHTML = self._drawn = html
            self.on_change()
        sel.value = self.style["id"] if self.style else ""
        by_id("st-edit").disabled = not self.style
        by_id("st-edit").textContent = "View" if self.style and self.style["id"] in self.starters else "Edit"

    def _on_pick(self, _ev) -> None:
        self.offered = None
        self.pick(self.find(by_id("st-style").value))

    def pick(self, style: dict | None, stamp: bool = True) -> None:
        self.style, self.said, self.wanted = style, "", ""
        self.stop()
        save_state({"st-style": style["id"] if style else ""})
        if style and stamp:
            self.stamp()
        self._draw_picker()
        self.show()

    def stamp(self) -> None:
        """The style's size, and its steps and CFG if it was made with this very model file (D-7)."""
        s = self.style["settings"]
        values = {"g-width": s["width"], "g-height": s["height"]}
        if s["checkpoint"] and s["checkpoint"] == self.checkpoint():
            values.update({k: s[f] for k, f in (("g-steps", "steps"), ("g-cfg", "cfg")) if s[f] is not None})
        self.panels.put(values)

    def model_changed(self) -> None:
        """Another model was picked, and its own numbers put in place."""
        if not self.started:
            return
        base, was = self.base(), self.style
        self.offered = None
        if was and was["base"] != base:
            same = next((s for s in self.starters.values() if was["id"] in self.starters
                         and (s["look"], s["base"]) == (was["look"], base)), None)
            if not same and base in TYPES:
                self.offered = was
            self.pick(same)
        else:
            if was:
                self.stamp()
            self._draw_picker()
            self.show()

    def _on_offer(self, ev) -> None:
        act = str(ev.target.getAttribute("data-act") or "")
        if act == "copy" and self.offered and not self.writing:
            spawn(self._copy(self.offered, self.base()), "copy style")
        elif act == "drop":
            self.offered = None
            self._draw_offer()

    async def _copy(self, style: dict, base: str) -> None:
        self.asked += 1
        mine = self.writing = self.asked
        self._draw_offer()
        r = await ask(Writer().adapt(style, base))
        if self.writing != mine:
            return
        self.writing = 0
        if not r.get("ok"):
            self._draw_offer()
            toast(f"Could not copy the style: {r.get('error')}", kind="error", timeout_ms=7000)
            return
        try:
            await store.save_style(r["style"])
        except StoreError as exc:
            self._draw_offer()
            toast(f"Could not save the style: {exc}", kind="error", timeout_ms=7000)
            return
        self.offered = None
        self.mine[r["style"]["id"]] = r["style"]
        if self.base() == base:
            self.pick(r["style"])
        self._draw_offer()
        toast(f"“{style['name']}” now has a version for {base}. {r.get('note') or ''}".strip(), timeout_ms=7000)

    def _draw_offer(self) -> None:
        box, s = by_id("st-offer"), self.offered
        box.classList.toggle("hidden", not s)
        box.innerHTML = "" if not s else (
            f'<span>“{esc(s["name"])}” is for {esc(s["base"])}.</span> '
            + ('<span>Copying…</span>' if self.writing else
               f'<button class="st-link" data-act="copy">Copy it to {esc(self.base())}</button> '
               '<button class="st-link" data-act="drop">Dismiss</button>'))

    # --- the texts ------------------------------------------------------------------------
    def inputs(self) -> tuple[str, dict, list[str]]:
        """(subject, the style with the dropdowns' changes in it, what they add to the subject)"""
        fields = self.sidebar.values()
        changes, extras = overrides(fields)
        return one_line(fields["f-extra"]), {**self.style, **changes}, extras

    def reads_negative(self) -> bool:
        return self.panels.reads_negative(self.checkpoint())

    def _fingerprint(self) -> str:
        subject, style, extras = self.inputs()
        look = {k: v for k, v in style.items() if k not in ("id", "name", "look", "settings")}
        return json.dumps([subject, look, extras, self.reads_negative(), is_pony(style["base"], self.checkpoint())],
                          sort_keys=True)

    def follow(self) -> None:
        """Something the prompt is made from may have changed."""
        if not self.active:
            return
        for what in ("prompt", "negative"):      # in this order: the negative is made for the prompt
            if self.by[what] == "simple":
                by_id("st-" + what).value = self._simple(what)
        self._save()
        self._draw()

    def _simple(self, what: str) -> str:
        """The template's text for one box. The negative leaves out what the prompt box asks for, whoever wrote that."""
        subject, style, extras = self.inputs()
        if what == "prompt":
            return compile_simple(subject, style, extras, self.checkpoint(), False)["positive"]
        prompt = str(by_id("st-prompt").value or "")
        return (join_negative([style["negative"]], prompt, style["base"], self.checkpoint())
                if prompt.strip() and self.reads_negative() else "")

    def _typed(self, what: str) -> None:
        self.stop()                              # an answer on its way must not replace this
        self.by[what], self.said = "you", ""
        if what == "prompt" or self.by["prompt"] == "simple":     # a changed negative says nothing of the prompt
            self.made_for = self._fingerprint()
        self.follow()

    def _save(self) -> None:
        save_state({**self.values(), "st-for": self.made_for})

    def _put(self, values: dict) -> None:
        for what, key in (("prompt", "st-by"), ("negative", "st-neg-by")):
            by = str(values.get(key) or "")
            self.by[what] = by if by in ("ai", "you") else "simple"
            by_id("st-" + what).value = str(values.get("st-" + what) or "")

    async def simple(self) -> None:
        if "you" in self.by.values() and not await message.confirm(
                "Replace the text you changed with the simple version?", title="Simple version", ok_text="Replace"):
            return
        self.stop()
        self.reset()

    def reset(self) -> None:
        self.by, self.said = {"prompt": "simple", "negative": "simple"}, ""
        self.follow()

    # --- writing --------------------------------------------------------------------------
    async def write(self) -> None:
        if self.writing or not self.active:
            return
        subject, style, extras = self.inputs()
        if not subject and not extras:
            await message.alert("Type a subject first: who or what is in the picture.", title="Write prompt")
            return
        if "you" in self.by.values() and not await message.confirm(
                "Replace the text you changed with a new one from the AI?", title="Write again", ok_text="Replace"):
            return
        self.asked += 1
        mine = self.writing = self.asked
        made_for, reads, self.said = self._fingerprint(), self.reads_negative(), ""
        self._draw()
        r = await ask(Writer().write(subject, style, extras, self.checkpoint()))
        if self.writing != mine:                 # stopped, or typed over
            return
        self.writing = 0
        if not r.get("ok"):
            self.said, self.said_for = str(r.get("error") or "Nothing was written."), made_for
            self._draw()
            return
        if r.get("by") == "ai":
            by_id("st-prompt").value, by_id("st-negative").value = r["prompt"], r.get("negative") or ""
            # None was written for a model that reads none; another file of the type may.
            self.by, self.made_for = {"prompt": "ai", "negative": "ai" if reads else "simple"}, made_for
            self.follow()
        else:
            # Worth more than the template's: the user's words, or the AI's for this same subject and style.
            kept = "you" in self.by.values() or self.by["prompt"] == "ai" and self.made_for == made_for
            if not kept:
                self.reset()
            self.said = f"{r.get('why') or ''} {'Your prompt is as it was.' if kept else 'This is the simple version.'}".strip()
            self.said_for = made_for
            await self.check_model()

    def stop(self) -> None:
        """Stop waiting; the text model may still finish, and its answer is dropped."""
        if self.writing:
            self.writing = 0
            self._draw()
            self._draw_offer()

    # --- showing --------------------------------------------------------------------------
    def show(self) -> None:
        """After a change of mode, model or style."""
        on, generate = self.active, self.get_mode() == "generate"
        by_id("st-pick").classList.toggle("hidden", not (generate and self.started))
        by_id("sb").classList.toggle("styled", on)
        by_id("st-boxes").classList.toggle("hidden", not on)
        by_id("preview-box").classList.toggle("hidden", on)
        by_id("prompt-label").textContent = "Subject" if on else "Prompt"
        by_id("mods-toggle").classList.toggle("hidden", not on)
        self.panels.own_negative(not on)
        self._draw_offer()
        self.follow()

    def _toggle_mods(self, _ev) -> None:
        by_id("sb").classList.toggle("mods-open")
        self._draw()

    def _draw(self) -> None:
        if not self.active:
            return
        written = any(v != "simple" for v in self.by.values())
        btn = by_id("st-write")
        btn.textContent = "Writing…" if self.writing else "Write again" if written else "Write prompt"
        btn.disabled = bool(self.writing) or not self.model["running"]
        btn.title = "" if self.model["running"] else self.model["why"]
        by_id("st-stop").classList.toggle("hidden", not self.writing)
        by_id("st-simple").classList.toggle("hidden", not written)
        by_id("st-neg-group").classList.toggle("hidden", not self.reads_negative())
        if self.writing:
            note = "The AI is writing. You can generate meanwhile."
        elif self.said and self.said_for == self._fingerprint():
            note = self.said
        elif written and self.made_for != self._fingerprint():
            note = "The subject, style or dropdowns have changed since this was written."
        elif not self.model["running"]:
            note = f"{self.model['why']} The simple version below works without it.".strip()
        else:
            note = ""
        by_id("st-note").textContent = note
        fields = self.sidebar.values()
        n = sum(1 for k, v in fields.items() if k != "f-extra" and v)
        open_ = by_id("sb").classList.contains("mods-open")
        by_id("mods-toggle").textContent = (("▾ " if open_ else "▸ ") + "Change parts of the style"
                                            + (f" ({n} set)" if n else ""))

    # --- what is sent and remembered ----------------------------------------------------------
    def texts(self) -> tuple[str, str]:
        """(prompt, negative), exactly as shown."""
        return (str(by_id("st-prompt").value or "").strip(),
                str(by_id("st-negative").value or "").strip() if self.reads_negative() else "")

    def values(self) -> dict:
        if not self.style:
            return {"st-style": ""}
        return {"st-style": self.style["id"], "st-prompt": str(by_id("st-prompt").value or ""),
                "st-negative": str(by_id("st-negative").value or ""),
                "st-by": self.by["prompt"], "st-neg-by": self.by["negative"]}

    def differs(self, values: dict) -> bool:
        """Would reuse() lose a text the AI or the user wrote here?"""
        return bool(self.style) and any(
            self.by[w] != "simple" and str(by_id("st-" + w).value or "") != str(values.get("st-" + w) or "")
            for w in self.by)

    def reuse(self, values: dict) -> str:
        """Put back a picture's style and texts, once its model and subject are back. A note, or ""."""
        self.offered = None
        want = str(values.get("st-style") or "")
        style = self.find(want)
        if want and (not style or style["base"] != self.base()):
            # Its text still works, as an ordinary prompt.
            self.pick(None)
            self.sidebar.apply({"f-extra": str(values.get("st-prompt") or "")})
            self.panels.put({"neg-prompt": str(values.get("st-negative") or "")})
            return ("Its style is no longer here, so its prompt was put in as text." if not style else
                    "Its style is for another model type, so its prompt was put in as text.")
        self.pick(style, stamp=False)
        if style:
            self._put(values)
            # The style or template may have changed since: keep the text the picture was made with.
            for what in ("prompt", "negative"):
                if self.by[what] == "simple" and str(by_id("st-" + what).value) != self._simple(what):
                    self.by[what] = "you"
            self.made_for = self._fingerprint()
            self.follow()
        return ""
