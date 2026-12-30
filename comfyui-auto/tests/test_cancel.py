"""Cancelling a job: the job table's states, and what ComfyUI is told.

    .venv/bin/python -m pytest -q tests

ComfyUI is replaced by a fake `client.run_workflow` that behaves like the real one where it
matters here: it reports the prompt id once "queued", then waits until `should_stop` says
yes (raising Cancelled) or the test lets it finish.
"""
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import client  # noqa: E402
from services import jobs  # noqa: E402


class FakeComfy:
    def __init__(self, monkeypatch, tmp_path):
        self.queue = threading.Event()        # set → the job reaches ComfyUI's queue
        self.finish = threading.Event()       # set → the job completes
        self.cancelled = []                   # prompt ids ComfyUI was told to stop
        self.cancel_error = None
        self.out = tmp_path / "out.png"
        monkeypatch.setattr(client, "is_running", lambda: True)
        monkeypatch.setattr(client, "run_workflow", self.run_workflow)
        monkeypatch.setattr(client, "cancel", self.cancel)
        monkeypatch.setattr(jobs.text2img, "build", lambda **kw: {"1": {"class_type": "KSampler"}})

    def cancel(self, prompt_id):
        if self.cancel_error:
            raise self.cancel_error
        self.cancelled.append(prompt_id)

    def run_workflow(self, workflow, save_dir, timeout, on_progress, on_queued, should_stop, rename=None, discard=None, stall=None):
        assert self.queue.wait(5)
        if should_stop():
            raise client.Cancelled("not queued")
        on_queued("p-1")
        on_progress(3, 20, "1")
        while not self.finish.wait(0.01):
            if should_stop():
                raise client.Cancelled("p-1")
        if should_stop():
            raise client.Cancelled("p-1")
        self.out.write_bytes(b"png")
        return [self.out]


@pytest.fixture
def comfy(monkeypatch, tmp_path, worker):
    fake = FakeComfy(monkeypatch, tmp_path)
    yield fake
    fake.queue.set()
    fake.finish.set()
    worker()


def start():
    """A job the worker has taken."""
    job_id = jobs.new_id()
    jobs.start(job_id, "text2img", {})
    wait_for(lambda: status(job_id) != "pending", "its turn")
    return job_id


def wait_for(cond, what):
    deadline = time.time() + 5
    while time.time() < deadline:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


def status(job_id):
    return jobs.view(job_id)["status"]


def test_cancel_while_sampling(comfy):
    job_id = start()
    comfy.queue.set()
    wait_for(lambda: jobs.view(job_id).get("progress"), "the first step")
    assert jobs.cancel(job_id) == {"ok": True}
    assert comfy.cancelled == ["p-1"]
    wait_for(lambda: status(job_id) == "cancelled", "cancelled")
    v = jobs.view(job_id)
    assert v["files"] == [] and v["message"] == "" and v["cancelling"] is False
    assert "prompt_id" not in v and "cancel" not in v


def test_cancel_before_comfyui_has_the_job(comfy):
    job_id = start()
    assert jobs.cancel(job_id) == {"ok": True}       # no prompt id yet: nothing to tell ComfyUI
    assert comfy.cancelled == [] and jobs.view(job_id)["cancelling"] is True
    comfy.queue.set()
    wait_for(lambda: status(job_id) == "cancelled", "cancelled")
    assert comfy.cancelled == []                      # it was never queued


def test_cancel_lands_as_the_job_is_queued(comfy, monkeypatch):
    """The flag is set after run_workflow's own check but before on_queued: on_queued
    must cancel the job that got through."""
    real, ids = comfy.run_workflow, []

    def run(workflow, save_dir, timeout, on_progress, on_queued, should_stop, rename=None, discard=None, stall=None):
        def queued(pid):
            jobs.JOBS[ids[0]]["cancel"] = True
            on_queued(pid)
        return real(workflow, save_dir, timeout, on_progress, queued, should_stop)

    monkeypatch.setattr(client, "run_workflow", run)   # before the job's thread calls it
    ids.append(jobs.new_id())
    jobs.start(ids[0], "text2img", {})
    job_id = ids[0]
    comfy.queue.set()
    wait_for(lambda: status(job_id) == "cancelled", "cancelled")
    assert comfy.cancelled == ["p-1"]


