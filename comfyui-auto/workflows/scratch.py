"""Make a finished graph leave nothing lasting in ComfyUI's output folder.

The page's outputs belong to the browser that asked for them, so ComfyUI should not keep its own
copy. Like lora.py this rewrites the finished graph, so no builder needs to know; `run.py` doesn't
call it and saves as always.

* Images: `SaveImage` → `PreviewImage`, which writes to ComfyUI's temp folder. ComfyUI empties that
  whenever it starts or stops.
* Videos: `SaveVideo` can only write to the output folder, so it gets the subfolder `iguana/`,
  where services/leftovers.py deletes the file once it is downloaded. The name is the job's own:
  ComfyUI skips a save it has done before with the same inputs and reports the old file, which
  would be the deleted one.
"""
from __future__ import annotations

VIDEO_FOLDER = "iguana"


def apply(workflow: dict, job_id: str) -> dict:
    for node in workflow.values():
        if node["class_type"] == "SaveImage":
            node["class_type"] = "PreviewImage"
            node["inputs"] = {"images": node["inputs"]["images"]}
        elif node["class_type"] == "SaveVideo":
            node["inputs"]["filename_prefix"] = f"{VIDEO_FOLDER}/{job_id}"
    return workflow
