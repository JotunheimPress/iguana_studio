"""Export, import, and copying what the server kept before browsers did.

Export and import are for browser storage, which a browser may clear; a folder is backed up as any
other folder. The zip itself is static/zip.js. The old gallery is offered once per browser, then
stays behind a button while something in it was not copied; its files stay where they are.
"""
from __future__ import annotations

import asyncio
import json
import time

import js
from pyodide.ffi import to_js

from bff.legacy import Legacy
from ui.common import by_id, esc, proxy, spawn, toast
from ui.gallery import save_as
from ui.store import StoreError, js_call, store
from ui.style_doc import StyleError, check, new_id

STYLE_FILE_MAX = 64 * 1024
KEY = "iguana.legacy"                    # {asked, items: [names copied], prompts: [names copied]}
MEDIA = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4")


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def buttons_html() -> str:
    return ('<button type="button" class="btn-notice" id="gallery-copy" data-move="copy" hidden>Copy from server</button>'
            '<button type="button" class="btn-notice" id="gallery-import" data-move="pick">Import</button>'
            '<button type="button" class="btn-notice" id="gallery-export" data-move="export" hidden>Export all</button>'
            '<input type="file" id="import-input" accept=".zip,.json,application/zip,application/json" multiple hidden>')


class Transfer:
    def __init__(self, place) -> None:
        self.place = place                       # ui/place.py: the notice strip and the state
        self.items: list[dict] = []              # on the server, not copied yet
        self.prompts: list[dict] = []
        self.done: dict = {}

    def mount(self) -> None:
        for el_id in ("store-notice", "gallery-header"):
            by_id(el_id).addEventListener("click", proxy(self._on_click), True)
        by_id("import-input").addEventListener("change", proxy(self._on_files))

    async def load(self) -> None:
        """What the server still has that this browser did not copy."""
        try:
            self.done = json.loads(js.localStorage.getItem(KEY) or "{}")
        except Exception:  # noqa: BLE001 - no storage, or not ours
            self.done = {}
        try:
            r = await Legacy().list_async()
        except Exception as exc:  # noqa: BLE001 - asked again on the next load
            js.console.warn(f"[iguana] the old gallery could not be read: {exc}")
            return
        copied = set(self.done.get("items") or [])
        self.items = [i for i in r.get("items") or []
                      if i["name"] not in copied and i["name"].lower().endswith(MEDIA)]
        copied = set(self.done.get("prompts") or [])
        self.prompts = [p for p in r.get("prompts") or [] if p["name"] not in copied]

    def _remember(self, **more) -> None:
        self.done.update(more)
        try:
            js.localStorage.setItem(KEY, json.dumps(self.done))
        except Exception:  # noqa: BLE001 - offered again next time; a second copy adds nothing
            pass

    # --- what is offered ----------------------------------------------------------------
    def update(self, count: int, prompts: int, styles: int = 0) -> None:
        usable = self.place.state in ("browser", "folder")
        by_id("gallery-import").hidden = not usable
        by_id("gallery-export").hidden = self.place.state != "browser" or not (count or prompts or styles)
        by_id("gallery-copy").hidden = not (usable and self.done.get("asked") and (self.items or self.prompts))

    def offer(self) -> str:
        """The notice's text when nothing more pressing is in it."""
        if self.done.get("asked") or not (self.items or self.prompts):
            return ""
        parts = []
        if self.items:
            parts.append(plural(len(self.items), "image") + (" is" if len(self.items) == 1 else " are")
                         + " in the old gallery on the server")
        if self.prompts:
            n = plural(len(self.prompts), "saved prompt")
            parts.append(n if parts else n + (" is" if len(self.prompts) == 1 else " are") + " on the server")
        where = "your folder" if self.place.state == "folder" else "this browser"
        return (f"<span>{esc(', and '.join(parts))}. Copy {'it' if len(self.items) + len(self.prompts) == 1 else 'them'} "
                f"to {where}?</span>"
                '<button type="button" class="btn-notice" data-move="copy">Copy</button>'
                '<button type="button" class="btn-notice" data-move="later">Not now</button>')

    # --- clicks ---------------------------------------------------------------------------
    def _on_click(self, ev) -> None:
        btn = ev.target.closest("[data-move]")
        if not btn:
            return
        ev.stopPropagation()                     # the header opens the gallery on a click
        act = str(btn.getAttribute("data-move"))
        if act == "later":
            self._remember(asked=True)
            spawn(self.place.changed(), "notice")
        elif act == "pick":
            by_id("import-input").click()
        elif self.place.moving:
            toast("Wait until the current copy is done.")
        elif act == "copy":
            spawn(self._run(self.copy), "copy from server")
        elif act == "export":
            spawn(self._run(self.export), "export")

    def _on_files(self, _ev) -> None:
        box = by_id("import-input")
        files = [box.files.item(i) for i in range(box.files.length)]
        box.value = ""                           # the same file can be picked again
        if files and self.place.moving:
            toast("Wait until the current copy is done.")
        elif files:
            spawn(self._run(lambda: self.import_(files)), "import")

    async def _run(self, work) -> None:
        self.place.moving = True
        try:
            await work()
        except StoreError as exc:
            toast(str(exc), kind="error", timeout_ms=9000)
        finally:
            self.place.moving = False
            await self.place.changed()

    def _progress(self, text: str):
        return proxy(lambda n, total: self.place.progress(f"{text} {n} of {total}"))

    # --- the work -------------------------------------------------------------------------
    async def export(self) -> None:
        zipper = js.window.iguanaZip
        parts = await js_call(zipper.plan())
        stamp = time.strftime("%Y%m%d")
        for n, names in enumerate(parts, 1):
            say = self._progress(f"Making export {n} of {len(parts)}:" if len(parts) > 1 else "Making the export:")
            blob = await js_call(getattr(zipper, "export")(to_js(names), say))
            url = str(js.URL.createObjectURL(blob))
            save_as(f"iguana-studio-{stamp}-{n}of{len(parts)}.zip", url)
            js.setTimeout(proxy(lambda u=url: store.release(u)), 600_000)     # a big one is still being written
            await asyncio.sleep(1)               # browsers drop downloads that start together
        toast("Exported " + (f"in {len(parts)} files. Your browser may ask to allow them all."
                             if len(parts) > 1 else "to your downloads."), timeout_ms=7000)

    async def import_(self, files) -> None:
        added = skipped = prompts = styles = 0
        styles_error = ""
        for f in files:
            name = str(f.name)
            try:
                if name.lower().endswith(".json"):
                    new, was = await self._add_styles([await self._style_in(f)])
                    styles, skipped = styles + new, skipped + was
                    continue
                r = await js_call(getattr(js.window.iguanaZip, "import")(
                    f, self._progress(f"Checking {name}:"), self._progress(f"Importing {name}:")))
            except StoreError as exc:
                so_far = added + int(exc.added or 0)
                raise StoreError(exc.code, f"{name} was not imported: {exc}."
                                 + (f" {plural(so_far, 'item')} had been added before that." if so_far else "")) from None
            added, skipped, prompts = added + r["added"], skipped + r["skipped"], prompts + r["prompts"]
            try:
                styles += (await self._add_styles(json.loads(r["styles"]), strict=False))[0]
            except StoreError as exc:            # the pictures are in, and the other files can go on
                styles_error = str(exc).rstrip(".")
        self._say(added, prompts, skipped, styles)
        if styles_error:
            toast(f"The image styles were not all imported: {styles_error}.", kind="error", timeout_ms=9000)

    @staticmethod
    async def _style_in(file) -> dict:
        """The style in a file saved from the style editor."""
        if file.size > STYLE_FILE_MAX:
            raise StoreError("bad", "that is not an Iguana image style")
        try:
            return json.loads(str(await file.text()))
        except ValueError:
            raise StoreError("bad", "that is not an Iguana image style") from None

    @staticmethod
    async def _add_styles(docs: list, strict: bool = True) -> tuple[int, int]:
        """(added, already here). One with the id of another style gets an id of its own; one that
        can't be used is an error, or with `strict` off is passed over."""
        if not docs:
            return 0, 0
        mine, new, was = {s["id"]: s for s in await store.styles()}, 0, 0
        for doc in docs:
            try:
                style = check(doc)
            except StyleError as exc:
                if strict:
                    raise StoreError("bad", str(exc).rstrip(".")) from None
                js.console.warn(f"[iguana] a style was not imported: {exc}")
                continue
            if any({**s, "id": ""} == {**style, "id": ""} for s in mine.values()):
                was += 1
                continue
            if style["id"] in mine or style["id"].startswith("starter-"):      # those are Iguana's own
                style["id"] = new_id()
            await store.save_style(style)
            mine[style["id"]] = style
            new += 1
        return new, was

    @staticmethod
    def _say(added: int, prompts: int, skipped: int, styles: int = 0) -> None:
        parts = [plural(n, w) for n, w in ((added, "item"), (prompts, "prompt"), (styles, "style")) if n]
        said = ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0] if parts else "0 items"
        toast(f"Added {said}."
              + (f" {skipped} {'was' if skipped == 1 else 'were'} already here." if skipped else ""), timeout_ms=7000)

    async def copy(self) -> None:
        """The old gallery and prompts. What was copied is remembered one by one, so this can
        stop anywhere, and something deleted here later is not offered again."""
        self._remember(asked=True)
        here = {i["name"] for i in await store.items()}
        items, prompts = list(self.done.get("items") or []), list(self.done.get("prompts") or [])
        added = skipped = new = failed = 0
        todo = list(self.items)
        for n, it in enumerate(todo, 1):
            self.place.progress(f"Copying from the server: {n} of {len(todo)}")
            try:
                resp = await js.fetch("/outputs/" + str(js.encodeURIComponent(it["name"])))
                if not resp.ok:
                    raise RuntimeError(f"the server answered {resp.status}")
                saved = await store.add({k: it[k] for k in ("name", "size", "created", "meta")}, await resp.blob())
            except StoreError as exc:
                if exc.code not in ("short", "bad"):
                    raise StoreError(exc.code, f"Copying stopped after {plural(added, 'item')}: {exc}") from None
                failed += 1
                continue
            except Exception as exc:  # noqa: BLE001 - the network: the rest may still work
                js.console.warn(f"[iguana] {it['name']} was not copied: {exc}")
                failed += 1
                continue
            skipped, added = skipped + (saved in here), added + (saved not in here)
            items.append(it["name"])
            self.items.remove(it)
            self._remember(items=items)
        names = {p["name"] for p in await store.prompts()}
        for p in list(self.prompts):
            if p["name"] not in names:           # the one here stays as it is
                try:
                    await store.save_prompt(p["name"], p.get("fields") or {}, p.get("saved"))
                    new += 1
                except StoreError as exc:
                    if exc.code != "bad":
                        raise
            prompts.append(p["name"])
            self.prompts.remove(p)
            self._remember(prompts=prompts)
        if failed:
            toast(f"{plural(failed, 'item')} could not be copied. Copy from server tries again.", kind="error", timeout_ms=9000)
        self._say(added, new, skipped)
