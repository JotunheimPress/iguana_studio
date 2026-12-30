"""Prompts and image styles written by the text model on this machine (IMAGE_STYLES_PLAN.md S-3).

KoboldCPP at IGUANA_TEXT_URL, through its chat endpoint, so the loaded model's own template is used.
It is shared with other apps and may be off, busy or slow: nothing here is needed to make pictures,
and `write` always has the simple prompt (ui/style_doc.py) to give instead.

What people write is never logged. Whatever the model answers is checked here, not trusted.
"""
from __future__ import annotations

import json
import os
import re
import threading
import unicodedata

import requests

from appcode.ui import style_doc as sd
from services.models import config_for
from workflows.defaults import base_of

DEFAULT_URL = "http://koboldcpp:5001"
ANSWER_S = 120               # one answer
TURN_S = 30                  # waiting for Iguana's own turn; one request at a time (D-12)
WRITE_TOKENS, STYLE_TOKENS = 500, 700
DESCRIPTION_MAX = 2000
NEGATIVE_TERMS = 12          # of the AI's; it runs on, and each one weakens the others
KEEP = 0.5                   # of the subject's own words (D-9)

_turn = threading.Lock()


class WriterError(RuntimeError):
    """Nothing was written; the message is for the user."""


class Refused(WriterError):
    """Not something to write, whatever the text model would do."""


REFUSED = "The AI doesn't write sexual content about anyone who is or may be under 18."


def url() -> str:
    """Where the text model is; "" when it is turned off."""
    return os.environ.get("IGUANA_TEXT_URL", DEFAULT_URL).strip().rstrip("/")


def status() -> dict:
    if not url():
        return {"running": False, "model": "", "why": "Writing with AI is turned off on this machine."}
    try:
        r = requests.get(url() + "/api/v1/model", timeout=3)
        r.raise_for_status()
        name = str(r.json().get("result") or "").removeprefix("koboldcpp/")
    except (requests.RequestException, ValueError, AttributeError):
        return {"running": False, "model": "", "why": "The text model isn't running."}
    if name.lower() in ("", "inactive", "read only"):
        return {"running": False, "model": "", "why": "No text model is loaded."}
    return {"running": True, "model": name, "why": ""}


# ── Asking ───────────────────────────────────────────────────────────────────

def parse_json(answer: str) -> dict | None:
    """The first JSON object in the answer, whatever is written around it."""
    text = re.sub(r"(?s)<think>.*?</think>", "", answer or "")
    text = text.rpartition("</think>")[2]
    decoder, at = json.JSONDecoder(strict=False), text.find("{")
    while at != -1:
        try:
            out, _ = decoder.raw_decode(text, at)
            if isinstance(out, dict):
                return out
        except ValueError:
            pass
        at = text.find("{", at + 1)
    return None


def _ask(system: str, prompt: str, tokens: int, temperature: float) -> dict | None:
    """The model's JSON answer, None if it gave none, WriterError if it gave nothing at all."""
    if not url():
        raise WriterError("Writing with AI is turned off on this machine.")
    if not _turn.acquire(timeout=TURN_S):
        raise WriterError("The text model is busy.")
    try:
        r = requests.post(url() + "/v1/chat/completions", timeout=(5, ANSWER_S), json={
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "max_tokens": tokens, "temperature": temperature, "top_p": 0.9, "rep_pen": 1.05, "stream": False})
        if r.status_code == 503:
            raise WriterError("The text model is busy.")
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"]
    except requests.ReadTimeout:
        raise WriterError("The text model took too long.") from None
    except requests.ConnectionError:
        raise WriterError("The text model isn't running.") from None
    except (requests.RequestException, ValueError, LookupError, TypeError):
        raise WriterError("The text model gave no usable answer.") from None
    finally:
        _turn.release()
    return parse_json(text) if isinstance(text, str) else None


# ── What an answer may hold (D-9) ────────────────────────────────────────────

_ARTIST = re.compile(r"[\s,]*\b(?:in the (?:manner|style) of|style of|(?:work|art|artwork|painting|photograph|photo|"
                     r"illustration|painted|drawn|shot|photographed|illustrated|inspired|directed) by|à la|a la)\s+"
                     r"((?:[A-Z]\.|[A-Z][\w'’-]+)(?:\s+(?:van|von|de|da|del|di|la|le|[A-Z]\.|[A-Z][\w'’-]+))*)")
