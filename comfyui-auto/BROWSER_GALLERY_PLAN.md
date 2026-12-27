# Your work lives on your computer: gallery, settings and saved prompts

Status: approved 2026-12-26 (changed the same day after the first check in S-0, see D-18)

What you make in Iguana Studio is kept where your browser runs, not on the server. In Chrome and
Edge on a computer (Linux or Windows) that is a real folder, `Pictures/Iguana Studio`. In other browsers,
and on tablets and phones, it is the browser's own storage. The server makes the images and holds each
one only until the browser has saved it. Which models and LoRAs exist stays the stack's business. For
everyone who installs Iguana Studio; it replaces the server gallery (user, 2026-12-26).

## Today

- **Gallery:** `services/jobs.py` `_run` downloads outputs into `userdata.ensure_gallery()`
  (`~/jotunheimPress/iguana_studio/gallery/`). `server.py` lists, serves (`/outputs/{f}`),
  thumbnails (`/thumbs/{f}`, cached in `data/thumbs/`) and deletes them; `bff/gallery.py` wraps that.
- **Settings of an output:** `services/meta.py`, in the gallery's `.meta/`.
- **Saved prompts:** `data/saved-prompts.json` through `server.py` and `bff/prompts.py`.
- **Already in the browser:** fields, mode and LoRA stack (`localStorage` `studio_v1`), and the running
  job's id (`sessionStorage` `iguana.job`, `ui/jobs.py:19`), which is lost with its tab.
- **The page's security policy** (pytincture, built into 1.0.0) allows images from `'self' data:
  https:` and no `blob:`, and has no setting for it. Images and videos in browser storage need `blob:`.
- **ComfyUI keeps its own copies:** outputs in its `output/`, source photos in its `input/`. It has no
  route to delete a file. Both folders are shared with the other apps.
- **Must not change:** the five modes, `studio_v1`, Reuse settings, cancel, the viewer's keys, the
  command line (`run.py` has no browser, so it still saves to the gallery folder), and existing
  files in the gallery folder: nothing here deletes or moves them.

## Decisions

- **D-1: Browser storage replaces the server gallery and prompts; it is not a setting.** (user)
- **D-2: A finished output is held on the server until its browser confirms it is stored, 24 hours at
  most.** (user)
- **D-3: The old gallery is offered for import; its files stay where they are.** The page offers each
  browser a copy of the files in the gallery folder, and any saved prompts on the server. (user)
- **D-4: Each computer or browser stands alone; no accounts and no syncing.** For browser storage, the home address and an
  `https://` address are different origins, so they have separate galleries even in one browser.
  The page says so where it matters (S-6). Cost if wrong: syncing would be a new design. (user, told of
  it before choosing)
- **D-5: Two places to save, one interface.** The page talks to `ui/store.py`; behind it, hand-written JavaScript
  (no library, no build step) saves either to a folder or to IndexedDB. IndexedDB holds files of any size
  and works over plain HTTP. (Claude)
- **D-12: The folder is `Iguana Studio` in the user's Pictures folder, in browsers that can do it.** (user)
  That is `showDirectoryPicker`: Chrome and Edge on a computer, on `https://` or `localhost`. Not Firefox or
  Safari, and not the plain-HTTP home address. A page can't create it unasked: the user clicks once, picks
  Pictures and allows it; then the page makes the folder. (user, told of the limits before choosing)
- **D-13: Without a folder, browser storage is used, and nothing waits for the choice.** A folder can be
  chosen later, and then everything in browser storage is moved into it. (user)
- **D-14: The folder is the truth.** The gallery shows the images and videos that are in it, whoever put
  them there. A file deleted or moved outside the app leaves the gallery; Delete in the gallery deletes the
  file, after the confirm. Files that aren't images or videos are never touched. (user, told of it)
- **D-15: A folder that needs its permission again is not replaced by browser storage.** The page asks to
  reconnect, and finished outputs wait on the server (24 h). Otherwise a gallery would split in two
  without the user noticing. Cost if wrong: one more click. (Claude)
