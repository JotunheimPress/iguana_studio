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
def _job_log(tmp_path, monkeypatch):
    """The tests' jobs are not written into the app's own log."""
    from services import joblog

    monkeypatch.setattr(joblog, "PATH", tmp_path / "log" / "jobs.log")


@pytest.fixture(autouse=True)
def _waiting_root(tmp_path, monkeypatch):
    from services import waiting

    monkeypatch.setattr(waiting, "ROOT", tmp_path / "queue")
