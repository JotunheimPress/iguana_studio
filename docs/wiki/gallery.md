# Results and the gallery

[Wiki home](README.md) · User guide

## While a job runs

A running job shows what ComfyUI is doing (loading the model, sampling, decoding), a progress
bar with the current step, and an estimate of the time left. The estimate comes from how
fast the steps have actually gone, so it appears from the second step and corrects itself as the
run goes on. The bar covers sampling; loading the model comes before it and decoding (or
building the video) after it.

**Reloading the page during a job reconnects to it.** Long videos keep reporting past any
time limit on a single connection.

## Results

Finished images and videos appear under the controls and in the gallery. Click one to open
it full screen. Under each result is a line with what made it: the model, the size, the
steps, the CFG or guidance, and the seed that was used (also when the seed box said `-1`).

Every result and gallery tile has a **"⋯" menu**:

| Item | What it does |
|---|---|
| Download | Saves the file |
| Refine | Opens Refine with this image as the source |
| Edit | Opens Edit with this image as the source |
| Animate | Opens Animate with this image as the source |
| Reuse settings | Puts back the prompt and settings this was made with |
| Delete | Deletes the file, after a confirm |

Refine, Edit and Animate aren't offered on videos.

## Reuse settings

Every image and video is saved with the settings that made it. **Reuse settings** switches to
the mode it came from and puts back:

- the prompt box and the dropdowns (for Edit and Animate, their instruction or motion box),
- the mode's controls: model, size, steps, CFG and the rest,
- the LoRA stack,
- the **seed that was used**, in place of `-1`, so Generate makes the same image again. Set
  the seed back to `-1` for a new variation.

If the sidebar holds a different prompt, it asks before replacing it.

What it can't put back:

- **Source images and reference photos.** Refine, Edit, Animate and Person need theirs
  picked again; a message says so.
- **A model that is no longer installed.** The model picker stays as it is, and a message
  names the missing one. A missing LoRA stays in the stack, marked as missing.

Images made before this feature have no saved settings, so their menu has no Reuse settings.

## The gallery

The gallery strip under the results opens into a grid of everything in your gallery folder
(`~/jotunheimPress/iguana_studio/gallery/`), newest
first, filling the whole workspace. It loads only the tiles in view, using small thumbnails, so
thousands of images scroll smoothly. Generating, or picking a source from it, closes it again.

## The viewer

Clicking a tile or a result opens the full-screen viewer:

| Key or action | Does |
|---|---|
| ← → | Previous / next |
| Home / End | First / last |
| + / − | Zoom in / out |
| 0 | Fit to the screen |
| 1 | Actual size (100%) |
| Wheel | Zoom at the cursor |
| Drag | Pan, once zoomed |
| Double-click | Fit ↔ 100% |
| Delete | Delete this file |
| Esc | Close |

Refine, Edit, Animate, Reuse settings and Delete are buttons in the viewer too, and the line
under the image shows what made it. Videos play with the usual controls and can't be zoomed.

## Deleting

Delete removes the file (with its thumbnail and its saved settings) from your gallery folder, from the gallery and from the
results at once. It can't be undone.
