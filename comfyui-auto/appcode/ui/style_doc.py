"""An image style, and the simple prompt made from one (IMAGE_STYLES_PLAN.md S-1).

A style is the look of a picture (kind of photo or medium, shot, lens, light, colors…) for one model
type. `compile` joins it with a subject by a fixed template: same input, same prompt, no text model.
The page and the server both use this file, so nothing here may need a browser (or `ui.*` at import).

A new model type in workflows/defaults.py `BASES` needs a record in `TYPES`; a test holds that.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

SCHEMA, VERSION = "iguana.image_style", 1
NAME_MAX, TEXT_MAX, LIST_MAX, ITEM_MAX = 60, 300, 12, 80
NEGATIVE_MAX, SUBJECT_MAX, PROMPT_MAX = 1500, 2000, 4000
FIRST_TOKENS = 70            # CLIP reads 77 at a time and weighs the first ones most
SIZE_MIN, SIZE_MAX, SIZE_STEP = 256, 2048, 64

TEXT_FIELDS = ("medium", "shot", "angle", "lens", "depth", "film", "setting")
LIST_FIELDS = ("lighting", "palette", "mood", "detail")
LABELS = {
    "name": "Name", "base": "Model type", "medium": "Kind of picture", "shot": "Shot", "angle": "Angle",
    "lens": "Lens", "depth": "Depth of field", "film": "Film or finish", "setting": "Setting",
    "lighting": "Lighting", "palette": "Colors", "mood": "Mood", "detail": "Details",
    "negative": "Negative prompt", "width": "Width", "height": "Height", "steps": "Steps", "cfg": "CFG",
}


@dataclass(frozen=True)
class Type:
    """What one model type needs of a prompt."""
    wording: str             # "phrases" or "sentences"
    words: tuple             # (fewest, most) words to ask the AI for
    faults: str              # what any negative for it keeps out
    guide: str               # told to the AI
    size: int = 1024


_CLIP_GUIDE = ("Write short descriptive phrases separated by commas, not sentences. Put the subject and what it is "
               "doing first, then the shot, then the kind of picture, setting, light, lens and mood. "
               "The first 50 words count most.")
_CLIP_FAULTS = ("low quality, lowres, jpeg artifacts, watermark, signature, text, deformed, bad anatomy, "
                "extra limbs, extra fingers, malformed hands")
_PROSE_FAULTS = "low quality, jpeg artifacts, watermark, signature, text, deformed, extra fingers"

TYPES = {
    "FLUX.2": Type("sentences", (60, 140), _PROSE_FAULTS,
                   "Write flowing, concrete sentences, as if describing a finished picture to someone who can't see it. "
                   "Start with the kind of picture, the shot and the subject. Then the setting, the light and where it "
                   "comes from, the camera, and the colors. No keyword lists."),
    "Z-Image": Type("sentences", (80, 180), _PROSE_FAULTS,
                    "Write precise, factual sentences. Start with the kind of picture, the shot and the subject. Then "
                    "say what is where in the frame, materials and textures, the light, and the colors. "
                    "No keyword lists and no praise such as 'masterpiece'."),
    "FLUX": Type("sentences", (60, 140), _PROSE_FAULTS,
                 "Write natural, concrete sentences. Start with the kind of picture, the shot and the subject. Then the "
                 "setting, the light, the lens and the mood. No keyword lists and no praise such as 'masterpiece'."),
    "SDXL": Type("phrases", (35, 75), _CLIP_FAULTS, _CLIP_GUIDE),
    "SD 1.5": Type("phrases", (25, 55), _CLIP_FAULTS, _CLIP_GUIDE, 512),
}

PONY_TAGS = "score_9, score_8_up, score_7_up"
PONY_FAULTS = "score_6, score_5, score_4"


class StyleError(ValueError):
    """A style that can't be used; `field` is the one at fault ("" for the whole document)."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


# ── The document ─────────────────────────────────────────────────────────────

def new_id() -> str:
    return uuid.uuid4().hex


def one_line(v) -> str:
    return " ".join(str(v).split())


def _text(doc: dict, field: str, limit: int) -> str:
    v = doc.get(field)
    if v is None:
        return ""
    if not isinstance(v, str):
        raise StyleError(field, f"{LABELS[field]} must be text.")
    v = one_line(v)
    if len(v) > limit:
        raise StyleError(field, f"{LABELS[field]} is too long (at most {limit} characters).")
    return v


def _list(doc: dict, field: str) -> list[str]:
    v = doc.get(field)
    if v is None:
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise StyleError(field, f"{LABELS[field]} must be a list of texts.")
    out = [x for x in (one_line(x) for x in v) if x]
    if len(out) > LIST_MAX:
        raise StyleError(field, f"{LABELS[field]} has too many entries (at most {LIST_MAX}).")
    if any(len(x) > ITEM_MAX for x in out):
        raise StyleError(field, f"An entry in {LABELS[field]} is too long (at most {ITEM_MAX} characters).")
    return out


