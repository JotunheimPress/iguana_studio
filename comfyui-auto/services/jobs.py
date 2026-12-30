"""Generation jobs — shared by the classic page (server.py) and the pytincture page.

A plain module on purpose: pytincture re-executes BFF modules on every call, so the job
table, the threads and the phase map must live somewhere that stays loaded. Both pages
run in the same process and see the same JOBS.

A job added waits in line (services/waiting.py: whose turn it is, and its folder on disk) until the
one worker thread takes it, so ComfyUI has at most one of our jobs and never decides their order.
client.py is sync (requests + websocket-client), hence threads. The worker only ever writes whole
values into a job's dict, so readers on other threads never see a torn update.
"""
from __future__ import annotations

import os
import random
import time
import threading
import uuid
from pathlib import Path
from typing import Optional

import client
from services import held, joblog, leftovers, waiting
from workflows import text2img, img2img, video, pulid, kontext, scratch

BASE_DIR = Path(__file__).resolve().parent.parent

# A 121-frame WAN clip runs well past the 600 s client default, and a job that finished
# but got reported as a timeout is the worst of both outcomes — it burned the GPU time and
# threw the result away. Video tasks get their own budget.
VIDEO_TIMEOUT = 1800
VIDEO_TASKS = {"img2vid", "video"}

# A job that hangs the graphics card says nothing more and never ends, and every app on the card waits
# or fails with it (2026-12-28: 33 minutes, until someone cancelled it by hand). A whole video of the usual size takes
# about 4 minutes, so this long without a step or a new phase means it isn't coming. 0 turns it off.
STALL_SECONDS = float(os.environ.get("IGUANA_STALL_SECONDS") or 600)

# Unfinished jobs one person may have at a time. 0 turns it off.
LIMIT = int(os.environ.get("IGUANA_QUEUE_LIMIT") or 10)
COMFY_CHECK_SECONDS = 5                   # how often a queue held up by ComfyUI being down looks again
WAIT_SECONDS = held.HOLD_SECONDS          # a job found at start-up that is older than this is not run

# ComfyUI names the running node; the browser wants a phase. Keyed by class_type, which
# the workflow dict already carries, so this works for every task without each builder
# having to describe itself. Unknown classes fall through to their own name — wrong-looking
# is better than a blank status bar with no clue what it is doing.
PHASES = {
    "UNETLoader": "loading model", "UnetLoaderGGUF": "loading model",
    "CheckpointLoaderSimple": "loading model", "ImageOnlyCheckpointLoader": "loading model",
    "CLIPLoader": "loading text encoder", "DualCLIPLoader": "loading text encoder",
    "VAELoader": "loading VAE",
    "LoraLoader": "applying LoRA",
    "ModelSamplingFlux": "preparing model",
    "PulidFluxModelLoader": "loading PuLID", "PulidFluxInsightFaceLoader": "loading face detector",
    "PulidFluxEvaClipLoader": "loading face encoder", "ResizeAndPadImage": "reading reference photos",
    "ApplyPulidFlux": "reading the reference faces",
    "CLIPTextEncode": "encoding prompt", "CLIPTextEncodeSDXL": "encoding prompt",
    "CLIPTextEncodeFlux": "encoding prompt",
    "LoadImage": "reading source image", "VAEEncode": "encoding source image",
    "Wan22ImageToVideoLatent": "preparing frames",
    "KSampler": "sampling", "SamplerCustom": "sampling", "SamplerCustomAdvanced": "sampling",
    "VAEDecode": "decoding", "CreateVideo": "encoding video",
    "SaveVideo": "saving", "SaveImage": "saving", "PreviewImage": "saving",
}

# ── background job runner ────────────────────────────────────────────────────

