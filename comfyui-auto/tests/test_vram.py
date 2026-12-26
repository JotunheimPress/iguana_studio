"""GPU memory figures and the Free memory button (services/vram.py, client, Studio).

    .venv/bin/python -m pytest -q tests
"""
import sys
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "appcode"))

import client  # noqa: E402
from services import vram  # noqa: E402

G = 1024 ** 3


@pytest.fixture(autouse=True)
def drm(tmp_path, monkeypatch):
    """No driver figures unless a test writes some: never this machine's own card."""
    monkeypatch.setattr(vram, "DRM", tmp_path)

    def card(n, **pools):
        d = tmp_path / f"card{n}" / "device"
        d.mkdir(parents=True)
        for pool, (total, used) in pools.items():
            (d / f"mem_info_{pool}_total").write_text(f"{total}\n")
            (d / f"mem_info_{pool}_used").write_text(f"{used}\n")
    return card


def stats(total, free, torch_total, torch_free):
    return {"system": {}, "devices": [{"name": "cuda:0", "type": "cuda", "vram_total": total,
            "vram_free": free, "torch_vram_total": torch_total, "torch_vram_free": torch_free}]}


def test_read_gives_the_card_as_a_whole():
    assert vram.read(stats(12 * G, 2 * G, 6 * G, 0)) == {"total": 12 * G, "free": 2 * G, "used": 10 * G}


@pytest.mark.parametrize("bad", [None, {}, {"devices": []}, {"devices": [{"vram_total": 1}]},
                                 {"devices": [{"vram_total": "x", "vram_free": 0}]},
                                 stats(0, 0, 0, 0), "nope"])
def test_read_gives_nothing_without_usable_figures(bad):
    assert vram.read(bad) is None


def test_read_never_goes_negative_or_past_the_card():
    assert vram.read(stats(12 * G, 13 * G, 0, 0)) == {"total": 12 * G, "free": 12 * G, "used": 0}
    assert vram.read(stats(12 * G, -5 * G, 0, 0)) == {"total": 12 * G, "free": 0, "used": 12 * G}


def test_an_amd_card_counts_every_program(drm):
    """The Halo: ComfyUI sees only itself; the driver sees the text model too."""
    drm(0, vram=(G // 2, G // 2), gtt=(94 * G, 22 * G))
    assert vram.read(stats(94 * G, 93 * G, 0, 0)) == {"total": 94 * G, "free": 72 * G, "used": 22 * G}


def test_a_discrete_amd_card_is_matched_by_its_own_memory(drm):
    drm(0, vram=(16 * G, 9 * G), vis_vram=(16 * G, 1 * G), gtt=(32 * G, 1 * G))
    assert vram.read(stats(16 * G, 15 * G, 0, 0))["free"] == 7 * G


def test_the_driver_is_ignored_when_the_card_is_not_clear(drm):
    drm(0, vram=(16 * G, 9 * G))
    assert vram.read(stats(12 * G, 2 * G, 0, 0))["free"] == 2 * G      # another card
    drm(1, vram=(16 * G, 1 * G))
    assert vram.read(stats(16 * G, 15 * G, 0, 0))["free"] == 15 * G    # twins


def test_unreadable_driver_figures_are_ignored(drm, tmp_path):
    drm(0, gtt=(94 * G, 22 * G))
    (tmp_path / "card0/device/mem_info_gtt_used").write_text("?")
    assert vram.read(stats(94 * G, 93 * G, 0, 0))["free"] == 93 * G


# --- client + BFF ---------------------------------------------------------------------
class Resp:
    def __init__(self, data, ok=True):
        self._data, self.ok = data, ok

    def json(self):
        if isinstance(self._data, Exception):
            raise self._data
        return self._data

    def raise_for_status(self):
        if not self.ok:
            raise requests.exceptions.HTTPError("500")


def test_system_stats_is_none_when_comfyui_is_down_slow_or_odd(monkeypatch):
    for exc in (requests.exceptions.ConnectionError(), requests.exceptions.ReadTimeout()):
        def boom(*a, _e=exc, **k):
            raise _e
        monkeypatch.setattr(client.requests, "get", boom)
        assert client.system_stats() is None
    for resp in (Resp(ValueError("not json")), Resp([1, 2]), Resp({"x": 1}, ok=False)):
        monkeypatch.setattr(client.requests, "get", lambda *a, _r=resp, **k: _r)
        assert client.system_stats() is None


def test_a_slow_comfyui_is_still_running(monkeypatch):
    def slow(*a, **k):
        raise requests.exceptions.ReadTimeout()
    monkeypatch.setattr(client.requests, "get", slow)
    assert client.is_running() is True
    from bff.studio import Studio
    assert Studio().comfy_status() == {"ok": True, "running": True, "vram": None, "slow": True}


def test_comfy_status_carries_the_figures(monkeypatch):
    monkeypatch.setattr(client, "system_stats", lambda: stats(12 * G, 2 * G, 6 * G, 0))
    from bff.studio import Studio
    r = Studio().comfy_status()
    assert r["running"] is True and r["slow"] is False and r["vram"]["free"] == 2 * G


def test_free_memory_is_refused_while_comfyui_works(monkeypatch):
    called = []
    monkeypatch.setattr(client, "queue_busy", lambda: True)
    monkeypatch.setattr(client, "free_memory", lambda: called.append(1))
    from bff.studio import Studio
    assert Studio().free_memory() == {"ok": False, "error": vram.BUSY}
    assert called == []


def test_free_memory_frees_and_reports(monkeypatch):
    called = []
    monkeypatch.setattr(client, "queue_busy", lambda: False)
    monkeypatch.setattr(client, "free_memory", lambda: called.append(1))
    monkeypatch.setattr(client, "system_stats", lambda: stats(12 * G, 11 * G, 0, 0))
    monkeypatch.setattr("time.sleep", lambda s: None)
    from bff.studio import Studio
    r = Studio().free_memory()
    assert called == [1] and r["ok"] and r["vram"]["free"] == 11 * G


def test_free_memory_reports_a_comfyui_that_cannot_be_reached(monkeypatch):
    def down():
        raise requests.exceptions.ConnectionError("refused")
    monkeypatch.setattr(client, "queue_busy", down)
    from bff.studio import Studio
    r = Studio().free_memory()
    assert r["ok"] is False and r["error"].startswith("ComfyUI did not free its memory")


def test_queue_busy(monkeypatch):
    for q, want in (({"queue_running": [], "queue_pending": []}, False),
                    ({"queue_running": [[1]], "queue_pending": []}, True),
                    ({"queue_running": [], "queue_pending": [[2]]}, True)):
        monkeypatch.setattr(client.requests, "get", lambda *a, _q=q, **k: Resp(_q))
        assert client.queue_busy() is want


def test_free_memory_waits_for_the_figures_to_settle(monkeypatch):
    readings = iter([stats(12 * G, 3 * G, 0, 0), stats(12 * G, 7 * G, 0, 0),
                     stats(12 * G, 11 * G, 0, 0), stats(12 * G, 11 * G, 0, 0)])
    monkeypatch.setattr(client, "queue_busy", lambda: False)
    monkeypatch.setattr(client, "free_memory", lambda: None)
    monkeypatch.setattr(client, "system_stats", lambda: next(readings))
    monkeypatch.setattr("time.sleep", lambda s: None)
    from bff.studio import Studio
    assert Studio().free_memory()["vram"]["free"] == 11 * G
