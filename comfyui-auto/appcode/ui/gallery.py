"""The gallery and the shared "⋯" item menu.

What is in it comes from the store (ui/store.py): the browser's own storage or a folder on this
computer. Nothing here asks the server.

Gallery: collapsed it is a header strip; open, it takes over the workspace (the output area
hides). It is VIRTUALISED: `items` is the whole list and only the rows in view (plus
OVERSCAN) are built, so thousands of outputs cost what a few dozen do. Tile geometry comes from
CSS custom properties (--gtile, --gitem-h, --ggap) so restyling keeps the row math right; tiles
stay hard-sized. A tile's picture is an object URL, made when the tile comes into view (`Thumbs`).

Viewer (ui/viewer.py): clicking a tile opens the full-screen viewer on that file, with
previous / next, zoom and the same actions as the menu. Result cards open it too (`view`).

Item menu: ONE element on <body>, position: fixed — the gallery clips overflow and
virtualisation destroys tiles on scroll, so a menu anchored inside a tile would vanish.
Right-aligned to its button, flipped above when there is no room below; closes on an
outside click, Escape, scroll of either area, and resize. Actions: Download, Refine / Edit /
Animate (images only), Reuse settings (outputs saved with their settings), Delete. Names travel
as escaped data attributes, never as inline JS.
"""
from __future__ import annotations

import js

from wapyt import message

from ui.common import by_id, esc, proxy, spawn, toast
from ui.store import StoreError, store
from ui.viewer import Viewer

VIDEO = (".mp4",)
SOURCES = (".png", ".jpg", ".jpeg", ".webp")     # what Refine / Edit / Animate take
OVERSCAN = 2
KEPT_HERE = ("<p>Your images are kept in this browser only. Clearing its site data deletes them. "
             "Export all makes a backup.</p>")


def px(value) -> float:
    """JS parseFloat for CSS lengths: "140px" → 140.0 (Python's float() rejects the unit)."""
    s = str(value or "").strip()
    for unit in ("px", "rem", "em"):
        if s.endswith(unit):
            s = s[: -len(unit)]
            break
    try:
        return float(s)
    except ValueError:
        return 0.0


def is_video(name: str) -> bool:
    return name.lower().endswith(VIDEO)


def save_as(name: str, url: str) -> None:
    """Hand a file to the browser's downloads."""
    a = js.document.createElement("a")
    a.href, a.download = url, name
    js.document.body.appendChild(a)
    a.click()
    a.remove()


def menu_button(name: str, meta: bool = False) -> str:
    """`meta`: this output's settings were saved, so its menu offers Reuse settings."""
    return (f'<button type="button" class="item-menu-btn" data-name="{esc(name)}" '
            + ('data-meta="1" ' if meta else "") +
            f'title="More actions" aria-label="More actions for {esc(name)}">⋯</button>')


def fmt_size(n: int) -> str:
    for unit in ("KB", "MB"):
        n /= 1024
        if n < 1000:
            return f"{n:.0f} {unit}"
    return f"{n / 1024:.1f} GB"


def gallery_html(extra: str = "") -> str:
    """`extra`: more buttons for the header."""
    return ('<div class="gallery-section" id="gallery-section">'
            '<div class="gallery-header" id="gallery-header"><span class="gallery-title">Gallery</span>'
            '<span class="gallery-count" id="gallery-count">loading…</span>'
            '<span class="gallery-place" id="gallery-place"></span>'
            + extra +
            '<button type="button" class="btn-notice" id="gallery-place-btn" hidden></button>'
            '<span class="gallery-toggle-icon" id="gallery-icon">▼</span></div>'
            '<div class="gallery-grid" id="gallery-grid"><div class="gallery-sizer" id="gallery-sizer">'
            '<div class="inner" id="gallery-inner"></div></div></div></div>')