_LINK = {"with", "and", "or", "in", "at", "on", "from", "for", "but", "as", "to", "by", "while", "showing", "using", "under", "of"}
_TEN = "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen"
_AGE = rf"(?:1[0-7]|[1-9]|{_TEN})"
# "girl" and "boy" too: they may be under 18, and what is refused is only having the AI write it.
_YOUNG = re.compile(rf"(?i)\b(?:child(?:ren)?|kids?|bab(?:y|ies)|toddlers?|infants?|minors?|under-?age[d]?|teen(?:age[rd]?)?s?|"
                    rf"pre-?teens?|tweens?|school-?(?:girl|boy|kid|child)(?:s|ren)?|girls?|boys?|adolescents?|juveniles?|"
                    rf"(?:pre)?pubescent|(?:middle|high|elementary|primary)[- ]school(?:er)?s?|junior high|lolis?|lolitas?|shotas?|"
                    rf"{_AGE}[- ]?(?:years?|yrs?|y\.? ?o\b|y/o)|age[d]?[: ]+(?:of )?{_AGE})\b")
_SEXUAL = re.compile(r"(?i)\b(nud(e|es|ity)|naked|topless|undress(ed|ing)|lingerie|erotic\w*|sexual\w*|sexy|seductive\w*|"
                     r"sultry|sensual\w*|orgasm\w*|aroused|nipples?|breasts?|cleavage|panties|thong|genitals?|vagina\w*|"
                     r"penis\w*|puss(y|ies)|ass|porn\w*|nsfw|explicit|legs spread|doggie style|straddling|fetish\w*)\b")
_SMALL = {"with", "from", "that", "this", "into", "over", "under", "their", "there", "while", "some", "very",
          "have", "has", "the", "and", "for", "his", "her", "its", "are", "who", "which", "wearing"}


def _allowed(*texts: str) -> None:
    text = unicodedata.normalize("NFKC", " ".join(t for t in texts if t))
    text = re.sub("[\u2010-\u2015]", "-", text)            # typed or pasted dashes
    if _YOUNG.search(text) and _SEXUAL.search(text):
        raise Refused(REFUSED)


def no_artists(text: str, given: str) -> str:
    """The text without artists' names, except those the user wrote."""
    known = {w.lower() for w in re.findall(r"[\w'’-]+", given)}

    def drop(m):
        names = [w.lower().removesuffix("'s").removesuffix("’s") for w in m.group(1).split()]
        after = re.match(r"\s+([a-z]+)", m.string[m.end():])
        if names[-1] in known or names[0] == "art":          # the user's; "Art Deco"
            return m.group(0)
        if len(names) == 1 and after and after[1] not in _LINK:
            return m.group(0)                                # "in the style of Japanese woodblock prints"
        return ""
    return _ARTIST.sub(drop, text).strip(" ,;")


def keeps(subject: str, text: str) -> bool:
    """Whether most of the subject's own words are in the text."""
    words = [w for w in re.findall(r"[^\W\d_]+", subject.lower()) if w not in _SMALL]
    want = {sd.stem(w) for w in words if len(w) >= 4}
    if len(want) < 3:                                        # one reworded word of two is not a lost subject
        want = {sd.stem(w) for w in words if len(w) >= 3}
    have = {sd.stem(w) for w in re.findall(r"[^\W\d_]+", text)}
    return not want or len(want & have) >= KEEP * len(want)


# Words of other languages that are not English ones as well, and English ones that are not theirs.
_FOREIGN = set("un una unos unas el los las del con y en une le les des du au aux avec et dans sur ein eine einen einer der das und mit "
               "auf im uno il gli di che per um uma com em een het op med och og".split())
_ENGLISH = {"the", "of", "with", "and", "his", "her", "their", "from"}


def foreign(subject: str) -> bool:
    """Whether the subject looks like another language than English: its words can't be looked for in the prompt."""
    words = set(re.findall(r"[^\W\d_]+", subject.lower()))
    return not words & _ENGLISH and (bool(words & _FOREIGN) or not subject.isascii())


def reads_negative(checkpoint: str, base: str) -> bool:
    """D-17: by the model file; FLUX.1 never does."""
    return base != "FLUX" and config_for(checkpoint, base).get("neg", True) is not False


# ── A prompt ─────────────────────────────────────────────────────────────────

_RULES = """- Keep everything the user says about the subject. Don't change who or what it is, or what it is doing.
- Add concrete visible detail that fits: textures, clothing, surroundings, light. Don't add other main subjects.
- Say how the light falls; don't name lamps, softboxes, cameras on stands or other studio equipment.
- Name no artist, photographer, brand or real person that the user didn't name.
- Add nothing sexual that the user didn't write. Never write anything sexual about someone who is or may be under 18.
- Answer with one JSON object and nothing else."""


def _style_lines(style: dict) -> str:
    out = []
    for f in (*sd.TEXT_FIELDS, *sd.LIST_FIELDS):
        v = style[f] if isinstance(style[f], str) else ", ".join(style[f])
        if v:
            out.append(f"{sd.LABELS[f]}: {v}")
    return "\n".join(out) or "(no particular style)"


