"""Shared by every test: no test touches the real data/held/ folder."""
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
