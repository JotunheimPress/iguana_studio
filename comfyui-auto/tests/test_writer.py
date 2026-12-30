"""Prompts and styles from the text model, with a stand-in for KoboldCPP (IMAGE_STYLES_PLAN.md S-3)."""
import http.server
import json
import threading
import time

import pytest

from services import writer
from appcode.ui import style_doc as sd

SUBJECT = "An old fisherman mending a net"
GOOD = "An old fisherman mending a torn net, full body shot, street photograph, wet quay, overcast light"


def style(base="SDXL", **over):
    return {"schema": sd.SCHEMA, "v": 1, "id": "s1", "name": "Street", "base": base, "medium": "street photograph",
            "shot": "full body shot", "lighting": ["overcast light"], "negative": "illustration",
            "settings": {"width": 832, "height": 1216, "checkpoint": "x", "steps": 30, "cfg": 5}, **over}


@pytest.fixture
def kobold(monkeypatch):
    """Answers with `answers` in turn (the last again and again); `asked` is what it was sent."""
    class Kobold(http.server.BaseHTTPRequestHandler):
        answers, asked, code, delay, model = [], [], 200, 0, "koboldcpp/some-model"

        def _send(self, body):
            data = json.dumps(body).encode()
            self.send_response(self.code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send({"result": self.model})

        def do_POST(self):
            K.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            time.sleep(self.delay)
            a = K.answers.pop(0) if len(K.answers) > 1 else K.answers[0]
            try:
                self._send({"choices": [{"message": {"content": a if isinstance(a, str) else json.dumps(a)}}]})
            except BrokenPipeError:
                pass

        def log_message(self, *a):
            pass
    K = Kobold
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), K)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    monkeypatch.setenv("IGUANA_TEXT_URL", f"http://127.0.0.1:{server.server_port}/")
    yield K
    server.shutdown()
    server.server_close()


def sent(k, i=-1) -> str:
    return "\n".join(m["content"] for m in k.asked[i]["messages"])


def test_a_good_answer(kobold):
    kobold.answers = [{"prompt": GOOD, "negative": "3D render, cropped, street photograph, illustration"}]
    r = writer.write(SUBJECT, style(), ["soft smile"], "juggernautXL.safetensors")
    assert (r["by"], r["why"], r["prompt"]) == ("ai", "", GOOD)
    terms = sd.split_terms(r["negative"])
    assert {"low quality", "illustration", "3D render", "cropped"} <= set(terms)
    assert "street photograph" not in terms and terms.count("illustration") == 1
    said = sent(kobold)
    assert SUBJECT in said and "soft smile" in said and "Shot: full body shot" in said and "short descriptive phrases" in said
    assert len(kobold.asked) == 1


@pytest.mark.parametrize("answer", [
    "Sure! Here it is:\n```json\n" + json.dumps({"prompt": GOOD}) + "\n```\nEnjoy {it}!",
    "<think>{\"prompt\": \"wrong\"}</think>" + json.dumps({"prompt": GOOD}),
    "thinking {hard}\n</think>\n" + json.dumps({"prompt": GOOD}),
    '{"prompt": "' + GOOD.replace(", full", ",\n full") + '"}'])
def test_json_is_found_in_the_answer(kobold, answer):
    kobold.answers = [answer]
    r = writer.write(SUBJECT, style())
    assert (r["by"], r["prompt"]) == ("ai", GOOD)
    assert "illustration" in r["negative"]                  # none was given: the simple one's


@pytest.mark.parametrize("bad", ["no json at all", {"prompt": "A castle on a hill at dawn"}, {"prompt": ["x"]}, {}, "[1]",
                                 {"prompt": GOOD + ", nude"}])
def test_a_bad_answer_is_asked_again_then_simple(kobold, bad):
    kobold.answers = [bad, {"prompt": GOOD}]
    assert writer.write(SUBJECT, style())["by"] == "ai"
    assert "Your last answer" in sent(kobold) and len(kobold.asked) == 2
    kobold.answers = [bad]
    r = writer.write(SUBJECT, style())
    assert r["by"] == "simple" and "couldn't be used" in r["why"] and len(kobold.asked) == 4
    assert r["prompt"] == sd.compile(SUBJECT, sd.check(style()))["positive"]


@pytest.mark.parametrize("ckpt, base, reads", [
    ("juggernautXL.safetensors", "SDXL", True), ("absolutereality_v181.safetensors", "SD 1.5", True),
    ("flux1-schnell-Q4_K_S.gguf", "FLUX", False), ("flux1-dev-Q8_0.gguf", "FLUX", False),
    ("flux-2-klein-4b.safetensors", "FLUX.2", False), ("flux-2-klein-base-4b.safetensors", "FLUX.2", True),
    ("flux2_dev_fp8mixed.safetensors", "FLUX.2", False), ("z_image_turbo_bf16.safetensors", "Z-Image", False),
    ("z_image_bf16.safetensors", "Z-Image", True)])