class Thumbs:
    """Object URLs for the tiles in view. Each one holds memory until it is released, so only
    the last KEEP are kept; the pictures themselves are cached by the store."""
    KEEP, AT_ONCE = 400, 6

    def __init__(self) -> None:
        self.urls: dict[str, str] = {}           # key -> URL ("" = there is no picture), oldest first
        self.wanted: list[tuple[str, str]] = []  # (key, name) in view, still to load
        self.running = 0

    @staticmethod
    def key(item: dict) -> str:
        return f"{item['name']}|{item.get('size')}"

    def want(self, items: list[dict]) -> None:
        """Only what is in view now: a fling through the gallery loads where it stops."""
        self.wanted = [(self.key(it), it["name"]) for it in items if self.key(it) not in self.urls]
        while self.running < min(self.AT_ONCE, len(self.wanted) + self.running) and self.wanted:
            self.running += 1
            spawn(self._work(), "thumbnails")

    async def _work(self) -> None:
        try:
            while self.wanted:
                key, name = self.wanted.pop(0)
                if key in self.urls:
                    continue
                try:
                    url = await (store.url(name) if is_video(name) else store.thumb_url(name)) or ""
                except StoreError:
                    url = ""                             # gone, or not readable: the tile stays plain
                if key in self.urls:                     # another worker was asked for it as well
                    store.release(url)
                    continue
                self.urls[key] = url
                self._put(key, url)
                while len(self.urls) > self.KEEP:
                    store.release(self.urls.pop(next(iter(self.urls))))
        finally:
            self.running -= 1

    def _put(self, key: str, url: str) -> None:
        for el in js.document.querySelectorAll("#gallery-inner .gthumb"):
            if url and str(el.getAttribute("data-key")) == key:
                el.src = url

    def drop(self, name: str) -> None:
        for key in [k for k in self.urls if k.rsplit("|", 1)[0] == name]:
            store.release(self.urls.pop(key))

    def clear(self) -> None:
        for url in self.urls.values():
            store.release(url)
        self.urls, self.wanted = {}, []


class ItemMenu:
    def __init__(self, on_send, on_delete, on_reuse, on_download) -> None:
        self.on_send, self.on_delete, self.on_reuse = on_send, on_delete, on_reuse
        self.on_download = on_download
        self.anchor = None
        self.name = ""
        menu = js.document.createElement("div")
        menu.className, menu.id = "item-menu", "item-menu"
        js.document.body.appendChild(menu)
        menu.addEventListener("click", proxy(self._on_menu_click))
        js.document.addEventListener("click", proxy(self._on_doc_click))
        js.document.addEventListener("keydown", proxy(
            lambda e: self.close() if e.key == "Escape" else None))
        js.window.addEventListener("resize", proxy(lambda e: self.close()))

    def bind(self, container) -> None:
        """Delegate "⋯" clicks inside a container; scrolling it closes the menu."""
        container.addEventListener("click", proxy(self._on_btn_click))
        container.addEventListener("scroll", proxy(lambda e: self.close()))

    def _on_btn_click(self, ev) -> None:
        btn = ev.target.closest(".item-menu-btn")
        if not btn:
            return
        ev.stopPropagation()
        ev.preventDefault()
        if self.anchor is not None and self.anchor == btn:
            self.close()                                   # same button: toggle shut
        else:
            self.open(btn, str(btn.getAttribute("data-name")))

    def _on_doc_click(self, ev) -> None:
        t = ev.target
        if not t.closest(".item-menu") and not t.closest(".item-menu-btn"):
            self.close()

    def open(self, btn, name: str) -> None:
        self.close()
        self.name, self.anchor = name, btn
        rows = ['<button type="button" data-act="download"><span class="mi-icon">↓</span>Download</button>']
        if name.lower().endswith(SOURCES):
            rows += [f'<button type="button" data-act="{a}"><span class="mi-icon">{i}</span>{lab}</button>'
                     for a, i, lab in (("refine", "✎", "Refine"), ("edit", "✦", "Edit"),
                                       ("animate", "▷", "Animate"))]
        if btn.getAttribute("data-meta"):                  # images and videos alike
            rows.append('<button type="button" data-act="reuse"><span class="mi-icon">↺</span>'
                        'Reuse settings</button>')
        rows += ['<div class="sep"></div>',
                 '<button type="button" class="danger" data-act="delete">'
                 '<span class="mi-icon">✕</span>Delete</button>']
        menu = by_id("item-menu")
        menu.innerHTML = "".join(rows)
        menu.classList.add("open")                         # show before measuring
        btn.classList.add("open")
        r = btn.getBoundingClientRect()
        w, h = menu.offsetWidth, menu.offsetHeight
        left, top = r.right - w, r.bottom + 4
        if top + h > js.window.innerHeight - 8:            # no room below: flip above
            top = max(8, r.top - h - 4)
        left = max(8, min(left, js.window.innerWidth - w - 8))
        menu.style.left, menu.style.top = f"{left}px", f"{top}px"

    def close(self) -> None:
        menu = by_id("item-menu")
        if menu:
            menu.classList.remove("open")
        if self.anchor is not None:
            self.anchor.classList.remove("open")
        self.anchor = None

    def _on_menu_click(self, ev) -> None:
        el = ev.target.closest("[data-act]")
        if not el:
            return
        act, name = str(el.getAttribute("data-act")), self.name
        # Close first: these switch mode or open a confirm, and a menu left hanging over
        # what they just filled in is exactly what the user would have to click away.
        self.close()
        if act in ("refine", "edit", "animate"):
            self.on_send(act, name)
        elif act == "reuse":
            self.on_reuse(name)
        elif act == "download":
            self.on_download(name)
        elif act == "delete":
            self.on_delete(name)