- **D-6: Export and import are for browser storage, in the first release.** The browser may clear its storage:
  the user can by hand, and Safari may after a week without use. An export is a `.zip` with the media as
  ordinary files. A folder gallery is already files, so it only needs Import. (Claude, told to the user)
- **D-7: Outputs get their own names,** `<task>-<yyyymmdd-hhmmss>-<4 hex>.<ext>` (server time).
  ComfyUI's counters restart when its folder is emptied, which would overwrite an older image. (Claude)
- **D-8: The job id is the key to a held output.** It is a random UUID only the starting page is given,
  and no route lists held jobs. (Claude)
- **D-9: `blob:` is added to the policy by a small middleware in `service.py`,** for images and media only.
  If a pytincture update changes the policy so the rewrite no longer fits, a test fails, and the
  server logs it at start. Cost if wrong: pictures don't show until it is fixed. (Claude)
- **D-10: ComfyUI's copies of images and source photos go to its temp folder,** which it empties
  whenever it starts or stops: `PreviewImage` instead of `SaveImage`, and uploads with `type=temp`.
  They are not gone at once, and files already in `input/` and `output/` are left alone: other
  apps' files are among them. (Claude)
- **D-16: Videos are saved under `ComfyUI/output/iguana/`, and each is deleted once it is downloaded.**
  `SaveVideo` can only write to `output/`. `run-podman.sh` mounts only that subfolder; where it isn't on the
  same machine, the copy stays and the docs say so. (user)
- **D-17: `feature/vram-check` merges first,** and this branch takes it in. (user)
- **D-11: Held outputs are on disk (`data/held/`), not in memory,** so a restart of Iguana Studio
  loses no finished work. A job running during a restart is still lost, as today (IG-001). (Claude)

- **D-18: A refused folder is explained, and browser storage carries on.** A Flatpak browser without access to
  Pictures is handed a hidden path in `/run`, which Chromium refuses as "system files" (Brave on Bazzite,
  2026-12-26). The browser shows its own message and the page only learns that no folder was chosen, the
  same as a cancel. So the page can't name the cause; on Linux it shows the likely fix. Cost if wrong: a
  hint that someone who only cancelled didn't need. (Claude, approved by the user)

## Open questions

None. Q-1 became D-16 and Q-2 became D-17 (user, 2026-12-26).

## Steps

### [x] S-0: The folder works on a real Linux and a real Windows computer
- Files: `tests/folder-check.html` (new, one self-contained page).
- Does: picks Pictures, makes `Iguana Studio`, writes, lists, reads back and deletes a small test image, saves the
  folder's handle, and after a reload says whether the browser asks again. It deletes only its own file.
- Check, by the user: every line green in Chrome or Edge on Linux and on Windows, and "Allow on every visit" is
  remembered. If picking Pictures is refused, stop: D-12 has to change.
- Needs: nothing
- Ticket: #30
- Done 2026-12-26 on Linux (Brave, the real Pictures folder, over HTTPS): every line green, not asked again.
  **Windows was not tested**, by the user's decision (D-34).
- Linux done 2026-12-26, by the user: Brave 1.101 (Flatpak) on Bazzite, over HTTPS. Pictures was refused until
  `flatpak override --user --filesystem=xdg-pictures com.brave.Browser`; then every line passed and the browser
  did not ask again. Windows waits until before release (user); S-3 goes ahead without it.

### [x] S-1: The page may show pictures and videos from browser storage
- Files: `service.py`, `tests/test_csp.py` (new).
- Values: `img-src` gains `blob:`; `media-src 'self' blob:` is added; nothing else in the policy changes.
- Check: unit tests: the header of `/iguana/` has both and is otherwise pytincture's own; a policy
  without the expected `img-src` is passed through unchanged, with a warning logged.
- Needs: nothing
- Ticket: #31
- Done 2026-12-26: pytest tests → 299 passed (test_csp.py); a real server sends both on `/iguana/`.

