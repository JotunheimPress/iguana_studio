# Image styles: a look you pick, a subject you type, a prompt the AI writes

Status: approved 2026-12-30

In Generate you pick an **image style** (an editorial portrait, a full-body fashion shot, a film still, a
landscape, a product photo, a painting…), type a short **subject**, and press **Write prompt**. The text
model on the same machine writes a prompt from both, in the wording the chosen image model understands. You read it,
change it if you like, and press Generate. Styles can be made from a description, too.

It takes NPC Maker's portrait styles as its example, but for any picture and any shot. Generate only, for now.

## Today

- The prompt is the text box followed by the dropdowns' values, joined with commas (`appcode/ui/prompt.py`
  `build_prompt`), the same for every model. SDXL reads short phrases through CLIP in 77-token chunks and weighs the
  first most; FLUX and Z-Image read sentences.
- `workflows/defaults.py` is the one place that knows model types: `BASES` = FLUX.2, Z-Image, FLUX, SDXL,
  SD 1.5, and `base_of(checkpoint)`. `services/models.py` gives each model its steps, CFG and size.
- `ui/modifiers.py` holds the dropdowns. Their values are in saved prompts and in the browser's state, so they can't change.
- Saved prompts are in the browser: IndexedDB version 1 (`static/store.js`) or `iguana-data/prompts.json` in the chosen
  folder (`static/store-folder.js`). They move and export with the gallery (`ui/transfer.py`).
- Iguana never talks to a text model. KoboldCPP is on the same network as `koboldcpp:5001`, one request at a time, shared with
  the other apps. NPC Maker calls its `/v1/chat/completions` and reads JSON out of the answer
  (`services/kobold.py`, `services/creator.py`); its style fields and guards are in `services/style_maker.py`.
- Must not change: Person, Refine, Edit and Animate; Generate with no style picked; saved prompts; no text model needed to run Iguana.

## Decisions

- **D-1: The AI writes the prompt when asked, and you can edit it before Generate.** With no text model, or before
  you press the button, a fixed template joins subject and style. (user)
- **D-2: A style belongs to one model type,** and the list shows those of the model you picked. "Copy to another model
  type" has the AI adapt one. (user)
