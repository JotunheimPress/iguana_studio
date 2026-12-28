"""Generation jobs — shared by the classic page (server.py) and the pytincture page.

A plain module on purpose: pytincture re-executes BFF modules on every call, so the job
table, the threads and the phase map must live somewhere that stays loaded. Both pages
run in the same process and see the same JOBS.

Each job runs in a daemon thread (client.py is sync: requests + websocket-client) and only
ever writes whole values into its dict, so readers on other threads never see a torn update.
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
from services import held, joblog, leftovers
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
    "KSampler": "sampling", "SamplerCustom": "sampling",
    "VAEDecode": "decoding", "CreateVideo": "encoding video",
    "SaveVideo": "saving", "SaveImage": "saving", "PreviewImage": "saving",
}

# ── background job runner ────────────────────────────────────────────────────

def _run(
    job_id: str,
    task: str,
    params: dict,
    image_path: Optional[Path] = None,
    image_paths: Optional[list[Path]] = None,
    record: Optional[dict] = None,
    by: str = "",
):
    job = JOBS[job_id]
    job["status"] = "running"
    began, sizes = time.time(), dict(params)
    joblog.note("started", job_id, task, by, sizes)
    try:
        if job.get("cancel"):
            raise client.Cancelled("before it was queued")
        if task == "text2img":
            workflow = text2img.build(**params)
        elif task == "img2img":
            workflow = img2img.build(image_path=image_path, **params)
        elif task == "img2vid":
            workflow = video.build_i2v(image_path=image_path, **params)
        elif task == "video":
            workflow = video.build_t2v(**params)
        elif task == "pulid":
            workflow = pulid.build(image_paths=image_paths, **params)
        elif task == "kontext":
            workflow = kontext.build(image_path=image_path, **params)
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
        job["status"] = "done"                          # last: a reader sees it with its files
    except Exception as e:
        held.drop(job_id)
        # A cancelled job ends as cancelled whatever ComfyUI said about it: an interrupted
        # run can also surface as a failed workflow.
        if job.get("cancel") or isinstance(e, client.Cancelled):
            job.update(status="cancelled", message="", phase="cancelled", progress=None)
        elif isinstance(e, TimeoutError):
            job.update(status="error", message=_give_up(job, e))
        else:
            job.update(status="error", message=str(e))
    finally:
        stopped = {"stopped": job["gave_up"]} if job.get("gave_up") else {}
        joblog.note(job["status"], job_id, task, by, seconds=round(time.time() - began), **stopped)
        if image_path and image_path.exists():
            image_path.unlink(missing_ok=True)
        for p in (image_paths or []):
            if p.exists():
                p.unlink(missing_ok=True)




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


def new_id() -> str:
    job_id = str(uuid.uuid4())
    JOBS[job_id] = {"status": "pending", "files": [], "message": "",
                    "phase": "queued", "progress": None, "step_t0": None,
                    "prompt_id": None, "cancel": False,
                    "created": time.time()}
    return job_id


def start(job_id: str, task: str, params: dict, image_path: Optional[Path] = None,
          image_paths: Optional[list[Path]] = None, record: Optional[dict] = None,
          by: str = "") -> None:
    """`record` (services.meta) is held with the outputs when the job finishes. `by` is who asked
    (services.who), for the job log only."""
    threading.Thread(target=_run, args=(job_id, task, params, image_path, image_paths, record, by),
                     daemon=True).start()


def settle_seed(f: dict) -> None:
    """Pick the random seed here, once, so the seed a job ran with is known and can be
    saved with its outputs. The builders keep their own -1 handling for run.py."""
    if f["seed"] < 0:
        f["seed"] = random.randint(0, 2**32 - 1)


FINISHED = ("done", "error", "cancelled")
_CANCEL_LOCK = threading.Lock()


def cancel(job_id: str) -> dict:
    """Ask for a job to stop. It ends as `cancelled` once its thread notices (about a second).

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
    """Drop the entries of jobs whose held outputs have expired."""
    for job_id in job_ids:
        JOBS.pop(job_id, None)


def params_for(task: str, f: dict) -> dict:
    """Builder kwargs for a task from the form fields (shared by both pages)."""
    if task == "text2img":
        params = dict(
            prompt=f['prompt'],
            negative_prompt=f['negative'] or text2img.DEFAULT_NEGATIVE,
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
    """Job state, plus a step counter and an ETA while it is sampling.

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
    out = {k: v for k, v in job.items() if k not in ("step_t0", "prompt_id", "cancel", "gave_up")}
    out["cancelling"] = bool(job.get("cancel")) and job["status"] not in FINISHED
    p, anchor = job.get("progress"), job.get("step_t0")
    if p and anchor and p["max"] > p["value"]:
        t0, v0 = anchor
        done = p["value"] - v0
        if done > 0:
            per_step = (time.time() - t0) / done
            out["eta"] = int(per_step * (p["max"] - p["value"]))
    return out
