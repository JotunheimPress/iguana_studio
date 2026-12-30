"""BFF for the generation side: models, jobs, and the job progress stream.

pytincture re-executes this module on every call, so it holds nothing: jobs live in
`services.jobs` (a plain module), and everything is imported inside methods.

`follow()` is the progress stream. pytincture caps a stream at BFF_STREAM_MAX_SECONDS (300)
and BFF_STREAM_IDLE_TIMEOUT_SECONDS (30), and an Animate job runs up to 30 min with silent
model loads. So the stream (a) sends the job's state whenever it changes and a heartbeat at
least every HEARTBEAT seconds, and (b) ends itself after a budget with `{"type": "continue"}`;
the page then calls follow() again. The job doesn't care: the stream is only a view of it.
That also means a page reload can pick a running job back up by id.
"""
from __future__ import annotations

import os

from pytincture.dataclass import backend_for_frontend, bff_stream

TASKS = ("text2img", "img2img", "pulid", "kontext", "img2vid", "video")


def _is_uuid(text) -> bool:
    import uuid

    try:
        return str(uuid.UUID(text)) == text
    except (ValueError, AttributeError, TypeError):
        return False


@backend_for_frontend
class Studio:
    def checkpoints(self) -> dict:
        """Installed models as [{name, base, config}] — config is what an explicit model
        change stamps into the steps/CFG/size boxes (services.models)."""
        import server
        from services import models
        from workflows.defaults import NEGATIVE

        r = server.list_checkpoints()
        items = [{**c, "config": models.config_for(c["name"], c["base"])}
                 for c in r.get("checkpoints") or []]
        return {"ok": not r.get("error"), "checkpoints": items, "error": r.get("error"),
                "negative": NEGATIVE}

    def loras(self) -> dict:
        import server

        r = server.list_loras()
        return {"ok": not r.get("error"), "loras": r.get("loras") or [], "error": r.get("error")}

    def comfy_status(self) -> dict:
        """`vram` is services.vram.read()'s figures, or None when ComfyUI gives none.
        `slow` means ComfyUI is there but did not answer in time: the page keeps what it had."""
        import client
        from services import vram

        stats = client.system_stats()
        if stats is not None:
            return {"ok": True, "running": True, "vram": vram.read(stats), "slow": False}
        running = bool(client.is_running())
        return {"ok": True, "running": running, "vram": None, "slow": running}

    def free_memory(self) -> dict:
        """Unload ComfyUI's models from the GPU. Refused while ComfyUI is working, or about to."""
        import time

        import client
        from services import jobs, vram

        try:
            if jobs.unfinished() or client.queue_busy():
                return {"ok": False, "error": vram.BUSY}
            client.free_memory()
        except Exception as e:                              # noqa: BLE001
            return {"ok": False, "error": f"ComfyUI did not free its memory: {e}"}
        # The figures lag the unload by a few seconds: wait until they stop falling.
        figures = vram.read(client.system_stats())
        for _ in range(6):
            time.sleep(1.0)
            now = vram.read(client.system_stats())
            settled = not now or not figures or figures["used"] - now["used"] < 64 * 1024 ** 2
            figures = now
            if settled:
                break
        return {"ok": True, "vram": figures}

    def generate(self, task: str, fields: dict, upload_ids: list | None = None,
                 ui: dict | None = None, browser: str = "") -> dict:
        """Add a job to the queue. `upload_ids` come from POST /upload — never paths. `ui` is the
        page's own control values, saved with the outputs for "Reuse settings". `browser` is
        the page's random id, which `watch()` finds its jobs by; it is as secret as a job id."""
        import service
        from services import jobs, meta, who

        if task not in TASKS:
            return {"ok": False, "error": f"unknown task: {task!r}"}
        if not _is_uuid(browser):                           # a page from before the queue
            return {"ok": False, "error": "Iguana was updated: reload the page."}
        paths = []
        for uid in upload_ids or []:
            p = service.upload_path(str(uid))
            if p is None:
                return {"ok": False, "error": "an uploaded image has expired — add it again"}
            paths.append(p)
        if task in ("img2img", "kontext", "img2vid") and len(paths) != 1:
            return {"ok": False, "error": "this mode needs one source image"}
        if task == "pulid" and not paths:
            return {"ok": False, "error": "add at least one reference photo"}
        f = {"prompt": "", "negative": "", "checkpoint": "", "width": 1024, "height": 1024,
             "steps": 25, "cfg": 7.0, "seed": -1, "denoise": 0.75, "length": 81, "fps": 24,
             "shift": 8.0, "weight": 1.0, "start_at": 0.0, "end_at": 1.0, "loras": []}
        if not isinstance((fields or {}).get("loras", []), list):
            return {"ok": False, "error": "loras must be a list"}
        f.update({k: v for k, v in (fields or {}).items() if k in f})
        # The classic route had FastAPI's Form() coercion; JSON doesn't, so do it here.
        try:
            for k in ("width", "height", "steps", "seed", "length", "fps"):
                f[k] = int(float(f[k]))
            for k in ("cfg", "denoise", "shift", "weight", "start_at", "end_at"):
                f[k] = float(f[k])
        except (TypeError, ValueError):
            return {"ok": False, "error": f"{k} must be a number"}
        for k in ("prompt", "negative", "checkpoint"):
            f[k] = str(f[k] or "")
        jobs.settle_seed(f)
        try:
            params = jobs.params_for(task, f)
        except (KeyError, ValueError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}
        if params.get("checkpoint"):
            f["checkpoint"] = params["checkpoint"]          # Person's default, when none was sent
        job_id = jobs.new_id()
        try:
            jobs.start(job_id, task, params, paths if task not in ("text2img", "video") else [],
                       record=meta.record(task, f, ui), by=who.name(), person=who.person(browser), browser=browser)
        except jobs.QueueFull:
            n = f"{jobs.LIMIT} job{'' if jobs.LIMIT == 1 else 's'}"
            return {"ok": False, "error": f"You have {n} in the queue already. "
                                          "Wait for one to finish, or cancel one."}
        except OSError as exc:
            return {"ok": False, "error": f"The server could not queue this job: {exc.strerror or exc}."}
        return {"ok": True, "job_id": job_id}

    def job(self, job_id: str) -> dict:
        from services import jobs

        return {"ok": True, **jobs.view(job_id or "")}

    def cancel(self, job_id: str) -> dict:
        """Stop a job that is waiting or running; it ends with status `cancelled`."""
        from services import jobs

        return jobs.cancel(str(job_id or ""))

    def collected(self, job_id: str) -> dict:
        """The page has saved this job's outputs; the server deletes its copies."""
        from services import jobs

        return jobs.collected(str(job_id or ""))

    @bff_stream()
    async def watch(self, browser: str):
        """All of one browser's jobs, whenever anything about them changes, until none is left to
        finish (`idle`). A page needs one of these however many jobs it has: a browser opens
        only six connections to a server."""
        import asyncio
        import json
        import time

        from services import jobs

        budget = float(os.environ.get("IGUANA_STREAM_BUDGET", "240"))
        heartbeat = 5.0
        t0 = last_sent = time.monotonic()
        last = None
        while True:
            now, state = time.monotonic(), jobs.for_browser(browser if _is_uuid(browser) else "")
            key = json.dumps(state, sort_keys=True, default=str)
            if key != last or now - last_sent >= heartbeat:
                yield {"type": "state", "jobs": state}
                last, last_sent = key, now
            if all(j["status"] in jobs.FINISHED for j in state):
                yield {"type": "idle"}
                return
            if now - t0 >= budget:
                yield {"type": "continue"}
                return
            await asyncio.sleep(0.5)

    @bff_stream()
    async def follow(self, job_id: str):
        import asyncio
        import json
        import time

        from services import jobs

        budget = float(os.environ.get("IGUANA_STREAM_BUDGET", "240"))
        heartbeat = 5.0
        t0 = last_sent = time.monotonic()
        last = None
        while True:
            state = jobs.view(job_id or "")
            key = json.dumps(state, sort_keys=True, default=str)
            now = time.monotonic()
            if key != last or now - last_sent >= heartbeat:
                yield {"type": "state", **state}
                last, last_sent = key, now
            if state.get("status") in ("done", "error", "cancelled", "not_found"):
                return
            if now - t0 >= budget:
                yield {"type": "continue"}
                return
            await asyncio.sleep(0.5)
