"""The page's frame, in the look Whimsy and npc_maker share ("Ember"): a menu on the left, a top bar,
one screen at a time, windows for what is looked at closely, and five colourways.

Screens: the five modes share one ("make"); Styles and Gallery have their own. The address says which
(`#/styles`), so Back works and a screen can be bookmarked.
"""
from __future__ import annotations

import js

from ui.common import by_id, esc, page_inert, proxy

# mode -> (label, icon, headline, what it does)
MODES = {
    "generate": ("Generate", "mdi-image-plus-outline", "Generate a picture", "Pick a look, type the subject, and have it drawn."),
    "person": ("Person", "mdi-account-outline", "Someone you have photos of", "Their face from your photos, in a scene you describe."),
    "refine": ("Refine", "mdi-auto-fix", "Refine a picture", "Draw a picture again, nearer to what you describe."),
    "edit": ("Edit", "mdi-image-edit-outline", "Edit a picture", "Say what to change; the rest stays."),
    "animate": ("Animate", "mdi-movie-open-outline", "Animate a picture", "Turn a picture into a short video."),
}
LIBRARY = {"styles": ("Styles", "mdi-palette-outline"), "gallery": ("Gallery", "mdi-image-multiple-outline")}
SCREENS = (*MODES, *LIBRARY)
THEMES = [("bone", "Bone", "#f5f1e8"), ("ember", "Ember", "#e8a33d"), ("moss", "Moss", "#9ec978"),
          ("dusk", "Dusk", "#b79df0"), ("harbor", "Harbor", "#7fb4d8")]
THEME_KEY = "iguana.theme"


def shell_html(notice: str, make: str, styles: str, gallery: str) -> str:
    def tile(attrs, label, icon):
        return f'<button type="button" class="ig-tile" {attrs}><i class="mdi {icon}"></i><span>{label}</span></button>'
    modes = "".join(tile(f'data-screen="{m}" data-mode="{m}"', d[0], d[1]) for m, d in MODES.items()).replace(
        'class="ig-tile"', 'class="ig-tile mode-tab"')
    library = "".join(tile(f'data-screen="{s}"', *d) for s, d in LIBRARY.items())
    swatches = "".join(f'<button type="button" class="ig-swatch" data-theme="{t}" title="{label}" aria-label="{label} colors">'
                       f'<i style="background:{dot}"></i></button>' for t, label, dot in THEMES)
    return (
        '<div class="ig-app" id="ig-app"><aside class="ig-side">'
        '<div class="ig-brand"><span class="ig-logo">I</span><span><b>Iguana Studio</b><small>pictures made at home</small></span></div>'
        f'<nav class="ig-nav"><h4>Make</h4>{modes}<h4>Library</h4>{library}</nav>'
        f'<div class="ig-themes"><span id="ig-theme-name"></span>{swatches}</div></aside>'
        '<div class="ig-veil" id="ig-veil"></div><main class="ig-main"><header class="ig-top">'
        '<button type="button" class="ig-ibtn ig-burger" id="ig-burger" title="Menu" aria-label="Menu"><i class="mdi mdi-menu"></i></button>'
        '<span class="ig-status"><span class="status-dot" id="status-dot"></span>'
        '<span class="status-label" id="status-label">Connecting…</span></span>'
        '<button type="button" class="ig-btn small ghost" id="free-btn" hidden title="Unload ComfyUI\'s models from the GPU" '
        'aria-label="Free memory"><i class="mdi mdi-memory"></i><span>Free memory</span></button>'
        '<span class="ig-spacer"></span><button type="button" class="ig-btn primary" id="top-gen-btn">Generate</button></header>'
        + notice +
        f'<section class="ig-make" id="workspace" data-view="make">{make}</section>'
        f'<section class="ig-scroll" data-view="styles" hidden>{styles}</section>'
        f'<section class="ig-gallery" data-view="gallery" hidden>{gallery}</section></main></div>')