def _run(entry: dict) -> None:
    """Take one job from start to end. `entry` is services.waiting's; the job's folder goes at the end."""
    job_id, task, by, record = (entry[k] for k in ("id", "task", "by", "record"))
    params, job = dict(entry["params"]), JOBS[entry["id"]]
    job["status"] = "running"
    began = time.time()
    joblog.note("started", job_id, task, by, params, waited=round(began - entry["added"]))
    try:
        if job.get("cancel"):
            raise client.Cancelled("before it was queued")
        waiting.mark_running(entry)
        photos = waiting.images(entry)
        source = photos[0] if photos else None
        if task == "text2img":
            workflow = text2img.build(**params)
        elif task == "img2img":
            workflow = img2img.build(image_path=source, **params)
        elif task == "img2vid":
            workflow = video.build_i2v(image_path=source, **params)
        elif task == "video":
            workflow = video.build_t2v(**params)
        elif task == "pulid":
            workflow = pulid.build(image_paths=photos, **params)
        elif task == "kontext":
            workflow = kontext.build(image_path=source, **params)
        else:
            raise ValueError(f"Unknown task: {task}")
        workflow = scratch.apply(workflow, job_id)

        def on_queued(prompt_id):
            # Under the lock cancel() uses, so a cancel that arrived before ComfyUI had
            # the job is either seen here or sees the id itself — never neither.
            with _CANCEL_LOCK:
                job["prompt_id"] = prompt_id
                wanted = job.get("cancel")
            if wanted:
                try:
                    client.cancel(prompt_id)
                except Exception:                       # noqa: BLE001
                    job["cancel"] = False               # still running there: keep following it
            waiting.set_prompt(entry, prompt_id)

        def on_progress(value, maximum, node):
            """Called from the websocket watcher. Only ever writes whole values into the
            job dict — the poll route reads it from another thread and a half-updated
            progress block would render as a bar jumping backwards."""
            if node is not None and not job.get("cancel"):
                cls = (workflow.get(str(node)) or {}).get("class_type", "")
                job["phase"] = PHASES.get(cls, cls or "working")
            if value is None or not maximum:
                return
            # Timing starts at the first step SEEN, and records the step number as well as
            # the time. ComfyUI throttles these messages, so the first one can already say
            # "step 18" — anchoring on time alone then divides a near-zero elapsed by 18
            # and reports 0s remaining for the rest of the run.
            if job.get("step_t0") is None:
                job["step_t0"] = (time.time(), int(value))
            job["progress"] = {"value": int(value), "max": int(maximum)}

        timeout = VIDEO_TIMEOUT if task in VIDEO_TASKS else 600
        paths = client.run_workflow(workflow, save_dir=held.open_folder(job_id), timeout=timeout,
                                    on_progress=on_progress, on_queued=on_queued,
                                    should_stop=lambda: bool(job.get("cancel")),
                                    rename=held.namer(task),
                                    discard=lambda item: leftovers.discard(item, job_id),
                                    stall=STALL_SECONDS)
        # Held for the page that asked, until it has saved them (services/held.py).
        job.update(files=held.finish(job_id, paths, record), meta=record)
        _end(job, "done")
    except Exception as e:
        held.drop(job_id)
        # A cancelled job ends as cancelled whatever ComfyUI said about it: an interrupted
        # run can also surface as a failed workflow.
        if job.get("cancel") or isinstance(e, client.Cancelled):
            _end(job, "cancelled", phase="cancelled", progress=None)
        elif isinstance(e, TimeoutError):
            _end(job, "error", message=_give_up(job, e))
        else:
            _end(job, "error", message=str(e))
    finally:
        stopped = {"stopped": job["gave_up"]} if job.get("gave_up") else {}
        joblog.note(job["status"], job_id, task, by, seconds=round(time.time() - began), **stopped)
        waiting.drop(job_id)


def _end(job: dict, status: str, **more) -> None:
    job.update(more, ended=time.time())
    job["status"] = status                              # last: a reader sees it with the rest


def _give_up(job: dict, why: TimeoutError) -> str:
    """Nobody waits for this job any more: ComfyUI must let go of it too, or it keeps the
    graphics card from everyone else. Returns what the page says."""
    stalled = isinstance(why, client.Stalled)
    job["gave_up"] = "no progress" if stalled else "took too long"
    said = (f"No progress for {STALL_SECONDS / 60:.0f} minutes, so this job was stopped. Try a smaller size, fewer "
            "frames or fewer steps." if stalled else "This job took too long and was stopped.")
    try:
        if job.get("prompt_id"):
            client.cancel(job["prompt_id"])
    except Exception as e:                              # noqa: BLE001
        return (said.replace("was stopped", "was given up")
                + f" ComfyUI did not take the cancel and may still be working on it: {e}")
    return said


JOBS: dict[str, dict] = {}
FINISHED = ("done", "error", "cancelled")
# What the page is never sent.
PRIVATE = ("step_t0", "prompt_id", "cancel", "gave_up", "person", "browser", "ended")


class QueueFull(Exception):
    """This person has LIMIT unfinished jobs already."""


