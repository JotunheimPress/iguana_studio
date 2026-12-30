"""Smoke test: open every mode, the gallery and its menu; fail on any browser console error.

    IGUANA_URL=http://127.0.0.1:7862 CHROME=…/chrome uv run --with playwright python tests/smoke.py
    SMOKE_GENERATE=1 …   # also run one real FLUX generation (needs ComfyUI + the GGUF)

Screenshots land in tests/shots/ (git-ignored). The gallery is the test browser's own,
so it starts empty; with SMOKE_GENERATE it makes an image, checks the viewer on it and deletes it.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

from playwright.async_api import async_playwright

URL = os.environ.get("IGUANA_URL", "http://127.0.0.1:7862")
CHROME = os.environ.get("CHROME") or None
SHOTS = Path(__file__).resolve().parent / "shots"
MODES = ["generate", "person", "refine", "edit", "animate"]


async def viewer_checks(pg, problems: list[str]) -> None:
    """Tile click → viewer; → steps; + zooms; 0 fits; Esc closes. Read-only."""
    first = await pg.get_attribute(".gallery-item >> nth=0", "data-file")
    await pg.click(".gallery-item >> nth=0 >> .gthumb")
    if not await pg.is_visible("#iv"):
        problems.append("viewer did not open on a tile click")
        return
    if await pg.text_content("#iv-name") != first:
        problems.append(f"viewer opened {await pg.text_content('#iv-name')!r}, not {first!r}")
    await pg.wait_for_function("!document.getElementById('iv-stage').classList.contains('loading')",
                               timeout=20_000)
    await pg.screenshot(path=str(SHOTS / "viewer.png"))
    fit = await pg.text_content("#iv-zoom")
    await pg.keyboard.press("+")
    if await pg.text_content("#iv-zoom") == fit:
        problems.append("viewer: + did not zoom")
    await pg.keyboard.press("0")
    if await pg.text_content("#iv-zoom") != fit:
        problems.append("viewer: 0 did not return to fit")
    if await pg.locator(".gallery-item").count() > 1:
        await pg.keyboard.press("ArrowRight")
        if (await pg.text_content("#iv-count") or "").split(" / ")[0] != "2":
            problems.append("viewer: → did not move to the next item")
        await pg.click("#iv .iv-prev")
        if await pg.text_content("#iv-name") != first:
            problems.append("viewer: ‹ did not come back")
    await pg.keyboard.press("Escape")
    if await pg.is_visible("#iv"):
        problems.append("viewer did not close on Escape")


ERROR_CARD = ".error-card:not(.cancelled-card)"


async def cancel_checks(pg, problems: list[str]) -> None:
    """Start a long job, cancel it, and see the card end as Cancelled with nothing saved.
    The real generation that follows then shows ComfyUI is still usable afterwards."""
    n0 = await pg.locator(".output-card").count()
    await pg.fill("#g-steps", "50")                  # long enough to be caught mid-run
    await pg.click("#top-gen-btn")
    try:
        await pg.wait_for_selector(".job-cancel:not([hidden])", timeout=60_000)
    except Exception:  # noqa: BLE001
        problems.append("cancel: no Cancel button on the job's row")
        return
    await pg.wait_for_timeout(1500)
    t0 = time.time()
    await pg.click(".job-cancel")
    try:
        await pg.wait_for_selector(".cancelled-card", timeout=60_000)
    except Exception:  # noqa: BLE001
        problems.append("cancel: the job did not end as Cancelled")
        return
    print(f"cancelled in {time.time() - t0:.1f}s")
    await pg.screenshot(path=str(SHOTS / "cancelled.png"))
    if await pg.locator(".output-card").count() != n0:
        problems.append("cancel: a cancelled job left an output")
    if await pg.is_disabled("#top-gen-btn"):
        problems.append("cancel: Generate still disabled after a cancel")
    if await pg.evaluate("(localStorage.getItem('iguana.jobs') || '[]') !== '[]'"):
        problems.append("cancel: the job id is still stored")


async def reuse_checks(pg, problems: list[str]) -> None:
    """The fresh result shows its settings; after changing the prompt and steps, Reuse
    settings (asked for from the "⋯" menu, confirmed) puts them back with the seed used."""
    import re

    caption = await pg.text_content(".output-card >> nth=0 >> .output-meta") or ""
    m = re.search(r"seed (\d+)", caption)
    if not m or "4 steps" not in caption or "512×512" not in caption:
        problems.append(f"reuse: result caption is {caption!r}")
        return
    print("caption:", caption)
    prompt = await pg.input_value("#f-extra")
    await pg.fill("#f-extra", "something else entirely")
    await pg.fill("#g-steps", "9")
    await pg.click('.mode-tab[data-mode="edit"]')
    await pg.hover(".output-card >> nth=0")
    await pg.click(".output-card >> nth=0 >> .item-menu-btn")
    await pg.click("#item-menu [data-act=reuse]")
    await pg.click(".wapyt-msg-btn-primary")                # "Replace the current prompt…?"
    await pg.wait_for_timeout(800)
    got = (await pg.input_value("#f-extra"), await pg.input_value("#g-steps"),
           await pg.input_value("#g-seed"), await pg.is_visible("#ctrl-generate"))
    if got != (prompt, "4", m.group(1), True):
        problems.append(f"reuse: controls after Reuse settings are {got!r}")
    await pg.screenshot(path=str(SHOTS / "reused.png"))
    # The viewer shows the same line and offers the same action.
    await pg.click(".output-card >> nth=0 >> .output-img")
    try:
        await pg.wait_for_function(
            "document.getElementById('iv-info') && document.getElementById('iv-info').textContent.includes('seed')",
            timeout=20_000)
    except Exception:  # noqa: BLE001
        problems.append("reuse: the viewer shows no settings line")
    if not await pg.is_visible("#iv .iv-reuse"):
        problems.append("reuse: the viewer has no Reuse settings button")
    await pg.wait_for_function("!document.getElementById('iv-stage').classList.contains('loading')",
                               timeout=20_000)
    await pg.screenshot(path=str(SHOTS / "viewer-settings.png"))
    await pg.click("#iv .iv-reuse")                         # same prompt now: no question asked
    await pg.wait_for_timeout(500)
    if await pg.is_visible("#iv"):
        problems.append("reuse: the viewer stayed open after Reuse settings")
    await pg.fill("#g-seed", "-1")


async def gallery_checks(pg, problems: list[str]) -> None:
    """The new output is in this browser's gallery: its menu and the viewer work there."""
    await pg.click("[data-screen=gallery]")
    try:
        await pg.wait_for_function("document.querySelector('.gthumb')?.naturalWidth > 0", timeout=20_000)
    except Exception:  # noqa: BLE001
        problems.append("gallery: the new output has no tile")
        return
    await pg.hover(".gallery-item >> nth=0")
    await pg.click(".gallery-item >> nth=0 >> .item-menu-btn")
    if not await pg.is_visible("#item-menu"):
        problems.append("item menu did not open")
    await pg.keyboard.press("Escape")
    if await pg.is_visible("#item-menu"):
        problems.append("item menu did not close on Escape")
    await viewer_checks(pg, problems)
    await pg.click("[data-screen=generate]")


