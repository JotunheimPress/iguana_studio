# GPU memory: a readout in the top bar and a button to free it

Status: approved 2026-12-26 (first approved 2026-12-23; changed after S-1's check, see D-8, and
after the test on the Halo, see D-12)

The top bar shows how much GPU memory is free on the card, and a "Free memory" button
unloads ComfyUI's models, replacing the `curl` command in the troubleshooting page. Today
the only clue that the card is full is a job that runs out of memory or crawls.

The first version of this plan also warned before a job that would not fit. That was
dropped: see D-8.

## Today

- `client.is_running()` (`client.py:19`) calls ComfyUI's `/system_stats` and throws the answer
  away. `Studio.comfy_status()` (`appcode/bff/studio.py:43`) returns only `running`.
- The page polls it every 10 s (`appcode/iguana.py:28`, `_check_comfy` at `:269`) and sets the
  dot and label in the top bar (`:69`).
- `Iguana.generate()` (`appcode/iguana.py:205`) checks ComfyUI is up, the source files and the
  prompt, then uploads and starts the job. Nothing looks at memory.
- The app's container reaches ComfyUI only over HTTP. It has no `nvidia-smi` and does not
  mount the model folders, so it cannot read model file sizes.
- `CLAUDE.md` "The VRAM conflict" and `docs/wiki/troubleshooting.md` "A job runs out of
  memory, or crawls" describe the problem and give the `curl -X POST …/free` fix. Both say the
  app never unloads models by itself.
- Must not change: jobs are never blocked, and nothing is unloaded or stopped unless the user
  presses a button for it. The app also runs on the Halo box, so no figure is assumed to be 12 GB.

## Decisions

- **D-1: All figures come from ComfyUI's `/system_stats`, first device.** It is the only
  source the container has. If the device list is empty or the fields are missing, the
  readout and the button are hidden. (Claude)
- **D-2: Two figures for the whole card, in bytes: `total` = `vram_total`, `free` =
  `vram_free`, and `used` = their difference.** Every program is included. Checked against
  `nvidia-smi`: within 0.1 GB, idle and with models loaded. (Claude; changed by D-8)
- **D-3, D-4: dropped** (the table of what a job needs, and the warning). See D-8.
- **D-5: The top bar reads `ComfyUI connected · 7.2 GB free of 11.6`**, with a tooltip saying
  what is in use and that it includes the models ComfyUI keeps loaded. It refreshes with the
  existing 10 s poll and when a job ends. (Claude)
- **D-6: "Free ComfyUI memory" is a button in the top bar, next to the readout.** It sends
  `POST /free {"unload_models": true, "free_memory": true}` and refreshes the readout. It is
  disabled while a job from this page runs, and refused server-side while ComfyUI's queue has
  anything running or waiting, since unloading under a running job breaks it. It helps
  other programs start afterwards; ComfyUI makes room for its own jobs by itself. (Claude)
- **D-7: No new settings.** (Claude)
- **D-8: No warning before a job.** ComfyUI cannot say how much of the card is its own. After
  an SDXL job its torch figures read 10 MB while its process held 6.9 GB; after FLUX, 6.5 GB
  against 8.5 GB. A warning built on them would blame "other programs" for ComfyUI's own
  models. The container has no other source: `nvidia-smi` inside a container lists no
  processes. A warning on plain free memory would fire after almost every job, since ComfyUI
  keeps its last model loaded. (user, 2026-12-24, from the options I gave)

- **D-12: On AMD, the amount in use comes from the kernel driver.** Tested on the Halo, ComfyUI's
  figure left out every other program (93.8 GB free against 72), so D-1 and D-2 hold only for NVIDIA.
  `/sys/class/drm` is readable in the container. It is used only when exactly one memory pool has
  ComfyUI's exact total; otherwise ComfyUI's figure stands. Cost if wrong: too much free memory is
  shown, as before. The tooltip no longer says "by every program", which may not hold then.
  (user, 2026-12-26)

## Open questions

None.

## Steps

### [x] S-1: The server reports GPU memory
- Files: `client.py`, `services/vram.py` (new), `appcode/bff/studio.py`.
- Interfaces: `client.system_stats() -> dict | None` (None when ComfyUI is down, slow or
  answers badly). `vram.read(stats) -> {"total", "free", "used"} | None` (D-2).
  `Studio.comfy_status()` gains `"vram": {...} | None` and `"slow": bool`; `running` is unchanged.
- Check: unit tests for `vram.read` with a real-shaped answer, an empty device list, missing
  fields and out-of-range figures. By hand, with ComfyUI up: `used` is within 300 MB of
  `nvidia-smi`'s used memory, idle and with a model loaded.