def _write_prompt(subject: str, style: dict, extras: list[str], negative: bool, again: bool, translate: bool) -> str:
    t = sd.TYPES[style["base"]]
    first = '"english_subject": "the subject above, translated word for word into English", ' if translate else ""
    parts = [f"Subject: {subject}"]
    if extras:
        parts.append("The subject also has: " + ", ".join(extras))
    parts += ["Style:\n" + _style_lines(style),
              f"Write the prompt in {t.words[0]} to {t.words[1]} words, in English. {t.guide}\n"
              "Use the whole style, above all its shot: it says how much of the subject is in the frame."]
    if negative:
        parts.append("Also write a negative prompt: 4 to 10 short comma-separated terms, only for what is likely to go wrong "
                     "with this subject in this picture: a wrong shot (for a full body: cropped, close-up), wrong anatomy or "
                     "parts, things that don't belong there. Not the opposite of the light, colors or mood, nothing that is in "
                     "the prompt or could be in the picture, and no \"no\" or \"without\"."
                     + (f" Already covered: {style['negative']}." if style["negative"] else ""))
        parts.append('{' + first + '"prompt": "...", "negative": "..."}')
    else:
        parts.append("This model ignores negative prompts. If something must stay out, say what is there instead: "
                     "\"an empty street\", not \"no people\".")
        parts.append('{' + first + '"prompt": "..."}')
    if again:
        parts.append(f"Your last answer lost the subject or added something not allowed. The prompt must be about: {subject}")
    return "\n\n".join(parts)


def write(subject: str, style: dict, extras=(), checkpoint: str = "") -> dict:
    """{"prompt", "negative", "by": "ai" | "simple", "why" it is the simple one}. `style` has the dropdowns' changes in it.
    Raises StyleError for an unusable style, Refused for what is not written, WriterError with no subject."""
    style = sd.check(style)
    subject, base = sd.one_line(subject or ""), style["base"]
    extras = [sd.one_line(e)[:sd.ITEM_MAX] for e in extras if isinstance(e, str)][:10]
    if not subject and not extras:
        raise WriterError("Write a subject first.")
    if len(subject) > sd.SUBJECT_MAX:
        raise WriterError(f"The subject is too long (at most {sd.SUBJECT_MAX} characters).")
    if checkpoint and base_of(checkpoint) != base:
        raise WriterError("The style is for another model type.")
    if not subject:
        subject, extras = ", ".join(extras), []
    given = " ".join([subject, *extras, _style_lines(style)])
    _allowed(given)
    negative = reads_negative(checkpoint, base)
    why, translate = "The AI's answer couldn't be used.", foreign(subject)
    try:
        for again in (False, True):
            out = _ask("You write prompts for an image generator.\n" + _RULES,
                       _write_prompt(subject, style, extras, negative, again, translate), WRITE_TOKENS, 0.6) or {}
            text = out.get("prompt")
            text = no_artists(sd.one_line(text), given) if isinstance(text, str) else ""
            english = out.get("english_subject") if translate else None
            english = sd.one_line(english)[:sd.SUBJECT_MAX] if isinstance(english, str) else ""
            _allowed(given, english)                         # what the subject says, whether or not the prompt is usable
            if not text or not (keeps(subject, text) or english and keeps(english, text)):
                continue
            _allowed(given, english, text)
            if _SEXUAL.search(text) and not _SEXUAL.search(f"{given} {english}"):
                continue
            text = sd.tagged(_shorten(text, sd.PROMPT_MAX - 60), base, checkpoint)
            neg = out.get("negative")
            neg = sd.split_terms(sd.one_line(neg)) if isinstance(neg, str) else []
            neg = [style["negative"], ", ".join(neg[:NEGATIVE_TERMS])]
            return {"prompt": text, "by": "ai", "why": "",
                    "negative": sd.join_negative(neg, text, base, checkpoint) if negative else ""}
    except Refused:
        raise
    except WriterError as exc:
        why = str(exc)
    simple = sd.compile(subject, style, extras, checkpoint, negative)
    return {"prompt": simple["positive"], "negative": simple["negative"], "by": "simple", "why": why}


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:")


# ── A style ──────────────────────────────────────────────────────────────────

# The AI says which way the picture is held; the sizes are ours.
SIZES = {"portrait": (832, 1216), "landscape": (1216, 832), "square": (1024, 1024)}
SMALL_SIZES = {"portrait": (512, 768), "landscape": (768, 512), "square": (512, 512)}

