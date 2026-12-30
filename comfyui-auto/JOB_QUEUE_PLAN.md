# Job queue: keep adding jobs, and take turns on the graphics card

Status: approved 2026-12-30

Generate stays usable while a job runs. Each press adds a job, and the page lists them, each with its
own Cancel. The server runs one job at a time and takes turns between the people using it. Waiting
jobs survive a restart of Iguana.

It also fixes a fault people sharing a card meet today: time spent waiting behind someone else's job
counts against a job's own time limit, so it can be stopped without ever having run.

## Today

- `jobs.start()` (`services/jobs.py`) starts one thread per job. All of them go straight to ComfyUI,
  whose own queue is first come, first served.
- The time limit in `client._watch_progress` (10 min, 30 for a video) starts when the job is handed to
  ComfyUI, so waiting there counts. The no-progress limit already leaves waiting out.
- `JOBS` is in memory: a restart loses every unfinished job, while ComfyUI goes on with the running
  one for nobody. Failed and cancelled jobs are never removed from it.
- The page does one job at a time: `Iguana.busy` (`appcode/iguana.py`) disables Generate, and `JobView`
  (`appcode/ui/jobs.py`) has one card and one `follow(job_id)` stream.
- Uploads wait in `temp/`, which is not on a mount, and are swept after an hour (`service.py`).
- `localStorage` `iguana.jobs` (`ui/pending.py`) lists the jobs a browser waits for. Nothing on the
  server lists job ids, and finished files are held 24 h (`services/held.py`).
- Must not change: outputs live on the user's computer; a cancel names its job, since ComfyUI is
  shared with other apps; the job log never has a prompt; `run.py` goes straight to ComfyUI.

## Decisions

- **D-1: Generate keeps adding jobs**, with the settings as they stand at the press. (user)
- **D-2: People take turns, one job each.** Next is the person who has waited longest since a job of
  theirs last started, someone with none yet first; ties go to the oldest job. Each person's own jobs
  run in the order they were added. A place in line can therefore move back when someone new
  arrives. (user chose taking turns; the exact rule is Claude's)
- **D-3: Waiting jobs survive a restart; the one that was running does not run again.** It ends with an
  error saying so. A job that hung the card can't hang it again by itself. (user)
- **D-4: At most 10 unfinished jobs per person.** `IGUANA_QUEUE_LIMIT` changes it, 0 means no limit. (user)
  **Removed 2026-12-30 at the user's request, with the time and no-progress limits (D-7).**
- **D-5: A person is the sign-in name, or else the browser.** The page makes a random id, kept in
  `localStorage` `iguana.browser`, and sends it with each job. `services/who.py` says nothing may be
  decided by the name, since someone on the local network can fake it. This is the one exception: faking it
  gains a better place in line, never someone's jobs or pictures. (user chose the split; the id is Claude's)
- **D-6: Iguana gives ComfyUI one job at a time.** Otherwise ComfyUI's own order would decide. Other
  apps' jobs still mix in there. Cost: a second or two between jobs. (Claude)
- **D-7: A job's time limit starts when ComfyUI starts it.** (Claude)
- **D-8: The queue waits while ComfyUI is down,** instead of failing every waiting job in seconds. (Claude)
- **D-9: A waiting job is a folder on disk,** `data/queue/<job id>/`: `job.json` and its source images,
  readable only by the server's user and deleted when the job ends. This puts prompts and photos on the
  server's disk while they wait, longer than now, and the docs say so. (follows from D-3)
- **D-10: One progress stream per page, for all of that browser's jobs,** found by the browser id. A stream
  per job would use up the six connections a browser allows. The id is as secret as a job id: never logged
  or shown. (Claude)
- **D-11: You see your place, not other people.** "Waiting · 3 jobs ahead", never whose. (Claude)
- **D-12: A job still waiting 24 h after it was added is dropped at start-up,** with an error. It matters only
  when the server was off that long; by then nobody expects it. (Claude)

## Open questions

None.

## Steps

### [x] S-1: Waiting in ComfyUI no longer counts against a job
- Files: `client.py`, `services/jobs.py`, `tests/test_stall.py`, `tests/test_cancel.py`
- Interfaces: `client.queued(prompt_id) -> "running" | "pending" | None`, from ComfyUI's `/queue`. New
  `client.Lost(Exception)`: ComfyUI no longer has the job.
- Values: over the websocket the limit starts at the first message about the job. When polling, it starts when
  `/queue` no longer says pending. A job in neither `/queue` nor `/history` on 3 polls in a row is lost:
  "ComfyUI restarted while this job was running." Limits stay 600 s and 1800 s.
