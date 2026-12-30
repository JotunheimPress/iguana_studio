"""Shared by every test: no test touches the real data/held/ or data/queue/ folder."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "appcode"))


@pytest.fixture(autouse=True)
def held_root(monkeypatch, tmp_path):
    from services import held

    monkeypatch.setattr(held, "ROOT", tmp_path / "held")
    return held.ROOT


@pytest.fixture(autouse=True)
def _no_text_model(monkeypatch):
    """No test reaches the machine's own text model."""
    monkeypatch.setenv("IGUANA_TEXT_URL", "")


@pytest.fixture(autouse=True)
def _job_log(tmp_path, monkeypatch):
    """The tests' jobs are not written into the app's own log."""
    from services import joblog

    monkeypatch.setattr(joblog, "PATH", tmp_path / "log" / "jobs.log")


@pytest.fixture(autouse=True)
def _waiting_root(tmp_path, monkeypatch):
    from services import waiting

    monkeypatch.setattr(waiting, "ROOT", tmp_path / "queue")


@pytest.fixture(autouse=True)
def _empty_line():
    from services import jobs

    yield
    with jobs.LINE.lock:
        jobs.LINE.waiting.clear()
        jobs.LINE.last_started.clear()
        jobs.LINE.comfy_down = False
    jobs.JOBS.clear()


@pytest.fixture
def worker():
    """The queue's worker, one thread for all tests. Call it to wait until nothing runs or waits:
    a test that uses this must do so before its stand-ins for ComfyUI go."""
    import threading
    import time

    from services import jobs

    if not any(t.name == "jobs" for t in threading.enumerate()):
        threading.Thread(target=jobs._work, name="jobs", daemon=True).start()

    def idle():
        deadline = time.time() + 10
        while jobs.unfinished():
            assert time.time() < deadline, "the queue did not empty"
            time.sleep(0.01)
    return idle
