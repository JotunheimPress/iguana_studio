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
| Details | Shows how this was made: model, prompt, settings, seed |
| Reuse settings | Puts back the prompt and settings this was made with |
| Delete | Deletes the file, after a confirm |

Refine, Edit and Animate aren't offered on videos.

## Details

**Details**, in the "⋯" menu and in the viewer, shows how a picture or video was made: the model file and the other files it
needs, LoRAs, the image style and subject, the full prompt and negative as they were sent, size, steps, CFG, sampler,
scheduler and the seed that was really used. The prompts and the seed have **Copy** buttons.

- **Use again, same seed** fills in the form with all of it. Change the prompt a little and generate: the same seed keeps
  the new picture close to this one.
- **Use again, new seed** does the same with the seed on -1, for fresh pictures with the same settings.

A PNG without saved settings still shows what ComfyUI wrote into it, if it did: copy what you need from there.

## Reuse settings

Every image and video is saved with the settings that made it. **Reuse settings** switches to
the mode it came from and puts back:

- the prompt box and the dropdowns (for Edit and Animate, their instruction or motion box),
- the mode's controls: model, size, steps, CFG and the rest,
- the LoRA stack,
- the **seed that was used**, in place of `-1`, so Generate makes the same image again. Set
  the seed back to `-1` for a new variation.

If the form holds a different prompt, it asks before replacing it.

What it can't put back:

- **Source images and reference photos.** Refine, Edit, Animate and Person need theirs
  picked again; a message says so.
- **A model that is no longer installed.** The model picker stays as it is, and a message
  names the missing one. A missing LoRA stays in the stack, marked as missing.

Images made before this feature have no saved settings, so their menu has no Reuse settings.

## The gallery

**Gallery** in the menu shows everything you made, newest first. It loads only the tiles in view, so thousands of images
scroll smoothly. Sending a picture to Refine, Edit or Animate from there opens that mode.

## Where your images are

**On your own computer, not on the server.** The top of the gallery says which of two places it is:

| Header | Where | When |
|---|---|---|
| `Pictures/Iguana Studio` | a real folder: images and videos as ordinary files | you chose a folder |
| `This browser` | the browser's own storage | until you do, or where a folder isn't possible |

Each browser on each computer has its own gallery, and there is no syncing. With browser storage, the
address counts too: `http://localhost:7862` and `http://<name>.local:7862` are two galleries.

### Choosing a folder

Press **Choose a folder…** in the gallery's header (it is also offered on your first visit), pick your
**Pictures** folder and allow it to edit files. Iguana Studio makes its own `Iguana Studio` folder in it and
moves what was in browser storage there.

- It works in **Chrome, Edge and Brave on a computer**, at `https://` or `http://localhost`. Firefox, Safari,
  phones, tablets and plain `http://` addresses use browser storage. It was tested on Linux, not on Windows:
  if it fails there, please [open an issue](https://github.com/JotunheimPress/iguana_studio/issues).
- After a restart the browser may ask again: press **Reconnect**. "Allow on every visit" stops that.
- The folder is the gallery: files you delete, add or rename there change in the page too. Settings and
  saved prompts are in `iguana-data` inside it. Back it up like any folder.
- If the folder is gone, choose another, or press **Use this browser instead**.

If the browser won't let you choose Pictures, see
[The browser refuses my Pictures folder](troubleshooting.md#the-browser-refuses-my-pictures-folder).

### Backing up browser storage

**Clearing the browser's data for this site deletes a gallery kept in the browser**, and Safari may do so by
itself after a week without a visit. **Export all** makes a `.zip` of everything, saved prompts included (one
for each GB). **Import** adds an export to any gallery, and skips what is already there.

### If saving fails

The server keeps a finished image or video until your browser has saved it, for **24 hours at most**. You can
close the page during a job and open it later in the same browser. When there is no room, the result says
so and has a **Download** button. Delete something and it is saved after all.

### The old gallery on the server

Older versions kept one gallery on the server. Each browser is asked once whether to copy it, and **Copy from
server** stays in the header until everything was copied. The server's files are never changed or
deleted; once you have your copy, you can delete `~/jotunheimPress/iguana_studio/gallery/` yourself.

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

Details, Refine, Edit, Animate, Reuse settings and Delete are buttons in the viewer too, and the line
under the image shows what made it. Videos play with the usual controls and can't be zoomed.

## Deleting

Delete removes the file and its saved settings from your folder or browser, from the gallery and from the
results at once. It can't be undone.