- Check: `pytest tests`, with new tests: pending longer than the limit, then runs, ends `done`; running past the
  limit is stopped; a lost job ends within 10 s; a cancel while pending still works.
- Needs: nothing
- Ticket: #44
- Done 2026-12-30: pytest tests → 330 passed (9 new); tests/browser.py → PASS, its stand-in now has a queue.

### [x] S-2: The queue: whose turn it is, and waiting jobs on disk
- Files: `services/waiting.py` (new), `tests/test_waiting.py` (new)
- Interfaces: `order(waiting, last_started) -> list[job_id]`, a pure function for D-2; the page's place in line
  uses it too. `add(entry, images)` moves the images in and writes `job.json` last; `load()`, `mark_running(id)`,
  `set_prompt(id, prompt_id)`, `drop(id)`. `job.json`:
  `{v: 1, id, person, browser, by, task, params, record, images: [name], added, state: "waiting" | "running", prompt_id}`.
- Values: folders 0700, files 0600; written to a temporary name and then renamed. Only UUID names reach the disk, as in `held.py`.
- Check: `pytest tests/test_waiting.py`: A adds 3, B adds 1, C adds 1 → A B C A A; someone just served goes behind
  others; ties; a folder without a readable `job.json` is dropped and the rest still load; permissions.
- Needs: nothing
- Ticket: #45
- Done 2026-12-30: pytest tests → 352 passed (22 new in test_waiting.py).

