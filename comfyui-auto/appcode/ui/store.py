"""The page's side of the store (static/store.js): where the gallery, the saved prompts and the
image styles are.

Thin on purpose: the rules live in store.js, which both places share. Files stay JavaScript
Blobs and never become Python bytes. Every failure is a StoreError with store.js's `code`.

    from ui.store import StoreError, store
"""
from __future__ import annotations

import json

import js
from pyodide.ffi import JsException, to_js

from ui.common import proxy
from ui.style_doc import StyleError, check


class StoreError(Exception):
    def __init__(self, code: str, message: str, added=0) -> None:
        super().__init__(message)
        self.code = code
        self.added = added                       # an import that stopped: how many got in


async def _do_js(promise):
    """The promise's value as it is, still a JavaScript one."""
    try:
        return await promise
    except JsException as e:
        raise StoreError(str(getattr(e, "code", "") or "failed"), str(getattr(e, "message", e)),
                         getattr(e, "added", 0)) from None


async def _do(promise):
    r = await _do_js(promise)
    if type(r).__name__ in ("JsNull", "JsUndefined"):
        return None
    return r.to_py() if hasattr(r, "to_py") else r        # a Blob comes back as it is


js_call = _do                                              # for static/zip.js, which fails the same way


def _js(value):
    return to_js(value, dict_converter=js.Object.fromEntries)


class Store:
    @property
    def _s(self):
        return js.window.iguanaStore

    async def state(self) -> str:
        """"browser", "folder", "reconnect", "gone" or "refused" (store.js)."""
        return await _do(self._s.state())

    async def items(self) -> list[dict]:
        return await _do(self._s.items())

    async def meta(self, name: str) -> dict | None:
        return await _do(self._s.meta(name))

    async def blob(self, name: str):
        return await _do(self._s.blob(name))

    async def url(self, name: str) -> str:
        """An object URL; hand it back to release()."""
        return await _do(self._s.url(name))

    async def thumb_url(self, name: str) -> str | None:
        return await _do(self._s.thumbUrl(name))

    def release(self, url: str | None) -> None:
        if url:
            self._s.release(url)

    async def add(self, item: dict, blob) -> str:
        """Returns the name it was saved under. Only then may the server let go of it."""
        return await _do(self._s.add(_js(item), blob))

    async def remove(self, name: str) -> None:
        await _do(self._s.remove(name))

    async def prompts(self) -> list[dict]:
        return await _do(self._s.prompts())

    async def save_prompt(self, name: str, fields: dict, saved=None) -> dict:
        return await _do(self._s.savePrompt(_js({"name": name, "fields": fields, "saved": saved})))

    async def remove_prompt(self, name: str) -> None:
        await _do(self._s.removePrompt(name))

    async def styles(self) -> list[dict]:
        """The user's image styles, by name. One that can't be used is left out, not deleted."""
        out = []
        # As JSON: a null would otherwise arrive as JsNull, which is not None.
        for doc in json.loads(str(js.JSON.stringify(await _do_js(self._s.styles())))):
            try:
                out.append(check(doc))
            except StyleError as exc:
                js.console.warn(f"[iguana] a style was left out: {exc}")
        return out

    async def save_style(self, style: dict) -> None:
        """Adds it, or replaces the one with its id. `style` is a checked one."""
        await _do(self._s.saveStyle(js.JSON.parse(json.dumps(style))))

    async def remove_style(self, style_id: str) -> None:
        await _do(self._s.removeStyle(style_id))

    async def usage(self) -> dict:
        return await _do(self._s.usage())

    def on_change(self, fn) -> None:
        self._s.onChange(proxy(fn))

    def can_folder(self) -> bool:
        return bool(self._s.canFolder())

    async def choose_folder(self) -> bool:
        return bool(await _do(self._s.chooseFolder()))

    async def label(self) -> str:
        """"Pictures/Iguana Studio", or "" when no folder was chosen."""
        return str(await _do(self._s.label()) or "")

    async def forget_folder(self) -> None:
        await _do(self._s.forgetFolder())

    async def reconnect(self) -> bool:
        return bool(await _do(self._s.reconnect()))

    async def left_in_browser(self) -> int:
        return int(await _do(self._s.leftInBrowser()))

    async def move_to_folder(self, progress=None) -> int:
        return int(await _do(self._s.moveToFolder(proxy(progress) if progress else None)))


store = Store()
