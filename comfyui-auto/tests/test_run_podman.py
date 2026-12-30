"""run-podman.sh mounts the user data root and moves old outputs once (USER_DATA_ROOT_PLAN.md S-2).

Runs the real script from a copy, with a fake `podman` on PATH that records `podman run`.
"""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "run-podman.sh"

FAKE_PODMAN = """#!/usr/bin/env bash
case "$1 $2" in
  "image exists") exit 0 ;;
  "container exists") exit 1 ;;
  "network exists") exit 0 ;;
esac
if [ "$1" = run ]; then printf '%s\\n' "$@" > "$FAKE_LOG"; fi
exit 0
"""


@pytest.fixture
def env(tmp_path):
    app = tmp_path / "comfyui-auto"
    app.mkdir()
    shutil.copy(SCRIPT, app / "run-podman.sh")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    fake = bin_ / "podman"
    fake.write_text(FAKE_PODMAN)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    root = tmp_path / "jp"
    os.environ.pop("COMFYUI_STATE", None)
    e = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(tmp_path / "home"),
         "JOTUNHEIM_USER_ROOT": str(root), "FAKE_LOG": str(tmp_path / "run.args")}
    return app, root, e, tmp_path / "run.args"


def run(app, e):
    return subprocess.run(["bash", str(app / "run-podman.sh")], env=e, capture_output=True,
                          text=True, timeout=60)


def test_mounts_the_root_and_passes_the_variable(env):
    app, root, e, log = env
    r = run(app, e)
    assert r.returncode == 0, r.stderr
    args = log.read_text().splitlines()
    assert f"{root}:/root/jotunheimPress:z" in args
    assert "JOTUNHEIM_USER_ROOT=/root/jotunheimPress" in args
    assert not any("/app/outputs" in a for a in args)
    assert root.is_dir()
    assert not (root / "iguana_studio").exists()        # the gallery is the app's to make
    assert not (app / "outputs").exists()


def test_passes_the_queue_limit_when_set(env):
    app, _root, e, log = env
    e.pop("IGUANA_QUEUE_LIMIT", None)
    assert run(app, e).returncode == 0
    assert "IGUANA_QUEUE_LIMIT" not in log.read_text()
    assert run(app, {**e, "IGUANA_QUEUE_LIMIT": "3"}).returncode == 0
    args = log.read_text().splitlines()
    assert args[args.index("IGUANA_QUEUE_LIMIT=3") - 1] == "-e"


def test_passes_the_text_models_address_when_set(env):
    app, _root, e, log = env
    e.pop("IGUANA_TEXT_URL", None)
    assert run(app, e).returncode == 0
    assert "IGUANA_TEXT_URL" not in log.read_text()
    for value in ("http://other:5001", ""):                 # empty turns writing with AI off
        assert run(app, {**e, "IGUANA_TEXT_URL": value}).returncode == 0
        args = log.read_text().splitlines()
        assert args[args.index(f"IGUANA_TEXT_URL={value}") - 1] == "-e"


def test_mounts_only_comfyuis_iguana_folder(env, tmp_path):
    app, _root, e, log = env
    assert run(app, e).returncode == 0                  # no ComfyUI here: no mount, and it still starts
    assert "comfy-videos" not in log.read_text()
    state = tmp_path / "state"
    (state / "output").mkdir(parents=True)
    r = run(app, {**e, "COMFYUI_STATE": str(state)})
    assert r.returncode == 0, r.stderr
    args = log.read_text().splitlines()
    assert f"{state}/output/iguana:/comfy-videos:z" in args and "IGUANA_COMFY_VIDEOS=/comfy-videos" in args
    assert not any(a.startswith(f"{state}/output:") for a in args)
    assert (state / "output" / "iguana").is_dir()


def test_default_root_is_home(env):
    app, root, e, log = env
    del e["JOTUNHEIM_USER_ROOT"]
    assert run(app, e).returncode == 0
    home_root = Path(e["HOME"]) / "jotunheimPress"
    assert f"{home_root}:/root/jotunheimPress:z" in log.read_text().splitlines()


def test_old_outputs_move_once(env):
    app, root, e, _ = env
    out = app / "outputs"
    (out / ".thumbs").mkdir(parents=True)
    (out / ".thumbs" / "a.png.webp").write_bytes(b"t")
    (out / "a.png").write_bytes(b"a")
    (out / "clip.MP4").write_bytes(b"v")
    gallery = root / "iguana_studio" / "gallery"
    r = run(app, e)
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in gallery.iterdir()) == ["a.png", "clip.MP4"]
    assert not out.exists()
    assert "Moved 2 file(s)" in r.stdout
    r2 = run(app, e)
    assert "Moved" not in r2.stdout


def test_a_clash_stays_and_is_named(env):
    app, root, e, _ = env
    gallery = root / "iguana_studio" / "gallery"
    gallery.mkdir(parents=True)
    (gallery / "a.png").write_bytes(b"new")
    out = app / "outputs"
    out.mkdir()
    (out / "a.png").write_bytes(b"old")
    (out / "b.png").write_bytes(b"b")
    r = run(app, e)
    assert r.returncode == 0, r.stderr
    assert (gallery / "a.png").read_bytes() == b"new"
    assert (out / "a.png").read_bytes() == b"old"
    assert (gallery / "b.png").exists()
    assert "outputs/a.png not moved" in r.stderr


def test_non_media_files_stay(env):
    app, root, e, _ = env
    out = app / "outputs"
    out.mkdir()
    (out / "notes.txt").write_text("x")
    assert run(app, e).returncode == 0
    assert (out / "notes.txt").exists()
    assert not (root / "iguana_studio").exists()
