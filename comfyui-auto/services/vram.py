"""GPU memory: the card's figures as ComfyUI reports them (/system_stats, first device).

Only the card as a whole. ComfyUI cannot say how much of it is its own: after an SDXL job
its torch figures read 10 MB while its process held 6.9 GB (measured 2026-12-23), and this
app's container sees no other source. That is why there is no "will it fit" warning
(VRAM_CHECK_PLAN.md).
"""
from __future__ import annotations

BUSY = "ComfyUI is working on a job. Try again when it has finished."


def read(stats) -> dict | None:
    """{"total", "free", "used"} in bytes for the whole card, every program included, or
    None when ComfyUI gives no figures."""
    try:
        dev = stats["devices"][0]
        total, free = int(dev["vram_total"]), int(dev["vram_free"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if total <= 0:
        return None
    free = min(max(free, 0), total)
    return {"total": total, "free": free, "used": total - free}
