"""The job queue: one job at a time, in turns, through restarts and a ComfyUI that comes and goes."""
import threading
import time
import uuid

import pytest

import client
from services import held, joblog, jobs, waiting


class Comfy:
    """Stands in for client.py. Jobs run until `let_go(prompt)`, or at once with `quick`."""

    def __init__(self, monkeypatch, tmp_path):
        self.up, self.quick, self.now, self.most = True, False, 0, 0
        self.ran, self.told, self.free, self.fail = [], [], set(), {}
        self.out = tmp_path / "made"
        self.out.mkdir()
        monkeypatch.setattr(client, "is_running", lambda: self.up)
        monkeypatch.setattr(client, "run_workflow", self.run)
        monkeypatch.setattr(client, "cancel", self.told.append)
        monkeypatch.setattr(jobs.text2img, "build", lambda prompt: {"1": {"class_type": "KSampler", "inputs": {}, "p": prompt}})
        monkeypatch.setattr(jobs, "COMFY_CHECK_SECONDS", 0.05)

    def let_go(self, *prompts):
        self.free.update(prompts)

    def run(self, workflow, on_queued, should_stop, **kw):
        prompt = workflow["1"]["p"]
        self.ran.append(prompt)
        self.now += 1
        self.most = max(self.most, self.now)
        try:
            on_queued(f"at-{prompt}")
            while not self.quick and prompt not in self.free:
                if should_stop():
                    raise client.Cancelled(prompt)
                time.sleep(0.005)
            if prompt in self.fail:
                raise self.fail[prompt]
            path = self.out / f"{prompt}.png"
            path.write_bytes(b"png")
            return [path]
        finally:
            self.now -= 1


@pytest.fixture
def comfy(monkeypatch, tmp_path, worker):
    fake = Comfy(monkeypatch, tmp_path)
    fake.idle = worker
    yield fake
    fake.up = fake.quick = True
    worker()


def add(prompt, person="A", browser="b", images=()):
    job_id = jobs.new_id()
    jobs.start(job_id, "text2img", {"prompt": prompt}, list(images), by="wren", person=person, browser=browser)
    return job_id


def until(cond, what):
    deadline = time.time() + 5
    while not cond():
        assert time.time() < deadline, f"timed out waiting for {what}"
        time.sleep(0.005)


def status(job_id):
    return jobs.view(job_id)["status"]


def kept():
    return sorted(d.name for d in waiting.ROOT.iterdir()) if waiting.ROOT.is_dir() else []


def test_one_at_a_time_and_in_turns(comfy):
    first = add("a1")
    until(lambda: comfy.ran == ["a1"], "the first job")
    others = [add("a2"), add("a3"), add("b1", "B"), add("c1", "C"), add("b2", "B")]
    v = jobs.view(first)
    assert (v["status"], v["ahead"], v["title"], v["task"]) == ("running", None, "a1", "text2img")
    assert [jobs.view(j)["ahead"] for j in others] == [3, 5, 1, 2, 4]
    assert "person" not in v and "browser" not in v
    comfy.quick = True
    comfy.idle()
    assert comfy.ran == ["a1", "b1", "c1", "a2", "b2", "a3"] and comfy.most == 1
    assert all(status(j) == "done" for j in [first, *others]) and kept() == []


def test_a_waiting_job_is_cancelled_at_once(comfy, tmp_path):
    (tmp_path / "up-1.png").write_bytes(b"x")
    add("a1")
    until(lambda: comfy.ran, "the first job")
    second = add("a2", images=[tmp_path / "up-1.png"])
    assert second in kept()
    assert jobs.cancel(second) == {"ok": True}
    assert status(second) == "cancelled" and second not in kept() and comfy.told == []
    assert jobs.cancel(second)["ok"] is False
    comfy.quick = True
    comfy.idle()
    assert comfy.ran == ["a1"]


def test_a_cancel_as_the_job_gets_its_turn_is_not_lost(comfy):
    """Whichever of the two gets there first, the job ends cancelled and the queue goes on."""
    for n in range(40):
        job_id = add(f"r{n}")
        time.sleep(n % 4 * 0.0005)
        assert jobs.cancel(job_id) == {"ok": True}
        until(lambda: status(job_id) == "cancelled", "cancelled")
    last = add("last")
    comfy.let_go("last")
    until(lambda: status(last) == "done", "the queue to go on")
    assert kept() == []


