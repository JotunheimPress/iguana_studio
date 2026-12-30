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
    return s


def _png(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG")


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


def test_saved_files_are_listed_and_served(server, root):
    _png(userdata.ensure_gallery() / "text2img_00001_.png")
    assert [f["name"] for f in server.gallery()] == ["text2img_00001_.png"]
    assert str(server.get_output("text2img_00001_.png").path) == str(
        root / "iguana_studio" / "gallery" / "text2img_00001_.png")


def test_names_cannot_leave_the_gallery(server, root):
    _png(root / "secret.png")
    userdata.ensure_gallery()
    from fastapi import HTTPException

    (userdata.gallery_dir() / "notes.txt").write_text("x")
    for name in ("../../secret.png", "notes.txt", "", "."):
        with pytest.raises(HTTPException):
            server.get_output(name)


def test_a_job_leaves_the_gallery_folder_alone(root, monkeypatch):
    """The page's outputs are held for its browser; only run.py saves into the gallery."""
    from services import held, jobs

    def fake_run(workflow, save_dir, **kw):
        _png(Path(save_dir) / "out.png")
        return [Path(save_dir) / "out.png"]

    monkeypatch.setattr(jobs.client, "run_workflow", fake_run)
    monkeypatch.setattr(jobs.text2img, "build", lambda **kw: {})
    job_id = jobs.new_id()
    jobs._run(jobs._keep(job_id, "text2img", {}))
    assert jobs.JOBS[job_id]["status"] == "done", jobs.JOBS[job_id]
    assert held.file(job_id, "out.png")
    assert not (root / "iguana_studio").exists()
