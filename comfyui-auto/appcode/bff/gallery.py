"""BFF for the gallery: list and delete outputs, through server.py's own functions (one
definition of what is listable and deletable). Holds nothing between calls."""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend


@backend_for_frontend
class Gallery:
    def items(self) -> dict:
        """[{name, mtime, size, meta}], newest first. `meta`: its settings were saved."""
        import server

        return {"ok": True, "items": server.gallery()}

    def meta(self, name: str) -> dict:
        """What an output was made with (services.meta), for Reuse settings and the viewer."""
        from services import meta

        rec = meta.read(str(name or ""))
        if rec is None:
            return {"ok": False, "error": "no settings were saved with that output"}
        return {"ok": True, "meta": rec}

    def delete(self, name: str) -> dict:
        import server
        from fastapi import HTTPException

        try:
            server.delete_output(str(name or ""))
        except HTTPException as exc:
            if exc.status_code != 404:            # already gone is the outcome we wanted
                return {"ok": False, "error": str(exc.detail)}
        return {"ok": True}
