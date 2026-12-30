"""Jobs that stop making progress, who asked for a job, and the job log."""
import json
import time
import types

import pytest
from fastapi.testclient import TestClient

import client
from services import joblog, jobs, who


class Socket:
    """A websocket that says what it is given, then nothing. An entry that is a number is silence."""

    def __init__(self, clock, said):
        self.clock, self.said = clock, list(said)

    def connect(self, *a, **k): pass
    def settimeout(self, s): pass
    def close(self): pass

    def recv(self):
        import websocket
        if self.said and not isinstance(self.said[0], (int, float)):
            return json.dumps(self.said.pop(0))
        self.clock.now += 1
        if self.said:
            self.said[0] -= 1
            if self.said[0] <= 0:
                self.said.pop(0)
        raise websocket.WebSocketTimeoutException()


def msg(kind, **data):
    return {"type": kind, "data": {"prompt_id": "p-1", **data}}


@pytest.fixture
def watch(monkeypatch):
    import websocket
    clock = types.SimpleNamespace(now=1000.0)
    monkeypatch.setattr(client, "time", types.SimpleNamespace(time=lambda: clock.now, sleep=lambda s: None))
    monkeypatch.setattr(client, "queue_prompt", lambda w, client_id=None: "p-1")
    monkeypatch.setattr(client, "queued", lambda pid: go.queued)

    def go(said, stall=600, timeout=1800):
        monkeypatch.setattr(websocket, "WebSocket", lambda: Socket(clock, said))
        return client._watch_progress({}, timeout, lambda *a: None, stall=stall)
    go.clock, go.queued = clock, "pending"
    return go


def test_a_running_job_that_goes_silent_is_stalled(watch):
    with pytest.raises(client.Stalled):
        watch([msg("execution_start"), msg("executing", node="3")])
    assert 600 <= watch.clock.now - 1000 <= 605


def test_steps_and_phases_keep_a_slow_job_alive(watch):
    said = [msg("execution_start")]
    for n in range(3):
        said += [500, msg("progress", value=n + 1, max=3, node="3")]
    assert watch([*said, 500, msg("execution_success")], timeout=3000) == "p-1"


def test_waiting_behind_other_jobs_is_not_a_stall(watch):
    others = {"type": "status", "data": {}}, {"type": "progress", "data": {"prompt_id": "p-0", "value": 1, "max": 2}}
    assert watch([*others, 1500, msg("execution_start"), msg("execution_success")]) == "p-1"


def test_another_jobs_messages_do_not_hide_a_stall(watch):
    other = {"type": "progress", "data": {"prompt_id": "p-0", "value": 1, "max": 2}}
    with pytest.raises(client.Stalled):
        watch([msg("execution_start"), 400, other, 400])


def test_no_limit_leaves_only_the_whole_jobs_timeout(watch):
    with pytest.raises(TimeoutError) as e:
        watch([msg("execution_start")], stall=0)
    assert not isinstance(e.value, client.Stalled)


def test_waiting_behind_other_jobs_is_not_the_jobs_own_time(watch):
    assert watch([5000, msg("execution_start"), 100, msg("execution_success")], timeout=600) == "p-1"


def test_the_jobs_own_time_starts_when_it_starts(watch):
    with pytest.raises(TimeoutError):
        watch([1000, msg("execution_start")], stall=0, timeout=600)
    assert 1600 <= watch.clock.now - 1000 <= 1605


def test_a_silent_job_comfyui_is_not_holding_back_is_polled_for(watch):
    watch.queued = None
    assert watch([], timeout=600) == "p-1"
    assert watch.clock.now - 1000 <= client.LOOK_SECONDS + 1


def test_a_start_that_crosses_the_look_keeps_the_socket(watch):
    """/queue says it runs before its first message is read: steps and the stall limit must stay."""
    watch.queued = "running"
    with pytest.raises(client.Stalled):
        watch([35, msg("execution_start")])
    assert watch.clock.now - 1000 >= 630


def test_a_missed_end_is_found(watch):
    watch.queued = None
    assert watch([msg("execution_start")]) == "p-1"
    assert watch.clock.now - 1000 <= client.LOOK_SECONDS + 2


