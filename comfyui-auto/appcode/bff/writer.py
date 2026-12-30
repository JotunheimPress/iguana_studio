"""BFF for prompts and styles written by the text model (services/writer.py). Holds nothing:
pytincture re-executes this module on every call.

Writing can take minutes when the graphics card is busy, and pytincture ends an ordinary call after
30 seconds. So these are streams: {"type": "wait"} every HEARTBEAT seconds, then one
{"type": "done", "ok", …}.
"""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend, bff_stream

HEARTBEAT = 5.0


async def _stream(work):
    import asyncio

    from appcode.ui.style_doc import StyleError
    from services.writer import WriterError

    task = asyncio.ensure_future(asyncio.to_thread(work))
    while not (await asyncio.wait({task}, timeout=HEARTBEAT))[0]:
        yield {"type": "wait"}
    try:
        yield {"type": "done", "ok": True, **task.result()}
    except (WriterError, StyleError) as exc:
        yield {"type": "done", "ok": False, "error": str(exc)}


@backend_for_frontend
class Writer:
    def status(self) -> dict:
        from services import writer

        return {"ok": True, **writer.status()}

    @bff_stream()
    async def write(self, subject: str, style: dict, extras: list, checkpoint: str):
        from services import writer

        async for m in _stream(lambda: writer.write(subject, style, extras, checkpoint)):
            yield m

    @bff_stream()
    async def make(self, description: str, base: str):
        from services import writer

        async for m in _stream(lambda: {"style": writer.make(description, base)}):
            yield m

    @bff_stream()
    async def adapt(self, style: dict, base: str):
        from services import writer

        def work():
            copy, note = writer.adapt(style, base)
            return {"style": copy, "note": note}
        async for m in _stream(work):
            yield m
