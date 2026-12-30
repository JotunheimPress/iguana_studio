# Architecture

[Wiki home](README.md) · Developer guide

The full notes, with the reasons and measurements behind each choice, are in
[`comfyui-auto/CLAUDE.md`](../../comfyui-auto/CLAUDE.md). This page is the map.

## The pieces

| Piece | Where | Reached at |
|---|---|---|
| Iguana Studio | Podman container `iguana` on network `ai-net` | `http://localhost:7862` |
| ComfyUI | its own container on `ai-net` (AI Ecosystem's) | `comfyui:8188`, by name on `ai-net` |
| the gallery | the user's computer: a folder, or IndexedDB | `window.iguanaStore` in the page |
| the old gallery | bind mount of the user data root (`~/jotunheimPress`) | `/root/jotunheimPress`, `JOTUNHEIM_USER_ROOT`; files in `iguana_studio/gallery/`, read only |
| ComfyUI's `output/iguana/` | bind mount | `/comfy-videos`, `IGUANA_COMFY_VIDEOS` |
| `data/` | bind mount of `comfyui-auto/data/` | `/app/data` |

`comfyui:8188` resolves only on `ai-net`, so joining that network is required.
[`run-podman.sh`](../../comfyui-auto/run-podman.sh) builds the image (amd64, `python:3.13-slim`
plus the wapyt wheel) and starts it there. [`frontend.json`](../../frontend.json) at the repo
root is what makes AI Ecosystem list it as a frontend.

## The code

```
comfyui-auto/
├── service.py      # the server: the pytincture app, plus plain routes in front of it
├── server.py       # what the BFFs call: models; the old gallery and prompts, read only
├── services/
│   ├── jobs.py     # the job table, one thread per job, parameters, progress and ETA
│   ├── models.py   # recommended steps, CFG and size per model
│   ├── held.py     # finished outputs, until their browser has them
│   ├── leftovers.py # deletes ComfyUI's copy of a video
│   ├── meta.py     # each output's settings record
│   └── vram.py     # the card's GPU memory, from ComfyUI and the AMD driver
├── appcode/        # the page (pytincture's modules_path)
│   ├── iguana.py   #   the page: generate, upload, and the wiring
│   ├── ui/         #   shell (menu, screens, windows), prompt, modifiers, sidebar, styles, LoRAs, panels, jobs, gallery, viewer,
│   │               #   store (the gallery's storage), place (the folder), transfer (export, import)
│   ├── bff/        #   studio.py (models, jobs, the progress stream), legacy.py (the old gallery),
│   │               #   writer.py (prompts and styles from the text model)
│   └── static/     #   studio.css, samples/; store.js, store-folder.js, zip.js: storage and export
├── client.py       # ComfyUI's API: queue, websocket progress, /history, downloads
├── workflows/      # one builder per mode and model family (see Workflow graphs)
├── run.py          # the CLI
└── tests/
```

## Python in the browser

The page is **Python running in the browser** (Pyodide), served by
[pytincture](https://pypi.org/project/pytincture/) with the
[wapyt](https://github.com/WAwesome-AI/wa_pytincture_widgetset) widget set. There is no
JavaScript build step: `appcode/` is a set of Python modules that pytincture ships to the
browser, plus one stylesheet and three plain JavaScript files for storage, which run outside Pyodide so
that files never pass through Python.

- **Everything request/response is a BFF call** ("backend for frontend"): Python classes under
  `appcode/bff/` whose methods the page calls as if they were local. `Studio` (models, LoRAs,
  ComfyUI's status, `generate`, `job`, `cancel`, `collected`, and `watch`, the progress stream) and
  `Legacy` (`list`: what the old server gallery has), and `Writer` (`status`, and `write`, `make` and `adapt`, streams that
  end with the text model's prompt or style). `/iguana/bff-docs` lists them.
- **Binary stays plain HTTP**, as routes `service.py` registers in front of pytincture's own:

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Redirects to `/iguana/`, the page |
| GET | `/api/health` | `{"ok": true}`, for the container healthcheck and `stack status` |
| POST | `/upload` | Source images, one per request, images only, up to 40 MB → ids |
| GET | `/held/{job}/{file}` | A finished output, until its browser has saved it |
| GET | `/outputs/{file}` | One file of the old gallery |
| GET | `/debug/nodes` | Every node class ComfyUI knows |
| POST | `/debug/workflow` | Build a graph and return it without queueing it |

- **BFF modules are re-executed on every call**, so they hold no state. The job table and
  caches live in `services/`.

## A job, end to end

1. The page sends `Studio.generate(task, fields, upload_ids, ui, browser)`. `jobs.params_for` checks and
   converts the fields; a bad value fails the request, not a queued job.
2. `jobs.start` writes the job and its source images to `data/queue/<job id>/` and puts it in line. One worker
   thread takes jobs from it one at a time, so ComfyUI never has two of ours. People take turns
   (`services/waiting.py` `order()`): next is whoever has gone longest since a job of theirs started. A person is the
   name a sign-in proxy sends, or else the browser, by a random id it keeps (`iguana.browser`).
3. The worker builds the graph (`workflows/`), opens ComfyUI's websocket, then queues the graph
   with the same client id. Opening the socket first means no early progress message is missed.
4. ComfyUI's `progress` messages give the step; `jobs.view()` adds the phase (from the running
   node's class) and an ETA measured from the steps so far.
5. The page follows all its browser's jobs over one `Studio.watch()`, a stream that sends changes and a heartbeat.
   It ends itself after `IGUANA_STREAM_BUDGET` seconds and the page reconnects, which is how a
   30-minute video gets past pytincture's 300 s stream limit. The job ids are in `localStorage`
   (`iguana.jobs`), so a reload, or another tab, picks them up.
6. When it finishes, `client.py` downloads the outputs into `data/held/<job id>/`, and the job's
   folder in `data/queue/` is deleted. ComfyUI's own copies are in its temp folder (`workflows/scratch.py`); a video's is
   deleted (`services/leftovers.py`).
7. The page fetches each file from `/held/`, saves it with its settings record (`services/meta.py`: what the
   server ran with, the seed it picked, the page's own control values), and only then calls
   `Studio.collected()`, which deletes the held copy. Anything not collected is deleted after 24 hours.

If the websocket can't be had, or drops, the job falls back to polling ComfyUI's `/history`.
It is never queued twice. While ComfyUI is down the line waits. After a restart of Iguana the waiting jobs and
held outputs are still there; the job that was running is stopped in ComfyUI and ends with an error, not run again,
in case it was what brought the machine down.

`Studio.cancel(job_id)` stops a job. One still in line just leaves it. For the running one, `client.cancel` removes it from ComfyUI's queue and
interrupts it, naming its prompt id in both calls so no other app's job is touched. The
worker stops waiting, downloads nothing, and the job ends with the status `cancelled`.

## Security

- **No login.** The container listens on all interfaces; anyone on the LAN can use it. A held output can only be
  fetched with its job id, a random UUID that only the page that started the job knows. The old gallery is
  open to anyone who can open the page.
- **Allowed hosts.** It answers only to loopback and the names in `IGUANA_ALLOWED_HOSTS` (set by
  `run-podman.sh` to the machine's names and addresses); anything else gets 400. That blocks DNS
  rebinding, where another web page points its own name at this machine to drive the app from
  your browser.
- **File names.** `/outputs/` strips any directory part and serves only media suffixes.
  Uploads are named by the server (`up-<hex>.<ext>`); BFF calls accept only ids of that shape.
- **Content policy.** `service.py` adds `blob:` to pytincture's policy for images and media only.
- **No markup injection.** The gallery's menus are built from escaped `data-` attributes read by
  delegated listeners, never inline handlers.
