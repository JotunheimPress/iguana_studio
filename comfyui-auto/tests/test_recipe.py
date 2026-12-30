"""ui/recipe.py: what a graph was told to make, for each kind of job.

    .venv/bin/python -m pytest -q tests
"""
import json
import struct
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import client  # noqa: E402
from appcode.ui import recipe  # noqa: E402
from services import jobs, meta  # noqa: E402
from workflows import flux2, img2img, kontext, pulid, text2img, video  # noqa: E402


@pytest.fixture(autouse=True)
def no_upload(monkeypatch):
    for m in (img2img, kontext, pulid, video):
        monkeypatch.setattr(m, "upload_image", lambda p: "source.png")


def has(made: dict, **want) -> None:
    assert {k: made.get(k) for k in want} == want


def test_text_to_image_for_each_model_type():
    lora = [{"name": "ink.safetensors", "strength": 0.6}]
    made = recipe.read(text2img.build("a fox", "blurry", checkpoint="sd_xl_base_1.0.safetensors", width=832, height=1216,
                                      steps=30, cfg=6.5, seed=7, loras=lora))
    has(made, model="sd_xl_base_1.0.safetensors", prompt="a fox", negative="blurry", width=832, height=1216, steps=30, cfg=6.5,
        seed=7, loras=lora)
    assert made["sampler"] and made["scheduler"]
    has(recipe.read(text2img.build("a fox", checkpoint="flux1-schnell-Q4_K_S.gguf", steps=4, cfg=1.0, seed=7)),
        model="flux1-schnell-Q4_K_S.gguf", prompt="a fox", steps=4, cfg=1.0, seed=7, vae="ae.safetensors")
    has(recipe.read(text2img.build("a fox", checkpoint="z_image_turbo_bf16.safetensors", steps=8, cfg=1.0, seed=7)),
        model="z_image_turbo_bf16.safetensors", prompt="a fox", steps=8, seed=7, encoders=["qwen_3_4b.safetensors"])
    has(recipe.read(flux2.build("a fox", checkpoint="flux-2-klein-4b.safetensors", steps=4, cfg=1.0, seed=7,
                                text_encoder="te.safetensors", vae="v.safetensors")),
        model="flux-2-klein-4b.safetensors", prompt="a fox", negative="", steps=4, cfg=1.0, seed=7, sampler="euler",
        scheduler="flux2", encoders=["te.safetensors"], vae="v.safetensors")


def test_jobs_with_a_source():
    has(recipe.read(img2img.build("a.png", "a fox", "blurry", checkpoint="sd_xl_base_1.0.safetensors", seed=7)),
        prompt="a fox", negative="blurry", seed=7)
    has(recipe.read(kontext.build("a.png", "make it night", seed=7)), model=kontext.DEFAULT_UNET, prompt="make it night", seed=7)
    has(recipe.read(pulid.build(["a.png", "b.png"], "a woman reading", checkpoint="flux1-dev-Q8_0.gguf", seed=7)),
        model="flux1-dev-Q8_0.gguf", prompt="a woman reading", seed=7, others=[pulid.PULID_MODEL])
    has(recipe.read(video.build_i2v("a.png", "she waves", seed=7)), model=video.DEFAULT_MODEL, prompt="she waves", seed=7)


def png(*chunks) -> bytes:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return recipe.PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 48, 8, 2, 0, 0, 0)) + b"".join(
        chunk(k, d) for k, d in chunks) + chunk(b"IDAT", b"x") + chunk(b"IEND", b"")


def test_a_png_tells_its_own():
    graph = text2img.build("a fox", checkpoint="sd_xl_base_1.0.safetensors", width=1024, height=1024, seed=7)
    made = recipe.from_png(png((b"tEXt", b"prompt\0" + json.dumps(graph).encode())))
    has(made, prompt="a fox", seed=7, width=64, height=48)                    # the size is the file's


def test_what_is_no_recipe_is_left_out():
    size = {"width": 64, "height": 48}
    assert recipe.from_png(png()) == size
    for bad in (b"not json", b"[1]", b'{"1": 2}', b'{"1": {"class_type": "KSampler", "inputs": {"positive": [], "latent_image": []}}}'):
        assert recipe.from_png(png((b"tEXt", b"prompt\0" + bad))) == size
    assert recipe.from_png(b"") == {} == recipe.from_png(b"GIF89a" + b"x" * 40) == recipe.read(None)
    loop = {"1": {"class_type": "KSampler", "inputs": {"latent_image": ["1", 0], "positive": ["2", 0], "seed": 3}},
            "2": {"class_type": "X", "inputs": {"conditioning": ["2", 0]}}}
    assert recipe.read(loop) == {"seed": 3}


def test_a_job_saves_it(monkeypatch, tmp_path):
    monkeypatch.setenv("JOTUNHEIM_USER_ROOT", str(tmp_path))

    def run(workflow, save_dir, **kw):
        (Path(save_dir) / "out.png").write_bytes(b"png")
        return [Path(save_dir) / "out.png"]
    monkeypatch.setattr(client, "run_workflow", run)
    fields = {"prompt": "a fox", "checkpoint": "sd_xl_base_1.0.safetensors", "seed": 7}
    job_id = jobs.new_id()
    jobs._run(jobs._keep(job_id, "text2img", fields, record=meta.record("text2img", fields)))
    has(jobs.view(job_id)["meta"]["made"], model="sd_xl_base_1.0.safetensors", prompt="a fox", seed=7)
