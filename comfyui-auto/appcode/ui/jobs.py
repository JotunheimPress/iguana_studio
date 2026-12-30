"""The output area: the list of jobs, live progress, results, errors; and saving what a job made.

The list shows every job of this browser, in the order they will run. A job belongs to the tab
that added it (`mine`), or that took it up when its tab was gone: that tab saves what it makes and
follows all of them over one `Studio.watch()` (a @bff_stream), which ends itself before
pytincture's 300 s cap with `{"type": "continue"}` and is simply called again. A tab with no job
of its own only looks at the list now and then (`tend()`).

Results are the browser's to keep. The server holds a finished job's files until this page has
fetched them, put them in the store and said so (`collected`). A job stays on the list in
ui/pending.py until then, so a closed tab, a lost connection or a full disk loses nothing: `tend()`
picks it up again, here or in another tab. What could not be saved is still shown, with the
reason and a Download button.

A row's text and bar are rewritten in place: replacing the node restarts the CSS spinner,
which reads as the job having started over.
"""
from __future__ import annotations

import time

import js
from pyodide.ffi import to_js

from bff.studio import Studio
from ui.common import by_id, esc, proxy, settings_line, spawn, toast
from ui.gallery import is_video, menu_button
from ui.pending import browser_id, forget, known, let_go, orphans, touch, waiting
from ui.store import StoreError, store

TRIES = 3                        # fetching one job's files, before waiting for a reload
TOUCH_SECONDS = 4                # how often a followed job is marked as in hand (pending.QUIET is 15)
LABELS = {"text2img": "Generate", "pulid": "Person", "img2img": "Refine", "kontext": "Edit",
          "img2vid": "Animate", "video": "Video"}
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
    if d.get("status") == "pending":
        if d.get("phase") == "waiting for ComfyUI":
            return "Waiting for ComfyUI"
        ahead = d.get("ahead")
        if ahead is None:
            return "Waiting"
        return "Waiting · next" if ahead <= 1 else f"Waiting · {ahead} jobs ahead"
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
            '<div class="job-list" id="job-list" hidden></div>'
            '<div class="output-placeholder" id="output-placeholder"><div class="big">🎨</div>'
            '<div>Write a prompt and hit Generate</div></div></div>')


def named(d: dict) -> str:
    """How a message refers to a job: there can be several."""
    title = d.get("title") or ""
    return f"“{title[:40].rstrip()}{'…' if len(title) > 40 else ''}”" if title else "The job"