async def vram_checks(pg, problems: list[str]) -> None:
    """The top bar's memory readout and the Free memory button."""
    label = await pg.text_content("#status-label")
    if label.startswith("ComfyUI connected"):
        try:
            await pg.wait_for_function(
                r"/^ComfyUI connected · \d+\.\d GB free of \d+\.\d$/.test("
                "document.getElementById('status-label').textContent)", timeout=15_000)
        except Exception:  # noqa: BLE001
            problems.append(f"memory readout missing: {await pg.text_content('#status-label')!r}")
        if await pg.is_hidden("#free-btn"):
            problems.append("Free memory button hidden while ComfyUI reports memory")
    else:
        print("ComfyUI is offline: the memory readout is not checked")


async def main() -> int:
    SHOTS.mkdir(exist_ok=True)
    problems: list[str] = []
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=CHROME)
        pg = await b.new_page(viewport={"width": 1440, "height": 900})
        errors: list[str] = []
        pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        pg.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))

        for path, want in (("/api/health", 200), ("/", 200)):
            r = await pg.request.get(URL + path)
            if r.status != want:
                problems.append(f"GET {path} → {r.status}")
        r = await pg.request.get(URL + "/api/health", headers={"Host": "evil.example"})
        if r.status != 400:
            problems.append(f"foreign Host header → {r.status}, expected 400")

        t0 = time.time()
        await pg.goto(URL + "/")                                # redirects to /iguana/
        await pg.wait_for_selector("#prompt-preview", timeout=180_000)
        await pg.wait_for_function("document.querySelectorAll('#g-checkpoint option').length > 1",
                                   timeout=60_000)
        print(f"boot: {time.time() - t0:.1f}s at {pg.url}")
        print("ComfyUI:", await pg.text_content("#status-label"))

        for mode in MODES:
            await pg.click(f'.mode-tab[data-mode="{mode}"]')
            await pg.wait_for_timeout(300)
            if not await pg.is_visible(f"#ctrl-{mode}"):
                problems.append(f"{mode}: control bar not visible")
            await pg.screenshot(path=str(SHOTS / f"mode-{mode}.png"))
        await pg.click('.mode-tab[data-mode="generate"]')

        await pg.click("[data-screen=gallery]")
        await pg.wait_for_function("document.getElementById('gallery-inner').children.length > 0",
                                   timeout=20_000)
        await pg.screenshot(path=str(SHOTS / "gallery.png"))
        if await pg.locator(".gallery-item").count():
            problems.append("a new browser's gallery is not empty")
        await pg.click("[data-screen=generate]")

        await vram_checks(pg, problems)

        if os.environ.get("SMOKE_GENERATE"):
            await pg.select_option("#g-checkpoint", "flux1-schnell-Q4_K_S.gguf")
            await pg.fill("#g-width", "512")
            await pg.fill("#g-height", "512")
            await pg.click("#sb-clear")
            await pg.fill("#f-extra", "smoke test: a small red cube on a white table")
            n0 = await pg.locator(".output-card").count()
            await cancel_checks(pg, problems)
            await pg.fill("#g-steps", "4")
            t0 = time.time()
            await pg.click("#top-gen-btn")
            await pg.wait_for_function(
                f"document.querySelectorAll('.output-card').length > {n0} || document.querySelector('{ERROR_CARD}')",
                timeout=300_000)
            err = await pg.evaluate(f"document.querySelector('{ERROR_CARD}')?.textContent || ''")
            if err:
                problems.append(f"generation failed: {err}")
            else:
                name = await pg.evaluate("document.querySelector('.output-card').dataset.file")
                print(f"generated {name} in {time.time() - t0:.1f}s")
                await pg.screenshot(path=str(SHOTS / "generated.png"))
                await reuse_checks(pg, problems)
                await gallery_checks(pg, problems)
                await pg.hover(".output-card >> nth=0")
                await pg.click(".output-card >> nth=0 >> .item-menu-btn")
                await pg.click("#item-menu [data-act=delete]")
                await pg.click(".wapyt-msg-btn-primary")
                await pg.wait_for_timeout(1000)

        await b.close()
    problems += errors
    for line in problems:
        print("FAIL:", line)
    print("PASS" if not problems else f"FAIL ({len(problems)})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
