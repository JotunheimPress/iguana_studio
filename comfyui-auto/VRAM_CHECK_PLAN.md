# GPU memory: a readout in the top bar and a warning before a job that won't fit

Status: approved 2026-12-23

The top bar shows how much GPU memory is free. When you press Generate and other programs
hold too much of the card for that kind of job, the page says so first and lets you go on or
stop. Today a job that doesn't fit runs out of memory or crawls for minutes, and the only clue
is in the troubleshooting page. A "Free ComfyUI memory" button replaces the `curl` command
that page gives.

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
  readout is hidden and no warning is given. (Claude)
- **D-2: Three figures, in bytes.** `total` = `vram_total`. `comfy` = `torch_vram_total -
  torch_vram_free` (what ComfyUI's own models hold, which it gives up when a new job needs
  the room). `others` = `total - vram_free - comfy`, never below 0 (the text model, the
  desktop). `room` = `total - others`: what a job can have. If wrong, the warning fires at the
  wrong time; S-1's check compares the figures with `nvidia-smi` to catch that. (Claude)
- **D-3: What a job needs is a fixed table of estimates, in GB.** SD 1.5: 3. SDXL: 7. FLUX,
  FLUX.2 and Z-Image: 6. Edit: 7. Person: 10. Animate: 10. Edit and Animate come from
  `CLAUDE.md`; the rest are my estimates. The FLUX figure is kept low on purpose: `CLAUDE.md`
  records FLUX schnell Q4 running in 24 s with the text model loaded, because ComfyUI moves
  part of a model to system memory when it must. This is the weakest part of the plan. File sizes
  would be better but can't be read (Today). If wrong, a warning shows when the job would have
  fitted, or is missing when it wouldn't; the user can always go on. (Claude)
- **D-4: The warning is a confirm, never a block.** It shows when `need > room`. Buttons:
  "Generate anyway" and "Cancel". It appears before any upload. (Claude)
- **D-5: The top bar reads `ComfyUI connected · 7.2 GB free of 11.6`**, where free is `room`,
  with a tooltip giving the split (ComfyUI's models, other programs). It refreshes with the
  existing 10 s poll and when a job ends. (Claude)
- **D-6: "Free ComfyUI memory" is a button in the top bar, next to the readout.** It sends
  `POST /free {"unload_models": true, "free_memory": true}` and refreshes the readout. It is
  disabled while a job from this page runs, and refused server-side while ComfyUI's queue has
  anything running or waiting, since unloading under a running job breaks it. It is not offered
  in the warning: ComfyUI already makes room among its own models, so it would not help
  there. It helps other programs start afterwards. (Claude)
- **D-7: No new settings.** The table and the wording live in one module,
  `services/vram.py`. (Claude)

## Open questions

None.

## Steps

### [ ] S-1: The server reports GPU memory
- Files: `client.py`, `services/vram.py` (new), `appcode/bff/studio.py`.
- Interfaces: `client.system_stats() -> dict | None` (None when ComfyUI is down or answers
  badly; `is_running()` uses it). `vram.read(stats) -> {"total", "comfy", "others", "room"} |
  None` (D-2). `Studio.comfy_status()` gains `"vram": {...} | None`; `running` is unchanged.
- Check: unit tests for `vram.read` with a real `/system_stats` answer, an empty device list,
  missing fields, and figures that would go negative. By hand, with ComfyUI up and a model
  loaded: `total - room` is within 300 MB of `nvidia-smi`'s used memory minus ComfyUI's own
  process, and `comfy` is within 300 MB of ComfyUI's process in `nvidia-smi`.
- Needs: nothing.
- Ticket: #23

### [ ] S-2: The top bar shows free memory
- Files: `appcode/iguana.py`, `appcode/ui/common.py` (`fmt_gb`), `appcode/static/iguana.css`.
- Values: text and tooltip as D-5; one decimal; "GB" means GiB (1024³), as `nvidia-smi` and
  the stack dashboard show it. Hidden when `vram` is None or ComfyUI is offline.
- Check: smoke test: with ComfyUI up, `#status-label` matches
  `ComfyUI connected · \d+\.\d GB free of \d+\.\d`.
- Needs: S-1.
- Ticket: #24

### [ ] S-3: Generate warns when the job won't fit
- Files: `services/vram.py`, `appcode/bff/studio.py`, `appcode/iguana.py`.
- Interfaces: `vram.need(task, fields) -> int` bytes (D-3; base from
  `workflows.defaults.base_of(fields["checkpoint"])` for `text2img` and `img2img`).
  `vram.warning(task, fields, figures) -> str | None`. `Studio.preflight(task, fields) ->
  {"ok": True, "warning": str | None}`; any failure to read memory gives `warning: None`.
- Values: wording, with the mode's name: "Edit needs about 7 GB of GPU memory, and other
  programs are using 5.9 GB of the card's 11.6. It may run out of memory or be very slow.
  Stopping the text model usually frees enough." Title: the mode's name.
- Check: unit tests for `need` across every task and base, and `warning` on each side of the
  limit and with `figures` None. Smoke test: with `preflight` forced to warn, Generate shows
  the confirm; "Cancel" starts no job and uploads nothing; "Generate anyway" starts one.
- Needs: S-1.
- Ticket: #25

### [ ] S-4: A button frees ComfyUI's memory
- Files: `client.py`, `appcode/bff/studio.py`, `appcode/iguana.py`, `appcode/static/iguana.css`.
- Interfaces: `client.free_memory()` (POST `/free`, timeout 10); `client.queue_busy() -> bool`
  (GET `/queue`); `Studio.free_memory() -> {"ok", "error"?, "vram"}`.
- Values: button text "Free memory", tooltip "Unload ComfyUI's models from the GPU". Refusal:
  "ComfyUI is working on a job. Try again when it has finished." Success toast: "ComfyUI's
  memory is freed."
- Check: unit tests: refused when the queue is busy, `/free` not called. By hand, after a
  generation: press the button, `comfy` in the tooltip drops below 0.5 GB within 5 s.
- Needs: S-2.
- Ticket: #26

### [ ] S-5: The docs describe it
- Files: `comfyui-auto/CLAUDE.md`, `docs/wiki/troubleshooting.md`, `docs/wiki/modes.md`,
  `docs/wiki/architecture.md`, `README.md` (the "VRAM is shared" line).
- Values: the `curl` command stays in troubleshooting as the way without the page. "Not
  automated" is reworded: nothing is unloaded unless you press the button.
- Check: every figure and string in the docs matches `services/vram.py`.
- Needs: S-1 to S-4.
- Ticket: #27

## Likely failures

1. ComfyUI is slow to answer `/system_stats` during a heavy job → the readout keeps its last
   value and the dot stays green; `preflight` gives no warning after 3 s → S-1 unit test with
   a timeout, S-3.
2. ComfyUI runs on a device with no memory figures (CPU, or a build that reports 0) → readout
   hidden, no warning → S-1.
3. A job from another app is running in ComfyUI when "Free memory" is pressed → refused with
   the message in S-4 → S-4.
4. The estimate is too high for a small quantised model and warns on every job → the user
   goes on each time; the table is one place to correct → S-3, and see Not doing.

## Not doing

- Blocking a job, or stopping or unloading anything automatically.
- A "don't warn me again" setting. Add it if the warnings turn out to be noise.
- Reading model file sizes for exact needs: it needs the model folders mounted, or a change
  in the stack.
- Stopping the text model from this page: that belongs to the stack dashboard.
- Memory figures on the job card while a job runs.

## Decided while building