### [x] S-3: One worker runs the queue, and a restart picks it up
- Files: `services/jobs.py`, `service.py`, `services/vram.py`, `tests/test_queue.py` (new), existing job tests
- Interfaces: `jobs.start(..., person, browser)` adds to the queue; it raises `jobs.QueueFull` at the limit, checked
  and added under one lock. `jobs.start_worker()` recovers, then starts the thread; called only from `service.py`'s main
  entry, like the sweeper. `jobs.view()` gains `ahead` (jobs before it, the running one included; `None` once it
  runs), `task` and `title` (the prompt's first 80 characters).
- Values: on recovery, a job marked running is cancelled in ComfyUI by its `prompt_id` and ends as "Iguana restarted
  while this job was running. Generate it again." ComfyUI down: the first waiting job's phase is "waiting for ComfyUI",
  checked every 5 s. Cancelling a waiting job ends it at once without asking ComfyUI. Failed and cancelled jobs leave `JOBS`
  after 24 h. The job log gains a `queued` line, and `waited` (seconds) on `started`.
- Check: `pytest tests`, with new tests: never two jobs in ComfyUI from Iguana; turns across two people; the recovery cases;
  ComfyUI down and back; cancel racing the worker's pick; an unexpected exception in one job doesn't end the worker.
- Needs: S-1, S-2
- Ticket: #46
- Done 2026-12-30: pytest tests → 368 passed (16 new in test_queue.py), 30 runs in a row; tests/browser.py → PASS, 54 checks.

### [x] S-4: The server's side of the page: adding, the limit, one stream
- Files: `appcode/bff/studio.py`, `run-podman.sh` (passes `IGUANA_QUEUE_LIMIT` when set), `tests/test_queue.py`, `tests/test_run_podman.py`
- Interfaces: `Studio.generate(task, fields, upload_ids, ui, browser)`. `Studio.watch(browser)` streams
  `{"type": "state", "jobs": [view + id]}`, in running order, when anything changes and at least every 5 s; `{"type": "continue"}` at
  the existing budget; `{"type": "idle"}` when that browser has nothing unfinished. Jobs that ended stay in it until
  collected or removed. `browser` must be a UUID. `follow()` stays until S-5.
- Values: at the limit: "You have 10 jobs in the queue already. Wait for one to finish, or cancel one." Free memory is
  refused while Iguana's own queue has anything unfinished, with the message it has now.
- Check: `pytest tests`: one browser's stream never holds another's jobs; the 11th job is refused, also with two requests at once; a
  signed-in person's limit covers all their browsers; no browser id or prompt in the job log.
- Needs: S-3
- Ticket: #47
- Done 2026-12-30: pytest tests → 380 passed (12 new); tests/browser.py → PASS, 54 checks.

### [x] S-5: The page: a list of jobs, and Generate that stays usable
- Files: `appcode/iguana.py`, `appcode/ui/jobs.py`, `appcode/ui/pending.py`, the stylesheet, `appcode/bff/studio.py` (`follow()` goes), `tests/browser.py`, `tests/smoke.py`
- Interfaces: `pending.browser_id()`. `JobView` keeps rows by job id and one `watch()` loop, started by a new job and at
  page load. Every tab shows the browser's queue; the tab that added a job saves its result, and `tend()` still covers closed tabs.
- Values: the list sits above the results, the running job on top with bar, step and time left as now, then waiting ones:
  mode, start of the prompt, "Waiting · next" or "Waiting · 3 jobs ahead", Cancel. Generate reads "Sending…" and is disabled only
  while uploading. An error or "Cancelled." names its job. Free memory is disabled while the list has anything.
- Check: `tests/browser.py`: three jobs added while the first is held, each with its own settings; cancelling the middle one;
  results arrive in order in the gallery; reload mid-queue; a second tab shows the same list and saves nothing twice; a server restart
  mid-queue. Screenshots at desktop and phone width, looked at.
- Needs: S-4
- Ticket: #48
- Done 2026-12-30: tests/browser.py → PASS, 57 checks (3 new, each with a server of its own); pytest tests → 380 passed. Screenshots looked at, 1280 and 768 px wide.

### [x] S-6: Documentation
- Files: `README.md`, `comfyui-auto/CLAUDE.md`, `docs/wiki/architecture.md`, `docs/wiki/troubleshooting.md`, `docs/wiki/getting-started.md`
- Values: "Jobs live in memory" and "Jobs disappeared after a restart" are rewritten; taking turns, the limit and its
  setting, and what waits on the server's disk (D-9) are described; `who.py`'s note gets D-5's exception.
- Check: `grep -rn "memory only\|live in memory" README.md docs comfyui-auto/CLAUDE.md` finds nothing about jobs.
- Needs: S-5
- Ticket: #49
- Done 2026-12-30: the grep finds nothing; `docs/wiki/modes.md` was changed too.

### [x] S-7: Installed and tried with real jobs
- **Changes a running service: ask first.** It restarts Iguana, which ends any job running then. Undo: tag the current image
  before building, and start that one again; `data/queue/` is ignored by the old version.
- Check: on the live page, three small images from one browser and one from a second: the second browser's runs second. Restart
  Iguana with jobs waiting: they run, and the interrupted one says so. `data/queue/` is empty afterwards.
- Needs: S-6
- Ticket: #50
- Done 2026-12-30: installed on the Halo, rollback image `iguana-comfyui:pre-job-queue-2a01791`. FLUX.2 Klein, two
  browsers: a1 a2 a3 b1 were added and ran a1 b1 a2 a3, never two in ComfyUI. Restarted at step 1 of 60 with two waiting:
  the running one said so, the other two ran, and `data/queue/` and `data/held/` were empty afterwards.

## Likely failures

1. ComfyUI restarts mid-job → that job ends quickly and the next waits for ComfyUI, instead of blocking everyone up to 30 min → S-1, S-3
2. Another app's long job is ahead in ComfyUI → ours waits, can be cancelled, and isn't timed out → S-1
3. The card hangs and ComfyUI won't take the cancel → the worker gives that job up and goes on; the next one waits in ComfyUI → a test in S-3
4. The disk is full when a job is added → Generate says it could not be queued; no half-written job is left → a test in S-2 and S-4
5. A page from before the update sends no browser id → "Reload the page: Iguana was updated." → a test in S-4

## Not doing

A "how many" box, reordering or pausing the queue, a cancel-all button, priorities, a guess at when a waiting job
starts, seeing other people's jobs, and a limit on video size.

## Decided while building

- **D-13: A job ComfyUI lost says "ComfyUI no longer has this job: it restarted, or the job was removed there."**
  Iguana can't tell the two apart, so S-1's wording claimed too much. A refused connection counts as a
  look that found nothing; a slow answer doesn't. (Claude)
- **D-14: A tab with no job of its own asks for the list every 10 s, and only while it is visible,** over a plain
  `Studio.queue(browser)`, instead of keeping a stream open. A stream in every open tab would use up the browser's six
  connections. Cost: progress is coarser there. (Claude)
- **D-15: The list adapts to its own width, and phone width was not made to work.** The whole page has a fixed
  280 px sidebar and no phone layout, so a phone leaves the list under 100 px; that is a job of its own.
  Checked at 768 px instead. (Claude)
- **D-16: Who had the last turn is not kept through a restart.** Then the oldest waiting job goes first and turns start
  afresh. Cost: at most one turn. (Claude)
- **D-17: No request to ComfyUI may wait without a limit,** since one worker makes them for everyone: 60 s for
  sending a job or fetching a file, and 10 min without any answer ends a job that waits there. Found in review. Cost
  if wrong: a job is given up on a ComfyUI that would have answered later. (Claude)
- **D-18: Iguana picks ComfyUI's job id itself,** so a job whose answer never came can still be cancelled. (Claude)
