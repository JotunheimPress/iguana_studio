"""ComfyUI keeps no lasting copy of what the page makes; the command line saves as always."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import client  # noqa: E402
from services import jobs, leftovers  # noqa: E402
from workflows import img2img, kontext, pulid, scratch, text2img, video  # noqa: E402

MODELS = ["sd_xl_base_1.0.safetensors", "v1-5-pruned-emaonly-fp16.safetensors", "flux1-schnell-Q4_K_S.gguf",
          "flux1-dev-fp8.safetensors", "z_image_turbo_bf16.safetensors", "flux-2-klein-4b.safetensors",
          "flux2_dev_fp8mixed.safetensors"]
JOB = "0f3c1d6e-0000-4000-8000-123456789abc"


class Resp:
    ok = True

    def __init__(self, data=None, content=b""):
        self.data, self.content = data, content

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


@pytest.fixture
def uploads(monkeypatch):
    """ComfyUI's upload route, recorded."""
    seen = []

    def post(url, files=None, data=None, **_kw):
        assert url.endswith("/upload/image")
        seen.append(data)
        return Resp({"name": "up-1.png"})
    monkeypatch.setattr(client.requests, "post", post)
    monkeypatch.setattr("workflows.flux2._installed", lambda *_: None)
    return seen


def graphs(tmp_path):
    src = tmp_path / "s.png"
    src.write_bytes(b"x")
    for m in MODELS:
        yield f"text2img {m}", text2img.build(prompt="p", checkpoint=m), 0
        yield f"img2img {m}", img2img.build(image_path=src, prompt="p", checkpoint=m), 1
    yield "kontext", kontext.build(image_path=src, prompt="p"), 1
    yield "pulid", pulid.build(image_paths=[src, src], prompt="p"), 2
    yield "img2vid", video.build_i2v(image_path=src, prompt="p"), 1
    yield "video", video.build_t2v(prompt="p"), 0


def kinds(graph):
    return [n["class_type"] for n in graph.values()]


def test_every_workflow_ends_in_temp_for_the_page_and_in_output_for_the_cli(tmp_path, uploads):
    for name, cli, sources in graphs(tmp_path):
        page = scratch.apply(copy.deepcopy(cli), JOB)
        if "SaveVideo" in kinds(cli):
            saver = next(n for n in page.values() if n["class_type"] == "SaveVideo")
            assert saver["inputs"]["filename_prefix"] == f"iguana/{JOB}", name
            assert "PreviewImage" not in kinds(page), name
        else:
            assert kinds(cli).count("SaveImage") == 1 and "PreviewImage" not in kinds(cli), name
            assert kinds(page).count("PreviewImage") == 1 and "SaveImage" not in kinds(page), name
            before = next(n for n in cli.values() if n["class_type"] == "SaveImage")
            after = next(n for n in page.values() if n["class_type"] == "PreviewImage")
            assert after["inputs"] == {"images": before["inputs"]["images"]}, name
        loaded = [n["inputs"]["image"] for n in page.values() if n["class_type"] == "LoadImage"]
        assert loaded == ["up-1.png [temp]"] * sources, name
    assert uploads and all(d == {"type": "temp"} for d in uploads)


def item(name=f"{JOB}_00001_.mp4", subfolder="iguana", type="output"):
    return {"filename": name, "subfolder": subfolder, "type": type}


def test_only_the_jobs_own_video_is_deleted(tmp_path, monkeypatch):
    folder = tmp_path / "output" / "iguana"
    folder.mkdir(parents=True)
    mine, other = folder / f"{JOB}_00001_.mp4", folder / "someone_00001_.mp4"
    outside = tmp_path / "output" / f"{JOB}_00001_.mp4"
    for p in (mine, other, outside):
        p.write_bytes(b"v")
    monkeypatch.setenv("IGUANA_COMFY_VIDEOS", str(folder))
    for bad in (item(other.name), item(f"../{JOB}_00001_.mp4"), item(subfolder=""), item(subfolder="iguana/.."),
                item(type="temp"), item(""), {}):
        assert leftovers.discard(bad, JOB) is False
    assert leftovers.discard(item(), "") is False
    assert mine.exists() and other.exists() and outside.exists()
    assert leftovers.discard(item(), JOB) is True
    assert not mine.exists() and other.exists() and outside.exists()
    assert leftovers.discard(item(), JOB) is False                # already gone: fine


def test_without_the_mount_nothing_is_deleted_or_fails(monkeypatch):
    monkeypatch.delenv("IGUANA_COMFY_VIDEOS", raising=False)
    assert leftovers.discard(item(), JOB) is False


def result(*items):
    return {"outputs": {"9": {"images": list(items), "animated": [True]}}}


def test_a_file_is_discarded_only_once_everything_is_saved(tmp_path, monkeypatch):
    saved_when_discarded, gone = [], []

    def discard(it):
        saved_when_discarded.append(len(list(tmp_path.iterdir())))
        gone.append(it["filename"])
    monkeypatch.setattr(client.requests, "get", lambda *a, **k: Resp(content=b"v"))
    client.download_outputs(result(item("a.mp4"), item("b.mp4")), tmp_path, None, discard)
    assert gone == ["a.mp4", "b.mp4"] and saved_when_discarded == [2, 2]

    def broken(*_a, **_k):
        raise client.requests.exceptions.ConnectionError("cut off")
    gone.clear()
    monkeypatch.setattr(client.requests, "get", broken)
    with pytest.raises(client.requests.exceptions.ConnectionError):
        client.download_outputs(result(item("c.mp4")), tmp_path, None, discard)
    assert gone == []


def test_a_cancelled_job_that_finished_anyway_leaves_no_file(tmp_path, monkeypatch):
    gone, asked = [], iter([False, True])
    monkeypatch.setattr(client, "is_running", lambda: True)
    monkeypatch.setattr(client, "queue_prompt", lambda *_a, **_k: "p")
    monkeypatch.setattr(client, "wait_for_completion", lambda *_a, **_k: result(item("a.mp4")))
    with pytest.raises(client.Cancelled):
        client.run_workflow({}, tmp_path, should_stop=lambda: next(asked), discard=lambda it: gone.append(it["filename"]))
    assert gone == ["a.mp4"] and list(tmp_path.iterdir()) == []


def test_the_page_job_uses_both(tmp_path, monkeypatch):
    """jobs._run hands ComfyUI the rewritten graph and deletes the video it reported."""
    folder = tmp_path / "iguana"
    folder.mkdir()
    monkeypatch.setenv("IGUANA_COMFY_VIDEOS", str(folder))
    sent = []

    def run_workflow(workflow, save_dir, timeout, on_progress, on_queued, should_stop, rename, discard, stall=None):
        sent.append(workflow)
        prefix = next(n for n in workflow.values() if n["class_type"] == "SaveVideo")["inputs"]["filename_prefix"]
        name = prefix.split("/")[1] + "_00001_.mp4"
        (folder / name).write_bytes(b"v")
        out = Path(save_dir) / rename(name)
        out.write_bytes(b"v")
        discard(item(name))
        return [out]
    monkeypatch.setattr(client, "run_workflow", run_workflow)
    ids = [jobs.new_id(), jobs.new_id()]
    for job_id in ids:                                            # the same settings twice
        jobs._run(jobs._keep(job_id, "video", {"prompt": "p", "seed": 1}))
        assert jobs.JOBS[job_id]["status"] == "done", jobs.JOBS[job_id]["message"]
    assert list(folder.iterdir()) == []
    assert sent[0] != sent[1]                                     # so ComfyUI saves again, not from its cache
