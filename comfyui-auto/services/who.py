"""Who sent a request, as far as Iguana can tell.

Iguana has no login of its own. Behind a proxy that signs people in (Authelia and others), the
proxy adds their name as `Remote-User`; a request straight from the local network has none. It is a
note for the job log (services/joblog.py) and nothing may be decided by it: anyone who can reach
the port directly can send the header too. The one exception is `person()`, which says who takes
turns in the job queue: a false name there gains a place in line, never someone's jobs or pictures.
"""
from __future__ import annotations

import re
from contextvars import ContextVar

HEADER = b"remote-user"
_NAME = re.compile(r"[\w.@+-]{1,64}")
_who: ContextVar[str] = ContextVar("iguana_who", default="")


def name() -> str:
    """The name on the request being answered, or ""."""
    return _who.get()


def person(browser: str) -> str:
    """Who takes turns: the signed-in name, in whichever browser, or else the browser."""
    return f"name:{name()}" if name() else f"browser:{browser}"


class Caller:
    """Keeps the request's name for whatever runs inside it, threads included."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        sent = next((v.decode("latin-1").strip() for k, v in scope["headers"] if k.lower() == HEADER), "")
        token = _who.set(sent if _NAME.fullmatch(sent) else "")
        try:
            await self.app(scope, receive, send)
        finally:
            _who.reset(token)
