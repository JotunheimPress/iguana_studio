"""The output area: job card, live progress, results, errors; and saving what a job made.

Progress arrives over `Studio.follow()` (a @bff_stream). The stream ends itself before
pytincture's 300 s cap with `{"type": "continue"}` and is simply called again.

Results are the browser's to keep. The server holds a finished job's files until this page has
fetched them, put them in the store and said so (`collected`). A job stays on the list in
ui/pending.py until then, so a closed tab, a lost connection or a full disk loses nothing: `tend()`
picks it up again, here or in another tab. What could not be saved is still shown, with the
reason and a Download button.

The card's text and bar are rewritten in place: replacing the node restarts the CSS spinner,
which reads as the job having started over.
"""
from __future__ import annotations

import js
from pyodide.ffi import to_js

from bff.studio import Studio
from ui.common import by_id, esc, proxy, settings_line, spawn, toast
from ui.gallery import is_video, menu_button
from ui.pending import forget, known, let_go, orphans, touch
from ui.store import StoreError, store

TRIES = 3                        # fetching one job's files, before waiting for a reload
KEPT = "the server keeps it for 24 hours."


def fmt_eta(secs) -> str:
    if secs is None or secs < 0:
        return ""
    if secs < 60:
        return f"~{secs}s left"
    return f"~{secs // 60}m {secs % 60:02d}s left"


def status_text(d: dict) -> str:
    if d.get("cancelling"):
        return "Cancelling…"
    p = d.get("progress") or {}
    phase = d.get("phase") or "working"
    if not p.get("max"):
        return phase[:1].upper() + phase[1:] + "…"
    pct = round(p["value"] / p["max"] * 100)
    eta = fmt_eta(d.get("eta"))
    return f"{phase} · step {p['value']}/{p['max']} · {pct}%" + (f" · {eta}" if eta else "")


def not_saved_text(name: str, exc: StoreError, place: str) -> str:
    if exc.code == "full":
        what = ("The drive your folder is on" if place == "folder" else "This browser")
        return (f"{what} is out of space, so {name} was not saved to the gallery. Download it now, "
                f"or delete some items: {KEPT}")
    if exc.code in ("reconnect", "gone"):
        return f"{name} is not saved yet: your folder can't be used right now. See the note below; {KEPT}"
    if exc.code == "refused":
        return f"This browser keeps no data for this page, so {name} was not saved. Download it now: {KEPT}"
    return f"{name} was not saved ({exc}). Download it now, or reload to try again: {KEPT}"


def output_html() -> str:
    return ('<div class="output-area" id="output-area">'
            '<div class="output-placeholder" id="output-placeholder"><div class="big">🎨</div>'
            '<div>Write a prompt and hit Generate</div></div></div>')


