"""Finished outputs wait on the server for the browser that asked, then go (services/held.py)."""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import client
import service
from bff.studio import Studio
from services import held, jobs

META = {"v": 1, "task": "text2img", "settings": {"seed": 7}, "ui": {}}


@pytest.fixture
def web():
    return TestClient(service.app, base_url="http://localhost")


@pytest.fixture
def make(monkeypatch):
    """Runs a job whose ComfyUI answers with these files; returns its id."""
    def run_job(files=(("ComfyUI_00001_.png", b"png-bytes"),), task="text2img", error=None):
        def run(workflow, save_dir, rename, **kw):
            out = []
            for name, data in files:
                p = Path(save_dir) / rename(name)
                p.write_bytes(data)
                out.append(p)
            if error:
                raise error
            return out

        monkeypatch.setattr(client, "run_workflow", run)
        monkeypatch.setattr(jobs.text2img, "build", lambda **kw: {})
        job_id = jobs.new_id()
        jobs._run(jobs._keep(job_id, task, {}, record=META))
        return job_id
    return run_job


def test_held_fetched_confirmed_gone(make, web, held_root):
    job_id = make()
    v = jobs.view(job_id)
    assert v["status"] == "done" and v["meta"] == META
    f, = v["files"]
    assert re.fullmatch(r"text2img-\d{8}-\d{6}-[0-9a-f]{4}\.png", f["name"])
    assert (f["type"], f["size"]) == ("image/png", 9)
    r = web.get(f"/held/{job_id}/{f['name']}")
    assert r.status_code == 200 and r.content == b"png-bytes"
    assert r.headers["content-type"] == "image/png" and "no-store" in r.headers["cache-control"]

    assert Studio().collected(job_id) == {"ok": True}
    assert list(held_root.iterdir()) == []
    assert web.get(f"/held/{job_id}/{f['name']}").status_code == 404
    assert jobs.view(job_id) == {"status": "not_found"}
    assert Studio().collected(job_id) == {"ok": True}       # already gone is fine


def test_only_the_recorded_files_exist(make, web, held_root):
    job_id = make()
    name = jobs.view(job_id)["files"][0]["name"]
    (held_root / "secret.png").write_bytes(b"x")
    (held_root / job_id / "extra.png").write_bytes(b"x")
    for path in (f"{job_id}/other.png", f"{job_id}/extra.png", f"{job_id}/job.json",
                 f"{job_id}/..%2Fsecret.png", f"{job_id}/%2e%2e%2fsecret.png",
                 f"{jobs.uuid.uuid4()}/{name}", f"%2e%2e/{name}", f"{job_id.upper()}x/{name}"):
        assert web.get("/held/" + path).status_code == 404, path


@pytest.mark.parametrize("bad", ["", "..", "../held", "nope", None, 7, "{x}", "0" * 32])
def test_nothing_but_a_job_id_reaches_the_disk(bad, held_root):
    held_root.mkdir()
    (held_root / "keep").write_text("x")
    assert held.read(bad) is None and held.file(bad, "keep") is None
    held.drop(bad)
    assert (held_root / "keep").exists()


def test_what_nobody_collects_expires(make, held_root):
    job_id = make()
    done = held.read(job_id)["finished"]
    assert held.sweep(now=done + 24 * 3600 - 1) == [] and held.read(job_id)
    gone = held.sweep(now=done + 24 * 3600)
    assert gone == [job_id] and list(held_root.iterdir()) == []
    jobs.forget(gone)
    assert jobs.view(job_id) == {"status": "not_found"}


def test_unfinished_folders_go_only_at_start(held_root):
    running = str(jobs.uuid.uuid4())
    (held.open_folder(running) / "half.png").write_bytes(b"x")
    (held_root / "not-ours").mkdir()
    assert held.sweep(now=time.time() + 10**7) == [] and (held_root / running).exists()
    assert held.sweep(at_start=True) == [running]
    assert (held_root / "not-ours").exists()


def test_a_restart_keeps_finished_work(make, web, held_root):
    """A new process: the job table is empty, the start-up sweep has run."""
    job_id = make()
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); from pathlib import Path\n"
            "from services import held, jobs\n"
            "held.ROOT = Path(sys.argv[2]); held.sweep(at_start=True)\n"
            "print(json.dumps(jobs.view(sys.argv[3])))")
    out = subprocess.run([sys.executable, "-c", code, str(Path(held.__file__).parent.parent),
                          str(held_root), job_id], capture_output=True, text=True, check=True)
    v = json.loads(out.stdout.strip().splitlines()[-1])
    assert v["status"] == "done" and v["meta"] == META and v["cancelling"] is False
    assert v["files"] == jobs.view(job_id)["files"]


def test_two_outputs_in_the_same_second_differ(make):
    job_id = make(files=[("a.png", b"1"), ("a.png", b"2"), ("clip.MP4", b"3")])
    files = jobs.view(job_id)["files"]
    assert len({f["name"] for f in files}) == 3
    assert files[2]["name"].endswith(".mp4") and files[2]["type"] == "video/mp4"


@pytest.mark.parametrize("error,status", [(RuntimeError("no"), "error"), (client.Cancelled("p"), "cancelled")])
def test_a_job_that_ends_badly_holds_nothing(make, held_root, error, status):
    job_id = make(error=error)
    v = jobs.view(job_id)
    assert v["status"] == status and v["files"] == [] and list(held_root.iterdir()) == []


def test_a_full_disk_is_an_error_not_a_lost_job(make, monkeypatch):
    monkeypatch.setattr(held, "finish", lambda *a: (_ for _ in ()).throw(OSError("No space left")))
    v = jobs.view(make())
    assert v["status"] == "error" and "No space left" in v["message"]


def test_a_running_job_cannot_be_collected(held_root):
    job_id = jobs.new_id()
    jobs.JOBS[job_id]["status"] = "running"
    held.open_folder(job_id)
    assert Studio().collected(job_id)["ok"] is False and (held_root / job_id).exists()


def test_the_command_line_keeps_comfyuis_names(monkeypatch, tmp_path):
    class Resp:
        content = b"x"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(client.requests, "get", lambda *a, **k: Resp())
    result = {"outputs": {"9": {"images": [{"filename": "text2img_00001_.png"}]}}}
    assert [p.name for p in client.download_outputs(result, tmp_path)] == ["text2img_00001_.png"]
    assert [p.name for p in client.download_outputs(result, tmp_path, lambda n: "new.png")] == ["new.png"]
