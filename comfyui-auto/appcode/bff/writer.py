"""BFF for prompts and styles written by the text model (services/writer.py). Holds nothing:
pytincture re-executes this module on every call."""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend


def _try(work) -> dict:
    from appcode.ui.style_doc import StyleError
    from services.writer import WriterError

    try:
        return {"ok": True, **work()}
    except (WriterError, StyleError) as exc:
        return {"ok": False, "error": str(exc)}


@backend_for_frontend
class Writer:
    def status(self) -> dict:
        from services import writer

        return {"ok": True, **writer.status()}

    def write(self, subject: str, style: dict, extras: list, checkpoint: str) -> dict:
        from services import writer

        return _try(lambda: writer.write(subject, style, extras, checkpoint))

    def make(self, description: str, base: str) -> dict:
        from services import writer

        return _try(lambda: {"style": writer.make(description, base)})

    def adapt(self, style: dict, base: str) -> dict:
        from services import writer

        def work():
            copy, note = writer.adapt(style, base)
            return {"style": copy, "note": note}
        return _try(work)