class _Line:
    """The jobs that wait, and the one that runs. Everything here is read and changed under `lock`."""

    def __init__(self) -> None:
        self.lock = threading.Condition()
        self.waiting: list[dict] = []                   # services.waiting entries, oldest first
        self.running: str | None = None                 # job id
        self.last_started: dict[str, float] = {}        # person -> when a job of theirs last started
        self.comfy_down = False

    def order(self) -> list[str]:
        return waiting.order(self.waiting, self.last_started)

    def take(self, job_id: str) -> dict | None:
        """Out of the line, or None if it isn't in it."""
        for n, entry in enumerate(self.waiting):
            if entry["id"] == job_id:
                return self.waiting.pop(n)
        return None


LINE = _Line()


def new_id() -> str:
    job_id = str(uuid.uuid4())
    JOBS[job_id] = _blank()
    return job_id


def _blank(**more) -> dict:
    return {"status": "pending", "files": [], "message": "",
            "phase": "queued", "progress": None, "step_t0": None,
            "prompt_id": None, "cancel": False,
            "created": time.time(), "task": "", "title": "", "person": "", "browser": "", "ended": None, **more}


def _about(entry: dict) -> dict:
    """What a job's dict says of its entry."""
    return {"task": entry["task"], "title": str(entry["params"].get("prompt") or "")[:80],
            "person": entry["person"], "browser": entry["browser"]}


def _keep(job_id: str, task: str, params: dict, images: list[Path] | None = None, record: Optional[dict] = None,
          by: str = "", person: str = "", browser: str = "") -> dict:
    """Write a new job to disk, where it stays until it ends."""
    entry = {"id": job_id, "person": person, "browser": browser, "by": by, "task": task, "params": params,
             "record": record, "added": time.time()}
    JOBS[job_id].update(_about(entry))
    return waiting.add(entry, images or [])


def start(job_id: str, task: str, params: dict, images: list[Path] | None = None, record: Optional[dict] = None,
          by: str = "", person: str = "", browser: str = "") -> None:
    """Add a job to the line. Raises QueueFull, or OSError when it can't be written down; the job
    is then forgotten.

    `images` are moved. `record` (services.meta) is held with the outputs when the job finishes.
    `by` is who asked (services.who), for the job log only; `person` is who takes turns, and
    `browser` whose page shows the job."""
    with LINE.lock:
        # Counted from here on, so that two requests at once can't both take the last place.
        mine = sum(1 for j in list(JOBS.values()) if j["person"] == person and j["status"] not in FINISHED
                   and j is not JOBS[job_id])
        if LIMIT and mine >= LIMIT:
            del JOBS[job_id]
            raise QueueFull()
        JOBS[job_id]["person"] = person
    try:
        entry = _keep(job_id, task, params, images, record, by, person, browser)
    except BaseException:
        JOBS.pop(job_id, None)
        raise
    joblog.note("queued", job_id, task, by, params)
    with LINE.lock:
        LINE.waiting.append(entry)
        LINE.waiting.sort(key=lambda e: e["added"])
        LINE.lock.notify_all()


def for_browser(browser: str) -> list[dict]:
    """One browser's jobs, as `view()` with the id: the running one, those that wait in the order
    they will run, then the ended ones it has not collected."""
    out = [{"id": i, **view(i)} for i, j in list(JOBS.items()) if browser and j["browser"] == browser]
    rank = {"running": 0, "pending": 1}
    return sorted((j for j in out if j["status"] != "not_found"),
                  key=lambda j: (rank.get(j["status"], 2), j.get("ahead") or 0, j["created"]))


def unfinished() -> bool:
    """Whether any job, anyone's, waits or runs."""
    with LINE.lock:
        return bool(LINE.waiting or LINE.running)


# ── the worker ───────────────────────────────────────────────────────────────

def start_worker() -> None:
    """Pick up what a restart left, then run jobs one at a time. Only from the server's own start."""
    threading.Thread(target=_work, args=(_recover(),), name="jobs", daemon=True).start()


def _recover() -> list[str]:
    """Put the jobs on disk back in line. Returns the prompt ids ComfyUI may still be working on."""
    left = []
    for entry in waiting.load():
        job_id = entry["id"]
        if held.read(job_id):                           # it had finished; only its folder was left
            waiting.drop(job_id)
            continue
        job = JOBS[job_id] = _blank(created=entry["added"], **_about(entry))
        if entry["state"] == "running":
            # Not run again: if it was the job that brought everything down, it would do so again.
            why, said = "restart", "Iguana restarted while this job was running. Generate it again."
            if entry["prompt_id"]:
                left.append(entry["prompt_id"])
        elif time.time() - entry["added"] > WAIT_SECONDS:
            why, said = "too old", "This job waited more than 24 hours, so it was not run."
        else:
            with LINE.lock:
                LINE.waiting.append(entry)
            continue
        _end(job, "error", message=said)
        joblog.note("error", job_id, entry["task"], entry["by"], stopped=why)
        waiting.drop(job_id)
    return left