def test_the_limit_holds_for_two_requests_at_once(comfy, monkeypatch):
    monkeypatch.setattr(jobs, "LIMIT", 3)
    said, go = [], threading.Barrier(8)

    def ask(n):
        go.wait()
        try:
            said.append(add(f"a{n}"))
        except jobs.QueueFull:
            said.append(None)
    threads = [threading.Thread(target=ask, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len([s for s in said if s]) == 3 and len(kept()) == 3
    other = add("b1", "B")                               # someone else's limit is their own
    jobs.cancel(next(s for s in said if s))
    until(lambda: sum(status(s) in jobs.FINISHED for s in said if s) == 1, "room")
    assert add("a9") and other


def test_no_limit(comfy, monkeypatch):
    monkeypatch.setattr(jobs, "LIMIT", 0)
    comfy.quick = True
    assert len({add(f"a{n}") for n in range(12)}) == 12


def test_the_queue_waits_for_comfyui(comfy):
    comfy.up = False
    a, b = add("a1"), add("a2")
    until(lambda: jobs.view(a)["phase"] == "waiting for ComfyUI", "the queue to notice")
    assert jobs.view(b)["phase"] == "queued" and comfy.ran == []
    comfy.up = comfy.quick = True
    comfy.idle()
    assert comfy.ran == ["a1", "a2"] and status(a) == status(b) == "done"


@pytest.mark.parametrize("error, said", [
    (RuntimeError("bad graph"), "bad graph"), (client.Lost(), "ComfyUI no longer has this job"),
    (client.Stalled("x"), "No progress for 10 minutes")])
def test_a_job_that_fails_does_not_hold_up_the_next(comfy, error, said):
    comfy.fail["a1"], comfy.quick = error, True
    a, b = add("a1"), add("a2")
    comfy.idle()
    assert (status(a), status(b)) == ("error", "done") and jobs.view(a)["message"].startswith(said)
    assert kept() == []


def test_a_hung_job_comfyui_will_not_stop_is_given_up(comfy, monkeypatch):
    def refuse(_pid):
        raise ConnectionError("no answer")
    monkeypatch.setattr(client, "cancel", refuse)
    comfy.fail["a1"], comfy.quick = client.Stalled("x"), True
    a, b = add("a1"), add("a2")
    comfy.idle()
    assert "may still be working on it" in jobs.view(a)["message"] and status(b) == "done"


def test_the_worker_survives_a_bug(comfy, monkeypatch):
    real = joblog.note

    def note(event, job_id, *a, **k):
        if event == "started" and job_id == bad[0]:
            raise ZeroDivisionError
        real(event, job_id, *a, **k)
    monkeypatch.setattr(joblog, "note", note)
    monkeypatch.setattr(jobs.time, "sleep", lambda s, real=time.sleep: real(min(s, 0.01)))
    comfy.up, comfy.quick, bad = False, True, []
    bad.append(add("a1"))
    b = add("a2")
    comfy.up = True
    comfy.idle()
    assert (status(bad[0]), status(b)) == ("error", "done")


def test_a_full_disk_is_said_and_forgotten(comfy, monkeypatch):
    def full(_entry):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(waiting, "_write", full)
    before = set(jobs.JOBS)
    with pytest.raises(OSError):
        add("a1")
    assert set(jobs.JOBS) == before and not jobs.unfinished() and kept() == []


def test_the_log_has_no_prompt_and_says_how_long_it_waited(comfy):
    comfy.quick = True
    add("SECRETWORDS", person="name:wren", browser="SECRETBROWSER")
    comfy.idle()
    log = joblog.PATH.read_text()
    assert [w in log for w in ('"queued"', '"waited": 0', '"done"', "SECRETWORDS", "SECRETBROWSER")] == [True, True, True, False, False]


def left(prompt="x", **more):
    """A job on disk from before a restart."""
    e = {"id": str(uuid.uuid4()), "person": "A", "browser": "b", "by": "", "task": "text2img",
         "params": {"prompt": prompt}, "record": None, "added": time.time() - 60, **more}
    return waiting.add(e, [])


def test_a_restart_goes_on_with_what_waited(comfy):
    comfy.up = False
    now = time.time()
    b, a = left("b", added=now - 10), left("a", added=now - 20)
    cut = left("cut")
    waiting.mark_running(cut)
    waiting.set_prompt(cut, "p-7")
    old = left("old", added=now - 25 * 3600)
    done = left("done")
    waiting.mark_running(done)
    path = held.open_folder(done["id"]) / "x.png"
    path.write_bytes(b"png")
    held.finish(done["id"], [path], None)

    assert jobs._recover() == ["p-7"]
    assert kept() == sorted([a["id"], b["id"]])
    assert status(cut["id"]) == "error" and jobs.view(cut["id"])["message"].startswith("Iguana restarted")
    assert "24 hours" in jobs.view(old["id"])["message"]
    assert status(done["id"]) == "done"
    assert jobs.view(a["id"])["title"] == "a"
    comfy.up = comfy.quick = True
    with jobs.LINE.lock:
        jobs.LINE.lock.notify_all()
    comfy.idle()
    assert comfy.ran == ["a", "b"] and kept() == []


def test_the_interrupted_job_is_stopped_in_comfyui_first(monkeypatch):
    told = []

    class Stop(BaseException):
        pass

    def nothing():
        raise Stop
    monkeypatch.setattr(client, "cancel", lambda pid: told.append(pid) or (_ for _ in ()).throw(ConnectionError()))
    monkeypatch.setattr(jobs, "_next", nothing)
    with pytest.raises(Stop):
        jobs._work(["p-7", "p-8"])                       # ComfyUI not answering stops neither
    assert told == ["p-7", "p-8"]


def test_ended_jobs_are_forgotten_after_a_day():
    a, b, c = (jobs.new_id() for _ in range(3))
    jobs._end(jobs.JOBS[a], "error", message="x")
    jobs._end(jobs.JOBS[b], "error", message="x")
    jobs.JOBS[a]["ended"] -= 25 * 3600
    jobs.forget([])
    assert [j in jobs.JOBS for j in (a, b, c)] == [False, True, True]
