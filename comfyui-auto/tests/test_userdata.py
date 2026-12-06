"""The gallery lives in the user data root (USER_DATA_ROOT_PLAN.md S-1)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import userdata  # noqa: E402


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "jp"
    monkeypatch.setenv("JOTUNHEIM_USER_ROOT", str(r))
    return r


@pytest.fixture
def server(root, tmp_path, monkeypatch):
    import server as s

    monkeypatch.setattr(s, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(s, "THUMB_DIR", tmp_path / "data" / "thumbs")
    return s


def _png(path: Path, size=(600, 400)):
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (200, 30, 30)).save(path)


def test_variable_wins(root):
    assert userdata.gallery_dir() == root / "iguana_studio" / "gallery"


def test_host_default_is_home(monkeypatch, tmp_path):
    monkeypatch.delenv("JOTUNHEIM_USER_ROOT", raising=False)
    monkeypatch.setattr(userdata, "_in_container", lambda: False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert userdata.gallery_dir() == tmp_path / "jotunheimPress" / "iguana_studio" / "gallery"


def test_container_without_root_keeps_outputs(monkeypatch):
    monkeypatch.delenv("JOTUNHEIM_USER_ROOT", raising=False)
    monkeypatch.setattr(userdata, "_in_container", lambda: True)
    assert userdata.root() is None
    assert userdata.gallery_dir() == userdata.FALLBACK


def test_listing_a_missing_gallery_is_empty_and_creates_nothing(server, root):
    assert server.gallery() == []
    assert not root.exists()


def test_ensure_gallery_creates_it(root):
    d = userdata.ensure_gallery()
    assert d.is_dir() and d == root / "iguana_studio" / "gallery"


def test_saved_files_are_listed_served_and_thumbed(server, root, tmp_path):
    _png(userdata.ensure_gallery() / "text2img_00001_.png")
    assert [f["name"] for f in server.gallery()] == ["text2img_00001_.png"]
    assert str(server.get_output("text2img_00001_.png").path) == str(
        root / "iguana_studio" / "gallery" / "text2img_00001_.png")
    t = server.thumb_path("text2img_00001_.png")
    assert t.parent == tmp_path / "data" / "thumbs"
    assert not (root / "iguana_studio" / "gallery" / ".thumbs").exists()


def test_delete_removes_file_and_thumb(server):
    _png(userdata.ensure_gallery() / "a.png")
    t = server.thumb_path("a.png")
    assert server.delete_output("a.png") == {"deleted": "a.png"}
    assert not (userdata.gallery_dir() / "a.png").exists() and not t.exists()


def test_names_cannot_leave_the_gallery(server, root):
    _png(root / "secret.png")
    userdata.ensure_gallery()
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        server.get_output("../../secret.png")
    with pytest.raises(HTTPException):
        server.delete_output("../../secret.png")
    assert (root / "secret.png").exists()


def test_job_saves_into_the_gallery(root, monkeypatch):
    from services import jobs

    seen = {}

    def fake_run(workflow, save_dir, **kw):
        seen["dir"] = Path(save_dir)
        _png(Path(save_dir) / "out.png")
        return [Path(save_dir) / "out.png"]

    monkeypatch.setattr(jobs.client, "run_workflow", fake_run)
    import server as s

    monkeypatch.setattr(s, "warm_thumbs", lambda names=None: 0)
    monkeypatch.setattr(jobs.text2img, "build", lambda **kw: {})
    jobs.JOBS["t1"] = {"status": "queued"}
    jobs._run("t1", "text2img", {})
    assert jobs.JOBS["t1"]["status"] == "done", jobs.JOBS["t1"]
    assert seen["dir"] == root / "iguana_studio" / "gallery"
