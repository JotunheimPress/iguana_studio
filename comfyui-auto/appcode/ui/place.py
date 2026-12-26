"""Where the gallery is kept: its label in the gallery header, and the notice above it.

The notice is one strip with one thing to say, by the store's state: offer a folder on the
first visit, ask for the folder's permission again, say that the folder is gone or that this
browser keeps nothing. A page can't open the folder window or ask for permission by itself, so
every one of those is a button. When no folder came of it, the page can't tell a cancel from a
browser that refused the folder (BROWSER_GALLERY_PLAN.md D-18), so it shows the likely fix.
"""
from __future__ import annotations

import js

from ui.common import by_id, esc, proxy, spawn, toast
from ui.store import StoreError, store

ASKED_KEY = "iguana.folderAsked"
FLATPAK = {"brave": "com.brave.Browser", "edge": "com.microsoft.Edge",
           "chrome": "com.google.Chrome", "": "org.chromium.Chromium"}


def notice_html() -> str:
    return '<div class="store-notice" id="store-notice" role="status" hidden></div>'


def _flag(value=None) -> bool:
    """Whether the first-visit offer was answered; with a value, remember that it was."""
    try:
        if value:
            js.localStorage.setItem(ASKED_KEY, value)
        return bool(js.localStorage.getItem(ASKED_KEY))
    except Exception:  # noqa: BLE001 - no storage
        return True


def _is_linux() -> bool:
    ua = str(js.navigator.userAgent)
    return "Linux" in ua and "Android" not in ua


def flatpak_app() -> str:
    ua = str(js.navigator.userAgent)
    if getattr(js.navigator, "brave", None):
        return FLATPAK["brave"]
    if "Edg/" in ua:
        return FLATPAK["edge"]
    brands = getattr(js.navigator, "userAgentData", None)
    names = [str(b.brand) for b in brands.brands] if brands else []
    return FLATPAK["chrome" if "Google Chrome" in names else ""]


def _btn(act: str, label: str) -> str:
    return f'<button type="button" class="btn-notice" data-place="{act}">{esc(label)}</button>'


class Place:
    def __init__(self) -> None:
        self.state = "browser"
        self.moving = False                      # a move, copy or import has the notice strip
        self.offer = lambda: ""                 # ui/transfer.py: shown when there is nothing else
        self.changed = self.refresh              # iguana.py: refresh the header's buttons too
        self.refused = False                     # the last try ended without a folder

    def mount(self) -> None:
        for el_id in ("store-notice", "gallery-header"):
            by_id(el_id).addEventListener("click", proxy(self._on_click), True)

    async def refresh(self) -> None:
        self.state = await store.state()
        label, button = by_id("gallery-place"), by_id("gallery-place-btn")
        label.textContent = {"browser": "This browser", "refused": "Not saved"}.get(self.state) or await store.label()
        act = {"browser": "choose", "gone": "choose", "reconnect": "reconnect"}.get(self.state, "")
        if act == "choose" and not store.can_folder():
            act = ""
        button.hidden = not act
        button.setAttribute("data-place", act)
        button.textContent = {"reconnect": "Reconnect", "choose": "Choose a folder…"}.get(act, "")
        if not self.moving:
            self._show(self._notice())

    def _notice(self) -> str:
        if self.state == "reconnect":
            return ("<span>Iguana Studio needs permission to use its folder again.</span>"
                    + _btn("reconnect", "Reconnect") + _btn("forget", "Use this browser instead"))
        if self.state == "gone":
            return ("<span>The folder your images were saved in is no longer there.</span>"
                    + _btn("choose", "Choose folder") + _btn("forget", "Use this browser instead"))
        if self.state == "refused":
            return ("<span>This browser keeps no data for this page (a private window?), so images "
                    "are not saved. Download the ones you want to keep.</span>")
        if self.state != "browser" or not store.can_folder():
            return self.offer()
        if self.refused:
            text = "<span>No folder was chosen, so your images stay in this browser.</span>"
            if _is_linux():
                text += ("<span>If the browser said the folder contains system files, it is probably a "
                         "Flatpak that can't see your Pictures folder. Run this, restart the browser "
                         "and try again:</span><code>flatpak override --user --filesystem=xdg-pictures "
                         f"{flatpak_app()}</code>")
            return text + _btn("choose", "Try again") + _btn("dismiss", "Close")
        if not _flag():
            return ("<span>Save your images to a folder on this computer? Pick your Pictures folder and "
                    "Iguana Studio makes its own folder in it.</span>"
                    + _btn("choose", "Choose folder") + _btn("dismiss", "Not now"))
        return self.offer()

    def _show(self, html: str) -> None:
        el = by_id("store-notice")
        el.innerHTML, el.hidden = html, not html

    def progress(self, text: str) -> None:
        el = by_id("store-progress")
        if el:
            el.textContent = text
        else:
            self._show(f'<span id="store-progress">{esc(text)}</span>')

    def _on_click(self, ev) -> None:
        btn = ev.target.closest("[data-place]")
        if not btn:
            return
        ev.stopPropagation()                     # the gallery header opens the gallery on a click
        act = str(btn.getAttribute("data-place"))
        if act in ("choose", "reconnect", "forget", "move"):
            spawn(self._do(act), act + " folder")
        elif act == "dismiss":
            _flag("1")
            self.refused = False
            self._show(self._notice())

    async def _do(self, act: str) -> None:
        try:
            if act == "choose":
                self.refused = not await store.choose_folder()
                _flag("1")
            elif act == "reconnect":
                if not await store.reconnect():
                    toast("The folder still needs your permission.", kind="error")
            elif act == "forget":
                await store.forget_folder()
        except StoreError as exc:
            toast(f"That folder can't be used: {exc}", kind="error", timeout_ms=9000)
        await self.refresh()
        await self.move()

    async def move(self) -> None:
        """Once there is a folder, everything in browser storage goes into it. Also at start,
        for a move that was cut off."""
        if self.moving or self.state != "folder" or not await store.left_in_browser():
            return
        self.moving, error = True, ""
        self.progress("Moving your images to the folder…")
        try:
            n = await store.move_to_folder(
                lambda done, total: self.progress(f"Moving your images to the folder… {done} of {total}"))
            toast(f"Moved {n} item{'' if n == 1 else 's'} to the folder." if n else "Moved to the folder.")
        except StoreError as exc:
            error = str(exc)
        finally:
            self.moving = False
        await self.refresh()
        if error and self.state == "folder":
            self._show(f"<span>Not everything could be moved to the folder: {esc(error)}. What is left is "
                       "still in this browser.</span>" + _btn("move", "Try again"))