class JobView:
    def __init__(self, on_busy, on_finished) -> None:
        self.on_busy = on_busy                  # called when a job left by another tab is taken up
        self.on_finished = on_finished          # called with (ok: bool) when a followed job ends
        self.job_id = ""                        # the job being followed; Cancel needs it
        self.held: dict[str, dict] = {}         # name -> {job, blob, meta}: shown, not saved
        self.waiting: dict[str, dict] = {}      # job id -> its state: the store said no
        self.saved: dict[str, set] = {}         # job id -> its files that are in the store
        self.tries: dict[str, int] = {}
        self.collecting: set[str] = set()
        self.tending = False
        # One delegated listener: the card is rebuilt per job, the output area is not.
        by_id("output-area").addEventListener("click", proxy(self._on_click))
        js.window.addEventListener("pagehide", proxy(
            lambda _e: let_go(self.job_id) if self.job_id else None))

    # --- card -------------------------------------------------------------------------
    def status(self, msg: str) -> None:
        self.clear()
        by_id("output-placeholder").classList.add("hidden")
        div = js.document.createElement("div")
        div.className, div.id = "job-status", "job-status-el"
        div.innerHTML = (f'<div class="spinner"></div><span id="job-status-text">{esc(msg)}</span>'
                         '<div class="job-bar" id="job-bar" hidden><span></span></div>'
                         '<button type="button" class="job-cancel" id="job-cancel">Cancel</button>')
        by_id("output-area").prepend(div)
        # Nothing to cancel until the server has given the job an id (uploading, queuing).
        by_id("job-cancel").hidden = not self.job_id

    def update(self, d: dict) -> None:
        el = by_id("job-status-text")
        if not el:
            return self.status(status_text(d))
        el.textContent = status_text(d)
        self._cancel_button(bool(d.get("cancelling")))
        bar, p = by_id("job-bar"), d.get("progress") or {}
        if p.get("max") and not d.get("cancelling"):
            bar.hidden = False
            bar.firstChild.style.width = f"{p['value'] / p['max'] * 100:.1f}%"
        else:
            bar.hidden = True

    def clear(self) -> None:
        el = by_id("job-status-el")
        if el:
            el.remove()

    # --- cancel -----------------------------------------------------------------------
    def _cancel_button(self, cancelling: bool) -> None:
        btn = by_id("job-cancel")
        if btn:
            btn.hidden = not self.job_id
            btn.disabled = cancelling
            btn.textContent = "Cancelling…" if cancelling else "Cancel"

    def _on_click(self, ev) -> None:
        btn = ev.target.closest("#job-cancel")
        if btn and self.job_id and not btn.disabled:
            spawn(self.cancel(), "cancel job")

    async def cancel(self) -> None:
        """Ask the server to stop the job. The stream then reports `cancelled` and
        follow() finishes the card; a refusal puts the button back."""
        job_id = self.job_id
        self._cancel_button(True)
        try:
            r = await Studio().cancel_async(job_id)
        except Exception as exc:  # noqa: BLE001 - network failure → same as a refusal
            r = {"ok": False, "error": str(exc)}
        if not r.get("ok") and self.job_id == job_id:
            self._cancel_button(False)
            toast(r.get("error") or "Could not cancel the job.", "error")

    def cancelled(self) -> None:
        self._note("error-card cancelled-card", "Cancelled.")

    def error(self, msg: str) -> None:
        self._note("error-card", "⚠ " + msg)

    def _note(self, cls: str, text: str) -> None:
        self.clear()
        by_id("output-placeholder").classList.add("hidden")
        div = js.document.createElement("div")
        div.className, div.textContent = cls, text
        by_id("output-area").prepend(div)

    # --- results ----------------------------------------------------------------------
    def _card(self, name: str):
        for el in js.document.querySelectorAll("#output-area .output-card"):
            if str(el.getAttribute("data-file")) == name:
                return el
        return None

    def show(self, name: str, blob, meta=None, warn: str = "") -> None:
        """A result's card. `meta`: the settings it was made with — a line under it, and
        Reuse settings in its menu. `warn`: why it is not in the gallery."""
        card = self._card(name)
        if card is None:
            by_id("output-placeholder").classList.add("hidden")
            line, url = settings_line(meta), str(js.URL.createObjectURL(blob))
            card = js.document.createElement("div")
            card.className = "output-card"
            card.setAttribute("data-file", name)
            card.setAttribute("data-url", url)           # released when the card goes (drop_card)
            media = (f'<video src="{esc(url)}" autoplay loop muted playsinline controls></video>'
                     if is_video(name) else
                     # A click opens the gallery viewer (Iguana wires it on #output-area).
                     f'<img class="output-img" src="{esc(url)}" alt="{esc(name)}">')
            card.innerHTML = (media + menu_button(name, bool(meta))
                              + (f'<div class="output-meta">{esc(line)}</div>' if line else "")
                              + '<div class="output-warn" hidden><span></span>'
                                f'<a class="btn-notice" href="{esc(url)}" download="{esc(name)}">Download</a></div>')
            by_id("output-area").prepend(card)
        note = card.querySelector(".output-warn")
        note.firstChild.textContent = warn
        note.hidden = not warn

    # --- saving them ------------------------------------------------------------------
    async def _fetch(self, job_id: str, f: dict):
        """A held file as a Blob, or None if the server no longer has it."""
        resp = await js.fetch(f"/held/{job_id}/{js.encodeURIComponent(f['name'])}",
                              to_js({"cache": "no-store"}, dict_converter=js.Object.fromEntries))
        if resp.status == 404:
            return None
        if not resp.ok:
            raise StoreError("network", f"the server answered {resp.status}")
        return await resp.blob()

    async def collect(self, job_id: str, d: dict) -> bool:
        """Save a finished job's files, show them, and only then tell the server to let go."""
        if job_id in self.collecting:
            return False
        self.collecting.add(job_id)
        self.waiting.pop(job_id, None)
        saved, meta, refused, lost = self.saved.setdefault(job_id, set()), d.get("meta") or None, False, []
        try:
            for f in d.get("files") or []:
                name = f["name"]
                if name in saved:
                    continue
                touch(job_id)
                blob = (self.held.get(name) or {}).get("blob")
                try:
                    if blob is None:
                        blob = await self._fetch(job_id, f)
                    if blob is None:                     # another tab may have saved it already
                        if any(i["name"] == name for i in await store.items()):
                            self.show(name, await store.blob(name), meta)
                            saved.add(name)
                        else:
                            lost.append(name)
                        continue
                    kept = await store.add({"name": name, "size": f.get("size"), "job_id": job_id, "meta": meta,
                                            "created": (meta or {}).get("created") or d.get("created")}, blob)
                except Exception as exc:  # noqa: BLE001 - the network, or the store
                    if not isinstance(exc, StoreError):
                        exc = StoreError("network", "the connection was lost")
                    if exc.code in ("network", "short") or blob is None:
                        self.tries[job_id] = self.tries.get(job_id, 0) + 1
                        if self.tries[job_id] >= TRIES:
                            refused = True
                            self.error(f"{name} could not be fetched: {exc}. Reload to try again: {KEPT}")
                        else:
                            let_go(job_id)
                            return False                 # tend() tries again
                        continue
                    refused = True
                    self.held[name] = {"job": job_id, "blob": blob, "meta": meta}
                    place = "folder" if await store.label() else "browser"
                    self.show(name, blob, meta, not_saved_text(name, exc, place))
                    continue
                self.held.pop(name, None)
                saved.add(name)
                self.show(name, blob, meta)
                if kept != name:                         # that name was taken by something else
                    self._card(name).setAttribute("data-file", kept)
                    self._card(kept).querySelector(".item-menu-btn").setAttribute("data-name", kept)
            if lost:
                self.error(f"{', '.join(lost)}: no longer on the server.")
            if refused:
                self.waiting[job_id] = d
                let_go(job_id)
                return False
            await self._confirm(job_id)
            return True
        finally:
            self.collecting.discard(job_id)

    async def _confirm(self, job_id: str) -> None:
        """Everything is saved. If the server can't be told now, the id stays on the list."""
        try:
            r = await Studio().collected_async(job_id)
        except Exception:  # noqa: BLE001 - told again by tend(), or after a reload
            r = {}
        if isinstance(r, dict) and r.get("ok"):
            forget(job_id)
        else:
            let_go(job_id)

    async def retry(self) -> None:
        """The store changed: room was made, or the folder is back."""
        for job_id, d in list(self.waiting.items()):
            await self.collect(job_id, d)

    async def discard(self, name: str) -> bool:
        """Delete on a result that was never saved. True if it was one."""
        entry = self.held.pop(name, None)
        if entry is None:
            return False
        job_id = entry["job"]
        self.saved.setdefault(job_id, set()).add(name)   # dealt with: not to be fetched again
        if not any(e["job"] == job_id for e in self.held.values()):
            self.waiting.pop(job_id, None)
            await self._confirm(job_id)
        return True

    # --- following a job --------------------------------------------------------------
    async def follow(self, job_id: str) -> None:
        self.job_id = job_id
        touch(job_id)
        self._cancel_button(False)
        last = {}
        try:
            while True:
                again = False
                async for ev in Studio().follow(job_id):
                    touch(job_id)
                    if ev.get("type") == "continue":
                        again = True
                        break
                    last = ev
                    if ev.get("status") in ("pending", "running"):
                        self.update(ev)
                if not again:
                    break
        except Exception as exc:  # noqa: BLE001 - the connection, not the job
            js.console.warn(f"[iguana] lost the progress of {job_id}: {exc}")
            last = {"status": "lost"}
        finally:
            self.job_id = ""
        ok = False
        if last.get("status") == "done":
            self.status("Saving…")
            ok = await self.collect(job_id, last)
            self.clear()
        elif last.get("status") in ("lost", "pending", "running"):
            let_go(job_id)
            self.error("The connection to the server was lost. The job goes on, and is picked up "
                       "again when the server answers.")
        else:
            self._ended(job_id, last)
        self.on_finished(ok)

    def _ended(self, job_id: str, d: dict) -> None:
        """A job there will be no output of."""
        expected = known(job_id)                         # not if another tab saved it just now
        forget(job_id)
        status = d.get("status")
        if status == "cancelled":
            self.cancelled()
        elif status != "not_found":
            self.error(d.get("message") or "Unknown error")
        elif expected:
            self.error("That job is no longer known to the server: it restarted while the job was "
                       "running, or the job finished more than 24 hours ago.")

    async def tend(self, busy) -> None:
        """Take up jobs nobody is following: finished ones are saved, a running one is followed.
        At start and every few seconds. `busy()`: this page is on a job already."""
        if self.tending:
            return
        self.tending = True
        try:
            for job_id in orphans():
                if job_id == self.job_id or job_id in self.collecting or job_id in self.waiting:
                    continue
                r = await Studio().job_async(job_id)
                status = r.get("status") if isinstance(r, dict) else None
                if status == "done":
                    await self.collect(job_id, r)
                elif status in ("pending", "running"):
                    if not busy():
                        self.on_busy()
                        self.job_id = job_id             # so that the card has its Cancel button
                        self.status("Reconnecting…")
                        await self.follow(job_id)
                elif status:
                    self._ended(job_id, r)
        except Exception as exc:  # noqa: BLE001 - no server just now: the next round tries again
            js.console.warn(f"[iguana] could not look for finished jobs: {exc}")
        finally:
            self.tending = False
