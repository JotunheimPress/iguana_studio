"""Iguana Studio — the pytincture page (served at /iguana/; `/` redirects here).

The wiring between the frame (ui/shell.py), the form (ui/sidebar.py, LoRAs in ui/loras.py, the modes'
controls in ui/panels.py), the job card and results (ui/jobs.py), the styles (ui/styles.py,
ui/style_guide.py) and the gallery (ui/gallery.py). What the user makes is kept on
their own computer (ui/store.py, ui/place.py), never on the server.
"""
from __future__ import annotations

import js
from pyodide.ffi import to_js

from wapyt import CellConfig, LayoutConfig, MainWindow, message

from bff.studio import Studio
from ui.common import by_id, copy_text, failed, fmt_gb, load_script, load_state, proxy, save_state, spawn, toast
from ui.details import open_details
from ui.gallery import GalleryView, ItemMenu, gallery_html, save_as
from ui.jobs import JobView, output_html
from ui.loras import LORA_MODES, LoraStack
from ui.panels import Panels, panels_html
from ui.pending import browser_id
from ui.place import Place, notice_html
from ui.prompt import SIDEBAR_UNUSED, active_prompt
from ui.recipe import HEAD_BYTES, from_png
from ui.shell import LIBRARY, MODES as SHOWN, Shell, narrow, shell_html
from ui.sidebar import Sidebar, form_html
from ui.store import StoreError, store
from ui.style_editor import StyleEditor
from ui.style_guide import StylesScreen, screen_html
from ui.styles import Styles
from ui.transfer import Transfer, buttons_html

APP_ENTRYPOINT = "Iguana"

MODES = [(mode, about[0]) for mode, about in SHOWN.items()]
COMFY_POLL_MS = 10_000
TASK = {"generate": "text2img", "person": "pulid", "refine": "img2img",
        "edit": "kontext", "animate": "img2vid"}
# What each mode needs before it can run (the classic page's checks, same wording intent).
MISSING_SOURCE = {
    "refine": "Pick a source image first.",
    "edit": "Pick a source image to edit first.",
    "animate": "Pick a source image to animate first.",
}
# Edit and Animate keep their prompt in their own box, not the sidebar.
PROMPT_BOX = {"edit": "k-instruction", "animate": "v-motion"}
# What Reuse settings cannot bring back: uploads are deleted after each job.
NOT_RESTORED = {
    "refine": "The source image is not restored: pick it again.",
    "edit": "The source image is not restored: pick it again.",
    "animate": "The source image is not restored: pick it again.",
    "person": "The reference photos are not restored: add them again.",
}
EMPTY_PROMPT = {
    "edit": 'Describe the change you want, e.g. "change the background to a snowy mountain".',
    "animate": ('Describe the motion, e.g. "she raises her right hand and touches her shoulder".\n\n'
                "The subject is already fixed by the source image — this box says what it DOES."),
}


