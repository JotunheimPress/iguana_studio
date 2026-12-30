"""Image styles: the document, the dropdowns over one, and the simple prompt (IMAGE_STYLES_PLAN.md S-1)."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "appcode")]
from ui import style_doc as sd  # noqa: E402
from ui.modifiers import SECTIONS  # noqa: E402
from workflows.defaults import BASES  # noqa: E402

SUBJECT = "An old fisherman mending a net."


def style(base="SDXL", **over):
    return sd.check({
        "schema": sd.SCHEMA, "v": 1, "id": "s1", "name": "Street", "base": base,
        "medium": "street documentary photograph", "shot": "full body shot", "angle": "low angle",
        "lens": "35mm lens", "depth": "deep focus", "film": "Tri-X grain", "setting": "a wet harbour quay",
        "lighting": ["overcast light"], "palette": ["slate blue"], "mood": ["quiet"], "detail": ["worn rope"],
        "negative": "illustration, 3D render", **over})


def test_every_model_type_has_a_record():
    assert set(sd.TYPES) == set(BASES)
    assert all(t.wording in ("phrases", "sentences") and t.guide and t.faults for t in sd.TYPES.values())


@pytest.mark.parametrize("base", ["SDXL", "SD 1.5"])
def test_phrases(base):
    assert sd.compile(SUBJECT, style(base), ["soft smile"])["positive"] == (
        "An old fisherman mending a net, soft smile, full body shot, street documentary photograph, "
        "a wet harbour quay, overcast light, low angle, 35mm lens, deep focus, Tri-X grain, quiet, "
        "slate blue, worn rope")


@pytest.mark.parametrize("base", ["FLUX.2", "Z-Image", "FLUX"])
def test_sentences(base):
    assert sd.compile(SUBJECT, style(base), ["soft smile"])["positive"] == (
        "Street documentary photograph, full body shot of an old fisherman mending a net, soft smile. "
        "The setting is a wet harbour quay. Lighting: overcast light. "
        "Camera: low angle, 35mm lens, deep focus, Tri-X grain. Mood: quiet. Colors: slate blue. "
        "Details: worn rope.")


def test_empty_fields_leave_nothing_behind():
    for base in BASES:
        got = sd.compile("a red fox", sd.blank(base))["positive"]
        assert got == ("a red fox" if sd.TYPES[base].wording == "phrases" else "A red fox.")
    assert sd.compile("  ", style()) == {"positive": "", "negative": ""}


def test_setting_with_its_own_preposition():
    assert "The scene is in a forest." in sd.compile("a fox", style("FLUX", setting="in a forest"))["positive"]


def test_subject_and_shot_in_the_first_chunk():
    short = sd.compile(SUBJECT, style())["positive"]
    assert sd.tokens(short[:short.index("full body shot") + 14]) <= sd.FIRST_TOKENS
    long = sd.compile("a fisherman, " + "with a very long coat, " * 20, style())["positive"]
    assert long.startswith("full body shot, a fisherman")


def test_pony_tags():
    got = sd.compile("a fox", style(), checkpoint="ponyDiffusionV6XL.safetensors")
    assert got["positive"].startswith("score_9, score_8_up, score_7_up, a fox")
    assert got["negative"].startswith("score_6, score_5, score_4, ")
    assert "score_9" not in sd.compile("a fox", style("FLUX"), checkpoint="pony-flux")["positive"]
    assert sd.tagged("score_9, a fox", "SDXL", "pony") == "score_9, a fox"


def test_negative_only_where_it_is_read():
    assert sd.compile("a fox", style(), negative=False)["negative"] == ""
    got = sd.compile("a fox", style())["negative"]
    assert got.startswith("low quality") and got.endswith("illustration, 3D render")


def test_negative_never_fights_the_prompt():
    s = style(medium="painted illustration", negative="illustrations, blurry, cropped, 3D render, cropped, (a, b:1.2)")
    got = sd.split_terms(sd.compile("a neon sign with text, blurred background", s)["negative"])
    assert not {"illustrations", "blurry", "text"} & set(got)
    assert got.count("cropped") == 1 and "3D render" in got and "(a, b:1.2)" in got
    assert "text" in sd.split_terms(sd.join_negative([], "a wall with no text", "SDXL"))
    assert "extra fingers" in sd.join_negative([], "a hand with five fingers", "SDXL")


def test_long_prompt_keeps_the_subject():
    s = style("Z-Image", **{f: ["x" * 78 + str(i) for i in range(10, 22)] for f in sd.LIST_FIELDS})
    got = sd.compile("a fox " + "y" * 1900, s)["positive"]
    assert len(got) <= sd.PROMPT_MAX and "a fox yyy" in got


def test_dropdowns():
    fields = {f[0]: "" for _, fs in SECTIONS for f in fs}
    assert sd.overrides(fields) == ({}, [])
    groups = {f[0]: f[2] for _, fs in SECTIONS for f in fs}
    want = {"Framing": "shot", "Angle": "angle", "Lens": "lens"}
    for group, options in groups["f-camera"][1:]:
        for v, _ in options:
            part = "depth" if v == "shallow depth of field" else want[group]
            assert sd.overrides({"f-camera": v}) == ({part: v}, [])
    for key, part in (("f-style", "medium"), ("f-setting", "setting"), ("f-lighting", "lighting")):
        for _, options in groups[key][1:]:
            for v, _ in options:
                assert sd.overrides({key: v}) == ({part: [v] if part == "lighting" else v}, [])
    changes, extras = sd.overrides({"f-eyes": "green", "f-expression": "smiling", "f-clothing": "a hoodie and jeans",
                                    "f-pose": "standing", "f-focus": "face focus"})
    assert changes == {} and extras == ["smiling", "green eyes", "wearing a hoodie and jeans", "standing", "face focus"]
    assert sd.overrides({"f-focus": "full body"}) == ({"shot": "full body shot"}, [])
    assert sd.overrides({"f-focus": "full body", "f-camera": "headshot"})[0] == {"shot": "headshot"}


def test_a_dropdown_replaces_its_part():
    changes, extras = sd.overrides({"f-camera": "close-up shot"})
    got = sd.compile("a fox", {**style(), **changes}, extras)["positive"]
    assert "close-up shot" in got and "full body" not in got


@pytest.mark.parametrize("field, value", [
    ("name", ""), ("name", "x" * 61), ("base", "SD9"), ("base", None), ("base", []), ("id", "../x"), ("id", None),
    ("look", "A b"), ("medium", 3), ("shot", "x" * 301), ("lighting", "soft"), ("mood", ["x"] * 13),
    ("detail", ["x" * 81]), ("palette", [1]), ("negative", "x" * 1501)])
def test_refused_naming_the_field(field, value):
    with pytest.raises(sd.StyleError) as e:
        style(**{field: value})
    assert e.value.field == field


@pytest.mark.parametrize("settings, field", [
    ({"width": 1000}, "width"), ({"height": 4096}, "height"), ({"steps": 0}, "steps"), ({"steps": 2.5}, "steps"),
    ({"cfg": "x"}, "cfg"), ({"cfg": float("nan")}, "cfg"), ({"width": True}, "width"), ([1], "settings"),
    ({"checkpoint": 5}, "settings")])
def test_refused_settings(settings, field):
    with pytest.raises(sd.StyleError) as e:
        style(settings=settings)
    assert e.value.field == field


def test_check_cleans_and_is_stable():
    s = style(name=" A \n b ", extra="x", settings={"width": "832", "height": 1216, "steps": 35, "cfg": 4.5})
    assert s["name"] == "A b" and "extra" not in s
    assert s["settings"] == {"width": 832, "height": 1216, "checkpoint": "", "steps": 35, "cfg": 4.5}
    assert sd.check(s) == s
    assert sd.blank("SD 1.5")["settings"]["width"] == 512
    for bad in (None, [], {}, {**s, "v": 2}, {**s, "schema": "npc_maker.portrait_template"}):
        with pytest.raises(sd.StyleError):
            sd.check(bad)


def test_starters():
    from ui.starters import FOR, LOOKS, starters
    from workflows.defaults import base_of

    all_ = starters()
    assert len(all_) == len({s["id"] for s in all_}) == len(FOR) * len(LOOKS) == 32
    for s in all_:
        got = sd.compile(SUBJECT, s)
        assert "fisherman" in got["positive"] and s["medium"].split(",")[0].lower() in got["positive"].lower()
        # What a look keeps out is not something it asks for itself.
        assert set(sd.split_terms(s["negative"])) <= set(sd.split_terms(got["negative"])), s["id"]
    assert base_of("x") == "SD 1.5" and "SD 1.5" not in FOR                       # D-13


def test_the_guide_covers_every_starter():
    """Read, not imported: the page's part of it needs a browser."""
    import ast

    from ui.starters import FOR, LOOKS

    tree = ast.parse((ROOT / "appcode" / "ui" / "style_guide.py").read_text())
    data = {n.targets[0].id: ast.literal_eval(n.value) for n in tree.body
            if isinstance(n, ast.Assign) and n.targets[0].id in ("GUIDE", "FILES", "COMPARED")}
    assert list(data["GUIDE"]) == list(LOOKS) and set(data["FILES"]) == set(FOR)
    assert all(set(g) == {"subject", "summary", "good", "tip"} and all(g.values()) for g in data["GUIDE"].values())
    want = {f"starter-{look}-{f}.webp" for look in LOOKS for f in data["FILES"].values()}
    want |= {f"{kind}-{look}-{f}.webp" for look, _, _ in data["COMPARED"] for kind in ("simple", "ai") for f in ("flux2", "sdxl")}
    have = {p.name: p.stat().st_size for p in (ROOT / "appcode" / "static" / "samples").iterdir()}
    assert set(have) == want | {"samples.json"} and sum(have.values()) < 3 << 20
    # Every picture's recipe, and the starters' texts are still what Iguana writes: else draw the sample again.
    from services.writer import reads_negative
    from ui.starters import starters

    tree = ast.parse((ROOT / "appcode" / "ui" / "details.py").read_text())
    models = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "MODELS")
    made = json.loads((ROOT / "appcode" / "static" / "samples" / "samples.json").read_text())
    assert {f"{k}.webp" for k in made} == want and {r["model"] for r in made.values()} == set(models)
    for s in starters():
        r, subject = made[f"starter-{s['look']}-{data['FILES'][s['base']]}"], data["GUIDE"][s["look"]]["subject"]
        now = sd.compile(subject, s, [], r["model"], reads_negative(r["model"], s["base"]))
        assert (now["positive"], now["negative"]) == (r["prompt"], r["negative"]), s["id"]
        assert (r["width"], r["height"]) == (s["settings"]["width"], s["settings"]["height"])
