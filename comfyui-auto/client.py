"""ComfyUI API client — queue workflows, poll for results, download outputs."""

import json
import os
import time
import uuid
import requests
from pathlib import Path

COMFY_HOST = os.environ.get("COMFY_HOST", "localhost")
COMFY_PORT = os.environ.get("COMFY_PORT", "8188")
COMFY_URL = f"http://{COMFY_HOST}:{COMFY_PORT}"


# For the requests that carry a graph or a file. One worker makes them for everyone's jobs, so none
# may wait for ever on a ComfyUI that accepts connections and never answers.
ANSWER_SECONDS = 60


class Cancelled(Exception):
    """The caller asked for the job to stop (see `cancel` and `should_stop`)."""


def is_running() -> bool:
    try:
        requests.get(f"{COMFY_URL}/system_stats", timeout=3)
        return True
    except requests.exceptions.ConnectionError:
        return False
    except requests.exceptions.Timeout:
        return True                       # busy, not gone: a heavy job can hold the answer up


def system_stats(timeout: float = 3) -> dict | None:
    """ComfyUI's /system_stats, or None when it is down, slow or answers something else."""
    try:
        resp = requests.get(f"{COMFY_URL}/system_stats", timeout=timeout)
        data = resp.json() if resp.ok else None
    except (requests.exceptions.RequestException, ValueError):
        return None
    return data if isinstance(data, dict) else None


def queue_busy() -> bool:
    """Whether ComfyUI has anything running or waiting, from any app."""
    resp = requests.get(f"{COMFY_URL}/queue", timeout=5)
    resp.raise_for_status()
    q = resp.json()
    return bool(q.get("queue_running") or q.get("queue_pending"))


def queued(prompt_id: str) -> str | None:
    """Where one job is in ComfyUI's queue: "running", "pending", or None when it isn't there."""
    resp = requests.get(f"{COMFY_URL}/queue", timeout=5)
    resp.raise_for_status()
    q = resp.json()
    for key, state in (("queue_running", "running"), ("queue_pending", "pending")):
        if any(item[1] == prompt_id for item in q.get(key) or []):
            return state
    return None


def free_memory() -> None:
    """Ask ComfyUI to unload its models and give the GPU memory back."""
    resp = requests.post(f"{COMFY_URL}/free",
                         json={"unload_models": True, "free_memory": True}, timeout=10)
    resp.raise_for_status()


def upload_image(image_path: str | Path) -> str:
    """Upload a source image for one job. Returns the name LoadImage takes.

    It goes to ComfyUI's temp folder, which ComfyUI empties whenever it starts or stops, not to
    `input/`, where every source ever used would stay. `[temp]` is ComfyUI's own notation.
    """
    with open(image_path, "rb") as f:
        resp = requests.post(f"{COMFY_URL}/upload/image", files={"image": f}, data={"type": "temp"},
                             timeout=ANSWER_SECONDS)
    resp.raise_for_status()
    return resp.json()["name"] + " [temp]"


def queue_prompt(workflow: dict, client_id: str | None = None) -> str:
    """Submit a workflow and return the prompt_id.

    `client_id` matters for progress: ComfyUI addresses its progress messages to the
    client that submitted the job, so the websocket has to be opened with the *same* id
    that is sent here. Left unset it is random, which is fine for fire-and-forget.
    """
    client_id = client_id or str(uuid.uuid4())
    # The id is ours, so that a job whose answer never came can still be named, and stopped.
    prompt_id = str(uuid.uuid4())
    try:
        resp = requests.post(f"{COMFY_URL}/prompt", timeout=ANSWER_SECONDS,
                             json={"prompt": workflow, "client_id": client_id, "prompt_id": prompt_id})
    except requests.exceptions.Timeout:
        try:
            cancel(prompt_id)
        except requests.exceptions.RequestException:
            pass
        # Not a requests error: those make the caller queue the job a second time.
        raise RuntimeError("ComfyUI did not answer, so this job was given up. It may need a restart.") from None
    if not resp.ok:
        try:
            detail = resp.json()
        except Exception:
            detail = resp.text
        raise RuntimeError(f"ComfyUI rejected the workflow (HTTP {resp.status_code}): {detail}")
    return resp.json()["prompt_id"]