def _work(left: list[str] = ()) -> None:
    for prompt_id in left:
        try:
            client.cancel(prompt_id)
        except Exception as e:                          # noqa: BLE001 - down too: then it lost the job
            print(f"  (ComfyUI was not told to stop {prompt_id}: {e})")
    while True:
        try:
            _next()
        except Exception as e:                          # noqa: BLE001 - one job must not end the queue
            print(f"  (the job queue goes on after: {type(e).__name__}: {e})")
            time.sleep(1)


def _next() -> None:
    """Wait for a job and run it."""
    with LINE.lock:
        while not LINE.waiting:
            LINE.lock.wait()
    # Handing jobs to a ComfyUI that isn't there would fail them all within seconds.
    down = not client.is_running()
    with LINE.lock:
        LINE.comfy_down = down
        if down:
            LINE.lock.wait(COMFY_CHECK_SECONDS)
            return
        ids = LINE.order()
        if not ids:                                     # cancelled meanwhile
            return
        entry = LINE.take(ids[0])
        LINE.running = entry["id"]
        LINE.last_started[entry["person"]] = time.time()
    try:
        _run(entry)
    finally:
        job = JOBS.get(entry["id"])
        if job and job["status"] not in FINISHED:       # _run itself broke
            _end(job, "error", message="The server could not run this job.")
        with LINE.lock:
            LINE.running = None


def settle_seed(f: dict) -> None:
    """Pick the random seed here, once, so the seed a job ran with is known and can be
    saved with its outputs. The builders keep their own -1 handling for run.py."""
    if f["seed"] < 0:
        f["seed"] = random.randint(0, 2**32 - 1)


_CANCEL_LOCK = threading.Lock()


def cancel(job_id: str) -> dict:
    """Ask for a job to stop. One still in line ends right away; one that runs ends as
    `cancelled` once the worker notices (about a second).

    Before ComfyUI has the job there is nothing to tell ComfyUI: the flag alone stops it
    (`_run` checks it before queueing, and `on_queued` cancels a job that got through).
    If ComfyUI cannot be told, the job is left running and followed as before — reporting
    it cancelled while it still holds the GPU would be worse than a failed button.
    """
    job = JOBS.get(job_id)
    if job is None:
        return {"ok": False, "error": "That job is no longer known to the server."}
    if job["status"] in FINISHED:
        return {"ok": False, "error": "That job has already finished."}
    with LINE.lock:
        entry = LINE.take(job_id)
    if entry:
        _end(job, "cancelled", phase="cancelled")
        joblog.note("cancelled", job_id, entry["task"], entry["by"])
        waiting.drop(job_id)
        return {"ok": True}
    with _CANCEL_LOCK:
        prompt_id = job.get("prompt_id")
        if not prompt_id:
            job["cancel"] = True
            return {"ok": True}
    # ComfyUI first, the flag after: the job's thread stops waiting as soon as it sees the
    # flag, and it must not do that for a job ComfyUI was never told to stop.
    try:
        client.cancel(prompt_id)
    except Exception as e:                              # noqa: BLE001
        return {"ok": False, "error": f"ComfyUI did not take the cancel: {e}"}
    job["cancel"] = True
    return {"ok": True}


def collected(job_id: str) -> dict:
    """The browser has saved a job's outputs: let go of them. Fine if they are already gone."""
    job = JOBS.get(job_id)
    if job is not None and job["status"] not in FINISHED:
        return {"ok": False, "error": "That job is still running."}
    held.drop(job_id)
    JOBS.pop(job_id, None)
    return {"ok": True}


def forget(job_ids: list[str]) -> None:
    """Drop the entries of jobs whose held outputs have expired, and of those that ended without
    any as long ago. Called every few minutes (held.start_sweeper)."""
    for job_id in job_ids:
        JOBS.pop(job_id, None)
    old = time.time() - held.HOLD_SECONDS
    for job_id, job in list(JOBS.items()):
        if job["status"] in ("error", "cancelled") and (job["ended"] or 0) < old:
            JOBS.pop(job_id, None)
    with LINE.lock:
        LINE.last_started = {p: at for p, at in LINE.last_started.items() if at >= old}