class Iguana(MainWindow):
    layout_config = LayoutConfig(rows=[
        CellConfig(id="main", grow=1),
    ])

    def load_ui(self):
        link = js.document.createElement("link")
        # Not iguana.css: some browsers hold a copy of that from before service.py's Fresh, and never
        # ask for a new one, not even on a hard refresh.
        link.rel, link.href = "stylesheet", "/istatic/studio.css"
        js.document.head.appendChild(link)
        self.set_theme("dark")
        js.document.title = "Iguana Studio"
        state = load_state()
        self.mode = state.get("__mode") if state.get("__mode") in dict(MODES) else "generate"

        self.get_cell("main").getContainer().innerHTML = shell_html(
            notice_html(), form_html(panels_html()) + output_html(), screen_html(), gallery_html(buttons_html()))
        self.shell = Shell(self._on_screen)

        self.ready = False                       # the store is there and the lists are loaded
        self.comfy_up = False
        self.freeing = False
        self.sending = False                     # uploading, until the server has the job
        self.vram = None                         # services.vram.read()'s figures, when known
        self.sidebar = Sidebar(lambda: self.mode)
        self.sidebar.mount()
        self.loras = LoraStack()
        self.loras.mount()
        self.panels = Panels(on_prompt_change=lambda: self.sidebar.update(save=False))
        self.panels.mount()
        self.styles = Styles(self.sidebar, self.panels, lambda: self.mode)
        self.styles.mount()
        self.style_editor = StyleEditor(self.styles, self.panels)
        self.style_editor.mount()
        self.styles_screen = StylesScreen(self.styles, self.panels, lambda: self.switch_mode("generate"), self._recreate)
        self.styles_screen.mount()
        self.styles.on_guide = lambda: self.shell.show("styles")
        self.jobs = JobView(self._sync_button, self.check_comfy)   # a job changes what is loaded
        self.menu = ItemMenu(on_send=self.send_to, on_delete=self._delete,
                             on_reuse=lambda name: spawn(self.reuse(name), "reuse settings"),
                             on_download=lambda name: spawn(self.download(name), "download"),
                             on_details=lambda name: spawn(self.details(name), "details"))
        self.menu.bind(by_id("output-area"))
        self.gallery = GalleryView()
        self.gallery.mount(self.menu)
        self.place = Place()
        self.place.mount()
        self.transfer = Transfer(self.place)
        self.transfer.mount()
        self.place.offer, self.place.changed = self.transfer.offer, self._show_store
        self.refreshing = self.changed = False
        by_id("output-area").addEventListener("click", proxy(self._on_result_click))
        by_id("top-gen-btn").addEventListener("click", proxy(lambda e: spawn(self.generate(), "generate")))
        by_id("free-btn").addEventListener("click", proxy(lambda e: spawn(self.free_memory(), "free memory")))
        self.shell.mount()
        self.shell.show(self.shell.asked_for() or self.mode, remember=False)
        self.check_comfy()
        js.setInterval(proxy(lambda: self._tick()), COMFY_POLL_MS)
        spawn(self._boot(), "boot")

    async def _boot(self):
        await load_script("/istatic/store-folder.js")
        await load_script("/istatic/store.js")
        await load_script("/istatic/zip.js")
        store.on_change(lambda: self._store_changed())
        await self.transfer.load()
        await self._show_store()
        await self.panels.load_checkpoints()
        await self.loras.load()
        await self.styles.start()
        spawn(self.place.move(), "move to folder")
        self.ready = True
        await self.jobs.tend()                   # what finished, or still runs, since last time

    async def _show_store(self):
        await self.gallery.load()                # and the header's count
        await self.sidebar.load_saved()
        await self.place.refresh()
        self.transfer.update(len(self.gallery.items), len(self.sidebar.saved), await self.styles.load())

    def _tick(self):
        self.check_comfy()
        self.styles.tick()
        if self.ready:
            spawn(self.jobs.tend(), "finished jobs")

    def _store_changed(self):
        """Something was saved, deleted or moved, here or in another tab. Many at once (an
        import, a move) become one refresh, and one more if anything came in during it."""
        self.changed = True
        if not self.refreshing:
            self.refreshing = True
            spawn(self._refresh(), "gallery refresh")

    async def _refresh(self):
        try:
            while self.changed:
                self.changed = False
                await self._show_store()
                await self.jobs.retry()
        finally:
            self.refreshing = False

    # --- screens and modes ------------------------------------------------------------
    def _on_screen(self, screen: str):
        self.gallery.show(screen == "gallery")
        self.styles_screen.show(screen == "styles")
        if screen not in LIBRARY:
            self.mode = screen
            save_state({"__mode": self.mode})
            self._show_mode()
            self.sidebar.update(save=False)
        self._sync_button()

    def switch_mode(self, mode: str):
        self.shell.show(mode)

    # --- gallery actions -----------------------------------------------------------------
    def send_to(self, mode: str, name: str):
        """Gallery/result "⋯" → Refine/Edit/Animate with that image as the source."""
        spawn(self._send_to(mode, name), "send to " + mode)

    async def _blob(self, name: str):
        """An output's file: from the store, or from a result that could not be saved. None,
        with a toast, when it is gone."""
        held = self.jobs.held.get(name)
        if held:
            return held["blob"]
        try:
            return await store.blob(name)
        except StoreError as exc:
            toast(f"Could not open {name}: {exc}", kind="error")
            return None

    async def _send_to(self, mode: str, name: str):
        blob = await self._blob(name)
        if blob is None:
            return
        self.panels.set_source(mode, name, blob)
        self.switch_mode(mode)
        by_id("ctrl-" + mode).scrollIntoView()

    async def download(self, name: str):
        blob = await self._blob(name)
        if blob is not None:
            url = str(js.URL.createObjectURL(blob))
            save_as(name, url)
            js.setTimeout(proxy(lambda: store.release(url)), 60_000)

    async def details(self, name: str):
        """Gallery/result "⋯" or the viewer → how that output was made, and the ways to go on from it."""
        held = self.jobs.held.get(name)
        blob = await self._blob(name)
        if blob is None:
            return
        try:
            meta = held["meta"] if held else await store.meta(name)
        except StoreError as exc:
            meta = None
            toast(f"Could not read the settings of {name}: {exc}", kind="error")
        made = (meta or {}).get("made") or {}
        if name.lower().endswith(".png"):        # its size; and the rest, for one from before `made` was saved
            head = (await blob.slice(0, HEAD_BYTES).arrayBuffer()).to_bytes()
            made = {**from_png(head), **made}
        style = self.styles.find(((meta or {}).get("ui") or {}).get("values", {}).get("st-style"))
        url = str(js.URL.createObjectURL(blob))

        def act(btn):
            if not btn:
                return
            again = str(btn.getAttribute("data-again") or "")
            if again:
                modal.close()
                spawn(self.reuse(name, again == "same"), "use again")
            else:
                spawn(copy_text(str(btn.closest(".sg-copy").querySelector("p").textContent)), "copy")
        modal = open_details(name, url, name.lower().endswith(".mp4"), meta, made, style["name"] if style else "", act,
                             lambda: store.release(url))

    async def reuse(self, name: str, same_seed: bool = True):
        """Gallery/result "⋯" or the viewer → put that output's prompt and settings back:
        its mode, the prompt rail, the mode's controls (with the seed it actually used)
        and the LoRA stack. Asks first if that would replace a different prompt."""
        held = self.jobs.held.get(name)
        meta = held["meta"] if held else await self.gallery.meta(name)
        if meta is None:
            return
        ui = meta.get("ui") or {}
        mode, values = ui.get("mode"), ui.get("values") or {}
        if mode not in dict(MODES):
            toast("Those settings are from a mode this version does not have.", kind="error")
            return
        await self._put_back(name, mode, values, (meta.get("settings") or {}).get("seed") if same_seed else -1,
                             ui.get("loras"))

    async def _recreate(self, name: str, values: dict, seed: int, said: str) -> None:
        """A style's sample (ui/style_guide.py): fill the form with what it was made with."""
        await self._put_back(name, "generate", values, seed, [], said)

    async def _put_back(self, name: str, mode: str, values: dict, seed, loras, said: str = "Settings restored.") -> None:
        if mode in PROMPT_BOX:
            now = str(by_id(PROMPT_BOX[mode]).value or "").strip()
            dirty = bool(now) and now != str(values.get(PROMPT_BOX[mode]) or "").strip()
        else:
            dirty = self.sidebar.differs(values) or (mode == "generate" and self.styles.differs(values))
        if dirty and not await message.confirm(
                f"Replace the current prompt and {dict(MODES)[mode]} settings with those of {name}?",
                title="Reuse settings", ok_text="Replace"):
            return
        self.switch_mode(mode)
        if mode not in SIDEBAR_UNUSED:
            self.sidebar.apply(values)
        notes = self.panels.apply(mode, values, seed)
        if mode == "generate":
            notes += [n for n in [self.styles.reuse(values)] if n]
        if mode in LORA_MODES:
            self.loras.apply(loras)
        self.sidebar.update(save=False)          # the preview, for Edit/Animate's own box too
        by_id("ctrl-" + mode).scrollIntoView()
        if mode in NOT_RESTORED:
            notes.append(NOT_RESTORED[mode])
        toast(" ".join([said] + notes), timeout_ms=9000 if notes else 4000)

    def _on_result_click(self, ev):
        """A result card's image → the gallery viewer (videos keep their own controls)."""
        img = ev.target.closest(".output-img")
        card = img.closest(".output-card") if img else None
        if card and not ev.target.closest(".item-menu-btn"):
            name = str(card.getAttribute("data-file"))
            if name not in self.jobs.held:       # one that isn't saved is not in the gallery
                spawn(self.gallery.view(name), "view result")

    def _delete(self, name: str):
        spawn(self.gallery.delete(name, self.jobs.discard, self._after_delete), "delete output")

    def _after_delete(self):
        # Nothing left in the results column — bring the placeholder back.
        if not by_id("output-area").querySelector(".output-card, .error-card, .job-status"):
            by_id("output-placeholder").classList.remove("hidden")

    def _show_mode(self):
        self.panels.show(self.mode)
        self.styles.show()
        by_id("lora-section").classList.toggle("hidden", self.mode not in LORA_MODES)
        self._sync_button()

    def _sync_button(self):
        btn = by_id("top-gen-btn")
        btn.disabled = self.sending
        btn.textContent = ("Sending…" if self.sending else "Generate")
        btn.hidden = self.shell.screen in LIBRARY
        by_id("free-btn").disabled = self.freeing or self.jobs.busy     # unloading under our own job would break it

    # --- generate ---------------------------------------------------------------------
    async def generate(self):
        if self.sending:
            return
        self.sending = True                      # a second click must not add the job twice
        try:
            await self._add_job()
        finally:
            self.sending = False
            self._sync_button()

    async def _add_job(self):
        """Add a job to the queue with the page's settings as they stand now."""
        mode = self.mode
        if not self.comfy_up:
            await message.alert("ComfyUI is not running — start the backends first.",
                                title="Generate")
            return
        title = dict(MODES)[mode]
        files = self.panels.files_for(mode)
        if mode in MISSING_SOURCE and not files:
            await message.alert(MISSING_SOURCE[mode], title=title)
            return
        if mode == "person" and not files:
            await message.alert("Add at least one reference photo.", title=title)
            return
        styled = mode == "generate" and self.styles.active
        prompt, negative = self.styles.texts() if styled else (active_prompt(self.sidebar.fields(), mode), None)
        if not prompt:
            await message.alert("Type a subject first: who or what is in the picture." if styled else
                                EMPTY_PROMPT.get(mode, "Write a prompt first."), title=title)
            return
        self.jobs.send(TASK[mode], prompt[:80], "Uploading…" if files else "Queuing…")
        if narrow():                             # the results are under the form there
            by_id("output-area").scrollIntoView()
        try:
            # Everything is read before the upload: the page can be changed meanwhile.
            fields = {**self.panels.fields(mode), "prompt": prompt}
            if styled:                           # exactly what its boxes show
                fields.update(negative=negative, negative_as_is=True)
            if mode in LORA_MODES:
                fields["loras"] = self.loras.active()
            # The controls as they stand, saved with the outputs for Reuse settings.
            ui = {"mode": mode, "values": self.panels.values(mode)}
            if mode not in SIDEBAR_UNUSED:
                ui["values"].update(self.sidebar.values())
            if mode == "generate":
                ui["values"].update(self.styles.values())
            if mode in LORA_MODES:
                ui["loras"] = [dict(e) for e in self.loras.stack]
            # One request per file: pytincture caps a request body (48 MiB here), and a
            # Person set of several photos would add up past it in one.
            ids = [await self._upload(f) for f in files]
            r = await Studio().generate_async(TASK[mode], fields, ids, ui, browser_id())
        except Exception as exc:  # noqa: BLE001 - upload/network failure → error card
            r = {"ok": False, "error": str(exc)}
        if not r.get("ok"):
            self.jobs.error(r.get("error") or "Could not start the job.")
            return
        self.jobs.add(r["job_id"])

    async def _upload(self, file) -> str:
        fd = js.FormData.new()
        fd.append("files", file)
        resp = await js.fetch("/upload", to_js({"method": "POST", "body": fd},
                                               dict_converter=js.Object.fromEntries))
        data = (await resp.json()).to_py()
        if not resp.ok:
            raise RuntimeError(data.get("detail") if isinstance(data, dict) else f"upload failed ({resp.status})")
        return data["ids"][0]

    # --- ComfyUI status -----------------------------------------------------------
    def check_comfy(self):
        spawn(self._check_comfy(), "comfy status")

    async def _check_comfy(self):
        r = await Studio().comfy_status_async()
        r = r if isinstance(r, dict) else {}
        up = bool(r.get("running"))
        self.comfy_up = up
        by_id("status-dot").classList.toggle("online", up)
        if not (up and r.get("slow")):           # slow = busy, not gone: keep the last figures
            self.vram = r.get("vram") if up else None
        self._show_vram()

    def _show_vram(self):
        v = self.vram if self.comfy_up and isinstance(self.vram, dict) else None
        label = by_id("status-label")
        if not self.comfy_up:
            label.textContent, label.title = "ComfyUI offline", ""
        elif v is None:
            label.textContent, label.title = "ComfyUI connected", ""
        else:
            label.textContent = (f"ComfyUI connected · {fmt_gb(v['free'])} GB free of "
                                 f"{fmt_gb(v['total'])}")
            label.title = (f"GPU memory in use: {fmt_gb(v['used'])} GB. That includes the "
                           "models ComfyUI keeps loaded, which it swaps out by itself when a "
                           "job needs the room.")
        by_id("free-btn").hidden = v is None

    async def free_memory(self):
        self.freeing = True
        self._sync_button()
        try:
            r = await Studio().free_memory_async()
        finally:
            self.freeing = False
            self._sync_button()
        if failed(r, "free ComfyUI's memory"):
            return
        self.vram = r.get("vram")
        self._show_vram()
        toast("ComfyUI's memory is freed.")