def test_a_finished_job_is_not_cancelled(comfy):
    job_id = start()
    comfy.queue.set()
    comfy.finish.set()
    wait_for(lambda: status(job_id) == "done", "done")
    r = jobs.cancel(job_id)
    assert r["ok"] is False and "finished" in r["error"]
    assert status(job_id) == "done" and [f["name"] for f in jobs.view(job_id)["files"]] == ["out.png"]


def test_a_job_that_finished_during_the_cancel_keeps_nothing(comfy):
    job_id = start()
    comfy.queue.set()
    wait_for(lambda: jobs.view(job_id).get("progress"), "the first step")
    jobs.JOBS[job_id]["cancel"] = True
    comfy.finish.set()
    wait_for(lambda: status(job_id) == "cancelled", "cancelled")
    assert jobs.view(job_id)["files"] == []


def test_comfyui_refusing_the_cancel_leaves_the_job_running(comfy):
    job_id = start()
    comfy.queue.set()
    wait_for(lambda: jobs.view(job_id).get("progress"), "the first step")
    comfy.cancel_error = ConnectionError("down")
    r = jobs.cancel(job_id)
    assert r["ok"] is False and "down" in r["error"]
    assert status(job_id) == "running" and jobs.view(job_id)["cancelling"] is False
    comfy.finish.set()
    wait_for(lambda: status(job_id) == "done", "done")


def test_unknown_job():
    assert jobs.cancel("nope")["ok"] is False


def test_an_error_after_a_cancel_is_a_cancel(comfy, monkeypatch):
    """An interrupted run can come back from ComfyUI as a failed workflow."""
    def run(workflow, save_dir, timeout, on_progress, on_queued, should_stop, rename=None, discard=None, stall=None):
        on_queued("p-1")
        while not should_stop():
            time.sleep(0.01)
        raise RuntimeError("Workflow failed: [execution_interrupted]")

    monkeypatch.setattr(client, "run_workflow", run)
    job_id = start()
    wait_for(lambda: jobs.JOBS[job_id]["prompt_id"], "queued")
    assert jobs.cancel(job_id) == {"ok": True}
    wait_for(lambda: status(job_id) == "cancelled", "cancelled")


# --- client.py -------------------------------------------------------------------------

class Resp:
    ok = True

    def __init__(self, data=None):
        self._data = data or {}

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


def test_client_cancel_names_the_job(monkeypatch):
    calls = []
    monkeypatch.setattr(client.requests, "post",
                        lambda url, json=None, timeout=None: calls.append((url, json)) or Resp())
    client.cancel("p-9")
    assert calls == [(client.COMFY_URL + "/queue", {"delete": ["p-9"]}),
                     (client.COMFY_URL + "/interrupt", {"prompt_id": "p-9"})]


def test_waiting_for_a_deleted_job_stops(monkeypatch):
    """A job removed from the queue never reaches /history; should_stop ends the wait."""
    monkeypatch.setattr(client.requests, "get", lambda url, **kw: Resp({}))
    polls = []
    with pytest.raises(client.Cancelled):
        client.wait_for_completion("p-9", timeout=5, poll_interval=0.01,
                                   should_stop=lambda: polls.append(1) or len(polls) > 2)


def test_run_workflow_downloads_nothing_after_a_cancel(monkeypatch, tmp_path):
    monkeypatch.setattr(client, "is_running", lambda: True)
    monkeypatch.setattr(client, "queue_prompt", lambda wf, client_id=None: "p-9")
    monkeypatch.setattr(client, "wait_for_completion", lambda *a, **kw: {"outputs": {}})
    monkeypatch.setattr(client, "download_outputs",
                        lambda *a, **kw: pytest.fail("downloaded a cancelled job"))
    queued, stop = [], []
    with pytest.raises(client.Cancelled):
        client.run_workflow({}, tmp_path, on_queued=lambda pid: (queued.append(pid), stop.append(1)),
                            should_stop=lambda: bool(stop))
    assert queued == ["p-9"]