- Needs: nothing.
- Ticket: #23
- Done 2026-12-24: pytest tests → 274 passed. Idle: app 1758 MiB used, nvidia-smi 1758. FLUX
  loaded: app 10050, nvidia-smi 10068.

### [x] S-2: The top bar shows free memory
- Files: `appcode/iguana.py`, `appcode/ui/common.py` (`fmt_gb`), `appcode/static/iguana.css`.
- Values: text and tooltip as D-5; one decimal; "GB" means GiB (1024³), as `nvidia-smi` and
  the stack dashboard show it. Hidden when `vram` is None or ComfyUI is offline.
- Check: smoke test: with ComfyUI up, `#status-label` matches
  `ComfyUI connected · \d+\.\d GB free of \d+\.\d`.
- Needs: S-1.
- Ticket: #24
- Done 2026-12-24: tests/smoke.py with SMOKE_GENERATE=1 → PASS; label read
  "ComfyUI connected · 9.9 GB free of 11.6".

### S-3: dropped (Generate warns when the job won't fit)
- See D-8. Ticket #25 is closed as not planned.

### [x] S-4: A button frees ComfyUI's memory
- Files: `client.py`, `appcode/bff/studio.py`, `appcode/iguana.py`, `appcode/static/iguana.css`.
- Interfaces: `client.free_memory()` (POST `/free`, timeout 10); `client.queue_busy() -> bool`
  (GET `/queue`); `Studio.free_memory() -> {"ok", "error"?, "vram"}`.
- Values: button text "Free memory", tooltip "Unload ComfyUI's models from the GPU". Refusal:
  "ComfyUI is working on a job. Try again when it has finished." Success toast: "ComfyUI's
  memory is freed."
- Check: unit tests: refused when the queue is busy, `/free` not called. By hand, after a
  generation: press the button, and ComfyUI's process in `nvidia-smi` drops below 0.5 GB.
- Needs: S-2.
- Ticket: #26
- Done 2026-12-24: unit tests pass. In the page after a FLUX job: readout 1.4 → 9.9 GB free,
  nvidia-smi 10553 → 1873 MiB used, ComfyUI's process 8476 → 284 MiB.

### [x] S-5: The docs describe it
- Files: `comfyui-auto/CLAUDE.md`, `docs/wiki/troubleshooting.md`, `docs/wiki/getting-started.md`,
  `docs/wiki/architecture.md`, `README.md` (the "VRAM is shared" line).
- Values: the `curl` command stays in troubleshooting as the way without the page. "Not
  automated" is reworded: nothing is unloaded unless you press the button.
- Check: every figure and string in the docs matches `services/vram.py`.
- Needs: S-1, S-2, S-4.
- Ticket: #27
- Done 2026-12-24: strings in the docs compared with `appcode/iguana.py` and `services/vram.py`.

### [x] S-6: The figure is right on an AMD card
- Files: `services/vram.py`, `appcode/iguana.py` (tooltip), `tests/test_vram.py`, docs.
- Interfaces: `vram.driver_used(total) -> int | None` (D-12).
- Check: unit tests for one match, no match, twin cards and unreadable files. By hand on the Halo with
  a text model loaded: the readout is within 0.3 GB of the driver, before and after Free memory.
- Needs: S-1, S-2, S-4.
- Ticket: #28
- Done 2026-12-26: pytest tests → 278 passed; tests/smoke.py with SMOKE_GENERATE=1 → PASS. On the Halo with a
  text model loaded: readout 60.5 GB free, driver 60.5; after Free memory 72.1 and 72.1.

## Likely failures

1. ComfyUI is slow to answer `/system_stats` during a heavy job → the readout keeps its last
   value and the dot stays green (`slow`) → S-1 unit test with a timeout.
2. ComfyUI runs on a device with no memory figures (CPU, or a build that reports 0) → readout
   and button hidden → S-1.
3. A job from another app is running in ComfyUI when "Free memory" is pressed → refused with
   the message in S-4 → S-4.

## Not doing

- A warning before a job (D-8), blocking a job, or stopping or unloading anything automatically.
- Stopping the text model from this page: that belongs to the stack dashboard.
- Memory figures on the job card while a job runs.

## Decided while building

- **D-9: `comfy_status` says `slow` when ComfyUI is there but did not answer in 3 s**, and
  `is_running()` counts a timeout as running. Without it the dot went red during a heavy job
  and the page could not tell "keep the last figures" from "no figures". (Claude)
- **D-10: After freeing, the server waits until the figures stop falling, up to 6 s.** One
  second after `/free` ComfyUI still showed 4.1 GB in use; it was 9 MB two seconds later.
  (Claude)
- **D-11: The readout says "free", meaning free on the card right now.** After a job it is
  low because ComfyUI keeps its model loaded; the tooltip says so. Cost if wrong: a low figure
  reads as "no room" when ComfyUI would make room. (Claude)