def _number(settings: dict, field: str, low, high, whole: bool):
    v = settings.get(field)
    if v is None or v == "":
        return None
    try:
        if isinstance(v, bool):
            raise ValueError
        n = float(v)
        if not low <= n <= high or (whole and n != int(n)):
            raise ValueError
    except (TypeError, ValueError):
        raise StyleError(field, f"{LABELS[field]} must be a {'whole ' if whole else ''}number "
                                f"from {low} to {high}.") from None
    return int(n) if whole else round(n, 2)


def _settings(doc: dict, base: str) -> dict:
    s = doc.get("settings") or {}
    if not isinstance(s, dict):
        raise StyleError("settings", "The settings can't be read.")
    out = {}
    for side in ("width", "height"):
        n = _number(s, side, SIZE_MIN, SIZE_MAX, True)
        if n is not None and n % SIZE_STEP:
            raise StyleError(side, f"{LABELS[side]} must be a multiple of {SIZE_STEP}.")
        out[side] = n or TYPES[base].size
    ckpt = s.get("checkpoint") or ""
    if not isinstance(ckpt, str) or len(ckpt) > 200:
        raise StyleError("settings", "The model file's name can't be read.")
    out["checkpoint"] = one_line(ckpt)
    out["steps"] = _number(s, "steps", 1, 150, True)
    out["cfg"] = _number(s, "cfg", 0.1, 100, False)
    return out


def check(doc) -> dict:
    """A clean copy with every field present, or StyleError. Unknown fields are left out."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise StyleError("", "That is not an Iguana image style.")
    if doc.get("v") != VERSION:
        raise StyleError("", "That style was made by another version of Iguana, which this one can't read.")
    base = doc.get("base")
    if not isinstance(base, str) or base not in TYPES:
        raise StyleError("base", "That style is for a model type this Iguana doesn't know.")
    ident = doc.get("id")
    if not isinstance(ident, str) or not re.fullmatch(r"[a-z0-9-]{1,64}", ident):
        raise StyleError("id", "That style has no usable id.")
    look = doc.get("look") or ""
    if not isinstance(look, str) or not re.fullmatch(r"[a-z0-9-]{0,40}", look):
        raise StyleError("look", "That style can't be read.")
    name = _text(doc, "name", NAME_MAX)
    if not name:
        raise StyleError("name", "Give the style a name.")
    return {"schema": SCHEMA, "v": VERSION, "id": ident, "name": name, "base": base, "look": look,
            **{f: _text(doc, f, TEXT_MAX) for f in TEXT_FIELDS},
            **{f: _list(doc, f) for f in LIST_FIELDS},
            "negative": _text(doc, "negative", NEGATIVE_MAX),
            "settings": _settings(doc, base)}


def blank(base: str, name: str = "New style") -> dict:
    return check({"schema": SCHEMA, "v": VERSION, "id": new_id(), "name": name, "base": base})


# ── The sidebar's dropdowns over a style (D-3) ───────────────────────────────

def overrides(fields: dict) -> tuple[dict, list[str]]:
    """(what replaces parts of the style, what is added to the subject), from the dropdowns' values."""
    from ui.modifiers import SECTIONS

    def val(key):
        return one_line(fields.get(key) or "")
    changes, extras = {}, []
    if val("f-style"):
        changes["medium"] = val("f-style")
    if val("f-setting"):
        changes["setting"] = val("f-setting")
    if val("f-lighting"):
        changes["lighting"] = [val("f-lighting")]
    focus, camera = val("f-focus"), val("f-camera")
    if focus == "full body":                 # a shot, though it sits under Focus
        changes["shot"], focus = "full body shot", ""
    if camera:
        groups = next(f[2] for _, fs in SECTIONS for f in fs if f[0] == "f-camera")
        group = next((g for g, opts in groups if any(v == camera for v, _ in opts)), "Framing")
        part = {"Framing": "shot", "Angle": "angle", "Lens": "lens"}[group]
        changes["depth" if camera == "shallow depth of field" else part] = camera
    if val("f-expression"):
        extras.append(val("f-expression"))
    if val("f-eyes"):
        extras.append(val("f-eyes") + " eyes")
    if val("f-clothing"):
        extras.append("wearing " + val("f-clothing"))
    extras += [v for v in (val("f-pose"), focus) if v]
    return changes, extras


# ── The simple prompt ────────────────────────────────────────────────────────

_PLACE = re.compile(r"(?i)(in|on|at|by|under|inside|outside|aboard|against|near|beside|among|along|above|below|"
                    r"beneath|between|before|behind|within|over|underwater)\b")


def _bare(text) -> str:
    return one_line(text or "").strip(" ,.;:")


