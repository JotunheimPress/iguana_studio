"""Iguana Studio's server: the pytincture page at /iguana/ (`/` redirects there).

One process, one FastAPI app. pytincture builds it; the few plain routes (`/upload`,
`/api/health`, and server.py's `/outputs/{f}` + `/debug/*`) go IN FRONT of pytincture's
own, because pytincture registers a catch-all `/{application}` that would otherwise swallow
one-segment paths. History: PYTINCTURE_PLAN.md (the classic page was deleted in Phase 5).

Plain routes, not BFF, for binary: `POST /upload` stores files into temp/ and hands back
ids the BFF's generate() takes — photos are megabytes, and the BFF is JSON.

`GET /held/{job}/{name}` is how the page fetches a finished output to save it on the user's
computer (services/held.py).

Any device on the LAN, no login: Iguana is a local tool for whoever installs it. There is
still a Host check: without one, any web page the user visits could DNS-rebind its own name
to this machine and drive the GUI from their browser (run jobs, read or delete outputs).
`allowed_hosts` admits loopback plus IGUANA_ALLOWED_HOSTS (comma-separated), which
run-podman.sh fills with this machine's names and LAN addresses; anything else gets 400.
"""
from __future__ import annotations

import logging
import os
import re
import sys
import time
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
APPCODE = BASE_DIR / "appcode"
# BFF modules import `services.*`, `workflows.*` and `client` from the repo root, and must
# share THIS process's modules (the job table) — so the root goes on sys.path first.
sys.path.insert(0, str(BASE_DIR))


from fastapi import File, HTTPException, UploadFile  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pytincture import PytinctureConfig, create_app  # noqa: E402

import server as classic  # noqa: E402  (server-side functions + /outputs and /debug routes)
from services import held, jobs  # noqa: E402

