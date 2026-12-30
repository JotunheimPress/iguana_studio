"""Saved settings: one record per output, written by the job, read for Reuse settings.

    .venv/bin/python -m pytest -q tests
"""
import json
import sys
import uuid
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


def old_record(gallery, name, rec):
    """As the server gallery wrote them."""
    (gallery / ".meta").mkdir(exist_ok=True)
    (gallery / ".meta" / (name + ".json")).write_text(json.dumps(rec))


def test_an_old_record_is_read(gallery):
    (gallery / "a.png").write_bytes(b"png")
    rec = meta.record("text2img", FIELDS, UI)
    old_record(gallery, "a.png", rec)
    assert meta.read("a.png") == rec and meta.names() == {"a.png"}
    (gallery / "a.png").unlink()
    assert meta.read("a.png") is None                      # its output is gone


def test_read_refuses_what_is_not_a_record(gallery):
    (gallery / "a.png").write_bytes(b"png")
    assert meta.read("a.png") is None and meta.read("") is None
    for bad in ("not json", "[1, 2]", '{"x": "' + "y" * meta.MAX_BYTES + '"}'):
        (gallery / ".meta").mkdir(exist_ok=True)
        (gallery / ".meta" / "a.png.json").write_text(bad)
        assert meta.read("a.png") is None


def test_a_name_cannot_leave_the_folder(gallery):
    (gallery.parent / "a.png").write_bytes(b"png")
    old_record(gallery, "a.png", {"v": 1})
    assert meta.read("../a.png") is None


def test_the_old_gallery_flags_outputs_with_settings(gallery):
    for n in ("a.png", "b.png"):
        (gallery / n).write_bytes(b"png")
    old_record(gallery, "a.png", {"v": 1})
    assert {f["name"]: f["meta"] for f in server.gallery()} == {"a.png": True, "b.png": False}


def test_seed_is_settled_once():
    f = dict(FIELDS, seed=-1)
    jobs.settle_seed(f)
    assert 0 <= f["seed"] < 2**32
    assert jobs.params_for("text2img", f)["seed"] == f["seed"]
    g = dict(FIELDS, seed=7)
    jobs.settle_seed(g)
    assert g["seed"] == 7


def test_a_finished_job_carries_its_settings(monkeypatch, gallery):
    def run(workflow, save_dir, **kw):
        out = Path(save_dir) / "out.png"
        out.write_bytes(b"png")
        return [out]

    monkeypatch.setattr(client, "run_workflow", run)
    monkeypatch.setattr(jobs.text2img, "build", lambda **kw: {})
    job_id = jobs.new_id()
    jobs._run(jobs._keep(job_id, "text2img", {}, record=meta.record("text2img", FIELDS, UI)))
    v = jobs.view(job_id)
    assert v["status"] == "done" and v["meta"]["settings"]["seed"] == 42
    assert v["meta"]["ui"]["mode"] == "generate"
    assert meta.names() == set()                            # nothing is left in the gallery folder


def test_generate_saves_the_seed_it_picked(monkeypatch, gallery):
    """Through the BFF: a -1 from the page becomes a real seed, in the graph and the record."""
    from bff.studio import Studio

    started = {}
    monkeypatch.setattr(jobs, "start", lambda job_id, task, params, images, record=None, **kw:
                        started.update(params=params, record=record))
    r = Studio().generate("text2img", {"prompt": "a cube", "checkpoint": "x.safetensors",
                                       "seed": "-1", "steps": "4"}, [], UI, str(uuid.uuid4()))
    assert r["ok"], r
    seed = started["record"]["settings"]["seed"]
    assert seed >= 0 and started["params"]["seed"] == seed
    assert started["record"]["ui"]["values"]["g-seed"] == "-1"   # the control, as it stood