def params_for(task: str, f: dict) -> dict:
    """Builder kwargs for a task from the form fields (shared by both pages). An empty negative means
    the default one, except with `negative_as_is`: an image style's box, sent as it stands."""
    if task == "text2img":
        params = dict(
            prompt=f['prompt'],
            negative_prompt=f['negative'] or ("" if f.get('negative_as_is') else text2img.DEFAULT_NEGATIVE),
            checkpoint=f['checkpoint'],
            width=f['width'], height=f['height'], steps=f['steps'], cfg=f['cfg'], seed=f['seed'],
            loras=f['loras'],
        )
    elif task == "img2img":
        params = dict(
            prompt=f['prompt'],
            negative_prompt=f['negative'] or img2img.DEFAULT_NEGATIVE,
            checkpoint=f['checkpoint'],
            denoise=f['denoise'], steps=f['steps'], cfg=f['cfg'], seed=f['seed'],
            loras=f['loras'],
        )
    elif task in VIDEO_TASKS:
        # img2vid and video take identical params — the only difference is the source
        # image, which rides the same upload path as img2img and is applied by the
        # dispatcher, not here.
        params = dict(
            prompt=f['prompt'],
            negative_prompt=f['negative'] or video.DEFAULT_NEGATIVE,
            width=f['width'], height=f['height'], length=f['length'],
            steps=f['steps'], cfg=f['cfg'], seed=f['seed'], fps=f['fps'], shift=f['shift'],
        )
    elif task == "pulid":
        # FLUX: no negative prompt, and `cfg` carries guidance (as for FLUX in Generate).
        # The range is checked here so a bad one fails the request, not a queued job.
        if not 0.0 <= f['start_at'] < f['end_at'] <= 1.0:
            raise ValueError("Identity 'from' must be below 'until'.")
        params = dict(
            prompt=f['prompt'],
            checkpoint=f['checkpoint'] or pulid.DEFAULT_CHECKPOINT,
            width=f['width'], height=f['height'], steps=f['steps'], guidance=f['cfg'],
            seed=f['seed'], weight=f['weight'], start_at=f['start_at'], end_at=f['end_at'],
            loras=f['loras'],
        )
    elif task == "kontext":
        # No negative prompt, no width/height and no denoise: Kontext zeroes its own
        # negative, and the output size is derived from the source by
        # FluxKontextImageScale. Guidance rides in on the `cfg` field so the frontend
        # can reuse the existing slider — it is NOT sampler CFG, which is pinned to 1.
        params = dict(
            prompt=f['prompt'],
            guidance=f['cfg'],
            steps=f['steps'],
            seed=f['seed'],
        )
    else:
        params = {}
    return params


def view(job_id: str) -> dict:
    """Job state, plus a step counter and an ETA while it is sampling. `ahead` is how many jobs
    run before one that waits, the running one included; None once it has its turn.

    The ETA is measured, not modelled: elapsed-per-completed-step extrapolated over the
    steps left, timed from the first step SEEN (ComfyUI throttles progress messages, so
    the first one can already say "step 18"). No ETA until a second step arrives.
    """
    job = JOBS.get(job_id)
    if job is None:
        rec = held.read(job_id)                         # finished before a restart
        if rec is None:
            return {"status": "not_found"}
        return {"status": "done", "files": rec["files"], "meta": rec.get("meta"), "message": "",
                "phase": "done", "progress": None, "cancelling": False,
                "created": rec.get("finished")}
    out = {k: v for k, v in job.items() if k not in PRIVATE}
    out["ahead"] = None
    if job["status"] == "pending":
        with LINE.lock:
            ids = LINE.order()
            if job_id in ids:
                out["ahead"] = ids.index(job_id) + (1 if LINE.running else 0)
                if out["ahead"] == 0 and LINE.comfy_down:
                    out["phase"] = "waiting for ComfyUI"
    out["cancelling"] = bool(job.get("cancel")) and job["status"] not in FINISHED
    p, anchor = job.get("progress"), job.get("step_t0")
    if p and anchor and p["max"] > p["value"]:
        t0, v0 = anchor
        done = p["value"] - v0
        if done > 0:
            per_step = (time.time() - t0) / done
            out["eta"] = int(per_step * (p["max"] - p["value"]))
    return out