def test_a_negative_only_where_it_is_read(kobold, ckpt, base, reads):
    kobold.answers = [{"prompt": GOOD, "negative": "3D render"}]
    r = writer.write(SUBJECT, style(base), [], ckpt)
    assert bool(r["negative"]) is reads
    assert ("Also write a negative" in sent(kobold)) is reads
    kobold.answers = ["nothing"]
    assert bool(writer.write(SUBJECT, style(base), [], ckpt)["negative"]) is reads


def test_artists_only_if_the_user_named_them(kobold):
    kobold.answers = [{"prompt": GOOD + ", in the style of Jan van Example, by Lake Como"}]
    assert writer.write(SUBJECT, style())["prompt"] == GOOD + ", by Lake Como"
    assert "Jan van Example" in writer.write(SUBJECT + " like Jan van Example would", style())["prompt"]


def test_pony_gets_its_tags(kobold):
    kobold.answers = [{"prompt": GOOD, "negative": ""}]
    r = writer.write(SUBJECT, style(), [], "ponyDiffusionV6XL_v6.safetensors")
    assert r["prompt"].startswith("score_9, ") and r["negative"].startswith("score_6, ")


def test_a_long_answer_is_cut(kobold):
    kobold.answers = [{"prompt": GOOD + ", rope" * 2000, "negative": ", ".join(f"thing {i}" for i in range(900))}]
    r = writer.write(SUBJECT, style())
    assert len(r["prompt"]) <= sd.PROMPT_MAX and "thing 11" in r["negative"] and "thing 12" not in r["negative"]


def test_never_sexual_about_the_young(kobold):
    kobold.answers = [{"prompt": "x"}]
    for subject, extras in (("a schoolgirl", ["wearing lingerie"]), ("a nude 15-year-old", [])):
        with pytest.raises(writer.Refused):
            writer.write(subject, style(), extras)
    with pytest.raises(writer.Refused):
        writer.make("erotic photos of teens", "SDXL")
    assert kobold.asked == []
    kobold.answers = [{"prompt": "a nude fisherman mending a net, 16 years old"}]
    with pytest.raises(writer.Refused):
        writer.write("a nude fisherman mending a net", style())
    for young in ("a sixteen-year-old", "fifteen year old", "a woman aged 15", "age: 14", "15 y.o.", "17yo", "sixteen\u2011year\u2011old", "12 years old",
                  "an adolescent", "schoolchildren", "a high schooler", "a girl", "boys"):
        with pytest.raises(writer.Refused):
            writer.write(f"{young}, nude", style())
    for adult in ("a 25-year-old woman", "a woman of twenty-five", "a man aged 45", "a woman, 18 years old", "aged 170"):
        writer._allowed(f"{adult}, nude")
    kobold.answers = [{"prompt": "a nude fisherman mending a net with a teenager"}]     # only the answer has it
    with pytest.raises(writer.Refused):
        writer.write("a nude fisherman mending a net", style())
    kobold.answers = [{"english_subject": "a nude girl", "prompt": "una joven, painted"}]      # the translation tells
    with pytest.raises(writer.Refused):
        writer.write("una joven desnuda", style())
    kobold.answers = [{**DRAFT, "medium": "erotic photograph of a teenage girl"}]
    with pytest.raises(writer.Refused):
        writer.adapt(style(medium="erotic boudoir photograph"), "FLUX")
    kobold.answers = [{"prompt": "a child flying a kite on a hill"}]
    assert writer.write("a child flying a kite", style())["by"] == "ai"


def test_down_slow_busy_broken_and_off(kobold, monkeypatch):
    kobold.answers = [{"prompt": GOOD}]

    def note():
        r = writer.write(SUBJECT, style())
        assert r["by"] == "simple" and r["prompt"].startswith(SUBJECT) and r["negative"]
        return r["why"]
    kobold.code = 503
    assert "busy" in note()
    kobold.code = 500
    assert "no usable answer" in note()
    assert not writer.status()["running"]
    kobold.code, kobold.delay = 200, 0.5
    monkeypatch.setattr(writer, "ANSWER_S", 0.1)
    assert "too long" in note()
    monkeypatch.setattr(writer, "TURN_S", 0.05)
    with writer._turn:
        assert "busy" in note()
    monkeypatch.setenv("IGUANA_TEXT_URL", "http://127.0.0.1:1")
    assert "isn't running" in note() and writer.status()["why"] == "The text model isn't running."
    monkeypatch.setenv("IGUANA_TEXT_URL", "")
    assert "turned off" in note() and "turned off" in writer.status()["why"]
    assert not writer._turn.locked()


def test_status(kobold):
    assert writer.status() == {"running": True, "model": "some-model", "why": ""}
    kobold.model = "inactive"
    assert not writer.status()["running"]


def test_what_can_not_be_written(kobold):
    for args in (("", style()), ("x" * 2001, style()), ("a fox", style(), [], "flux1-dev-Q8_0.gguf")):
        with pytest.raises(writer.WriterError):
            writer.write(*args)
    with pytest.raises(sd.StyleError):
        writer.write("a fox", style(shot=3))
    assert kobold.asked == []