def test_a_frozen_comfyui_does_not_hold_a_waiting_job_for_ever(watch, monkeypatch):
    def frozen(_pid):
        raise client.requests.exceptions.ReadTimeout("slow")
    monkeypatch.setattr(client, "queued", frozen)
    with pytest.raises(client.Stalled):
        watch([])
    assert 600 <= watch.clock.now - 1000 <= 660


def test_a_prompt_never_answered_is_given_up_and_not_sent_twice(monkeypatch, tmp_path):
    import websocket
    sent = []

    def post(url, json=None, timeout=None, **kw):
        sent.append((url.rsplit("/", 1)[1], json))
        assert timeout
        raise client.requests.exceptions.ReadTimeout("slow")
    monkeypatch.setattr(client.requests, "post", post)
    monkeypatch.setattr(client, "is_running", lambda: True)
    monkeypatch.setattr(websocket, "WebSocket", lambda: Socket(None, []))
    with pytest.raises(RuntimeError, match="did not answer"):
        client.run_workflow({}, tmp_path, on_progress=lambda *a: None)
    assert [s[0] for s in sent] == ["prompt", "queue"]
    assert sent[1][1] == {"delete": [sent[0][1]["prompt_id"]]}


class Polled:
    """ComfyUI without a websocket. `at(seconds)` gives "pending", "running", "done", None (it has
    no such job) or an exception."""

    def __init__(self, monkeypatch, at):
        self.now, self.at = 0.0, at
        monkeypatch.setattr(client, "time", types.SimpleNamespace(time=lambda: self.now, sleep=self.sleep))
        monkeypatch.setattr(client.requests, "get", self.get)

    def sleep(self, s):
        self.now += s

    def get(self, url, **kw):
        state = self.at(self.now)
        if isinstance(state, Exception):
            raise state
        if "/history/" in url:
            data = {"p-1": {"outputs": {}}} if state == "done" else {}
        else:
            data = {f"queue_{k}": [[1, "p-1", {}]] if state == k else [] for k in ("running", "pending")}
        return types.SimpleNamespace(ok=True, raise_for_status=lambda: None, json=lambda: data)


def test_polling_leaves_the_wait_out_too(monkeypatch):
    Polled(monkeypatch, lambda t: "pending" if t < 5000 else "running" if t < 5500 else "done")
    assert client.wait_for_completion("p-1", timeout=600) == {"outputs": {}}


def test_a_polled_job_that_runs_too_long_is_stopped(monkeypatch):
    comfy = Polled(monkeypatch, lambda t: "pending" if t < 5000 else "running")
    with pytest.raises(TimeoutError):
        client.wait_for_completion("p-1", timeout=600)
    assert 5600 <= comfy.now <= 5605


@pytest.mark.parametrize("gone", [None, client.requests.exceptions.ConnectionError("refused")])
def test_a_job_comfyui_lost_ends_soon(monkeypatch, gone):
    comfy = Polled(monkeypatch, lambda t: "running" if t < 100 else gone)
    with pytest.raises(client.Lost, match="no longer has this job"):
        client.wait_for_completion("p-1", timeout=600)
    assert comfy.now <= 110


def test_a_slow_answer_is_not_a_lost_job(monkeypatch):
    slow = client.requests.exceptions.ReadTimeout("slow")
    Polled(monkeypatch, lambda t: slow if t < 300 else "done")
    assert client.wait_for_completion("p-1", timeout=600) == {"outputs": {}}


def test_a_slow_answer_does_not_start_the_clock(monkeypatch):
    slow = client.requests.exceptions.ReadTimeout("slow")
    Polled(monkeypatch, lambda t: slow if 50 < t < 60 else "pending" if t < 5000 else "done")
    assert client.wait_for_completion("p-1", timeout=600) == {"outputs": {}}


def test_a_comfyui_that_never_answers_again_ends_the_wait(monkeypatch):
    slow = client.requests.exceptions.ReadTimeout("slow")
    comfy = Polled(monkeypatch, lambda t: "pending" if t < 100 else slow)
    with pytest.raises(client.Stalled):
        client.wait_for_completion("p-1", timeout=600)
    assert comfy.now <= 720