log = logging.getLogger("iguana")
APPLICATION = "iguana"
HOST = os.environ.get("IGUANA_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "7862"))
TEMP_DIR = BASE_DIR / "temp"
UPLOAD_MAX = 40 * 1024 * 1024
UPLOAD_ID = re.compile(r"^up-[0-9a-f]{32}\.(png|jpe?g|webp)$")
UPLOAD_TTL = 3600            # an upload no job consumed is swept after an hour


def upload_path(upload_id: str) -> Path | None:
    """temp/ path for an id from POST /upload, or None. The BFF resolves ids through
    here, so a request can only ever name a file this route wrote."""
    if not UPLOAD_ID.match(upload_id or ""):
        return None
    p = TEMP_DIR / upload_id
    return p if p.is_file() else None


def upload_from_output(name: str) -> str | None:
    """Copy the gallery's <name> into temp/ as an upload id, or None if it isn't a usable image.

    "Send to Refine/Edit/Animate" from the gallery uses this, so a job never reads
    the gallery directly: jobs DELETE their source when they finish, and that must be a copy.
    The name is reduced to a basename and must be an image already in the gallery.
    """
    import shutil

    import userdata

    if not name or name != Path(name).name:
        return None
    src = userdata.gallery_dir() / name
    suffix = src.suffix.lower()
    if suffix not in (".png", ".jpg", ".jpeg", ".webp") or not src.is_file():
        return None
    _sweep_uploads()
    upload_id = f"up-{uuid.uuid4().hex}{suffix}"
    shutil.copyfile(src, TEMP_DIR / upload_id)
    return upload_id


def _sweep_uploads() -> None:
    now = time.time()
    for p in TEMP_DIR.glob("up-*"):
        try:
            if now - p.stat().st_mtime > UPLOAD_TTL:
                p.unlink(missing_ok=True)
        except OSError:
            pass


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def allowed_hosts() -> tuple[str, ...]:
    """Loopback plus IGUANA_ALLOWED_HOSTS. No wildcards: "*" would switch the check off."""
    raw = os.environ.get("IGUANA_ALLOWED_HOSTS", "")
    extra = (h.strip().lower() for h in raw.split(","))
    return tuple(dict.fromkeys((*LOOPBACK_HOSTS, *(h for h in extra if h and "*" not in h))))


CSP = "content-security-policy"


def allow_blobs(policy: str) -> str | None:
    """pytincture's policy, plus `blob:` for images and media: the page shows pictures and
    videos out of the browser's own storage. None if the policy isn't the shape this expects."""
    parts = [p.strip() for p in policy.split(";") if p.strip()]
    at = [i for i, p in enumerate(parts) if p.split()[0] == "img-src"]
    if len(at) != 1 or any(p.split()[0] == "media-src" for p in parts):
        return None
    if "blob:" not in parts[at[0]].split():
        parts[at[0]] += " blob:"
    parts.insert(at[0] + 1, "media-src 'self' blob:")
    return "; ".join(parts)


class BlobPolicy:
    """Applies allow_blobs to every response. pytincture 1.0.0 has no setting for it. Wrapped
    around the app rather than added to it, so it sees the header pytincture sets."""

    def __init__(self, app):
        self.app, self.warned = app, False

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_on(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [self._header(k, v) for k, v in message["headers"]]}
            await send(message)

        await self.app(scope, receive, send_on)

    def _header(self, key: bytes, value: bytes):
        if key.lower() != CSP.encode():
            return key, value
        new = allow_blobs(value.decode("latin-1"))
        if new is None:
            if not self.warned:
                self.warned = True
                log.warning("pytincture's security policy has changed shape: images and videos in "
                            "the browser's storage will not show. See service.allow_blobs.")
            return key, value
        return key, new.encode("latin-1")


def build_app():
    app = create_app(PytinctureConfig(
        modules_path=str(APPCODE),
        default_application=APPLICATION,
        allowed_hosts=allowed_hosts(),
        cookie_namespace="iguana",
        # pytincture caps EVERY request body at 16 MiB, ahead of any route — an 18 MB photo
        # was refused before reaching /upload. The env var MAX_REQUEST_BODY_BYTES does NOT
        # change it (the config's own default wins); this field does. 48 MiB = one UPLOAD_MAX
        # file plus multipart overhead; the page uploads one file per request.
        max_request_body_bytes=48 * 1024 * 1024,
    ))

    # The page's stylesheet.
    app.mount("/istatic", StaticFiles(directory=str(APPCODE / "static")), name="istatic")

    extra = []

    async def health():
        return {"ok": True}

    async def upload(files: list[UploadFile] = File(...)):
        """Store uploads in temp/ and return their ids, in order."""
        _sweep_uploads()
        ids = []
        for f in files:
            suffix = (Path(f.filename or "").suffix or ".png").lower()
            if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
                raise HTTPException(status_code=400, detail=f"{f.filename}: not an image")
            upload_id = f"up-{uuid.uuid4().hex}{suffix}"
            dest = TEMP_DIR / upload_id
            size = 0
            with open(dest, "wb") as out:
                while chunk := await f.read(1 << 20):
                    size += len(chunk)
                    if size > UPLOAD_MAX:
                        out.close()
                        dest.unlink(missing_ok=True)
                        raise HTTPException(status_code=413, detail=f"{f.filename}: over 40 MB")
                    out.write(chunk)
            ids.append(upload_id)
        return {"ids": ids}

    async def held_file(job_id: str, name: str):
        found = held.file(job_id, name)
        if found is None:
            raise HTTPException(status_code=404, detail="Not held here (saved already, or expired)")
        return FileResponse(found[0], media_type=found[1], headers={"Cache-Control": "no-store"})

    extra.append(APIRoute("/held/{job_id}/{name}", held_file, methods=["GET"]))
    extra.append(APIRoute("/api/health", health, methods=["GET"]))
    extra.append(APIRoute("/upload", upload, methods=["POST"]))

    # server.py's routes + ours ahead of pytincture's catch-alls. Only APIRoutes: its own
    # /docs and /openapi.json would clash with pytincture's.
    classic_routes = [r for r in classic.app.routes
                      if isinstance(r, APIRoute) and not r.path.startswith(("/docs", "/openapi"))]
    app.router.routes[0:0] = extra + classic_routes
    return app


app = BlobPolicy(build_app())

# Fill in any missing gallery thumbnails once, in the background (server.warm_thumbs).
import threading  # noqa: E402

threading.Thread(target=classic.warm_thumbs, name="warm-thumbs", daemon=True).start()


if __name__ == "__main__":
    import uvicorn

    TEMP_DIR.mkdir(exist_ok=True)
    held.start_sweeper(on_expired=jobs.forget)
    print(f"\n  Iguana Studio → http://localhost:{PORT}/\n")
    uvicorn.run(app, host=HOST, port=PORT)
