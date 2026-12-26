"""BFF for what the server kept before browsers did: the old gallery's list and saved prompts, for
a browser to copy. Read only; the files themselves are at GET /outputs/{name}."""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend


@backend_for_frontend
class Legacy:
    def list(self) -> dict:
        """{items: [{name, size, created, meta}], prompts: [{name, fields, saved}]}, oldest first."""
        import server
        from services import meta

        items = []
        for f in reversed(server.gallery()):
            rec = meta.read(f["name"]) if f["meta"] else None
            items.append({"name": f["name"], "size": f["size"], "meta": rec,
                          "created": (rec or {}).get("created") or f["mtime"]})
        return {"ok": True, "items": items, "prompts": server.list_prompts()["prompts"]}
