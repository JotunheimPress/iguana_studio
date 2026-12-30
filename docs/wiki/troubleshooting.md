# Troubleshooting

[Wiki home](README.md) · User guide

First steps for anything odd: the app's log (`podman logs -f iguana`, or `stack logs
iguana_studio`) and ComfyUI's log (`stack logs comfyui` with AI Ecosystem). An error in a job
card usually quotes ComfyUI's own message.

## A job runs out of memory, or crawls

Edit (Flux Kontext), Person (PuLID with FLUX.1-dev) and Animate (WAN) each want most of a 12 GB
card. If the text model is loaded too, they don't fit.

- With AI Ecosystem: stop the text model first (`stack down koboldcpp`), or free ComfyUI's memory
  from the dashboard's VRAM screen.
- The top bar shows how much GPU memory is free on the card, including what other programs use.
- After a big job, **ComfyUI keeps the model loaded**, so the figure stays low. ComfyUI makes
  room by itself for its next job, but another program may not start for lack of memory.
  Press **Free memory** in the top bar to unload ComfyUI's models (no restart needed). It is
  refused while ComfyUI is working on a job. Without the page:

  ```bash
  curl -X POST http://localhost:8188/free -H 'Content-Type: application/json' \
       -d '{"unload_models":true,"free_memory":true}'
  ```

  Iguana Studio never does this by itself: unloading models without being asked would be a
  surprise.
- Smaller models help: FLUX.1 as a Q4 GGUF instead of Q8, 960×544 instead of 1280×704 for video.

## Cancel didn't stop the job

Cancel has to reach ComfyUI. If it can't, a message says ComfyUI did not take the cancel and
the job carries on, still shown in its card. Check that ComfyUI is up (the dot in the top
bar) and press Cancel again.

ComfyUI checks for a cancel between steps, so a job in the middle of loading a model or
decoding a long video can take a little longer to stop.

## A job says "Waiting"

The server makes one thing at a time. "Waiting · 3 jobs ahead" counts everyone's jobs that run before yours. People take
turns, one job each, so the number can go up when someone new adds a job. "Waiting for ComfyUI" means ComfyUI is
not running: the jobs start by themselves once it is.

There is no limit on how many jobs you add or how long one takes. If a job hangs, everything behind it waits: press
**Cancel** on it.

## Iguana Studio restarted while I had jobs

Waiting jobs go on by themselves. The one that was running ends with a message, and has to be generated again. A
finished job is still collected by the browser that started it, and what is in your gallery is on your own computer.

## The browser refuses my Pictures folder

"This folder contains system files", or nothing happens after you pick it: on Linux the browser is probably a
**Flatpak that can't see your Pictures folder**. Allow it, then restart the browser:

```bash
flatpak override --user --filesystem=xdg-pictures com.brave.Browser      # Brave
flatpak override --user --filesystem=xdg-pictures com.google.Chrome      # Chrome
flatpak override --user --filesystem=xdg-pictures com.microsoft.Edge     # Edge
```

To undo it, use `--nofilesystem=xdg-pictures` in the same command. Until then, your images are kept in the
browser and nothing is lost.

## My gallery is empty

The gallery belongs to one browser on one computer, and with browser storage also to one address. Open the
page the way you did before. If the header has a **Reconnect** button, press it. If you cleared the browser's
data, only an export or your folder has the images.

## An image was not saved

The result says why. The server keeps it for 24 hours: press **Download**, or make room by deleting something,
and it is saved by itself.

## The model ignores my style words

- **Pony Diffusion V6 XL** mostly ignores plain style words. It was trained on tags like
  `score_9, score_8_up, source_anime`: type those into the prompt instead.
- **Edit redraws the whole picture**: write an instruction ("make the sky stormy"), not a
  description (see [Edit](modes.md#edit)).
- **Animate barely moves**: make it longer (81 frames or more) and check the source shows what
  should move (see [Animate](modes.md#animate)).

## Person mode made a stranger

PuLID found no face in any reference photo, so it ran without one. Use clear, front-facing
photos where the face isn't tiny, and FLUX.1-dev rather than schnell.

## Person mode fails on every image

With AI Ecosystem, `stack doctor` checks the PuLID node's patch. An error mentioning
`timestep_zero_index` means the node is unpatched; `stack install comfyui` applies the patch.

## The page says ComfyUI is unreachable

ComfyUI isn't running, or the container can't reach it. Start the backends (`stack up`) and
check that both containers are on `ai-net` (`podman network inspect ai-net`). For a ComfyUI
elsewhere, set `COMFY_HOST` and `COMFY_PORT`.

## Another device gets "400 Bad Request"

It reached the app by a name it doesn't answer to (see
[From other devices](getting-started.md#from-other-devices)). Add the name to
`IGUANA_ALLOWED_HOSTS` and restart, or restart after the machine got a new address.

## An upload is refused

Uploads are images only, up to 40 MB each.

## A model is missing from the picker

The picker lists what ComfyUI reports when the page loads. Check the file is in the right folder
([Models](models.md)), restart ComfyUI if it was added while it ran (`stack restart comfyui`), then
reload the page. A FLUX.2 or Z-Image file belongs in `models/diffusion_models/`, not
`checkpoints/`.
