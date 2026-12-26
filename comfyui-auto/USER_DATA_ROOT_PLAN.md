# User data root: Iguana Studio's gallery moves to `~/jotunheimPress`

Status: approved 2026-12-06

> **Replaced for the page, 2026-12-26:** the gallery is now kept by each browser (`BROWSER_GALLERY_PLAN.md`), which
> replaces D-1 here. The folder below is still where `run.py` saves and where the old gallery is.

The images and videos you generate go to `~/jotunheimPress/iguana_studio/gallery/` instead of
`comfyui-auto/outputs/` inside the repo. They are then where every JotunheimPress app keeps
what you make, they survive `stack frontend remove iguana_studio`, and you can find them
without knowing the repo layout. Existing outputs are moved there once.

Convention: jp-parent `docs/design-user-data-root.md` (jp-parent#47). The stack passes
`JOTUNHEIM_USER_ROOT` to every frontend's start script (ai_ecosystem#67).

## Today

- `server.py:30` and `services/jobs.py:22`: `OUTPUT_DIR = BASE_DIR / "outputs"`;
  `server.py:37` creates it at import. `client.download_outputs` writes there, `server.py`
  serves `/outputs/{f}`, lists the gallery (`:137`), deletes files (`:222`), and keeps
  thumbnails in `outputs/.thumbs/` (`:152`). `run.py:34` (CLI) has its own `OUTPUT_DIR`.
- `run-podman.sh` creates `outputs/` and `data/` in the repo and mounts them at
  `/app/outputs` and `/app/data`.
- `data/saved-prompts.json` is app state and stays.
- On this machine: 6 images in `outputs/` (12 MB).
- Must not change: the `/outputs/{f}` URL, file names, the gallery's behaviour, ComfyUI's own
  output folder.

## Decisions

- **D-1: The gallery folder is `<root>/iguana_studio/gallery/`.** Iguana has no projects, so
  one folder stands in for `<project>`; a later "projects" feature can add siblings. (Claude)
- **D-2: Root resolution, in one function (`userdata.py`):** `JOTUNHEIM_USER_ROOT`, else
  `~/jotunheimPress` outside a container. Inside a container (`/run/.containerenv`) with no
  variable, fall back to `outputs/` beside the code, as today, and log it once: a default
  under the container's `/root` would be lost on the next rebuild. (Claude)
- **D-3: The folder is created on first save, never at start** (the convention). Listing a
  missing gallery shows the empty gallery. (Claude)
- **D-4: Thumbnails move to `data/thumbs/`.** They are a cache, not your files. (Claude)
- **D-5: `run-podman.sh` mounts the root at `/root/jotunheimPress`**
  (`JOTUNHEIM_USER_ROOT=/root/jotunheimPress`, as World Builder does) and creates the root
  only. Without the variable it uses `~/jotunheimPress`. (Claude)
- **D-6: Moving existing outputs happens in `run-podman.sh`, before the container starts:**
  media files in `outputs/` are moved into the gallery. A name already in the gallery is left
  where it is and named in the output, never overwritten. `outputs/.thumbs/` is deleted
  (regenerated). `outputs/` is removed once empty. Cost if wrong: files left in `outputs/`,
  never lost. (Claude)
- **D-7: Released as v1.1.0** so `stack frontend update iguana_studio` installs it. (Claude)

## Open questions

None.

## Steps

### [x] S-1: The app saves, lists, serves and deletes in the gallery folder
- Files: new `userdata.py`; `server.py`, `services/jobs.py`, `run.py`, `service.py:59-75`;
  tests.
- Interfaces: `userdata.gallery_dir() -> Path` (not created); `userdata.ensure_gallery() -> Path`
  (created, for writers). `OUTPUT_DIR` uses go through these.
- Values: D-1 to D-4.
- Check: new `tests/test_userdata.py`: resolution order; container fallback; a listing with no
  folder is empty and creates nothing; a saved file lands in `<root>/iguana_studio/gallery/`;
  thumbnails land in `data/thumbs/`; delete removes from the gallery.
  `pytest -q tests` passes. Dev server with `JOTUNHEIM_USER_ROOT=<tmp>` and `tests/smoke.py`:
  0 console errors.
- Needs: nothing.
- Ticket: #3
- Done 2026-12-06: pytest tests → 231 passed (9 new in test_userdata.py). Dev server on :7872 with a scratch root, in Chromium: the gallery listed 2 images from `<root>/iguana_studio/gallery/`, thumbnails loaded from `data/thumbs/`, the viewer opened, 0 console errors, no failed requests. The full `tests/smoke.py` wasn't run (D-8).

### [x] S-2: `run-podman.sh` mounts the root and moves existing outputs once
- Files: `run-podman.sh`, a test running it with a fake `podman` on `PATH`.
- Values: D-5, D-6.
- Check: with a fake podman and a tmp `JOTUNHEIM_USER_ROOT`: the run arguments carry the mount
  and variable; two files in `outputs/` end in the gallery; a clashing name stays and is named;
  `.thumbs` is gone; a second run moves nothing.
- Needs: S-1.
- Ticket: #4
- Done 2026-12-06: pytest tests → 236 passed (5 new in test_run_podman.py, the real script with a fake podman): mount and variable passed, `~/jotunheimPress` by default, only the root created, media moved and `.thumbs` gone, a second run moves nothing, a clash stays and is named, non-media files stay.

### [x] S-3: The docs say where your images are
- Files: `README.md`, `comfyui-auto/CLAUDE.md`, `docs/wiki/` pages that name `outputs/`.
- Check: `grep -rn 'outputs/' README.md docs comfyui-auto/CLAUDE.md` names only the
  fallback and the URL.
- Needs: S-1, S-2.
- Ticket: #5
- Done 2026-12-06: README, `comfyui-auto/CLAUDE.md` and the wiki (getting-started, gallery, architecture, troubleshooting) name the gallery folder; `grep -rn 'outputs/' README.md docs comfyui-auto/CLAUDE.md` leaves only the `/outputs/{f}` URL, the container fallback and the one-time move. `JOTUNHEIM_USER_ROOT` added to both variable tables.

### [x] S-4: This machine runs it (moves your 6 images: ask first)
- Release v1.1.0, then `stack frontend update iguana_studio` and `stack iguana_studio`.
- Check: the 6 images are in `~/jotunheimPress/iguana_studio/gallery/`, the gallery shows
  them, a new generation lands there, `comfyui-auto/outputs/` is gone.
- Undo: move the files back into `comfyui-auto/outputs/` and install v1.0.1.
- Needs: S-1 to S-3 merged.
- Ticket: #6
- Done 2026-12-06: released v1.1.0; `stack frontend update iguana_studio` (now at a70f8c8) rebuilt the image and `stack restart iguana_studio` started it. The 6 images are in `~/jotunheimPress/iguana_studio/gallery/` with matching SHA-256s, `comfyui-auto/outputs/` is gone, the container mounts the root with `JOTUNHEIM_USER_ROOT` set, and in Chromium the live gallery shows all 6 with thumbnails, 0 console errors. Not checked: a new generation landing there (it would load a model on the GPU beside KoboldCPP); the job path is covered by `test_userdata.py`.

## Likely failures

1. Started outside the stack, by hand, with no variable → `~/jotunheimPress` is used → S-2.
2. Moving across disks (root on another drive) → `mv` copies then deletes; a failure leaves the
   file in `outputs/` → S-2's check covers a clash, not this; accepted.
3. A gallery link to an image from before the move → same file name, same URL → S-1.
4. The dashboard started before ai_ecosystem#67 → no variable; the stack refuses to start
   frontends there → not this repo's.

## Not doing

- Moving `data/saved-prompts.json`: app state.
- Projects or subfolders in the gallery.
- ComfyUI's own output folder.

## Decided while building

- **D-8: S-1's browser check is the gallery part only.** `tests/smoke.py` waits for ComfyUI's
  model list, and ComfyUI wasn't running; starting it changes running services. The change is in
  the gallery and the file routes, which the narrower check covered. Cost if wrong: a mode tab
  broken by something else in this change, which touches no mode code. (Claude)