def tokens(text: str) -> int:
    """About what CLIP counts: each word and each mark. Rare words are more, so this errs short."""
    return len(re.findall(r"[A-Za-z]+|\d+|[^\sA-Za-z\d]", text or ""))


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _phrases(subject: str, s: dict) -> list[str]:
    shot = _bare(s["shot"])
    # The shot is within CLIP's first chunk either way; a long subject would push it out.
    head = [subject, shot] if tokens(f"{subject}, {shot}") <= FIRST_TOKENS else [shot, subject]
    rest = [s["medium"], s["setting"], *s["lighting"], s["angle"], s["lens"], s["depth"], s["film"],
            *s["mood"], *s["palette"], *s["detail"]]
    return [p for p in [*head, *map(_bare, rest)] if p]


def _sentences(subject: str, s: dict) -> list[str]:
    medium, shot, setting = _bare(s["medium"]), _bare(s["shot"]), _bare(s["setting"])
    lead = ", ".join(p for p in (medium, shot) if p)
    first = re.sub(r"^(A|An|The)\b", lambda m: m.group(0).lower(), subject) if lead else subject
    camera = [p for p in map(_bare, (s["angle"], s["lens"], s["depth"], s["film"])) if p]

    def named(label, items):
        items = [p for p in map(_bare, items) if p]
        return f"{label}: {', '.join(items)}." if items else ""
    out = [_cap(f"{lead} of {first}" if lead else first) + "."]
    if setting:
        out.append(f"The scene is {setting}." if _PLACE.match(setting) else f"The setting is {setting}.")
    out += [named("Lighting", s["lighting"]), named("Camera", camera), named("Mood", s["mood"]),
            named("Colors", s["palette"]), named("Details", s["detail"])]
    return [p for p in out if p]


def is_pony(base: str, checkpoint: str) -> bool:
    return base == "SDXL" and "pony" in (checkpoint or "").lower()


def tagged(positive: str, base: str, checkpoint: str) -> str:
    """The prompt with the tags its model file needs in front (Pony's score tags, D-8)."""
    if positive and is_pony(base, checkpoint) and "score_9" not in positive:
        return f"{PONY_TAGS}, {positive}"
    return positive


def compile(subject: str, style: dict, extras=(), checkpoint: str = "", negative: bool = True) -> dict:  # noqa: A001
    """{"positive", "negative"} for a checked style. `negative` False: this model file reads none (D-17)."""
    base = style["base"]
    subject = ", ".join(p for p in [_bare(subject), *map(_bare, extras)] if p)
    if not subject:
        return {"positive": "", "negative": ""}
    phrases = TYPES[base].wording == "phrases"
    parts, glue = (_phrases, ", ") if phrases else (_sentences, " ")
    blocks = parts(subject, style)
    text = tagged(glue.join(blocks), base, checkpoint)
    while len(text) > PROMPT_MAX and len(blocks) > 2:      # the style's tail goes, never the subject
        blocks.pop()
        text = tagged(glue.join(blocks), base, checkpoint)
    text = text[:PROMPT_MAX]
    return {"positive": text,
            "negative": join_negative([style["negative"]], text, base, checkpoint) if negative else ""}


# ── The negative (D-16) ──────────────────────────────────────────────────────

def split_terms(text: str) -> list[str]:
    """The comma terms of a negative; a bracketed group such as "(a, b:1.2)" stays whole."""
    out, depth, cur = [], 0, ""
    for ch in text or "":
        if ch == "," and depth <= 0:
            out.append(cur)
            cur = ""
            continue
        depth += (ch == "(") - (ch == ")")
        cur += ch
    return [t for t in (one_line(t).strip(" .;") for t in [*out, cur]) if t]


def stem(word: str) -> str:
    """Enough to match "blurred" with "blurry", "painting" with "painted" and "smile" with "smiling"."""
    w = word.lower()
    for end in ("ings", "ing", "ies", "ed", "es", "s", "y"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            w = w[:-len(end)]
            break
    if len(w) > 3 and w[-1] == w[-2] != "e":
        w = w[:-1]
    return w[:-1] if len(w) > 3 and w[-1] == "e" else w


def _stems(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[^\W_]+(?:_\w+)*", text or "")]


def _asked_for(term: str, wanted: list[str]) -> bool:
    """Whether the prompt has this term's words in a row, and not as "no …" or "without …"."""
    t = _stems(term)
    return bool(t) and any(wanted[i:i + len(t)] == t and (i == 0 or wanted[i - 1] not in ("no", "not", "without"))
                           for i in range(len(wanted) - len(t) + 1))


def join_negative(parts, positive: str, base: str, checkpoint: str = "") -> str:
    """The type's common faults and `parts`, each term once, without anything the prompt asks for."""
    faults = [PONY_FAULTS] if is_pony(base, checkpoint) else []
    wanted, seen, out = _stems(positive), set(), []
    for term in (t for p in [*faults, TYPES[base].faults, *parts] for t in split_terms(p)):
        if term.lower() in seen or _asked_for(term, wanted):
            continue
        if len(", ".join([*out, term])) > NEGATIVE_MAX:
            break
        seen.add(term.lower())
        out.append(term)
    return ", ".join(out)