### [x] S-2: A finished job is held for its browser, then deleted
- Files: `services/held.py` (new), `services/jobs.py`, `bff/studio.py`, `service.py`, `client.py`, tests.
- Interfaces:
  - `data/held/<job_id>/`: the files, and `job.json` `{v: 1, finished, files: [{name, type, size}], meta}`,
    written last, so a folder without it is incomplete.
  - `GET /held/{job_id}/{name}`: the file, `Cache-Control: no-store`. 404 for anything not in `job.json`.
  - `Studio.collected(job_id) -> {"ok"}`: deletes the folder; ok if it is already gone.
  - `jobs.view()` of a job that is not in memory but is held returns `done` with its `files` and `meta`.
  - `client.download_outputs(..., rename=None)`: the CLI passes nothing and keeps ComfyUI's names.
- Values: 24 h from `finished`, checked at start and every 15 minutes. Incomplete folders go at start.
- Check: unit tests: held, fetched, confirmed, gone; a wrong name, a wrong id and `../` give 404; expiry
  with a set clock; a new process still serves a held job; two outputs in the same second get different names.
- Needs: nothing
- Ticket: #32
- Done 2026-12-26: pytest tests → 299 passed (test_held.py). A real server started on prepared folders kept and
  served the finished job, and deleted the unfinished and the expired one.

### [x] S-3: The store, in the browser or in a folder
- Files: `appcode/static/store.js` (interface, IndexedDB), `appcode/static/store-folder.js`, `appcode/ui/store.py` (all new),
  `tests/browser.py` (new: Playwright against a server with a stub in place of ComfyUI).