class Stalled(TimeoutError):
    """ComfyUI started the job and then gave no sign of life for too long."""


class Lost(Exception):
    """ComfyUI has neither the job nor a result of it."""

    def __init__(self):
        super().__init__("ComfyUI no longer has this job: it restarted, or the job was removed there.")


LOST_AFTER = 3                            # looks in a row that find no trace of the job
LOOK_SECONDS = 30                         # how often a silent websocket's job is looked up in the queue
SILENT_SECONDS = 600                      # ComfyUI answers nothing at all for this long: it hangs


def cancel(prompt_id: str) -> None:
    """Stop one job, wherever it is: waiting in ComfyUI's queue, or running.

    Both calls name the job. ComfyUI is shared with other apps, and a bare `/interrupt`
    stops whatever is running, theirs included; with a `prompt_id` ComfyUI interrupts only
    if that job is the running one. The queue delete comes first: a job that starts
    between the two calls is then caught by the interrupt. A job that already finished is
    untouched by both.
    """
    for path, body in (("/queue", {"delete": [prompt_id]}), ("/interrupt", {"prompt_id": prompt_id})):
        requests.post(f"{COMFY_URL}{path}", json=body, timeout=10).raise_for_status()


def wait_for_completion(prompt_id: str, timeout: int = 600, poll_interval: float = 1.5,
                        should_stop=None) -> dict:
    """Poll /history until the job is done. Raises TimeoutError if it takes too long.

    `timeout` starts when the job leaves ComfyUI's waiting line: the jobs ahead of it, other
    apps' included, are not its doing. A job ComfyUI has no trace of raises Lost, and a
    ComfyUI that answers nothing for SILENT_SECONDS raises Stalled.
    A job removed from the queue never reaches /history, so `should_stop` is what ends
    this wait after a cancel (raises Cancelled)."""
    deadline, misses, answered = None, 0, time.time()
    while deadline is None or time.time() < deadline:
        if should_stop is not None and should_stop():
            raise Cancelled(prompt_id)
        try:
            # History first: a job that ends between the two looks is found by the next one.
            resp = requests.get(f"{COMFY_URL}/history/{prompt_id}", timeout=10)
            resp.raise_for_status()
            history = resp.json()
            if prompt_id in history:
                return history[prompt_id]
            state = queued(prompt_id)
            misses, answered = 0 if state else misses + 1, time.time()
            if state == "pending":
                deadline = None
            elif deadline is None:
                deadline = time.time() + timeout
        except requests.exceptions.Timeout:             # busy, not gone: nothing new is known
            if time.time() - answered > SILENT_SECONDS:
                raise Stalled(f"ComfyUI has not answered for {SILENT_SECONDS}s") from None
        except requests.exceptions.ConnectionError:     # not there at all: its queue went with it
            misses += 1
        if misses >= LOST_AFTER:
            raise Lost()
        time.sleep(poll_interval)
    raise TimeoutError(f"Job {prompt_id} did not finish within {timeout}s")


def _collect_output_items(result: dict) -> list[dict]:
    """Every downloadable file a finished job produced, across every output key.

    Two traps here, both found the hard way against SaveVideo:

    * **Not every entry is a file.** SaveVideo reports its mp4 under `images` and sets
      `"animated": [true]` alongside — a list of *booleans*. Extending blindly put `True`
      in this list and `download_outputs` then died on `item["filename"]`, i.e. after a
      multi-minute render had already succeeded. Only real file dicts are taken.
    * **One file can appear under two keys**, so the same bytes would be fetched twice and
      the UI would render two cards for one result. Identity is (filename, subfolder,
      type) — the same triple `/view` is addressed by.
    """
    items, seen = [], set()
    for node_output in result.get("outputs", {}).values():
        for key in ("images", "gifs", "videos", "animated"):
            for item in node_output.get(key, []):
                if not isinstance(item, dict) or "filename" not in item:
                    continue
                ident = (item["filename"], item.get("subfolder", ""), item.get("type", "output"))
                if ident in seen:
                    continue
                seen.add(ident)
                items.append(item)
    return items


