"""Saved settings: one record per output, written by the job, read for Reuse settings.

    .venv/bin/python -m pytest -q tests
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "appcode"))

import client  # noqa: E402
import server  # noqa: E402
import userdata  # noqa: E402
from services import jobs, meta  # noqa: E402

FIELDS = {"prompt": "a red cube", "negative": "", "checkpoint": "sd_xl_base_1.0.safetensors",
          "width": 1024, "height": 1024, "steps": 25, "cfg": 7.0, "seed": 42, "denoise": 0.75,
          "length": 81, "fps": 24, "shift": 8.0, "weight": 1.0, "start_at": 0.0, "end_at": 1.0,
          "loras": [{"name": "a.safetensors", "strength": 0.8}]}
UI = {"mode": "generate", "values": {"f-extra": "a red cube", "g-steps": "25", "g-seed": "-1"},
      "loras": [{"name": "a.safetensors", "strength": 0.8}]}


@pytest.fixture
def gallery(monkeypatch, tmp_path):
    monkeypatch.setenv("JOTUNHEIM_USER_ROOT", str(tmp_path))
    monkeypatch.setattr(server, "THUMB_DIR", tmp_path / "thumbs")
    d = userdata.ensure_gallery()
    return d


def test_record_holds_what_the_task_used():
    rec = meta.record("text2img", FIELDS, UI)
    assert rec["v"] == 1 and rec["task"] == "text2img"
    assert rec["settings"]["seed"] == 42 and rec["settings"]["width"] == 1024
    assert "length" not in rec["settings"] and "denoise" not in rec["settings"]
    assert rec["ui"] == UI
    assert set(meta.record("kontext", FIELDS)["settings"]) == {"prompt", "cfg", "steps", "seed"}
    assert "length" in meta.record("img2vid", FIELDS)["settings"]


def test_ui_is_bounded_not_refused():
    assert meta.clean_ui(None) == {} and meta.clean_ui("x") == {}
    ui = meta.clean_ui({"mode": "generate",
                        "values": {"ok": "v", "n": 3, "long": "x" * 9000, "k" * 99: "v",
                                   "obj": {"a": 1}, 7: "v"},
                        "loras": [{"name": "a", "strength": "0.5"}, {"name": "b"}, "junk"]})
    assert ui["values"] == {"ok": "v", "n": "3", "long": "x" * meta.UI_VALUE_MAX}
    assert ui["loras"] == [{"name": "a", "strength": 0.5}]
    many = meta.clean_ui({"values": {f"k{i}": "v" for i in range(500)}})
    assert len(many["values"]) == meta.UI_VALUES_MAX


def test_write_read_delete(gallery):
    (gallery / "a.png").write_bytes(b"png")
    rec = meta.record("text2img", FIELDS, UI)
    meta.write("a.png", rec)
    assert (gallery / ".meta" / "a.png.json").is_file()
    assert meta.read("a.png") == json.loads(json.dumps(rec))
    assert meta.names() == {"a.png"}
    assert not list((gallery / ".meta").glob("*.tmp"))
    meta.delete("a.png")
    assert meta.read("a.png") is None and meta.names() == set()
    meta.delete("a.png")                                   # already gone: fine


def test_read_refuses_what_is_not_a_record(gallery):
    assert meta.read("") is None and meta.read("nope.png") is None
    (gallery / "a.png").write_bytes(b"png")
    assert meta.read("a.png") is None                      # an output from before this
    (gallery / ".meta").mkdir()
    (gallery / ".meta" / "a.png.json").write_text("not json")
    assert meta.read("a.png") is None
    (gallery / ".meta" / "a.png.json").write_text("[1, 2]")
    assert meta.read("a.png") is None
    meta.write("a.png", {"v": 1})
    (gallery / "a.png").unlink()                           # a record whose output is gone
    assert meta.read("a.png") is None


def test_a_name_cannot_leave_the_folder(gallery):
    (gallery / "a.png").write_bytes(b"png")
    meta.write("../../a.png", {"v": 1})
    assert (gallery / ".meta" / "a.png.json").is_file()
    assert not (gallery.parent.parent / "a.png.json").exists()


def test_gallery_flags_outputs_with_settings_and_delete_removes_them(gallery):
    for n in ("a.png", "b.png"):
        (gallery / n).write_bytes(b"png")
    meta.write("a.png", {"v": 1})
    listed = {f["name"]: f["meta"] for f in server.gallery()}
    assert listed == {"a.png": True, "b.png": False}       # .meta itself is not listed
    server.delete_output("a.png")
    assert not (gallery / ".meta" / "a.png.json").exists()


def test_seed_is_settled_once():
    f = dict(FIELDS, seed=-1)
    jobs.settle_seed(f)
    assert 0 <= f["seed"] < 2**32
    assert jobs.params_for("text2img", f)["seed"] == f["seed"]
    g = dict(FIELDS, seed=7)
    jobs.settle_seed(g)
    assert g["seed"] == 7


def _fake_job(monkeypatch, gallery, fail_write=False):
    def run(workflow, save_dir, **kw):
        out = Path(save_dir) / "out.png"
        out.write_bytes(b"png")
        return [out]

    monkeypatch.setattr(client, "run_workflow", run)
    monkeypatch.setattr(server, "warm_thumbs", lambda names=None: 0)
    monkeypatch.setattr(jobs.text2img, "build", lambda **kw: {})
    if fail_write:
        monkeypatch.setattr(meta, "write", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    job_id = jobs.new_id()
    jobs._run(job_id, "text2img", {}, record=meta.record("text2img", FIELDS, UI))
    return jobs.view(job_id)


def test_a_finished_job_saves_its_settings(monkeypatch, gallery):
    v = _fake_job(monkeypatch, gallery)
    assert v["status"] == "done" and v["files"] == ["out.png"]
    assert v["meta"]["settings"]["seed"] == 42
    assert meta.read("out.png")["ui"]["mode"] == "generate"


def test_settings_that_cannot_be_saved_do_not_fail_the_job(monkeypatch, gallery):
    v = _fake_job(monkeypatch, gallery, fail_write=True)
    assert v["status"] == "done" and v["files"] == ["out.png"]


def test_generate_saves_the_seed_it_picked(monkeypatch, gallery):
    """Through the BFF: a -1 from the page becomes a real seed, in the graph and the record."""
    from bff.studio import Studio

    started = {}
    monkeypatch.setattr(jobs, "start", lambda job_id, task, params, single, many, record=None:
                        started.update(params=params, record=record))
    r = Studio().generate("text2img", {"prompt": "a cube", "checkpoint": "x.safetensors",
                                       "seed": "-1", "steps": "4"}, [], UI)
    assert r["ok"], r
    seed = started["record"]["settings"]["seed"]
    assert seed >= 0 and started["params"]["seed"] == seed
    assert started["record"]["ui"]["values"]["g-seed"] == "-1"   # the control, as it stood