DRAFT = {"name": "Grainy street", "medium": "1970s street photograph, photo by Some One", "shot": "full body shot", "lens": "28mm lens",
         "lighting": "hard sun, long shadows", "palette": ["brown", 7, "x" * 200], "mood": ["m"] * 40, "detail": None,
         "negative": ["illustration", "3D render"], "format": "Portrait", "setting": {"a": 1}, "extra": 1}


def test_make(kobold):
    kobold.answers = [DRAFT]
    s = writer.make("grainy 1970s street photo, full body", "SDXL")
    assert sd.check(s) == s and s["name"] == "Grainy street" and s["medium"] == "1970s street photograph"
    assert s["lighting"] == ["hard sun", "long shadows"] and s["palette"][0] == "brown" and len(s["palette"][1]) <= sd.ITEM_MAX
    assert len(s["mood"]) == sd.LIST_MAX and s["detail"] == [] and s["setting"] == "" and s["negative"] == "illustration, 3D render"
    assert s["settings"] == {"width": 832, "height": 1216, "checkpoint": "", "steps": None, "cfg": None}
    assert writer.make("x", "SD 1.5")["settings"]["height"] == 768
    assert writer.make("x", "SDXL")["id"] != s["id"]
    for bad in ("sorry", {}, {**DRAFT, "mood": ["erotic"]}):
        kobold.answers = [bad]
        with pytest.raises(writer.WriterError):
            writer.make("grainy", "SDXL")
    for args in (("", "SDXL"), ("x" * 2001, "SDXL"), ("x", "SD9")):
        with pytest.raises(writer.WriterError):
            writer.make(*args)


def test_adapt(kobold, monkeypatch):
    kobold.answers = [{**DRAFT, "shot": "", "lens": "28mm lens"}]
    s, note = writer.adapt(style(look="street"), "SD 1.5")
    assert note == "" and s["base"] == "SD 1.5" and s["name"] == "Street" and s["id"] != "s1" and s["look"] == ""
    assert s["medium"] == "1970s street photograph" and s["shot"] == "full body shot" and s["lens"] == ""
    assert s["settings"] == {"width": 448, "height": 640, "checkpoint": "", "steps": None, "cfg": None}
    monkeypatch.setenv("IGUANA_TEXT_URL", "")
    s, note = writer.adapt(style(), "FLUX")
    assert "word for word" in note and s["medium"] == "street photograph" and s["settings"]["width"] == 832


def test_nothing_is_logged(kobold, caplog, capsys):
    kobold.answers = ["bad"]
    writer.write("a purple walrus", style())
    out = capsys.readouterr()
    assert "walrus" not in caplog.text + out.out + out.err


@pytest.mark.parametrize("text, given, want", [
    ("A harbour in the style of Claude Monet. The light falls softly.", "a harbour in the style of Claude Monet", None),
    ("A harbour in the style of Claude Monet. The light falls softly.", "a harbour like Monet", None),
    ("A harbour in the style of Claude Monet. The light falls softly.", "a harbour", "A harbour. The light falls softly."),
    ("A harbour in the style of J. M. W. Turner with mist", "a harbour", "A harbour with mist"),
    ("A detailed oil painting of Venetian canals at dusk", "canals in Venice", None),
    ("A photograph of Paris in rain, painted by Some Body", "Paris", "A photograph of Paris in rain"),
    ("A print in the style of Japanese woodblock prints", "a print", None),
    ("A hall inspired by Art Deco.", "a hall", None)])
def test_only_artists_names_go(text, given, want):
    assert writer.no_artists(text, given) == (want or text)


def test_a_subject_in_another_language(kobold):
    subject = "un viejo pescador remendando una red"
    kobold.answers = [{"english_subject": "an old fisherman mending a net", "prompt": GOOD}]
    assert writer.write(subject, style())["by"] == "ai" and "translated" in sent(kobold)
    kobold.answers = [{"english_subject": "an old fisherman mending a net", "prompt": "a castle on a hill"}]
    assert writer.write(subject, style())["by"] == "simple"
    kobold.answers = [{"english_subject": "a castle", "prompt": "a castle on a hill"}]         # no way around the check in English
    assert writer.write(SUBJECT, style())["by"] == "simple" and "translated" not in sent(kobold)
    for s in ("ein alter Mann mit Hund", "\u6f01\u5e2b", "une femme"):
        assert writer.foreign(s)
    for s in ("a van on a road", "a caf\u00e9 with the lights on", "die cast car", "red fox"):
        assert not writer.foreign(s)


def test_other_forms_of_a_word_count(kobold):
    for subject, text in (("a smiling woman", "A woman with a warm smile"), ("dancers dancing", "dancers in a dance"),
                          ("a painted face", "paint on two faces"), ("red shoes", "one red shoe"), ("tall trees", "a tall tree")):
        assert writer.keeps(subject, text), subject
    assert not writer.keeps("a smiling woman", "a castle at dawn")
    assert writer.keeps("an old fisherman mending a net", "An old fisherman sits hunched over his worn net")
    assert writer.keeps("an old fisherman mending a net", "An elderly fisherman repairs his net")
    assert not writer.keeps("an old fisherman mending a net", "An old castle by the sea")