def download_outputs(result: dict, save_dir: str | Path = "outputs", rename=None,
                     discard=None) -> list[Path]:
    """Download every output file from a completed job result. `rename(name)` gives the name
    to save each one under; without it ComfyUI's own is kept. `discard(item)` is called for each
    file once all of them are saved here."""
    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)

    paths, items = [], _collect_output_items(result)
    for item in items:
        params = {
            "filename": item["filename"],
            "subfolder": item.get("subfolder", ""),
            "type": item.get("type", "output"),
        }
        resp = requests.get(f"{COMFY_URL}/view", params=params, timeout=ANSWER_SECONDS)
        resp.raise_for_status()
        out_path = save_dir / (rename(item["filename"]) if rename else item["filename"])
        out_path.write_bytes(resp.content)
        paths.append(out_path)

    for item in items if discard else ():
        discard(item)
    return paths


def _watch_progress(workflow: dict, timeout: int, on_progress, on_queued=None,
                    should_stop=None, stall: float | None = None) -> str:
    """Queue a workflow over a websocket subscription and report progress until it ends.

    ComfyUI exposes step-level progress *only* over the websocket — `/api/jobs/{id}`
    carries a status and a duration but no step counter, and there is no REST progress
    route. So this is the one way to know a 3-minute render is 40% done rather than hung.

    The socket is opened **before** the job is queued. Connecting afterwards races the
    first `progress` messages, and on a short job that means the bar never moves at all.

    `on_progress(value, max, node)` is called with the sampler step counter; `node` also
    arrives on its own at each node transition (value/max None) so the caller can name the
    phase. Sampling is the bulk of a video job but not all of it: the model load happens
    before the first step and the VAE decode plus mp4 mux after the last, which is why the
    phase is reported separately instead of pretending the step bar covers the whole run.

    `stall` is how many seconds a job may run without a message about it (a step, the next
    node) before this raises Stalled. Waiting behind other jobs doesn't count: the clock starts
    with the first message, which ComfyUI sends when it starts the job. So does `timeout`'s. While
    a job is silent, ComfyUI's queue is asked now and then where it is.
    """
    import websocket                                   # websocket-client, sync by design

    cid = str(uuid.uuid4())
    ws = websocket.WebSocket()
    # Anything that fails before the job is queued propagates: nothing is running yet, so
    # the caller is free to fall back to an ordinary queue+poll.
    ws.connect(f"ws://{COMFY_HOST}:{COMFY_PORT}/ws?clientId={cid}", timeout=10)
    try:
        prompt_id = queue_prompt(workflow, client_id=cid)
    except Exception:
        ws.close()
        raise
    print(f"  Job ID: {prompt_id}")
    _notify(on_queued, prompt_id)

    def report(value, maximum, node):
        # A caller's progress callback must not be able to kill the watch — and if it
        # could, the failure would surface as a re-queued duplicate render.
        try:
            on_progress(value, maximum, node)
        except Exception:                               # noqa: BLE001 - cosmetic only
            pass

    try:
        deadline = alive = None                         # alive: when ComfyUI last said something of this job
        answered = heard = time.time()                  # by /queue; about this job, by either
        ws.settimeout(1)                                # also how soon a cancel is noticed
        while deadline is None or time.time() < deadline:
            if should_stop is not None and should_stop():
                raise Cancelled(prompt_id)
            if time.time() - heard >= LOOK_SECONDS:
                try:
                    state = queued(prompt_id)
                    answered = time.time()
                except (requests.exceptions.RequestException, ValueError):
                    state = "unknown"
                    if deadline is None and time.time() - answered > SILENT_SECONDS:
                        raise Stalled(f"ComfyUI has not answered for {SILENT_SECONDS}s") from None
                if state is None:
                    return prompt_id                    # its end was missed: the caller finds the result
                if state == "running" and deadline is None:
                    alive = time.time()                 # its start may be the next message we read
                    deadline = alive + timeout
                heard = time.time()
            if stall and alive is not None and time.time() - alive > stall:
                raise Stalled(f"Job {prompt_id} made no progress for {stall:.0f}s")
            try:
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue                                # idle socket, not a stalled job
            if isinstance(raw, bytes):
                continue                                # preview images; not our business
            msg = json.loads(raw)
            kind, data = msg.get("type"), msg.get("data") or {}
            # Messages for other jobs share this socket; ones with no prompt_id at all
            # (e.g. queue status) are global and harmless to ignore.
            if data.get("prompt_id") not in (None, prompt_id):
                continue
            if data.get("prompt_id") == prompt_id:
                alive = heard = time.time()
                deadline = deadline or alive + timeout
            if kind == "progress":
                report(data.get("value"), data.get("max"), data.get("node"))
            elif kind == "executing":
                if data.get("node") is None and data.get("prompt_id") == prompt_id:
                    return prompt_id
                report(None, None, data.get("node"))
            elif kind in ("execution_success", "execution_error", "execution_interrupted"):
                if data.get("prompt_id") == prompt_id:
                    return prompt_id
        raise TimeoutError(f"Job {prompt_id} did not finish within {timeout}s")
    except (TimeoutError, Cancelled):
        raise
    except Exception as e:                              # noqa: BLE001
        # The socket died, but the JOB is still running on the other side. Handing the id
        # back so the caller can poll for it is the whole point — re-queueing here would
        # silently render a multi-minute video twice.
        print(f"  (progress stream ended: {e}; polling for the result instead)")
        return prompt_id
    finally:
        try:
            ws.close()
        except Exception:                               # noqa: BLE001 - best effort
            pass


