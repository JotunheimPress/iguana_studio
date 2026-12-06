"""Where the user's generated images and videos live: ``<root>/iguana_studio/gallery/``.

The JotunheimPress user data root (jp-parent ``docs/design-user-data-root.md``): every app
keeps what the user makes under one folder, ``~/jotunheimPress/<repo>/``. Resolved on every
call, never cached, and never created here at start: ``ensure_gallery()`` makes the folder
when the first file is saved. Nothing in this module deletes anything.

Order: ``JOTUNHEIM_USER_ROOT`` (the stack and ``run-podman.sh`` set it), else
``~/jotunheimPress`` on a host. In a container with neither, the default would sit inside the
container and vanish on the next rebuild, so the gallery stays in ``outputs/`` beside the code,
as before (said once in the log).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

APP = "iguana_studio"
GALLERY = "gallery"
BASE_DIR = Path(__file__).resolve().parent
FALLBACK = BASE_DIR / "outputs"

log = logging.getLogger(__name__)
_warned = False


def _in_container() -> bool:
    return Path("/run/.containerenv").exists() or Path("/.dockerenv").exists()


def root() -> Path | None:
    """The user data root, or None when there is none to use (a container without one)."""
    v = os.environ.get("JOTUNHEIM_USER_ROOT", "").strip()
    if v:
        return Path(v).expanduser()
    if _in_container():
        global _warned
        if not _warned:
            _warned = True
            log.warning("JOTUNHEIM_USER_ROOT is not set in this container: "
                        "the gallery stays in %s", FALLBACK)
        return None
    return Path.home() / "jotunheimPress"


def gallery_dir() -> Path:
    """The gallery folder. Not created: a missing one is an empty gallery."""
    r = root()
    return r / APP / GALLERY if r is not None else FALLBACK


def ensure_gallery() -> Path:
    """The gallery folder, created (with its parents) for a file about to be saved."""
    d = gallery_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d
