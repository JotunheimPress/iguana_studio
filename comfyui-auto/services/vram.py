"""GPU memory: the card's figures, from ComfyUI's /system_stats (first device).

On an AMD card ComfyUI counts only its own process: on the Halo it said 93.8 GB free while
a text model held 21 GB more (measured 2026-12-26). The kernel's amdgpu driver has the
card's real use in /sys, readable in this app's container, so that is used when it is
clearly the same card. On NVIDIA, ComfyUI's figures already count every program.

ComfyUI cannot say how much of the card is its own: after an SDXL job its torch figures
read 10 MB while its process held 6.9 GB (measured 2026-12-23). That is why there is no
"will it fit" warning (VRAM_CHECK_PLAN.md).
"""
from __future__ import annotations

from pathlib import Path

BUSY = "ComfyUI is working on a job. Try again when it has finished."
DRM = Path("/sys/class/drm")


def driver_used(total: int) -> int | None:
    """Bytes in use by every program in the one amdgpu memory pool that is exactly `total`
    big, or None. A card has its own memory (`vram`) and system memory it may use (`gtt`);
    on an APU like the Halo's, ComfyUI works in `gtt`. No match, or two (twin cards), means
    it is not clear which card ComfyUI is on."""
    found = []
    for f in DRM.glob("card*/device/mem_info_*_total"):
        if f.name not in ("mem_info_vram_total", "mem_info_gtt_total"):
            continue                              # vis_vram is a part of vram, not a pool
        try:
            if int(f.read_text()) == total:
                found.append(int(f.with_name(f.name.replace("_total", "_used")).read_text()))
        except (OSError, ValueError):
            continue
    return found[0] if len(found) == 1 else None


def read(stats) -> dict | None:
    """{"total", "free", "used"} in bytes for the card, or None when ComfyUI gives no figures."""
    try:
        dev = stats["devices"][0]
        total, free = int(dev["vram_total"]), int(dev["vram_free"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if total <= 0:
        return None
    used = driver_used(total)
    if used is not None:
        free = total - used
    free = min(max(free, 0), total)
    return {"total": total, "free": free, "used": total - free}