class GalleryView:
    def __init__(self, on_toggle=None) -> None:
        self.items: list[dict] = []
        self.is_open = False
        self.key = ""
        self.pending = False
        self.on_toggle = on_toggle or (lambda is_open: None)
        self.viewer: Viewer | None = None
        self.thumbs = Thumbs()
        self.place = ""

    def mount(self, menu: ItemMenu) -> None:
        by_id("gallery-header").addEventListener("click", proxy(lambda e: self.toggle()))
        grid = by_id("gallery-grid")
        grid.addEventListener("scroll", proxy(lambda e: self.schedule(False)))
        grid.addEventListener("click", proxy(self._on_click))
        js.window.addEventListener("resize", proxy(lambda e: self._on_resize()))
        menu.bind(grid)
        # The viewer walks this list and reuses the menu's actions (send / delete).
        self.viewer = Viewer(lambda: self.items, menu.on_send, menu.on_delete, menu.on_reuse,
                             menu.on_download)

    def _on_resize(self) -> None:
        self.key = ""
        self.schedule(True)

    def _on_click(self, ev) -> None:
        thumb = ev.target.closest(".gthumb")
        item = thumb.closest(".gallery-item") if thumb else None
        if item and not ev.target.closest(".item-menu-btn"):
            self.viewer.open(str(item.getAttribute("data-file")))

    async def view(self, name: str) -> None:
        """Open the viewer on `name`. A result card's file may be newer than the list
        (the refresh after a job is still in flight), so reload once if it is missing."""
        if not any(it.get("name") == name for it in self.items):
            await self.load()
        if not any(it.get("name") == name for it in self.items):
            toast(f"{name} is no longer in the gallery.", kind="error")
            return
        self.viewer.open(name)

    # --- open / close -----------------------------------------------------------------
    def toggle(self) -> None:
        self.is_open = not self.is_open
        for el_id, cls in (("gallery-grid", "open"), ("gallery-icon", "open"),
                           ("gallery-section", "open")):
            by_id(el_id).classList.toggle(cls, self.is_open)
        by_id("workspace").classList.toggle("gallery-open", self.is_open)
        self.on_toggle(self.is_open)
        if self.is_open:
            self.key = ""
            spawn(self.load(), "gallery")

    def close(self) -> None:
        if self.viewer is not None:
            self.viewer.close()
        if self.is_open:
            self.toggle()

    # --- data -------------------------------------------------------------------------
    async def load(self) -> None:
        place = await store.state()
        if place != self.place:                              # other files, perhaps with the same names
            self.place = place
            self.thumbs.clear()
        try:
            self.items = list(await store.items() or [])
        except StoreError:                                   # the notice (ui/place.py) says why
            self.items = []
        self._count()
        self.key = ""
        self.render(True)
        if self.viewer is not None:
            self.viewer.sync()

    async def meta(self, name: str):
        """An output's saved settings, or None (with a toast saying why)."""
        try:
            rec = await store.meta(name)
        except StoreError as exc:
            toast(f"Could not read the settings of {name}: {exc}", kind="error")
            return None
        if not rec:
            toast(f"No settings were saved with {name}.", kind="error")
        return rec or None

    def _count(self) -> None:
        n = len(self.items)
        size = sum(int(it.get("size") or 0) for it in self.items)
        by_id("gallery-count").textContent = (f"{n} item{'' if n == 1 else 's'}"
                                              + (f" · {fmt_size(size)}" if n else ""))

    def forget(self, name: str) -> None:
        """Drop a deleted file from the list (the DOM holds only visible rows)."""
        self.items = [it for it in self.items if it.get("name") != name]
        self._count()
        self.render(True)
        if self.viewer is not None:
            self.viewer.removed(name)

    async def delete(self, name: str, unsaved, on_removed) -> None:
        """`unsaved(name)` deals with a result that never reached the gallery, and says if it did."""
        where = ("the file from your folder" if self.place == "folder" else "it from this browser")
        if not await message.confirm(
                f"Delete {name}?\n\nThis removes {where} for good — there is no undo.",
                title="Delete output", ok_text="Delete", danger=True):
            return
        if not await unsaved(name):
            try:
                await store.remove(name)
            except StoreError as exc:
                toast(f"Could not delete {name}: {exc}", kind="error", timeout_ms=7000)
                return
        # One file can be on screen twice (result card + tile): drop every match. Compared
        # in Python, not via an attribute selector, so no quoting to get wrong.
        for el in list(js.document.querySelectorAll("[data-file]")):
            if str(el.getAttribute("data-file")) == name:
                store.release(str(el.getAttribute("data-url") or ""))      # a result card's own
                el.remove()
        self.thumbs.drop(name)
        self.forget(name)
        on_removed()

    # --- virtual window -----------------------------------------------------------------
    def schedule(self, force: bool) -> None:
        if self.pending:
            return
        self.pending = True

        def frame(_ts):
            self.pending = False
            self.render(force)

        js.requestAnimationFrame(proxy(frame))

    def render(self, force: bool = False) -> None:
        grid, sizer, inner = by_id("gallery-grid"), by_id("gallery-sizer"), by_id("gallery-inner")
        if not self.is_open or not grid.clientWidth:        # collapsed: width is 0
            return
        n = len(self.items)
        if not n:
            sizer.style.height = ""
            inner.innerHTML = ('<div class="gallery-empty">No outputs yet.' + (KEPT_HERE if self.place == "browser" else "")
                               + '</div>')
            self.key = "empty"
            return
        root = js.getComputedStyle(js.document.documentElement)
        tile = px(root.getPropertyValue("--gtile"))
        item_h = px(root.getPropertyValue("--gitem-h"))
        gap = px(root.getPropertyValue("--ggap"))
        cs = js.getComputedStyle(grid)
        avail = grid.clientWidth - px(cs.paddingLeft) - px(cs.paddingRight)
        cols = max(1, int((avail + gap) // (tile + gap)))
        rows = -(-n // cols)
        row_h = item_h + gap
        sizer.style.height = f"{rows * row_h - gap}px"
        first = max(0, int(grid.scrollTop // row_h) - OVERSCAN)
        last = min(rows - 1, int((grid.scrollTop + grid.clientHeight) // row_h) + OVERSCAN)
        start, end = first * cols, min(n, (last + 1) * cols)
        key = f"{cols}:{start}:{end}"
        if key == self.key and not force:
            return
        self.key = key
        inner.style.gridTemplateColumns = f"repeat({cols}, {tile}px)"
        inner.style.transform = f"translateY({first * row_h}px)"
        inner.innerHTML = "".join(self._tile(it) for it in self.items[start:end])
        self.thumbs.want(self.items[start:end])

    def _tile(self, item: dict) -> str:
        name = esc(item["name"])
        key = self.thumbs.key(item)
        url = self.thumbs.urls.get(key)                      # else Thumbs fills it in
        src = f'src="{esc(url)}" ' if url else ""
        media = (f'<video class="gthumb" {src}data-key="{esc(key)}" muted preload="metadata" title="{name}"></video>'
                 if is_video(item["name"]) else
                 f'<img class="gthumb" {src}data-key="{esc(key)}" alt="" title="{name}" decoding="async">')
        return (f'<div class="gallery-item" data-file="{name}">{media}'
                f'<span class="gname">{name}</span>{menu_button(item["name"], bool(item.get("meta")))}</div>')