- Interfaces: `window.iguanaStore`: `items()`, `add(item, blob)`, `blob(name)`, `thumbUrl(name)`, `remove(name)`,
  `prompts()`, `savePrompt(p)`, `removePrompt(name)`, `usage()`, `onChange(fn)`; `state()` → `browser`,
  `folder` or `reconnect`; `canFolder()`, `chooseFolder()`, `reconnect()`, `moveToFolder(progress)`.
  - IndexedDB `iguana_studio`, version 1: `items` (key `name`: `{name, type, size, created, job_id, meta}`), `blobs`,
    `thumbs` (key `name`), `prompts` (key `name`: `{name, fields, saved}`), `config` (the folder's handle).
  - Folder: `Iguana Studio/<name>`, and `Iguana Studio/iguana-data/` with `settings/<name>.json` (the item's record)
    and `prompts.json`. Thumbnails stay in IndexedDB: they can be made again.
- Values: the picker is asked for read and write, starting at Pictures. If the picked folder is itself called
  `Iguana Studio` it is used; otherwise that folder is made inside it. IndexedDB writes item, file and
  thumbnail in one transaction. The folder writes the file first and its record second, and never overwrites
  a file: a taken name gets `-2`. Thumbnail: JPEG, 280 px on the short side, quality 0.8; if one can't be made
  the item is still saved. Other tabs hear of a change (`BroadcastChannel` `iguana_store`); a folder is also
  read again when the page regains focus. `moveToFolder` deletes from the browser only what it has read back
  from the folder with the same size.
- Check: `tests/browser.py`, the same tests for both places: add, list newest first, read back byte for byte,
  delete, survive a reload, a second tab sees a new item, a failed write leaves no item. For the folder: a
  file added or removed behind the page's back; other files untouched; a move cut off halfway loses
  nothing. The tests hand the page a private browser folder instead of the picker.
- Needs: S-0, S-1
- Ticket: #33
- Done 2026-12-26: tests/browser.py → 30 checks pass, three runs in a row; pytest tests → 299 passed. Listing
  1,000 items: 10 ms in the browser, 170 ms then 55 ms in a folder. `ui/store.py` is first exercised in S-4.

### [x] S-4: Results and the gallery come from the store
- Files: `iguana.py`, `ui/jobs.py`, `ui/gallery.py`, `ui/viewer.py`, `ui/panels.py`; `bff/gallery.py`,
  `server.py` and `services/meta.py` lose what is no longer called; `tests/smoke.py`, `test_meta.py`,
  `test_userdata.py`.
- Interfaces: `localStorage` `iguana.jobs` = `[{id, started}]` replaces `sessionStorage` `iguana.job`. An
  id leaves the list when its outputs are stored and confirmed, or the job failed, was cancelled or
  is unknown. At start the page collects every finished job on the list and follows a running one.
- Values: the server is told `collected` only after the store's transaction completes. Refine, Edit and
  Animate from the gallery upload the stored file through `/upload`, as a picked file does;
  `Studio.from_output` and `service.upload_from_output` go. Storage full or refused: "This browser is
  out of space, so <name> was not saved to the gallery. Download it now, or delete some items and
  reload: the server keeps it for 24 hours." with a Download button.
  Gallery header: `Pictures/Iguana Studio` or `This browser`, with "Choose a folder…" where it is possible.
  First visit: "Save your images to a folder on this computer? Pick your Pictures folder and Iguana Studio
  makes its own folder in it." with Choose folder, Not now. Reconnect: "Iguana Studio needs permission to
  use its folder again." with Reconnect. A folder that is gone: the same place offers Choose folder.
  No folder chosen (D-18): "No folder was chosen, so your images stay in this browser." with Try again. On
  Linux also: "If the browser said the folder contains system files, it is probably a Flatpak that can't see
  your Pictures folder. Run this, restart the browser and try again:" and
  `flatpak override --user --filesystem=xdg-pictures <app>`, where `<app>` is `com.brave.Browser` in Brave,
  `com.microsoft.Edge` in Edge, `com.google.Chrome` in Chrome and `org.chromium.Chromium` otherwise.
- Check: `tests/browser.py`: generate → on screen, in the gallery after a reload, and `data/held/` is empty;
  close the tab mid-job, open a new one → the output arrives; a full store → the message, and the
  output is still held; a second browser profile sees an empty gallery; a job finished while the folder needs reconnecting is saved after Reconnect;
  a refused picker shows the hint and the next output is still kept in the browser; image and video in the viewer,
  Download, Reuse settings, Refine from the gallery and Delete work.
- Needs: S-2, S-3
- Ticket: #34
- Done 2026-12-26: `tests/browser.py` → PASS, 0 failed (the store and the whole page, with a stand-in for ComfyUI);
  `pytest tests` → 298 passed; `tests/smoke.py` → PASS with a generated image against the stand-in, and read-only
  against the real ComfyUI. No image was made on the GPU with this page yet (S-7's check by hand).

### [x] S-5: Saved prompts are kept in the store
- Files: `ui/sidebar.py`; `bff/prompts.py` and the write functions in `server.py` go.
- Values: the picker, names, confirms and limits (name 80, field 4000 characters) stay as they are.
- Check: `tests/browser.py`: save, reload, load, overwrite, delete; a second profile sees none.
- Needs: S-3
- Ticket: #35
- Done 2026-12-26: `tests/browser.py` → PASS, 0 failed, with the prompt check in browser storage and in a folder;
  `pytest tests` → 298 passed. `server.list_prompts()` stays, read only, for S-6.

### [x] S-6: Export, import, and bringing in the old gallery
- Files: `appcode/static/zip.js` (new), `ui/gallery.py`, `ui/store.py`, `static/iguana.css`, `bff/legacy.py` (new),
  `server.py` (listing and `/outputs/{f}` stay, for reading only), tests.
- Interfaces: export `iguana-studio-<yyyymmdd>-<n>of<m>.zip`: `media/<name>` and `iguana.json`
  `{v: 1, items, prompts}`. Stored, not compressed. `Legacy.list() -> {items, prompts}`.
- Values: gallery header: "42 items · 1.3 GB" and the buttons Import and, for browser storage, Export all. Parts of
  at most 1 GB, each importable alone. Import skips names already here and says how many. A one-time
  note in an empty gallery, for browser storage: "Your images are kept in this browser only. Clearing its site data deletes
  them. Export all makes a backup." Where the browser allows it (HTTPS), ask it to keep the storage. The old
  gallery: "6 images are in the old gallery on the server. Copy them to this browser?" with Copy, Not now;
  asked once per browser, then a "Copy from server" button while there is something left to copy.
- Check: `tests/browser.py`: export, clear the database, import → same items, settings and bytes; Python's
  `zipfile` opens the export and its checksums pass; a damaged and an unrelated zip are refused with
  nothing changed; importing twice adds nothing; the old folder's files are the same after a copy.
- Needs: S-4, S-5
- Ticket: #36
- Done 2026-12-26: `tests/browser.py` → PASS, 0 failed (round trip checked with Python's `zipfile`, damaged and unrelated
  zips, importing twice, three parts, the old gallery); `pytest tests` → 298 passed; `tests/smoke.py` → PASS against
  the stand-in. 300 MB: 2.5 s to export, 2.6 s to check.

### [x] S-7: ComfyUI keeps no lasting copy
- Files: `workflows/*.py`, `client.py`, `services/jobs.py`, tests; `run-podman.sh`.
- Values: D-10 and D-16. The command line keeps `SaveImage`. Videos: prefix `iguana/`, only the file the job
  itself reported is deleted, and without the mount nothing is deleted and nothing fails.
- Check: unit tests: every image workflow ends in `PreviewImage` from the page and `SaveImage` from the CLI;
  a `[temp]` source reaches `LoadImage` in every mode that takes one. By hand on the GPU (ask first): one
  image, one Refine and one video leave no new file in `ComfyUI/input` or `ComfyUI/output`.
- Needs: S-4
- Ticket: #37
- Done 2026-12-26: `pytest tests` → 305 passed (every workflow, the video's deletion, the mount),
  `tests/browser.py` → PASS. On the GPU (FLUX schnell image 12 s,
  Refine 12 s, WAN video 223 s): all three in the browser, and the 480 files in `ComfyUI/input` and `output` unchanged.

### [x] S-8: The docs say where your work is
- Files: `README.md`, `CLAUDE.md`, `docs/wiki/` (`getting-started`, `gallery`, `prompts`, `architecture`, `troubleshooting`),
  a note at the top of `USER_DATA_ROOT_PLAN.md` that this replaces its D-1.
- Values: must state: which browsers can use a folder and how to choose it, the Flatpak fix (D-18) and its undo, per browser and per address
  otherwise, how to back up, the 24 hours, what ComfyUI keeps.
- Check: no page still says the gallery or prompts are on the server, except the old gallery and the CLI.
- Needs: S-6, S-7
- Ticket: #38
- Done 2026-12-26: README, wiki and `CLAUDE.md` searched for the removed parts: only the old gallery and the CLI are
  still described as on the server. Added a check of the page over plain `http://`, as other devices open it:
  `tests/browser.py` → PASS, 0 failed; `pytest tests` → 305 passed.

### [x] S-9: Installed on this machine (changes a running service: ask first)
- Rebuild and restart the `iguana` container. A running job is lost. Undo: tag the current image
  `iguana-comfyui:pre-browser-gallery` first, and start from it. The gallery folder is untouched either way.
- Check: through the HTTPS address in Chrome or Edge, an image appears in `Pictures/Iguana Studio`; on a tablet, one
  is kept in the browser; each device shows only its own; the old gallery's 6 images are offered.
- Needs: S-8, and the PR merged
- Ticket: #39
- Done 2026-12-26: installed from e932df9; `tests/smoke.py` → PASS on the live app, and the old gallery's 6 files unchanged. The
  user tried it over the HTTPS address: "it works". A tablet was not reported on separately.

## Likely failures

1. The browser dies between storing and confirming → collected again under the same name, no
   duplicate → S-4, with `collected` blocked once.
2. Two tabs collect the same job → one stores it, the other finds it gone and shows it from the store → S-4.
3. A gallery of 1,000 items opens slowly, because every file is read → the list reads `items` only, and
   thumbnails for the tiles in view → S-3, with 1,000 small items under 1 s.
4. A long video on a slow link is cut off while downloading → not stored, not confirmed, fetched again on
   the next load → S-4, with a truncated response (size differs from `job.json`).
5. The folder's drive is full or unplugged → nothing is confirmed, the output stays on the server, and the page
   says so → S-4, with a folder whose writes fail.
6. Private windows, or a browser that refuses storage → the page says so at start, and results still show
   with Download → S-4, with IndexedDB disabled.

## Not doing

Accounts, syncing between browsers, encrypting what is stored, subfolders in the gallery,
keeping running jobs across a restart (IG-001), and removing old files from ComfyUI's folders.

## Decided while building

- **D-19: Between S-2 and S-4 this branch's page shows no results:** jobs already hold their outputs, and the
  page still looks in the gallery folder. Keeping both ways working would be code written to be deleted.
  Cost if wrong: none outside the branch, which merges only when it is whole. (Claude)
- **D-20: The start-up sweep runs only from `service.py`'s main entry.** The BFF imports `service` a second time
  while jobs run, and a sweep there would delete a running job's folder. (Claude)
- **D-21: `collected` also removes the job from the table,** so a second tab asking for it gets `not_found` and must
  look for the job id in the store. Collecting a running job is refused. (Claude)
- **D-22: `items()` carries a yes/no for settings, and `meta(name)` reads them,** as the server's gallery did. A
  folder would otherwise have to read every record to draw the list. What it did read is remembered in
  IndexedDB (`seen`). `state()` also has `gone` (the folder was deleted) and `refused` (no storage). (Claude)
- **D-23: Two files count as the same item only if their bytes are the same,** not by job id. That covers a job
  collected twice, an import run twice and a move that was cut off, with one rule. (Claude)
- **D-24: The store checks a prompt's limits,** since the server no longer sees prompts. A `prompts.json` that
  can't be read is never overwritten; saving reports it instead. (Claude)
- **D-25: What could not be saved is tried again by itself** when something is deleted or the folder is back, so the
  message says "or delete some items" without "and reload". A full folder says "The drive your folder is on is out
  of space". (Claude)
- **D-26: An entry in `iguana.jobs` also has `seen`,** the last sign of life of the tab following the job. Every tab
  looks every 10 s and takes up a job that has been quiet for 15 s, so two tabs don't follow the same one and a
  closed tab's job needs no reload. Cost if wrong: a job collected twice, which D-23 makes harmless. (Claude)
- **D-27: A folder that is gone or waits for permission can be given up** with "Use this browser instead", which
  leaves the folder and its files alone. Without it, someone who deleted the folder could only pick another. (Claude)
- **D-28: The server's thumbnails and Pillow are gone,** as is `bff/gallery.py`. The server can still list and
  serve the old gallery and read its settings, for S-6. (Claude)
- **D-29: An import compares bytes, not only names** (D-23): the same file is skipped and counted, and a different file under
  a taken name comes in as `-2` instead of being left out. A prompt with a taken name is skipped. The same goes
  for the old gallery. (Claude)
- **D-30: What was copied from the server is remembered by name in this browser** (`localStorage` `iguana.legacy`), so
  something copied and then deleted is not offered again. (Claude)
- **D-31: The page side is its own module, `ui/transfer.py`,** not part of `ui/gallery.py`. (Claude)
- **D-32: The finished graph is rewritten in one place** (`workflows/scratch.py`), as `lora.py` does, so no builder
  changes. Sources go to ComfyUI's temp folder from the command line too. (Claude)
- **D-33: A video is saved under its job's id** (`iguana/<job id>`). ComfyUI skips a save it has already done with the same
  inputs and reports the old file, which would be the deleted one. Only a file with the job's own id is
  ever deleted, also when a cancelled job finished anyway. (Claude)
- **D-34: Windows is released untested.** There is no Windows computer to test on; it is assumed to work, and a report that
  it doesn't becomes a bug. Cost if wrong: the folder can't be chosen there, and images stay in the browser's
  storage, which the page already handles. (user)