- **D-3: The dropdowns stay, folded away under a style, and replace that part of it.** Art style replaces the medium,
  Setting the setting, Lighting the lighting, and Camera the shot, the angle or the lens, by the group the value is in. Eyes, expression,
  outfit, pose and focus are added to the subject. (user; the mapping is Claude's)
- **D-4: Styles you make are kept with your gallery, on your computer.** Iguana ships starters that everyone
  sees and nobody can change; Copy makes one yours. Styles are in Export and Import, and one can be saved as a file. (user)
- **D-5: What you see is what is sent.** Generate sends the text in the prompt box. While it is the template's text it follows every
  change. Once the AI or you have written it, it stays, and a note says when the subject, style or dropdowns
  have changed since, with "Write again" and "Use the simple version". (Claude)
- **D-6: What a model type needs is one record in one file:** phrases or sentences, how long, the common faults for its negative (D-16), and the
  instructions for the AI. A test fails when a type in `BASES` has none, so a new model can't be added without it. (Claude)
- **D-7: A style's size always applies; its steps and CFG only with the model file it was made for.** Within SDXL a
  lightning model wants 6 steps and another 35, so another file keeps its own numbers. (Claude)
- **D-8: Pony is SDXL with its score tags added by code** (`score_9, score_8_up, score_7_up`), when the file name says
  Pony. It is not a type of its own. (Claude)
- **D-9: The AI keeps to what you asked.** Most of the subject's own words must be in its prompt, or it is asked once more, and
  then the simple version is used and the page says so. It names no artist you didn't name, and adds nothing sexual you didn't write;
  it writes nothing sexual about anyone who is or may be under 18, whatever is asked. The first three are checked or asked
  for in the instructions; code can't prove the last two, so you still read the prompt. (Claude)
  **Removed 2026-12-30 at the user's request**, but for the sexual-content checks (D-19): the AI may stray and may name artists.
- **D-10: Changing to another model type keeps the look where it can:** a starter becomes the same starter for that type. With one of
  your own, the style is put to "None", and the page offers to copy it to that type. (Claude)
- **D-11: A picture remembers its style, subject and final text,** so Reuse settings puts all three back, and the negative. If the style is gone, the
  final text is still used. A saved prompt holds the subject and dropdowns as now, not the style. (Claude)
- **D-12: Writing doesn't wait for the picture queue,** so you can write the next prompt while one is drawn. Both use the
  card, so each is slower meanwhile. One request at a time goes from Iguana to the text model. (Claude)
- **D-13: SD 1.5 can have styles but gets no starters.** It is the oldest type, and every starter has to be tuned and
  looked at. (Claude)
- **D-14: Styles get a browser database of their own** (`iguana_styles`). Adding them to the gallery's would raise its version,
  and an older Iguana could then no longer open the gallery. (Claude)
- **D-15: The AI writes the negative prompt too,** in the same answer, for this subject in this style: a photo keeps out "illustration,
  3D render", a painting doesn't, and a full-body shot keeps out "cropped, close-up". It shows in the Negative prompt box, editable, and D-5 holds for it as well. (user asked
  for it; the rest is Claude's)
- **D-16: A negative is three parts joined by code:** a short list of common faults for the model type, the style's own negative, and
  what the AI adds. Anything the prompt itself asks for is taken out, so the two never fight. The simple version has the first two. (Claude)
- **D-17: Whether a negative is used depends on the model file, not only its type,** as `config_for()`'s `neg` says today. SDXL, SD 1.5, FLUX.2
  Klein base and Z-Image base read one. FLUX.1, FLUX.2 Klein, FLUX.2 Dev and Z-Image Turbo don't: there the AI isn't asked for one, the box is hidden as now,
  and what must be avoided is said in the prompt as what should be there instead ("empty street", not "no people"). (Claude)

## Open questions

- **Q-1:** Are the starters good, and which should go or change? The user decides at S-6 from sample pictures. Nothing before S-6 waits for it.

## Steps

### [x] S-1: What a style is, and the simple prompt made from one
- Files: `appcode/ui/style_doc.py` (new; nothing browser-only in it, so the server uses it too), `tests/test_style_doc.py` (new)
- Interfaces: `check(doc) -> doc` or `StyleError(field, message)`; `TYPES[base]` (D-6); `compile(subject, style, extras, checkpoint)
  -> {"positive", "negative"}`; `overrides(fields) -> (style changes, extras)` for D-3. A style:
  ```
  {"schema": "iguana.image_style", "v": 1, "id", "name", "base": "SDXL", "look": "" (a starter's key),
   "medium", "shot", "angle", "lens", "depth", "film", "setting", "lighting": [], "palette": [], "mood": [], "detail": [],
   "negative", "settings": {"width", "height", "checkpoint", "steps", "cfg"}}
  ```
- Values: name 60 characters, texts 300, lists 12 of 80, negative 1500, subject 2000, final prompt 4000. Sizes 256–2048 in steps
  of 64. Phrases: subject first, within about 70 tokens with the shot, then the rest. Sentences: medium and shot with the subject, then setting,
  light, camera, mood and colours. Empty fields leave nothing behind. `medium` is where the kind of photo goes ("street documentary photograph").
- Check: `pytest tests/test_style_doc.py`: golden prompts for each type; every type in `BASES` has a record; each dropdown value lands in the
  right field; the subject is within the first 70 tokens for SDXL; Pony's tags; a negative only for
  the files that read one (D-17), with nothing in it that the prompt asks for (D-16).
- Needs: nothing
- Ticket: #52
- Done 2026-12-30: pytest tests/test_style_doc.py → 40 new tests passed; the whole suite 429 passed.

### [x] S-2: Styles kept in the browser or the folder
- Files: `appcode/static/store.js`, `appcode/static/store-folder.js`, `appcode/ui/store.py`, `appcode/ui/transfer.py`, `tests/browser.py`
- Interfaces: store `styles()`, `saveStyle(doc)`, `removeStyle(id)`; IndexedDB `iguana_styles`, version 1, store `styles` (key `id`; D-14); the
  folder has `iguana-data/styles.json`. An export has `styles.json`; import also takes one style's `.json`.
- Values: 200 styles, 20 KB each. An imported style with a taken id and other content is added under a new id.
- Check: `tests/browser.py`, for both places: add, change, delete, reload; moving to a folder; export and import; the
  gallery's database stays at version 1; an export from before styles still imports; a damaged `styles.json` is never overwritten.
- Needs: S-1
- Ticket: #53
- Done 2026-12-30: tests/browser.py → all checks pass, 5 new ones for styles (both places, move, damaged file, export and import); pytest 429 passed.

### [x] S-3: The server writes prompts and styles with the text model
- Files: `services/writer.py` (new), `appcode/bff/writer.py` (new), `run-podman.sh`, `tests/test_writer.py` (new, with a stand-in for KoboldCPP)
- Interfaces: BFF `Writer.status() -> {"ok", "running", "model"}`; `write(subject, style, extras, checkpoint) -> {"ok", "prompt", "negative", "by": "ai"|"simple",
  "note"}`; `make(description, base) -> {"ok", "style"}`; `adapt(style, base) -> {"ok", "style"}`. All answers pass `style_doc.check`.
- Values: `IGUANA_TEXT_URL`, default `http://koboldcpp:5001`, empty turns the AI off. `/v1/chat/completions`, temperature 0.6 for prompts and
  0.4 for styles, 500 and 700 tokens, 120 s limit, and 30 s to wait for Iguana's own turn before "The text model is busy." Prompts are never logged.
  "Keeps the subject" means half of its words of 4 letters or more, by stem (of 3, if it has fewer than three such). It was 60% until S-8.
- Check: `pytest tests/test_writer.py`: a good answer; one with text around the JSON; reasoning in `<think>`; a dropped subject is retried once, then simple; a negative that names
  the subject or the medium loses those words; no negative asked for or returned for a file that reads none; a missing one falls back to the simple one's;
  an artist's name goes unless the user wrote it; too-long fields are cut; down, slow and busy give a plain message and the simple prompt.
- Needs: S-1
- Ticket: #54
- Done 2026-12-30: pytest → 460 passed, 31 of them new (stand-in for KoboldCPP: good, wrapped, bad, slow, busy, down and off). Not yet tried on the real model: that is S-6.

### [x] S-4: Pick a style, type a subject, read the prompt
- Files: `appcode/ui/styles.py` (new), `appcode/ui/sidebar.py`, `appcode/ui/panels.py`, `appcode/iguana.py`, `appcode/static/iguana.css`,
  `styles/starters.json` (new, one look for each type to start with), `appcode/bff/writer.py` (`starters()`), `Containerfile`, `tests/browser.py`
- Values: in Generate, top to bottom: "Image style" (None, Yours, Starters), "Subject", "Write prompt", "Prompt" (editable), "Negative prompt" for the
  models that read one (editable; with a style it is here, not in the bar above), then the
  dropdowns, folded when a style is picked. With "None" the sidebar is exactly as now, and your own negative is back as you left it. Other modes never show the style. Picking a
  style sets its size (D-7). Without a text model, "Write prompt" is off and says why.
- Check: `tests/browser.py`: the simple prompt follows the subject; Write prompt fills the box; an edit survives a change of subject, with the note; the graph sent
  to the stand-in ComfyUI has exactly the text in both boxes; a dropdown replaces its part; changing model type (D-10); Reuse settings, also with the
  style deleted; None gives today's prompt byte for byte; Person and Refine are unchanged. Screenshots looked at.
- Needs: S-2, S-3
- Ticket: #55
- Done 2026-12-30: tests/browser.py → all checks pass, 5 new ones for styles in the page; pytest 461 passed; screenshots looked at.

### [x] S-5: Make, change and copy styles
- Files: `appcode/ui/style_editor.py` (new), `appcode/ui/styles.py`, `appcode/static/iguana.css`, `tests/browser.py`
- Values: "New style" asks for a description ("grainy 1970s street photo, full body, wide lens") and opens the AI's draft in the editor, unsaved;
  "Blank" skips the AI. The editor has every field in plain words, "Use the current size and settings", Save, Copy, Copy to another model
  type, Save as file, and Delete (asks). Starters open read-only, with Copy. Closing with unsaved changes asks.
- Check: `tests/browser.py`: make with AI, change, save, use, copy to another type, delete, export one and import it; a starter can't be changed; no text
  model: Blank still works. Screenshots looked at.
- Needs: S-4
- Ticket: #56
- Done 2026-12-30: tests/browser.py → all checks pass, 1 new one for the editor; pytest 461 passed; screenshots looked at, also at phone width.

### [x] S-6: The starters, judged on real pictures
- **Uses the graphics card and the text model: ask first,** and at a time the user picks. Nothing to undo.
- Files: `styles/starters.json`
- Values: eight looks, each written for FLUX.2, Z-Image, FLUX and SDXL: Editorial portrait (head and shoulders, 85mm), Full-body fashion
  (50mm), Street documentary (35mm, candid), Cinematic film still (wide), Landscape at golden hour (wide), Product macro (100mm), Painted
  fantasy illustration, Anime key art.
- Check: one picture for each of the 32 with a fitting subject, on a page the user looks through (Q-1); for five short
  subjects, the AI's prompt next to the simple one, with pictures from the same seed; on SDXL also with and
  without the AI's part of the negative. Times written down.
- Needs: S-5
- Ticket: #57
- Done 2026-12-30: 73 pictures without errors, all 17 prompts written by the AI; the user looked through them: "those are excellent". Times and findings are in the plan.

### [x] S-9: A style guide in the app
- Changed 2026-12-30: the guide is now the **Styles** screen, with a card and a window per style; the user found the panel a poor
  design and asked for the look Whimsy and npc_maker share.
- Added 2026-12-30 at the user's request ("add this to the app as a user reference and summarize each style as a guide"). Built before S-7 is ticked.
- Files: `appcode/ui/style_guide.py` (new), `appcode/static/samples/*.webp` (S-6's pictures, made smaller), `appcode/ui/styles.py`, `appcode/ui/common.py`,
  `appcode/static/iguana.css`, `tests/test_style_doc.py`, `tests/browser.py`, `docs/wiki/prompts.md`
- Values: a "Guide" button by the style list opens it. For each starter: a summary, what it is good for, a tip, its shot, lens and light, the subject used,
  a picture for each model type with the picked model's marked, and "Use this style". Below, three subjects as the simple version and as the AI's,
  on FLUX.2 and SDXL. Pictures load as they are scrolled to, 3 MB at most in all.
- Check: a test that every look has a text and every picture is there; `tests/browser.py`: open it, use a style from it, close it; at phone width; screenshots looked at.
- Needs: S-6
- Ticket: #60
- Done 2026-12-30: tests/browser.py → all checks pass, 1 new one for the guide; pytest 462 passed; screenshots looked at, also at phone width. 44 pictures, 1.4 MB.

### [x] S-7: Documentation
- Files: `README.md`, `CLAUDE.md` (with "a new model type needs" gaining D-6's record), `docs/wiki/prompts.md`, `docs/wiki/modes.md`, `docs/wiki/models.md`,
  `docs/wiki/architecture.md`, `docs/wiki/getting-started.md` (the setting)
- Check: each says what the page does; `docs/publish-wiki.sh --out <dir>` builds.
- Needs: S-6
- Ticket: #58
- Done 2026-12-30: README, CLAUDE.md and six wiki pages say what the page does; docs/publish-wiki.sh --out builds 10 pages. Published after the merge.

### [ ] S-8: Installed and tried
- **Changes a running service: ask first.** Undo: tag the current image first and start it again; the older version
  ignores the styles and leaves them where they are (D-14).
- Check: on the live page, write and generate with one starter for each installed type, and make one style from a description.
- Needs: S-7
- Ticket: #59
- Comes after the merge, so its result is written on the issue. The user agreed to it on 2026-12-30.

## Likely failures

1. The text model ignores the format or adds chatter → the JSON is found in it, else one retry, else the simple prompt with a note → S-3
2. The text model is in use by another app for a minute → "Writing…" can be closed, and Generate works with the simple prompt meanwhile → S-3, S-4
3. The AI's prompt is too long for SDXL, and the subject gets lost → the subject comes first and the length is limited by type → S-1, S-3
4. A style file from someone else holds wrong or oversized fields, or markup in its name → it is refused naming the field, and names are shown as text → S-1, S-2
5. A style's words fight a dropdown ("close-up" and "full body") → the dropdown replaces, never adds → S-1

## Not doing

Refine, Person, Edit and Animate; styles from an example picture; the content hub; sharing on the server; LoRAs in a style; a preview picture
for each style; stopping the text model halfway; several prompts to choose from.

## Decided while building

- **D-18: "Full body" under Focus sets the shot,** though D-3 adds Focus to the subject. Added to a style's close-up it would fight it
  (likely failure 5). A framing picked under Camera wins over it. Cost if wrong: one dropdown value acts on the style instead of the subject. (Claude)
- **D-19: Two of D-9's rules are also checked by code,** with word lists: an answer with sexual words the user didn't write is not used, and
  nothing is written when words for someone under 18 and sexual words come together, in the request or in the answer. The loaded model is an
  uncensored one, so asking it isn't enough. Cost if wrong: a harmless mix of words is refused, and the user writes that prompt themselves. (Claude)
- **D-20: A style made by the AI gets a portrait, landscape or square size,** from what the AI says of the format; the sizes are Iguana's.
  Cost if wrong: the user changes two numbers. (Claude)
- **D-21: Copying a style to another model type works without the AI too,** word for word, and says so. The words suit any type; only the
  template around them differs. Cost if wrong: none. (Claude)
- **D-22: The starters are in `appcode/ui/starters.py`,** as data next to the dropdowns' (`ui/modifiers.py`), not in `styles/starters.json`. The page
  has them without asking the server, and the Containerfile needs no change. All eight looks are there from S-4; S-6 judges them. Cost if wrong: none. (Claude)
- **D-23: Writing is a stream with a heartbeat, not a plain call.** pytincture ends a plain call after 30 seconds on the server and 35 in the
  page, and an answer may take minutes while a picture is drawn. Cost if wrong: none. (Claude)
- **D-24: With a style, an empty negative is sent empty.** Without one, the server puts its default negative there, as before; with one, that
  would break D-5. Cost if wrong: a user who empties the box gets a picture without any negative, as they asked. (Claude)
- **D-25: The AI adds at most 12 terms to a negative, and only for what is likely to go wrong.** Found in S-6: it wrote up to 25, some against
  the picture itself ("indoor lighting" for an interior). Cost if wrong: a useful thirteenth term is lost. (Claude)
- **D-26: Styles and the AI say how light falls, and name no equipment; the painted look says "illustration", not "book cover".** Found in S-6: the
  lamp and gibberish titles were drawn. Cost if wrong: none. (Claude)

S-6 so far (2026-12-30): 73 pictures drawn without errors, 16 of them again after D-26, which removed the lamps and titles. All 17 prompts were
the AI's, none the simple version, 10 to 14 s each; a style took 20 s. A picture took about 11 s on FLUX.2 Klein, 24 s on Z-Image Turbo
and FLUX.1 schnell, 34 s on Juggernaut XL. The AI's part of the negative changed little on SDXL in these five. The user judged them on 2026-12-30: "those are excellent" (Q-1).
- **D-27: When the AI can't write again, a prompt it wrote for the same subject and style stays, and so does one the user edited.** A simple one, or the AI's for another
  subject, is replaced by the simple version. Found in review, and corrected in S-8. Cost if
  wrong: none; "Use the simple version" still gives the simple version. (Claude)
- **D-28: A subject in another language is recognised by its small words or letters,** and the AI returns it in English too, so the check that the
  prompt keeps the subject still works. Cost if wrong: such a subject gets the simple version. (Claude)
