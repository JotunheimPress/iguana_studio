# Writing prompts

[Wiki home](README.md) · User guide

The first card of the form is the prompt, for Generate, Person and Refine. Edit and Animate have
their own boxes instead (see [The five modes](modes.md)).

## Prompt first

You write the subject in the **prompt box**. The dropdowns below it only **add** to what you
wrote, and every one of them is off (`—`) by default, so a fresh session sends exactly what you
typed. The composed prompt is shown live under the box, so you always see what goes to the model.

## Image styles

In Generate, **Image style** at the top of the form holds the look of a picture: the kind of photo or medium, the shot
(close-up, full body, wide…), angle, lens, depth of field, film, setting, lighting, colors, mood and details, with a
size and a negative prompt. You type only the **subject**. With **None**, everything works as in the rest of this page.

1. Pick a style. The list has the styles for the type of model you picked: yours, and the starters Iguana comes with.
2. Type a subject, such as `an old fisherman mending a net`.
3. The **Prompt** box shows the two joined by a fixed template. Press **Write prompt** and a text model writes a fuller one,
   in the wording the image model understands, with a negative prompt to go with it.
4. Change what you like, and press Generate. **What is in the boxes is exactly what is sent.** An empty negative stays empty.

Good to know:

- **Your text stays.** Once the AI or you have written the prompt, changing the subject doesn't replace it. A note says when
  it no longer matches; **Write again** and **Use the simple version** make a new one.
- **The dropdowns replace parts of the style** for this picture: open **Change parts of the style**. A `close-up shot` takes the
  place of the style's shot. Expression, eyes, outfit, pose and focus are added to the subject.
- **The size always comes with the style.** Steps and CFG only do if the style was made with the very model file you use.
- **Another type of model:** a starter changes to its version for that type. For a style of yours, Iguana offers to copy it.
- **Read the prompt before you generate.** The AI writes freely: it may stray from your subject or name an artist. It adds
  nothing sexual you didn't write, and writes nothing sexual about anyone who is or may be under 18. The checks behind that aren't perfect.
- The AI needs a text model on the server (see [Settings](getting-started.md#settings)). Without one, everything but
  **Write prompt** still works.

### The starters

**Styles** in the menu shows every style as a card, for one type of model at a time. Click a card for its own window: for a starter,
a sample from every model type, what it is good for and a tip for the subject. **Use** picks it, and a model of its type if
yours is another. **How this picture was made** has the model and where to get it, the files it needs, the full prompt and negative,
the settings and the seed, each text with a **Copy** button. **Recreate this picture** fills in the form with all of it: with the
same model you get the same picture. Under **What each part of the prompt does**, see which words to change for your own version. New styles are made there too, and **What the AI adds** compares the simple version with the AI's prompt.

| Starter | What it gives | Good for |
|---|---|---|
| Editorial portrait | Head and shoulders, soft side light, plain grey background | Faces, profile pictures, character headshots |
| Full-body fashion | Head to toe with shoes, in a bright empty room | Outfits, costumes, character sheets |
| Street documentary | An unposed moment on a street, surroundings in focus, a little grain | People at work, markets, daily life |
| Cinematic film still | A wide, dark frame with haze, teal against amber | Night scenes, suspense, story moments |
| Golden-hour landscape | A wide view in low sun, long shadows, mist far off | Nature, travel, backdrops |
| Product macro | One object close up on plain grey | Objects, jewellery, food, props |
| Painted fantasy | A full figure in a vast landscape, in oils | Heroes, monsters, game and story scenes |
| Anime key art | Clean lines, cel shading, strong color, movement | Characters in action |

There are starters for FLUX.2, Z-Image, FLUX.1 and SDXL, not for SD 1.5.

### Making your own

**New** asks you to describe a look (`grainy 1970s street photo, full body, hard afternoon sun`) and the AI fills in a draft;
**Start blank** skips it. **Edit** opens the picked style. There you can also:

- tie it to the current size, model file, steps and CFG;
- **Copy** it, also to another type of model, with the AI rewording it;
- **Save as file**, to share it. **Import** in the gallery's bar takes the file in.

Starters can't be changed, but a copy can. Your styles are kept with your gallery, and are in its export.

## The modifiers

| Dropdown | Choices | Groups |
|---|---|---|
| Art style | 18 | Photographic · Digital & cinematic · Illustration · Traditional media |
| Setting | 29 | Studio & interior · Outdoor & nature · Urban · Fantasy & sci-fi |
| Lighting | 25 | Natural · Studio · Dramatic & cinematic · Coloured & artificial |
| Camera | 20 | Framing · Angle · Lens |
| Clothing | 36 | Casual · Formal · Costume & genre · Swim & active · Lingerie & revealing · Undressed |
| Pose | 30 | Standing · Seated & reclining · Action · Intimate |
| Focus | 14 | Portrait · Body · Explicit |
| Expression | 24 | Warm · Composed · Distressed · Sensual |
| Eye colour | 15 | Natural · Striking |

Explicit choices sit in their own clearly labelled group at the end of a list.

Some tips:

- **Film-stock styles are the strongest realism words** on photographic SDXL models:
  `35mm film photography`, `analog photograph`, `candid snapshot` change grain and colour, not
  just the label.
- **Genres are places, under Setting**: `in a neon-lit cyberpunk alley`, `in a gothic
  cathedral`. That way they don't fight the art style.
- **Lighting uses real photographic names** (`Rembrandt lighting`, `chiaroscuro`, `high key`),
  which models know from their training captions.
- Nothing stops two dropdowns contradicting each other (`moonlight` in a kitchen). Settle it in
  the prompt box.

## The order the prompt is built in

The parts are joined in a fixed order, your text first, because models weigh early words more:

your text → expression → eye colour → clothing (`wearing …`) → setting → lighting → art style →
camera → pose → focus

The order is fixed in code. It doesn't follow the order of the dropdowns on screen.

## The negative prompt

Generate and Refine have a negative prompt for models that use one (SD 1.5, SDXL, Z-Image base,
FLUX.2 Klein base). It is hidden for the models that ignore it.

## Saved prompts

The row under the Prompt heading saves and reloads prompts:

- **Save** asks for a name. Re-using a name overwrites it, after a confirm.
- Picking a saved prompt loads it. If the form already holds something different, it asks
  first.
- **✕** deletes the selected one.

A saved prompt is the prompt box, the nine dropdowns and the negative prompt. It deliberately
doesn't include the model, the image style, LoRAs or numbers, so loading a prompt never swaps your model. Saved
prompts are kept with your gallery, in your folder or in the browser (see
[Where your images are](gallery.md#where-your-images-are)), so another browser has its own. A saved dropdown value that no longer exists comes back as `—`.

To get back everything an image was made with, model, style and numbers included, use **Reuse
settings** on that image instead (see [Results and the gallery](gallery.md#reuse-settings)).

## What is remembered

Your current prompt, mode, model, LoRA stack and every mode's numbers are kept in the
browser's local storage and come back on the next visit, in that browser.