def _notify(on_queued, prompt_id: str) -> None:
    """Tell the caller the job's id. Never raises: the job is queued either way."""
    if on_queued is None:
        return
    try:
        on_queued(prompt_id)
    except Exception:                                   # noqa: BLE001
        pass


def run_workflow(
    workflow: dict,
    save_dir: str | Path = "outputs",
    timeout: int = 600,
    on_progress=None,
    on_queued=None,
    should_stop=None,
    rename=None,
    discard=None,
    stall: float | None = None,
) -> list[Path]:
    """Queue a workflow, wait for it, download results. Returns saved file paths.

    With `on_progress` the wait happens over the websocket so progress can be reported;
    without it, or if the socket cannot be established, it falls back to polling
    `/history`. **Progress is a nicety and the render is the point**, so a websocket
    failure must never fail a job that would otherwise have succeeded.

    `on_queued(prompt_id)` is called once ComfyUI has the job — the id `cancel` needs.
    `should_stop()` is asked while waiting; when it says yes this raises Cancelled, and
    nothing is downloaded even if the job finished in the meantime. `rename` and `discard` as
    in `download_outputs`; a cancelled job that finished anyway has its files discarded too.
    `stall` as in `_watch_progress`; only the websocket can tell, so polling has just `timeout`.
    After a TimeoutError (Stalled is one) ComfyUI still has the job: the caller cancels it.
    """
    if not is_running():
        raise ConnectionError(
            "ComfyUI is not running. Start it and try again (default port 8188)."
        )

    print("Queueing workflow...")
    prompt_id = None
    if on_progress is not None:
        try:
            prompt_id = _watch_progress(workflow, timeout, on_progress, on_queued, should_stop, stall)
        except (TimeoutError, RuntimeError, Cancelled):
            raise
        except Exception as e:                          # noqa: BLE001 - degrade, don't fail
            print(f"  (progress unavailable: {e}; falling back to polling)")

    if prompt_id is None:
        if should_stop is not None and should_stop():
            raise Cancelled("not queued")
        prompt_id = queue_prompt(workflow)
        print(f"  Job ID: {prompt_id}")
        _notify(on_queued, prompt_id)

    print("Waiting for completion (this may take a while)...")
    result = wait_for_completion(prompt_id, timeout=timeout, should_stop=should_stop)
    if should_stop is not None and should_stop():
        for item in _collect_output_items(result) if discard else ():
            discard(item)
        raise Cancelled(prompt_id)

    status = result.get("status", {})
    if status.get("status_str") == "error":
        msgs = [m for m in status.get("messages", []) if m[0] == "execution_error"]
        raise RuntimeError(f"Workflow failed: {msgs}")

    paths = download_outputs(result, save_dir, rename, discard)
    for p in paths:
        print(f"  Saved → {p}")
    return paths