def test_a_waiting_job_can_be_cancelled(monkeypatch):
    comfy = Polled(monkeypatch, lambda t: "pending")
    with pytest.raises(client.Cancelled):
        client.wait_for_completion("p-1", timeout=600, should_stop=lambda: comfy.now > 2000)


def ended(monkeypatch, error, refuse=None, queued=True):
    told = []

    def run(workflow, on_queued, stall, **kw):
        assert stall == jobs.STALL_SECONDS
        if queued:
            on_queued("p-1")
        raise error

    def cancel(pid):
        if refuse:
            raise refuse
        told.append(pid)

    monkeypatch.setattr(client, "run_workflow", run)
    monkeypatch.setattr(client, "cancel", cancel)
    monkeypatch.setattr(jobs.video, "build_t2v", lambda **kw: {})
    job_id = jobs.new_id()
    jobs._run(jobs._keep(job_id, "video", {"width": 1280, "height": 704, "length": 81, "steps": 30, "prompt": "SECRETWORDS"}, by="wren"))
    return jobs.view(job_id), told, [json.loads(x) for x in joblog.PATH.read_text().splitlines()]


def test_a_stalled_job_is_taken_from_comfyui(monkeypatch):
    v, told, log = ended(monkeypatch, client.Stalled("x"))
    assert told == ["p-1"]
    assert v["status"] == "error" and v["message"].startswith("No progress for 10 minutes, so this job was stopped.")
    assert log[-1]["stopped"] == "no progress"


def test_so_is_one_that_took_too_long(monkeypatch):
    v, told, log = ended(monkeypatch, TimeoutError("x"))
    assert told == ["p-1"] and v["message"] == "This job took too long and was stopped."
    assert log[-1]["stopped"] == "took too long"


def test_a_cancel_comfyui_refuses_is_said(monkeypatch):
    v, _, _ = ended(monkeypatch, client.Stalled("x"), refuse=RuntimeError("no answer"))
    assert "was stopped" not in v["message"] and "may still be working on it: no answer" in v["message"]


def test_other_errors_cancel_nothing(monkeypatch):
    v, told, log = ended(monkeypatch, RuntimeError("bad graph"))
    assert (v["message"], told) == ("bad graph", []) and "stopped" not in log[-1]


def test_the_log_says_who_and_what_and_never_the_prompt(monkeypatch):
    v, _, log = ended(monkeypatch, RuntimeError("bad graph"))
    assert [r["event"] for r in log] == ["started", "error"]
    assert {k: log[0][k] for k in ("task", "by", "width", "height", "length", "steps")} == {
        "task": "video", "by": "wren", "width": 1280, "height": 704, "length": 81, "steps": 30}
    assert "SECRETWORDS" not in joblog.PATH.read_text()
    assert "wren" not in json.dumps(v) and v["title"] == "SECRETWORDS" and "gave_up" not in v              # the page isn't told


def test_a_log_that_cannot_be_written_stops_nothing(monkeypatch, tmp_path):
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(joblog, "PATH", tmp_path / "file" / "jobs.log")
    joblog.note("started", "j", "video")


def test_the_log_starts_again_when_it_is_full(monkeypatch):
    monkeypatch.setattr(joblog, "MAX_BYTES", 200)
    for n in range(10):
        joblog.note("started", str(n), "video")
    assert joblog.PATH.stat().st_size < 400 and joblog.PATH.with_name("jobs.log.1").exists()


@pytest.mark.parametrize("sent, name", [("wren", "wren"), (None, ""), ("a b\tc", ""), ("x" * 65, "")])
def test_the_proxys_name_reaches_the_job(monkeypatch, sent, name):
    import service
    got = []
    monkeypatch.setattr(jobs, "start", lambda *a, by="", **k: got.append(by))
    web = TestClient(service.app, base_url="http://localhost")
    r = web.post("/iguana/classcall/bff/studio.py/Studio/generate", headers={"Origin": "http://localhost", **({"Remote-User": sent} if sent else {})},
                 json={"args": ["text2img", {"prompt": "a cat"}], "kwargs": {"browser": "0b0e3bd6-6a3e-4b0c-9d5c-3f1f0f6a7c11"}})
    assert r.status_code == 200, r.text
    assert got == [name] and who.name() == ""