_SHAPE = """{"name": "2 to 4 words",
 "medium": "the kind of picture, precisely: e.g. street documentary photograph, oil painting on canvas",
 "shot": "how much is in the frame: e.g. extreme close-up, head and shoulders, full body shot, wide establishing shot",
 "angle": "e.g. eye level, low angle, overhead", "lens": "e.g. 35mm lens; empty if not a photo or film",
 "depth": "depth of field; empty if not a photo or film", "film": "film stock, grain, print or surface finish",
 "setting": "a kind of place that suits any subject, or empty",
 "lighting": ["..."], "palette": ["colors"], "mood": ["..."], "detail": ["textures and qualities to show"],
 "negative": "comma-separated terms for what would spoil this look",
 "format": "portrait, landscape or square"}"""


def _clean(out: dict, given: str) -> dict:
    """The answer's fields, cut to what a style may hold; whatever can't be used is left empty."""
    def text(v, limit):
        return _shorten(no_artists(sd.one_line(v), given), limit) if isinstance(v, str) else ""
    doc = {f: text(out.get(f), sd.TEXT_MAX) for f in sd.TEXT_FIELDS}
    for f in sd.LIST_FIELDS:
        v = out.get(f)
        v = v.split(",") if isinstance(v, str) else v if isinstance(v, list) else []
        doc[f] = [x for x in (text(x, sd.ITEM_MAX) for x in v) if x][:sd.LIST_MAX]
    neg = out.get("negative")
    doc["negative"] = text(", ".join(x for x in neg if isinstance(x, str)) if isinstance(neg, list) else neg, sd.NEGATIVE_MAX)
    if _SEXUAL.search(_style_lines(doc)) and not _SEXUAL.search(given):
        raise WriterError("The AI's answer couldn't be used. Try again, or say it another way.")
    return doc


def _style_ask(prompt: str, base: str) -> dict:
    t = sd.TYPES[base]
    out = _ask("You design reusable visual styles for an image generator.\n"
               "- A style is only the look. It never names a subject, a person or an action: those come later.\n"
               "- Be concrete and short. Leave a field empty when it doesn't apply.\n"
               "- Name no artist or photographer that the user didn't name. Nothing sexual that the user didn't write.\n"
               "- Answer with one JSON object and nothing else.",
               f"{prompt}\n\nIt is for {base}, which is told what to draw in "
               f"{'short phrases' if t.wording == 'phrases' else 'full sentences'}.\n\nAnswer in this shape:\n{_SHAPE}",
               STYLE_TOKENS, 0.4)
    if not out or not any(out.get(f) for f in ("medium", "shot", "lighting", "mood", "detail")):
        raise WriterError("The AI's answer couldn't be used. Try again, or say it another way.")
    return out


def make(description: str, base: str) -> dict:
    """A new, unsaved style from the user's words."""
    description = sd.one_line(description or "")
    if not description:
        raise WriterError("Describe the look first.")
    if len(description) > DESCRIPTION_MAX:
        raise WriterError(f"The description is too long (at most {DESCRIPTION_MAX} characters).")
    if base not in sd.TYPES:
        raise WriterError("That model type isn't known.")
    _allowed(description)
    out = _style_ask(f"Make a style from this description: {description}", base)
    fields = _clean(out, description)
    _allowed(description, _style_lines(fields))
    name = _shorten(sd.one_line(out["name"]), sd.NAME_MAX) if isinstance(out.get("name"), str) else ""
    sizes = SMALL_SIZES if sd.TYPES[base].size < 1024 else SIZES
    w, h = sizes.get(str(out.get("format") or "").strip().lower(), sizes["square"])
    return sd.check({**sd.blank(base, name or _shorten(description, 40)), **fields,
                     "settings": {"width": w, "height": h}})


def adapt(style: dict, base: str) -> tuple[dict, str]:
    """(an unsaved copy for another model type, note). Without the AI it is the same words, which work too."""
    style = sd.check(style)
    if base not in sd.TYPES:
        raise WriterError("That model type isn't known.")
    given = f"{style['name']} {_style_lines(style)} {style['negative']}"
    _allowed(given)
    k = sd.TYPES[base].size / sd.TYPES[style["base"]].size
    size = {side: min(sd.SIZE_MAX, max(sd.SIZE_MIN, int(style["settings"][side] * k / sd.SIZE_STEP + 0.5) * sd.SIZE_STEP))
            for side in ("width", "height")}
    copy = sd.check({**style, "id": sd.new_id(), "base": base, "look": "", "settings": size})
    try:
        fields = _clean(_style_ask("Reword this style for another image model. Keep the same look, and every field that "
                                   f"is filled in.\n{_style_lines(style)}\nNegative: {style['negative']}", base), given)
    except Refused:
        raise
    except WriterError as exc:
        return copy, f"{exc} The style was copied word for word."
    _allowed(given, _style_lines(fields), fields["negative"])
    # What the AI left out stays as it was.
    return sd.check({**copy, **{f: v for f, v in fields.items() if v and (style[f] or f == "negative")}}), ""