class JobView:
    def __init__(self, on_change, on_finished) -> None:
        self.on_change = on_change              # called when the list becomes empty or stops being so
        self.on_finished = on_finished          # called when a job of this tab has ended
        self.mine: set[str] = set()             # the jobs this tab follows and saves
        self.rows: dict[str, object] = {}       # job id -> its element ("" is the one being sent)
        self.live: list[dict] = []              # unfinished jobs, as the server last told
        self.sending: dict | None = None        # the job being uploaded, before it has an id
        self.saving: dict[str, dict] = {}       # finished, and being fetched
        self.ended: list[dict] = []             # this tab's jobs that ended, until each is dealt with
        self.asked: set[str] = set()            # Cancel pressed, no answer yet
        self.watching = self.added = False
        self.touched = 0.0
        self.held: dict[str, dict] = {}         # name -> {job, blob, meta}: shown, not saved
        self.waiting: dict[str, dict] = {}      # job id -> its state: the store said no
        self.saved: dict[str, set] = {}         # job id -> its files that are in the store
        self.tries: dict[str, int] = {}
        self.collecting: set[str] = set()
        self.tending = False
        by_id("job-list").addEventListener("click", proxy(self._on_click))
        js.window.addEventListener("pagehide", proxy(lambda _e: let_go(*self.mine)))

    # --- the list ---------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        """Whether a job of this browser is on its way, waits or runs."""
        return bool(self.sending or self.live or self.saving)

    def send(self, task: str, title: str, text: str) -> None:
        """A row for the job about to be added, until added() or error()."""
        self.sending = {"id": "", "task": task, "title": title, "text": text}
        self.draw()

    def draw(self) -> None:
        jobs = [{**d, "text": "Saving…"} for d in self.saving.values()]
        jobs += [d for d in self.live if d["id"] not in self.saving]
        jobs += [self.sending] if self.sending else []
        box, had = by_id("job-list"), bool(self.rows)
        for job_id in [i for i in self.rows if i not in {d["id"] for d in jobs}]:
            self.rows.pop(job_id).remove()
        for n, d in enumerate(jobs):
            row = self.rows.get(d["id"])
            if row is None:
                row = self.rows[d["id"]] = self._row(d)
            self._fill(row, d)
            at = box.children.item(n)
            if not at or not at.isSameNode(row):       # moved only when it must: see the top
                box.insertBefore(row, at)
        box.hidden = not jobs
        if jobs:
            by_id("output-placeholder").classList.add("hidden")
        elif had and not js.document.querySelector("#output-area > :is(.output-card, .error-card)"):
            by_id("output-placeholder").classList.remove("hidden")
        self.on_change()

    def _row(self, d: dict):
        row = js.document.createElement("div")
        row.className = "job-row"
        row.setAttribute("data-job", d["id"])
        title = d.get("title") or ""
        row.innerHTML = ('<div class="spinner"></div>'
                         f'<span class="job-what" title="{esc(title)}"><b>{esc(LABELS.get(d.get("task"), "Job"))}</b> '
                         f'{esc(title)}</span><span class="job-text"></span>'
                         '<div class="job-bar" hidden><span></span></div>'
                         '<button type="button" class="job-cancel" hidden>Cancel</button>')
        return row

    def _fill(self, row, d: dict) -> None:
        job_id, own = d["id"], d.get("text")            # own: not the server's to describe
        cancelling = bool(d.get("cancelling")) or job_id in self.asked
        row.classList.toggle("waiting", not own and d.get("status") == "pending")
        row.querySelector(".job-text").textContent = own or status_text({**d, "cancelling": cancelling})
        bar, p = row.querySelector(".job-bar"), d.get("progress") or {}
        bar.hidden = bool(own) or cancelling or not p.get("max")
        if not bar.hidden:
            bar.firstChild.style.width = f"{p['value'] / p['max'] * 100:.1f}%"
        btn = row.querySelector(".job-cancel")
        btn.hidden, btn.disabled = bool(own), cancelling
        btn.textContent = "Cancelling…" if cancelling else "Cancel"

    # --- cancel -----------------------------------------------------------------------
    def _on_click(self, ev) -> None:
        btn = ev.target.closest(".job-cancel")
        if btn and not btn.disabled:
            spawn(self.cancel(str(btn.closest(".job-row").getAttribute("data-job"))), "cancel job")

    async def cancel(self, job_id: str) -> None:
        """Ask the server to stop a job. Its state then says `cancelled`; a refusal puts the
        button back."""
        self.asked.add(job_id)
        self.draw()
        try:
            r = await Studio().cancel_async(job_id)
        except Exception as exc:  # noqa: BLE001 - network failure → same as a refusal
            r = {"ok": False, "error": str(exc)}
        self.asked.discard(job_id)
        if not r.get("ok"):
            toast(r.get("error") or "Could not cancel the job.", "error")
        else:                                            # until the server says so itself
            self.live = [{**d, "cancelling": True} if d["id"] == job_id else d for d in self.live]
        self.draw()
        if not self.watching:
            await self._look()

    # --- messages ---------------------------------------------------------------------
    def error(self, msg: str) -> None:
        """The job being sent could not be."""
        self.sending = None
        self.draw()
        self._note("error-card", "⚠ " + msg)

    def _note(self, cls: str, text: str) -> None:
        div = js.document.createElement("div")
        div.className, div.textContent = cls, text
        self._put(div)

    def _put(self, el) -> None:
        """Newest first, below the list."""
        by_id("output-placeholder").classList.add("hidden")
        by_id("job-list").after(el)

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
            self._put(card)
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
                            self._note("error-card", f"⚠ {name} could not be fetched: {exc}. Reload to try again: {KEPT}")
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
                self._note("error-card", f"⚠ {', '.join(lost)}: no longer on the server.")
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

    # --- following the jobs -----------------------------------------------------------
    def add(self, job_id: str, d: dict | None = None) -> None:
        """A job for this tab to follow: one it has just sent, or (with its state) one left behind."""
        if d is None:
            d, self.sending = {"task": "", **(self.sending or {}), "status": "pending"}, None
            d.pop("text", None)
        if not any(j["id"] == job_id for j in self.live):
            self.live = [*self.live, {**d, "id": job_id}]
        self.mine.add(job_id)
        touch(job_id)
        self.added = True
        self.draw()
        if not self.watching:
            self.watching = True
            spawn(self._watch(), "follow jobs")

    async def _watch(self) -> None:
        """Follow until none of this browser's jobs is left to finish."""
        try:
            more = True
            while more:
                self.added, more = False, False
                async for ev in Studio().watch(browser_id()):
                    if ev.get("type") == "continue":
                        more = True
                    if ev.get("type") != "state":
                        break
                    for d in self._told(ev["jobs"]):
                        self.ended.append(d)
                        if len(self.ended) == 1:         # one at a time, in the order they ended
                            spawn(self._finish(), "finish jobs")
                more = more or self.added                # added as the stream was ending
        except Exception as exc:  # noqa: BLE001 - the connection, not the jobs
            js.console.warn(f"[iguana] lost the progress of the jobs: {exc}")
            if self.mine:
                self._note("error-card lost-card", "⚠ The connection to the server was lost. Your jobs go on, and "
                                                   "are picked up again when the server answers.")
        finally:
            # What is left in `mine` the stream said nothing about: tend() asks for each.
            self.watching = False
            let_go(*self.mine)
            self.mine.clear()
            self.live = []
            self.draw()

    def _told(self, jobs: list[dict]) -> list[dict]:
        """Take in the server's word on this browser's jobs. Returns those of this tab that ended."""
        self._back()
        self.live = [d for d in jobs if d["status"] in ("pending", "running")]
        ended = [d for d in jobs if d["status"] not in ("pending", "running") and d["id"] in self.mine]
        for d in ended:
            self.mine.discard(d["id"])
            touch(d["id"])
            if d["status"] == "done":
                self.saving[d["id"]] = d
        if self.mine and time.time() - self.touched > TOUCH_SECONDS:
            self.touched = time.time()
            touch(*self.mine)
        self.draw()
        return ended

    def _back(self) -> None:
        """The server answers (again)."""
        for el in js.document.querySelectorAll("#output-area .lost-card"):
            el.remove()

    async def _finish(self) -> None:
        while self.ended:
            d = self.ended[0]
            try:
                if d["status"] == "done":
                    await self.collect(d["id"], d)
                else:
                    self._ended(d["id"], d)
            except Exception as exc:  # noqa: BLE001 - the others still have to be saved
                js.console.error(f"[iguana] could not finish {d['id']}: {exc}")
                let_go(d["id"])
            finally:
                self.ended.pop(0)
                self.saving.pop(d["id"], None)
                self.draw()
                self.on_finished()

    def _ended(self, job_id: str, d: dict) -> None:
        """A job there will be no output of."""
        expected = known(job_id)                         # not if another tab saved it just now
        forget(job_id)
        status = d.get("status")
        if status == "cancelled":
            self._note("error-card cancelled-card", f"Cancelled: {named(d)}")
        elif status != "not_found":
            self._note("error-card", f"⚠ {named(d)}: {d.get('message') or 'Unknown error'}")
        elif expected:
            self._note("error-card", "⚠ A job is no longer known to the server: it ended more than 24 hours ago, "
                                     "or the server lost it.")

    async def _look(self) -> None:
        """The list, for a tab that follows nothing."""
        r = await Studio().queue_async(browser_id())
        if not self.watching and isinstance(r, dict) and r.get("ok"):
            self._told(r["jobs"])

    async def tend(self) -> None:
        """Take up jobs nobody is following: finished ones are saved, others are followed. Then
        show the list, if this tab has no stream that does. At start and every few seconds."""
        touch(*(d["id"] for d in self.ended))            # they wait for an earlier one to be saved
        if self.tending:
            return
        self.tending = True
        try:
            for job_id in orphans():
                if job_id in self.mine or any(d["id"] == job_id for d in self.ended) or job_id in self.collecting or job_id in self.waiting:
                    continue
                r = await Studio().job_async(job_id)
                status = r.get("status") if isinstance(r, dict) else None
                if status:
                    self._back()
                if status == "done":
                    await self.collect(job_id, r)
                elif status in ("pending", "running"):
                    self.add(job_id, r)
                elif status:
                    self._ended(job_id, r)
            if not self.watching and (self.live or waiting()) and not js.document.hidden:
                await self._look()
        except Exception as exc:  # noqa: BLE001 - no server just now: the next round tries again
            js.console.warn(f"[iguana] could not look for finished jobs: {exc}")
        finally:
            self.tending = False