class Shell:
    def __init__(self, on_show) -> None:
        self.on_show = on_show                   # (screen), after the page changed to it
        self.screen = ""

    def mount(self) -> None:
        self.theme(self._stored())
        app = by_id("ig-app")
        app.addEventListener("click", proxy(self._on_click))
        js.window.addEventListener("popstate", proxy(lambda e: self.show(self.asked_for() or "generate", remember=False)))

    @staticmethod
    def asked_for() -> str:
        """The screen in the address, "" for none."""
        name = str(js.window.location.hash or "").lstrip("#/")
        return name if name in SCREENS else ""

    def show(self, screen: str, remember: bool = True) -> None:
        by_id("ig-app").classList.remove("drawer")
        if screen != self.asked_for():
            history = js.window.history
            (history.pushState if remember else history.replaceState)(None, "", f"#/{screen}")
        if screen != self.screen:
            by_id("sb").scrollTop = by_id("workspace").scrollTop = 0
        self.screen = screen
        view = screen if screen in LIBRARY else "make"
        for el in js.document.querySelectorAll("[data-view]"):
            el.hidden = str(el.getAttribute("data-view")) != view
        for el in js.document.querySelectorAll(".ig-tile"):
            on = str(el.getAttribute("data-screen")) == screen
            el.classList.toggle("active", on)
            el.setAttribute("aria-current", "page" if on else "false")
        if view == "make":
            _, _, title, lead = MODES[screen]
            by_id("mode-title").textContent, by_id("mode-lead").textContent = title, lead
        self.on_show(screen)

    # --- colours ------------------------------------------------------------------------
    @staticmethod
    def _stored() -> str:
        try:
            return str(js.localStorage.getItem(THEME_KEY) or "")
        except Exception:  # noqa: BLE001 - no storage
            return ""

    def theme(self, name: str) -> None:
        names = {t: label for t, label, _ in THEMES}
        name = name if name in names else "bone"
        js.document.documentElement.setAttribute("data-ptheme", name)
        try:
            js.localStorage.setItem(THEME_KEY, name)
        except Exception:  # noqa: BLE001 - it lasts until the page closes
            pass
        by_id("ig-theme-name").textContent = names[name]
        for el in js.document.querySelectorAll(".ig-swatch"):
            el.classList.toggle("on", str(el.getAttribute("data-theme")) == name)

    def _on_click(self, ev) -> None:
        def hit(selector):
            return ev.target.closest(selector)
        if hit("#ig-burger"):
            by_id("ig-app").classList.toggle("drawer")
        elif hit("#ig-veil"):
            by_id("ig-app").classList.remove("drawer")
        elif hit(".ig-swatch"):
            self.theme(str(hit(".ig-swatch").getAttribute("data-theme")))
        elif hit(".ig-tile"):
            self.show(str(hit(".ig-tile").getAttribute("data-screen")))


class Modal:
    """A window over the page. Esc, a click beside it and anything with `data-close` close it."""

    def __init__(self, html: str, label: str, cls: str = "", on_close=None) -> None:
        self.on_close = on_close or (lambda: None)
        self.back_to = js.document.activeElement
        self.el = js.document.createElement("div")
        self.el.className = "ig-modal-veil"
        self.el.innerHTML = (f'<div class="ig-modal {cls}" role="dialog" aria-modal="true" aria-label="{esc(label)}" tabindex="-1">'
                             f'{html}</div>')
        js.document.body.appendChild(self.el)
        self.panel = self.el.firstElementChild
        self._listeners = [(self.el, "click", proxy(self._on_click)), (js.document, "keydown", proxy(self._on_key))]
        for target, name, fn in self._listeners:
            target.addEventListener(name, fn)
        self.is_open = True
        page_inert(True)
        self.panel.focus()

    def _on_click(self, ev) -> None:
        if ev.target == self.el or ev.target.closest("[data-close]"):
            self.close()

    def _on_key(self, ev) -> None:
        if ev.key == "Escape" and not js.document.querySelector(".wapyt-msg-overlay"):
            self.close()

    def close(self) -> None:
        if not self.is_open:
            return
        self.is_open = False
        self.el.remove()
        for target, name, fn in self._listeners:
            target.removeEventListener(name, fn)
        page_inert(False)
        if self.back_to:
            self.back_to.focus()
        self.on_close()


def narrow() -> bool:
    return bool(js.window.matchMedia("(max-width: 900px)").matches)
