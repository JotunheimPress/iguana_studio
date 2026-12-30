"""Browser-side helpers shared by every part of the page. Runs in Pyodide only.

Import *names* from here (``from ui.common import spawn``), never the module: pytincture's
packager follows only that form. Never name a ``js.window`` attribute with a leading
double underscore inside a class — Python mangles it (``__x`` → ``_Class__x``).
"""
from __future__ import annotations

import asyncio
import html
import json
import traceback

import js
from pyodide.ffi import create_proxy

from wapyt import message

_KEEP: list = []


def spawn(coro, label: str):
    """Run a coroutine detached, but never silently — ensure_future swallows errors."""

    async def _guarded():
        try:
            await coro
        except Exception:  # noqa: BLE001 - last line of defence
            js.console.error(f"[iguana] {label} failed:\n{traceback.format_exc()}")

    return asyncio.ensure_future(_guarded())


def proxy(fn):
    """A JS-callable proxy kept alive for the page's lifetime (listeners, timers)."""
    p = create_proxy(fn)
    _KEEP.append(p)
    return p


async def load_script(src: str) -> None:
    """Add a plain JavaScript file to the page and wait for it."""
    done = asyncio.get_event_loop().create_future()
    el = js.document.createElement("script")
    el.onload = create_proxy(lambda _e: done.done() or done.set_result(None))
    el.onerror = create_proxy(lambda _e: done.done() or done.set_exception(RuntimeError(f"{src} did not load")))
    el.src = src
    js.document.head.appendChild(el)
    await done


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def by_id(element_id: str):
    """``getElementById``; a miss is ``JsNull`` (falsy, but not ``None``)."""
    return js.document.getElementById(element_id)


def page_inert(on: bool) -> None:
    """Keep focus and clicks out of the page while a panel is over it."""
    for part in js.document.querySelectorAll("#ig-app"):
        part.inert = on


async def copy_text(text: str) -> None:
    """Put a text on the clipboard. Over plain http there is no clipboard API, so the old way is the way there."""
    try:
        await js.navigator.clipboard.writeText(text)
    except Exception:  # noqa: BLE001 - not there, or not allowed
        box, was = js.document.createElement("textarea"), js.document.activeElement
        box.value, box.readOnly = text, True
        (was.parentElement if was and was.parentElement else js.document.body).appendChild(box)
        box.select()
        done = js.document.execCommand("copy")
        box.remove()
        if was:
            was.focus()
        if not done:
            toast("This browser did not allow copying. Select the text instead.", kind="error")
            return
    toast("Copied.")


def toast(text: str, kind: str = "info", timeout_ms: int = 4000) -> None:
    message.toast(text, kind=kind, timeout_ms=timeout_ms)


def failed(result, what: str) -> bool:
    """True (and a toast) when a BFF result is an error: ``if failed(r, "x"): return``."""
    if isinstance(result, dict) and result.get("ok"):
        return False
    error = result.get("error") if isinstance(result, dict) else None
    toast(f"Could not {what}: {error}" if error else f"Could not {what}.", kind="error",
          timeout_ms=7000)
    return True


def fmt_gb(n) -> str:
    """Bytes as GiB with one decimal, the unit nvidia-smi and the stack dashboard show."""
    try:
        return f"{float(n) / 1024 ** 3:.1f}"
    except (TypeError, ValueError):
        return "?"


def settings_line(meta) -> str:
    """One line for a saved settings record (services/meta.py): model · size · steps · … · seed.
    Only what the task used is in the record, so only that is shown."""
    s = (meta or {}).get("settings") if isinstance(meta, dict) else None
    if not isinstance(s, dict):
        return ""
    guidance = meta.get("task") in ("kontext", "pulid") or "flux" in str(s.get("checkpoint") or "").lower()
    parts = []
    if s.get("checkpoint"):
        name = str(s["checkpoint"])
        parts.append(name.rsplit(".", 1)[0] if "." in name else name)
    if s.get("width") and s.get("height"):
        parts.append(f"{s['width']}×{s['height']}")
    if s.get("length"):
        parts.append(f"{s['length']} frames")
    if s.get("steps") is not None:
        parts.append(f"{s['steps']} steps")
    if s.get("cfg") is not None:
        parts.append(f"{'guidance' if guidance else 'CFG'} {s['cfg']:g}")
    if s.get("denoise") is not None:
        parts.append(f"denoise {s['denoise']:g}")
    if s.get("seed") is not None:
        parts.append(f"seed {s['seed']}")
    return " · ".join(parts)


# ── the classic page's browser state ─────────────────────────────────────────
# The classic page's localStorage blob, kept so nobody lost their fields at the switch-over.
# Writes MERGE, so keys written by another part of the page are never dropped.
STATE_KEY = "studio_v1"


def load_state() -> dict:
    try:
        data = json.loads(js.localStorage.getItem(STATE_KEY) or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - private mode, corrupt blob
        return {}


def save_state(patch: dict) -> None:
    data = load_state()
    data.update(patch)
    try:
        js.localStorage.setItem(STATE_KEY, json.dumps(data))
    except Exception:  # noqa: BLE001 - storage full / blocked: state just won't persist
        pass
