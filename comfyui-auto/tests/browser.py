"""The browser's side of the gallery, in a real browser (BROWSER_GALLERY_PLAN.md S-3 to S-6).

    CHROME=…/chrome [WAPYT_WHEEL=…] uv run --with playwright --with-requirements requirements.txt python tests/browser.py [name…]

Runs its own copy of the server on a free port, so nothing here touches data/ or a gallery.
Checks marked BOTH run once for browser storage and once for a folder. The folder is one of the
browser's private ones, handed to the page instead of the picker (a picker needs a person;
tests/folder-check.html is for that). Each check gets a fresh browser profile; they run
side by side. The page_* checks use the whole page with a stand-in for ComfyUI; they need wapyt
installed and its browser wheel in appcode/ (or at WAPYT_WHEEL). A prompt with HOLD in it stays
running until the check lets it go; HOLD BAD then fails.
"""
from __future__ import annotations

import asyncio
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import struct
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
import uuid
import zipfile
import zlib
from pathlib import Path

from playwright.async_api import async_playwright

APP = Path(__file__).resolve().parent.parent
CHROME = os.environ.get("CHROME") or None

PICKER = """
window.showDirectoryPicker = async () =>
  (await navigator.storage.getDirectory()).getDirectoryHandle('Pictures', {create: true});
"""
HELPERS = """
window.S = window.iguanaStore;
window.png = async (w, h, color) => { const c = new OffscreenCanvas(w, h), g = c.getContext('2d');
  g.fillStyle = color; g.fillRect(0, 0, w, h); return c.convertToBlob({type: 'image/png'}); };
window.hash = async b => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', await b.arrayBuffer()))).join();
window.code = async p => { try { await p; return 'ok'; } catch (e) { return e.code; } };
window.disk = async (...path) => { let d = await (await navigator.storage.getDirectory()).getDirectoryHandle('Pictures', {create: true});
  for (const p of path) d = await d.getDirectoryHandle(p, {create: true}); return d; };
window.ls = async (...path) => { const o = []; for await (const k of (await disk(...path)).keys()) o.push(k); return o.sort(); };
window.drop = async (dir, name, data) => { const h = await dir.getFileHandle(name, {create: true}), w = await h.createWritable();
  await w.write(data); await w.close(); };
window.names = async () => (await S.items()).map(i => i.name);
"""


def png(width: int, height: int, rgb: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\0" + rgb * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


MODELS = ["sd_xl_base_1.0.safetensors", "flux1-schnell-fp8.safetensors", "absolutereality_v181.safetensors"]
UNETS = ["z_image_turbo_bf16.safetensors", "z_image_bf16.safetensors"]


class Comfy(http.server.BaseHTTPRequestHandler):
    """As much of ComfyUI as the app talks to. No websocket, so jobs are polled. It is the text
    model as well: `written` answers what bff/writer.py asks of KoboldCPP."""
    jobs: dict = {}
    files: dict = {}
    released: set = set()
    asked: set = set()
    uploads: list = []
    video = b""

    def log_message(self, *a):
        pass

    def reply(self, data, kind="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def holds(self, job):
        return "HOLD" in job["text"] and not any(r in job["text"] for r in self.released)

    def written(self, asked: str) -> str:
        subject = re.search(r"^Subject: (.*)$", asked, re.M)
        if not subject:                                      # a style
            while "SLOW" in asked and not any(r in asked for r in self.released):
                time.sleep(0.05)
            medium = re.search(r"^Kind of picture: (.*)$", asked, re.M)
            return json.dumps({"name": "Grainy street", "medium": medium[1] + ", reworded" if medium else "1970s street photograph",
                               "shot": "full body shot", "lens": "28mm lens", "lighting": ["hard sun"], "mood": ["restless"],
                               "negative": "3D render", "format": "portrait"})
        while "SLOW" in subject[1] and not any(r in subject[1] for r in self.released):
            time.sleep(0.05)
        if "FLAKY" in subject[1] and subject[1] in self.asked:
            return "not again"
        self.asked.add(subject[1])
        if "BAD" in subject[1]:
            return "I would rather not."
        return "Here you go: " + json.dumps({"prompt": f"AI wrote of {subject[1]}, in rich detail", "negative": "ai fault, " + subject[1]})

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/api/v1/model":
            self.reply({"result": "koboldcpp/test-model"})
        elif path == "/system_stats":
            self.reply({"devices": [{"vram_total": 12 << 30, "vram_free": 8 << 30}]})
        elif path == "/object_info/CheckpointLoaderSimple":
            self.reply({"CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": [MODELS]}}}})
        elif path == "/object_info/UNETLoader":
            self.reply({"UNETLoader": {"input": {"required": {"unet_name": [UNETS]}}}})
        elif path == "/object_info/LoraLoader":
            self.reply({"LoraLoader": {"input": {"required": {"lora_name": [[]]}}}})
        elif path.startswith("/history/"):
            job = self.jobs.get(path.rsplit("/", 1)[1])
            held = job and self.holds(job)
            how = "error" if job and "HOLD BAD" in job["text"] else "success"
            self.reply({} if not job or held else {job["id"]: {"status": {"status_str": how}, "outputs": {
                "9": {"images": [{"filename": job["file"], "subfolder": "", "type": "output"}]}}}})
        elif path == "/view":
            self.reply(self.files[urllib.parse.parse_qs(query)["filename"][0]], "application/octet-stream")
        else:
            self.reply({"queue_running": [[0, j["id"]] for j in list(self.jobs.values()) if self.holds(j)],
                        "queue_pending": []})

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/v1/chat/completions":
            return self.reply({"choices": [{"message": {"content": self.written(json.loads(body)["messages"][-1]["content"])}}]})
        if self.path == "/upload/image":
            self.uploads.append(body)
            return self.reply({"name": "source.png"})
        if self.path == "/prompt":
            graph = json.loads(body)["prompt"]
            video = any(n["class_type"] == "SaveVideo" for n in graph.values())
            job_id = str(uuid.uuid4())
            name = f"x_{len(self.jobs):05d}_.{'mp4' if video else 'png'}"
            self.files[name] = self.video if video else png(320, 200, os.urandom(3))
            self.jobs[job_id] = {"id": job_id, "file": name, "text": json.dumps(graph)}
            return self.reply({"prompt_id": job_id})
        self.reply({})


class Server:
    def __init__(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="iguana-browser-"))
        skip = shutil.ignore_patterns("data", "outputs", "temp", "venv", ".venv", "__pycache__", "shots")
        shutil.copytree(APP, self.dir / "app", ignore=skip)
        wheel = os.environ.get("WAPYT_WHEEL")
        if wheel:
            shutil.copy(wheel, self.dir / "app" / "appcode")
        self.has_page = bool(list((self.dir / "app" / "appcode").glob("wapyt-*.whl")))
        self.comfy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Comfy)
        threading.Thread(target=self.comfy.serve_forever, daemon=True).start()
        if shutil.which("ffmpeg"):                           # VP9: Chromium has no H.264 of its own
            clip = self.dir / "clip.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x96:rate=8:duration=1",
                            "-c:v", "libvpx-vp9", str(clip)], check=True)
            Comfy.video = clip.read_bytes()
        self.old = self.dir / "root" / "iguana_studio" / "gallery"          # what the server kept before
        (self.old / ".meta").mkdir(parents=True)
        for i in range(3):
            (self.old / f"old_{i}.png").write_bytes(png(40 + i, 30, b"xyz"))
        (self.old / ".meta" / "old_1.png.json").write_text(json.dumps(
            {"v": 1, "task": "text2img", "created": 1_700_000_000.5, "settings": {"seed": 7}, "ui": {}}))
        (self.dir / "app" / "data").mkdir(exist_ok=True)
        (self.dir / "app" / "data" / "saved-prompts.json").write_text(json.dumps(
            [{"name": "old prompt", "fields": {"f-extra": "from the server"}, "saved": 1_700_000_000}]))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        env = {**os.environ, "PORT": str(self.port), "IGUANA_HOST": "127.0.0.1", "COMFY_HOST": "127.0.0.1",
               "COMFY_PORT": str(self.comfy.server_port), "IGUANA_ALLOWED_HOSTS": "lan.test",
               "IGUANA_TEXT_URL": f"http://127.0.0.1:{self.comfy.server_port}", "JOTUNHEIM_USER_ROOT": str(self.dir / "root")}
        self.log, self.env = open(self.dir / "log", "w"), env
        self.url = f"http://localhost:{self.port}"
        self.start()

    def start(self) -> None:
        self.proc = subprocess.Popen([sys.executable, "service.py"], cwd=self.dir / "app", env=self.env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                urllib.request.urlopen(self.url + "/api/health", timeout=1)
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError((self.dir / "log").read_text()[-2000:])

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:                # a page still listens to a stream
            self.proc.kill()
            self.proc.wait(5)

    def held(self) -> list[str]:
        d = self.dir / "app" / "data" / "held"
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []

    def close(self) -> None:
        self.comfy.shutdown()
        self.stop()
        self.log.close()
        shutil.rmtree(self.dir, ignore_errors=True)


async def tab(ctx, url: str, before: str = ""):
    """A blank page of the server's own origin, under its security policy, with the store."""
    pg = await ctx.new_page()
    await pg.goto(url + "/api/health")
    await pg.evaluate(PICKER + before + ";0")
    await pg.add_script_tag(url=url + "/istatic/store-folder.js")
    await pg.add_script_tag(url=url + "/istatic/store.js")
    await pg.evaluate(HELPERS + ";0")
    return pg


CHECKS = {}


OWN = set()


def check(both: bool = False, own: bool = False):
    """page_* checks get no blank page: they open the real one themselves. `own`: a server to itself,
    since the others' jobs take turns with this check's."""
    def add(fn):
        for place in (("browser", "folder") if both else ("browser",)):
            CHECKS[f"{fn.__name__}[{place}]" if both else fn.__name__] = (fn, place)
        if own:
            OWN.add(fn)
        return fn
    return add


def same(got, want, what: str) -> None:
    if got != want:
        raise AssertionError(f"{what}: got {got!r}, wanted {want!r}")


# ── both places ──────────────────────────────────────────────────────────────

@check(both=True)
async def keeps_what_it_is_given(ctx, url, pg, place):
    r = await pg.evaluate("""async () => {
        const a = await png(1200, 800, 'red'), b = await png(300, 900, 'blue');
        const v = new Blob([new Uint8Array(9 << 20).fill(7)], {type: 'video/mp4'});
        await S.add({name: 'a.png', size: a.size, created: 100, job_id: 'j1', meta: {settings: {seed: 7}}}, a);
        await S.add({name: 'v.mp4', created: 300}, v);
        await S.add({name: 'b.png', created: 200}, b);
        const t = await S.thumbUrl('a.png'), bmp = await createImageBitmap(await (await fetchBlob(t)));
        return {state: await S.state(), items: await S.items(), meta: await S.meta('a.png'), none: await S.meta('b.png'),
                same: [await hash(a) === await hash(await S.blob('a.png')), await hash(v) === await hash(await S.blob('v.mp4'))],
                thumb: [bmp.width, bmp.height], videoThumb: await S.thumbUrl('v.mp4'), usage: (await S.usage()).count}; }""")
    same(r["state"], place, "state")
    same([i["name"] for i in r["items"]], ["v.mp4", "b.png", "a.png"], "newest first")
    same([(i["type"], i["meta"], i["job_id"]) for i in r["items"]],
         [("video/mp4", False, None), ("image/png", False, None), ("image/png", True, "j1")], "items")
    same(r["meta"], {"settings": {"seed": 7}}, "settings")
    same((r["none"], r["same"], r["thumb"], r["videoThumb"], r["usage"]),
         (None, [True, True], [420, 280], None, 3), "contents")
    await pg.close()
    pg = await tab(ctx, url)
    same(await pg.evaluate("async () => [await S.state(), await names(), (await S.blob('v.mp4')).size]"),
         [place, ["v.mp4", "b.png", "a.png"], 9 << 20], "after a reload")


@check(both=True)
async def shows_an_object_url(ctx, url, pg, place):
    r = await pg.evaluate("""async () => {
        await S.add({name: 'a.png'}, await png(20, 10, 'red'));
        const u = await S.url('a.png'), im = new Image(); im.src = u; await im.decode();
        S.release(u); return [im.naturalWidth, im.naturalHeight]; }""")
    same(r, [20, 10], "an image under the page's security policy")


@check(both=True)
async def deletes_every_part(ctx, url, pg, place):
    r = await pg.evaluate("""async () => {
        for (const n of ['a.png', 'b.png']) await S.add({name: n, meta: {x: 1}}, await png(9, 9, n === 'a.png' ? 'red' : 'blue'));
        await S.thumbUrl('a.png'); await S.remove('a.png'); await S.remove('a.png');
        const d = await new Promise(ok => { const r = indexedDB.open('iguana_studio'); r.onsuccess = () => ok(r.result); });
        const keys = s => new Promise(ok => { const r = d.transaction(s).objectStore(s).getAllKeys(); r.onsuccess = () => ok(r.result); });
        return {names: await names(), blob: await code(S.blob('a.png')), meta: await S.meta('a.png'),
                items: await keys('items'), blobs: await keys('blobs')}; }""")
    same((r["names"], r["blob"], r["meta"]), (["b.png"], "missing", None), "after deleting")
    if place == "browser":
        same((r["items"], r["blobs"]), (["b.png"], ["b.png"]), "what IndexedDB holds")
    else:
        same(await pg.evaluate("ls('Iguana Studio', 'iguana-data', 'settings')"), ["b.png.json"], "records")


@check(both=True)
async def adding_again_makes_no_second_item(ctx, url, pg, place):
    r = await pg.evaluate("""async () => {
        const a = await png(50, 50, 'red'), b = await png(50, 50, 'blue');
        const one = await S.add({name: 'a.png', job_id: 'j'}, a), again = await S.add({name: 'a.png', job_id: 'j'}, a);
        const other = await S.add({name: 'a.png'}, b), other2 = await S.add({name: 'a.png'}, b);
        return [one, again, other, other2, (await names()).sort(), await hash(a) === await hash(await S.blob('a.png'))]; }""")
    same(r, ["a.png", "a.png", "a-2.png", "a-2.png", ["a-2.png", "a.png"], True], "names")


@check(both=True)
async def a_second_tab_sees_changes(ctx, url, pg, place):
    two = await tab(ctx, url)
    await two.evaluate("async () => { await S.items(); window.told = new Promise(ok => S.onChange(async () => ok(await names()))); return 0 }")
    await pg.evaluate("async () => S.add({name: 'a.png'}, await png(9, 9, 'red'))")
    same(await two.evaluate("Promise.race([told, new Promise(ok => setTimeout(ok, 5000, 'nothing'))])"), ["a.png"], "the other tab")


@check(both=True)
async def two_tabs_saving_the_same_output_make_one(ctx, url, pg, place):
    two = await tab(ctx, url)
    add = "async () => S.add({name: 'a.png', job_id: 'j'}, await png(400, 400, 'red'))"
    same(await asyncio.gather(pg.evaluate(add), two.evaluate(add)), ["a.png", "a.png"], "names given")
    same(await pg.evaluate("names()"), ["a.png"], "items")


@check(both=True)
async def refuses_what_is_not_whole_or_not_media(ctx, url, pg, place):
    r = await pg.evaluate("""async () => { const b = await png(9, 9, 'red');
        return [await code(S.add({name: 'a.png', size: b.size + 1}, b)), await code(S.add({name: 'a.png'}, new Blob([]))),
                await code(S.add({name: 'a.html'}, b)), await S.add({name: '../x/..a:b.png'}, b), await names()]; }""")
    same(r, ["short", "short", "bad", "_x_..a_b.png", ["_x_..a_b.png"]], "codes and names")


@check(both=True)
async def an_unreadable_image_is_still_kept(ctx, url, pg, place):
    r = await pg.evaluate("async () => { await S.add({name: 'a.png'}, new Blob(['not a png'])); return [await names(), await S.thumbUrl('a.png')]; }")
    same(r, [["a.png"], None], "item and thumbnail")


@check(both=True)
async def a_failed_write_leaves_no_item(ctx, url, pg, place):
    if place == "browser":                               # really full, not a pretend error
        cdp = await ctx.new_cdp_session(pg)
        await cdp.send("Storage.overrideQuotaForOrigin", {"origin": url, "quotaSize": 2 << 20})
        r = await pg.evaluate("""async () => { await S.add({name: 'ok.png'}, await png(9, 9, 'red'));
            const big = new Blob([crypto.getRandomValues(new Uint8Array(65536)), new Uint8Array(12 << 20)]);
            return [await code(S.add({name: 'big.mp4'}, big)), await names()]; }""")
        same(r, ["full", ["ok.png"]], "a full browser")
        return
    r = await pg.evaluate("""async () => { await S.add({name: 'ok.png'}, await png(9, 9, 'red'));
        const real = FileSystemFileHandle.prototype.createWritable, out = [];
        for (const failing of ['a.png', 'a.png.json']) {
          FileSystemFileHandle.prototype.createWritable = async function (...x) { const w = await real.apply(this, x);
            if (this.name === failing) w.write = async () => { throw new DOMException('full', 'QuotaExceededError'); }; return w; };
          out.push(await code(S.add({name: 'a.png'}, await png(9, 9, 'blue'))));
        }
        FileSystemFileHandle.prototype.createWritable = real;
        return [out, await names(), await ls('Iguana Studio'), await ls('Iguana Studio', 'iguana-data', 'settings')]; }""")
    same(r, [["full", "full"], ["ok.png"], ["iguana-data", "ok.png"], ["ok.png.json"]], "a full drive")


@check(both=True)
async def prompts_are_saved_overwritten_and_deleted(ctx, url, pg, place):
    r = await pg.evaluate("""async () => { const p = (name, x, saved) => S.savePrompt({name, fields: {'f-extra': x}, saved});
        await p('one', 'a', 1); await p('two', 'b', 2); await p(' one ', 'c', 3);
        const list = (await S.prompts()).map(q => [q.name, q.fields['f-extra']]);
        await S.removePrompt('two'); await S.removePrompt('nope');
        return [list, (await S.prompts()).map(q => q.name), await code(p('', 'x')), await code(p('n'.repeat(81), 'x')),
                await code(p('n', 'x'.repeat(4001)))]; }""")
    same(r, [[["one", "c"], ["two", "b"]], ["one"], "bad", "bad", "bad"], "prompts")


@check(both=True)
async def styles_are_kept_changed_and_deleted(ctx, url, pg, place):
    r = await pg.evaluate("""async () => { const s = (id, name, x) => S.saveStyle({id, name, x});
        await s('b', 'Zoo', 1); await s('a', 'Ärt', 1); await s('c', 'Art', 1); await s('b', 'Zoo', 2);
        const list = (await S.styles()).map(q => [q.id, q.name, q.x]);
        await S.removeStyle('c'); await S.removeStyle('nope');
        const bad = [await code(s('', 'x')), await code(s('../a', 'x')), await code(s('d', 'x', 'y'.repeat(20001)))];
        for (let i = 0; i < 198; i++) await s('n' + i, 'n');
        return [list, bad, await code(s('one-more', 'x')), await code(s('a', 'again')), (await S.styles()).length,
                (await indexedDB.databases()).map(d => [d.name, d.version]).sort()]; }""")
    same(r[0], [["c", "Art", 1], ["a", "Ärt", 1], ["b", "Zoo", 2]], "styles")
    same(r[1:5], [["bad"] * 3, "bad", "ok", 200], "limits")
    same([d for d in r[5] if d[0] == "iguana_studio"], [["iguana_studio", 1]], "the gallery's database is as it was (D-14)")
    if place == "browser":
        await pg.reload()
        await pg.add_script_tag(url=url + "/istatic/store-folder.js")
        await pg.add_script_tag(url=url + "/istatic/store.js")
        same(await pg.evaluate("async () => (await iguanaStore.styles()).length"), 200, "after a reload")


@check(both=True)
async def a_thousand_items_list_quickly(ctx, url, pg, place):
    ms = await pg.evaluate("""async (place) => {
        const b = await png(8, 8, 'red'), bytes = await b.arrayBuffer();
        if (place === 'browser') {
          await S.items();
          const d = await new Promise(ok => { const r = indexedDB.open('iguana_studio'); r.onsuccess = () => ok(r.result); });
          await new Promise(ok => { const t = d.transaction(['items', 'blobs'], 'readwrite'); t.oncomplete = ok;
            for (let i = 0; i < 1000; i++) { const name = `n${i}.png`;
              t.objectStore('items').add({name, type: 'image/png', size: b.size, created: i, job_id: null, meta: {ui: 'x'.repeat(800)}});
              t.objectStore('blobs').put(b, name); } });
        } else {
          const d = await disk('Iguana Studio'), s = await disk('Iguana Studio', 'iguana-data', 'settings');
          for (let i = 0; i < 1000; i += 50) await Promise.all(Array.from({length: 50}, async (_, k) => { const name = `n${i + k}.png`;
            await drop(d, name, bytes); await drop(s, name + '.json', JSON.stringify({created: i + k, meta: {ui: 'x'.repeat(800)}})); }));
        }
        const time = async () => { const t = performance.now(), n = (await S.items()).length; return [n, Math.round(performance.now() - t)]; };
        return [await time(), await time()]; }""", place)
    print(f"    1,000 items [{place}]: first {ms[0][1]} ms, then {ms[1][1]} ms")
    same([ms[0][0], ms[1][0]], [1000, 1000], "count")
    if ms[1][1] > 1000:
        raise AssertionError(f"listing 1,000 items took {ms[1][1]} ms")


# ── the folder ───────────────────────────────────────────────────────────────

@check()
async def the_folder_is_the_truth(ctx, url, pg, place):
    r = await pg.evaluate("""async () => {
        const p = await disk(); await drop(p, 'holiday.png', await png(9, 9, 'green'));
        await S.chooseFolder(); const d = await disk('Iguana Studio');
        await S.add({name: 'a.png'}, await png(9, 9, 'red'));
        await drop(d, 'theirs.jpg', await png(9, 9, 'blue')); await drop(d, 'notes.txt', 'mine'); await d.getDirectoryHandle('sub.png', {create: true});
        const first = (await names()).sort();
        let told = 0; S.onChange(() => told++); await S.items(); window.dispatchEvent(new Event('focus'));
        await new Promise(ok => setTimeout(ok, 300)); told = 0;
        await d.removeEntry('a.png'); window.dispatchEvent(new Event('focus')); await new Promise(ok => setTimeout(ok, 300));
        const toldOnce = told; window.dispatchEvent(new Event('focus')); await new Promise(ok => setTimeout(ok, 300));
        const after = await names(), toldAfter = told; await S.remove('theirs.jpg');
        return {first, after, toldOnce, toldAfter, txt: await code(S.remove('notes.txt')), left: await ls('Iguana Studio'), pictures: await ls()}; }""")
    same(r["first"], ["a.png", "theirs.jpg"], "what is in the folder")
    same((r["after"], r["toldOnce"], r["toldAfter"]), (["theirs.jpg"], 1, 1), "after one was removed outside the page")
    same((r["txt"], r["left"], r["pictures"]),
         ("bad", ["iguana-data", "notes.txt", "sub.png"], ["Iguana Studio", "holiday.png"]), "other files")


@check()
async def picking_the_folder_itself_works(ctx, url, pg, place):
    r = await pg.evaluate("""async () => { const d = await disk('Iguana Studio'); window.showDirectoryPicker = async () => d;
        const chosen = await S.chooseFolder(); await S.add({name: 'a.png'}, await png(9, 9, 'red')); return [chosen, await ls('Iguana Studio')]; }""")
    same(r, [True, ["a.png", "iguana-data"]], "no folder inside the folder")


@check()
async def no_folder_chosen_changes_nothing(ctx, url, pg, place):
    r = await pg.evaluate("""async () => { window.showDirectoryPicker = async () => { throw new DOMException('no', 'AbortError'); };
        const chosen = await S.chooseFolder(); await S.add({name: 'a.png'}, await png(9, 9, 'red')); return [chosen, await S.state(), await names()]; }""")
    same(r, [False, "browser", ["a.png"]], "a refused or cancelled picker")


@check()
async def a_folder_without_permission_waits(ctx, url, pg, place):
    await pg.evaluate("async () => { await S.chooseFolder(); await S.add({name: 'a.png'}, await png(9, 9, 'red')); return 0 }")
    await pg.close()
    pg = await tab(ctx, url, """window.perm = 'prompt'; FileSystemHandle.prototype.queryPermission = async () => perm;
        FileSystemHandle.prototype.requestPermission = async () => perm = window.answer;""")
    r = await pg.evaluate("""async () => { const b = await png(9, 9, 'blue'); const out = [await S.state(), await code(S.add({name: 'b.png'}, b)), await code(S.items())];
        window.answer = 'denied'; out.push(await S.reconnect(), await S.state());
        window.answer = 'granted'; out.push(await S.reconnect(), await S.state(), await S.add({name: 'b.png'}, b), (await names()).sort());
        perm = 'prompt'; window.dispatchEvent(new Event('focus')); await new Promise(ok => setTimeout(ok, 200)); out.push(await S.state()); return out; }""")
    same(r, ["reconnect", "reconnect", "reconnect", False, "reconnect", True, "folder", "b.png", ["a.png", "b.png"], "reconnect"], "states")


@check()
async def a_folder_that_is_gone_says_so(ctx, url, pg, place):
    r = await pg.evaluate("""async () => { await S.chooseFolder(); await S.add({name: 'a.png'}, await png(9, 9, 'red'));
        await (await disk()).removeEntry('Iguana Studio', {recursive: true});
        const out = [await code(S.add({name: 'b.png'}, await png(9, 9, 'blue'))), await S.state(), await code(S.items())];
        out.push(await S.chooseFolder(), await names()); return out; }""")
    same(r, ["gone", "gone", "gone", True, []], "states")


@check()
async def damaged_prompts_are_not_overwritten(ctx, url, pg, place):
    r = await pg.evaluate("""async () => { await S.chooseFolder(); await S.savePrompt({name: 'a', fields: {}});
        const d = await disk('Iguana Studio', 'iguana-data'); await drop(d, 'prompts.json', '[{"name": "a", ');
        return [await code(S.savePrompt({name: 'b', fields: {}})), await (await (await d.getFileHandle('prompts.json')).getFile()).text()]; }""")
    same(r, ["damaged", '[{"name": "a", '], "prompts.json")


@check()
async def damaged_styles_are_not_overwritten(ctx, url, pg, place):
    r = await pg.evaluate("""async () => { await S.chooseFolder(); await S.saveStyle({id: 'a', name: 'a'});
        const d = await disk('Iguana Studio', 'iguana-data'); await drop(d, 'styles.json', '[{"id": "a", ');
        return [await code(S.saveStyle({id: 'b', name: 'b'})), await (await (await d.getFileHandle('styles.json')).getFile()).text()]; }""")
    same(r, ["damaged", '[{"id": "a", '], "styles.json")


@check()
async def moving_takes_the_styles_along(ctx, url, pg, place):
    r = await pg.evaluate("""async () => { const s = (id, x) => S.saveStyle({id, name: id, x}), wait = () => new Promise(ok => setTimeout(ok, 5));
        await s('old', 1); await s('only', 1); await wait(); await S.chooseFolder(); await s('old', 2);
        const left = await S.leftInBrowser(); await S.moveToFolder();
        const got = (await S.styles()).map(q => [q.id, q.x]), after = await S.leftInBrowser(); await S.forgetFolder();
        return [left, got, after, await S.styles()]; }""")
    same(r, [2, [["old", 2], ["only", 1]], 0, []], "styles")


@check()
async def moving_to_a_folder_loses_nothing(ctx, url, pg, place):
    r = await pg.evaluate("""async () => {
        const h = {}; let n = 0;
        for (const c of ['red', 'green', 'blue', 'gold']) { const b = await png(60, 60, c); h[c + '.png'] = await hash(b);
          await S.add({name: c + '.png', created: ++n, meta: {c}}, b); }
        await S.savePrompt({name: 'p', fields: {x: 'new'}, saved: 5}); await S.savePrompt({name: 'q', fields: {x: 'old'}, saved: 1});
        await S.chooseFolder(); await S.savePrompt({name: 'q', fields: {x: 'newer'}, saved: 9});
        const before = [await names(), await S.leftInBrowser()];
        const real = FileSystemFileHandle.prototype.createWritable;            // cut off at the third
        FileSystemFileHandle.prototype.createWritable = async function (...x) { if (this.name === 'blue.png') throw new DOMException('full', 'QuotaExceededError'); return real.apply(this, x); };
        const cut = await code(S.moveToFolder()), half = [await names(), await S.leftInBrowser()];
        FileSystemFileHandle.prototype.createWritable = real;
        const steps = [], moved = await S.moveToFolder((a, b) => steps.push([a, b]));
        const whole = (await Promise.all(Object.entries(h).map(async ([k, v]) => v === await hash(await S.blob(k))))).every(Boolean);
        return {before, cut, half, moved, steps, whole, names: await names(), left: await S.leftInBrowser(), meta: await S.meta('gold.png'),
                prompts: (await S.prompts()).map(p => [p.name, p.fields.x])}; }""")
    same((r["before"], r["cut"], r["half"]), ([[], 6], "full", [["green.png", "red.png"], 4]), "cut off halfway")
    same((r["moved"], r["steps"], r["whole"], r["left"]), (2, [[1, 2], [2, 2]], True, 0), "run again")
    same((r["names"], r["meta"]), (["gold.png", "blue.png", "green.png", "red.png"], {"c": "gold"}), "order and settings")
    same(r["prompts"], [["q", "newer"], ["p", "new"]], "prompts")


@check()
async def a_browser_that_stores_nothing_says_so(ctx, url, pg, place):
    pg = await tab(ctx, url, "IDBFactory.prototype.open = () => { throw new DOMException('no', 'SecurityError'); };")
    r = await pg.evaluate("async () => [await S.state(), await code(S.items()), await code(S.add({name: 'a.png'}, await png(9, 9, 'red')))]")
    same(r, ["refused", "refused", "refused"], "codes")


# ── the whole page ───────────────────────────────────────────────────────────

async def page(ctx, url: str, before: str = "", place: str = "browser", legacy: bool = False):
    """`legacy`: let it offer the old gallery (every check shares the server that has one)."""
    pg = await ctx.new_page()
    if not legacy:
        await pg.add_init_script("""try { localStorage.getItem('iguana.legacy') ||
            localStorage.setItem('iguana.legacy', '{"asked": true}'); } catch {}""")
    await pg.add_init_script("""window.showDirectoryPicker = async () => {
        if (!navigator.userActivation.isActive) throw new DOMException('no click', 'SecurityError');
        return (await navigator.storage.getDirectory()).getDirectoryHandle('Pictures', {create: true}); };
        """ + before)
    await pg.goto(url + "/iguana/")
    await loaded(pg)
    if place == "folder":
        await pg.click("#store-notice [data-place=choose]")
        await pg.wait_for_function("document.getElementById('gallery-place').textContent === 'Pictures/Iguana Studio'")
    return pg


async def loaded(pg) -> None:
    await pg.wait_for_function("document.querySelector('#g-checkpoint option:not([value=\"\"])') && window.iguanaStore"
                               " && !/loading/.test(document.getElementById('gallery-count').textContent)"
                               " && /connected/.test(document.getElementById('status-label').textContent)", timeout=45_000)
    await pg.evaluate("window.S = window.iguanaStore; window.names = async () => (await S.items()).map(i => i.name); 0")


async def generate(pg, prompt: str, wait: str = ".output-card") -> None:
    await pg.fill("#f-extra", prompt)
    await pg.click("#top-gen-btn")
    await pg.wait_for_selector(wait, timeout=20_000)


async def until(pg, js: str, arg=None, seconds: float = 20) -> None:
    """Waits for an async condition. (wait_for_function takes the promise itself for a yes.)"""
    end, last = time.time() + seconds, None
    while time.time() < end:
        try:
            last = await pg.evaluate(js, arg)
        except Exception as exc:  # noqa: BLE001 - e.g. the folder is not back yet
            last = str(exc)[:200]
        if last is True:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"waited {seconds}s for {js[:120]}: {last}")


async def saved(pg, count: int) -> list[str]:
    """The gallery's names, once there are `count` and no job is outstanding."""
    await until(pg, """async n => (await iguanaStore.items()).length === n &&
        (localStorage.getItem('iguana.jobs') || '[]') === '[]'""", count)
    return await pg.evaluate("names()")


async def pending(pg) -> list[str]:
    return await pg.evaluate("JSON.parse(localStorage.getItem('iguana.jobs') || '[]').map(j => j.id)")


async def open_gallery(pg) -> None:
    await pg.click("[data-screen=gallery]")
    await pg.wait_for_selector("#gallery-grid.open")


@check(both=True)
async def page_keeps_what_it_makes(ctx, url, server, place):
    pg = await page(ctx, url, place=place)
    await generate(pg, "a red cube")
    name, = await saved(pg, 1)
    same(bool(re.fullmatch(r"text2img-\d{8}-\d{6}-[0-9a-f]{4}\.png", name)), True, name)
    same(await pg.evaluate("document.querySelector('.output-img').naturalWidth"), 320, "the picture on screen")
    same("seed" in await pg.text_content(".output-meta"), True, "the settings line")
    same(await pg.is_hidden(".output-warn"), True, "no warning")
    await pg.reload()
    await loaded(pg)
    same(await pg.text_content("#gallery-count"), "1 item · 1 KB", "count")
    await open_gallery(pg)
    await pg.wait_for_function("document.querySelector('.gthumb')?.naturalWidth > 0")
    if place == "folder":
        same(await pg.text_content("#gallery-place"), "Pictures/Iguana Studio", "place")
    # Another browser profile, and the server, have none of it.
    other = await ctx.browser.new_context()
    two = await page(other, url)
    same(await two.text_content("#gallery-count"), "0 items", "the other profile")
    await other.close()


@check()
async def page_gets_a_job_its_tab_left(ctx, url, server, place):
    pg = await page(ctx, url)
    await generate(pg, "HOLD left-behind", ".job-cancel:not([hidden])")
    job, = await pending(pg)
    await pg.close(run_before_unload=False)
    pg = await page(ctx, url)
    await pg.wait_for_selector(".job-cancel:not([hidden])", timeout=20_000)        # followed again
    await pg.goto("about:blank")
    Comfy.released.add("left-behind")
    for _ in range(100):
        if (server.dir / "app/data/held" / job / "job.json").exists():
            break
        await asyncio.sleep(0.1)
    await pg.goto(url + "/iguana/")                                                # finished meanwhile
    await loaded(pg)
    await pg.wait_for_selector(".output-card", timeout=20_000)
    await saved(pg, 1)
    same(job in server.held(), False, "still held")


@check()
async def page_says_when_the_browser_is_full(ctx, url, server, place):
    pg = await page(ctx, url)
    cdp = await ctx.new_cdp_session(pg)
    await cdp.send("Storage.overrideQuotaForOrigin", {"origin": url, "quotaSize": 1})
    await generate(pg, "too much", ".output-warn:not([hidden])")
    text = await pg.text_content(".output-warn")
    same("This browser is out of space, so text2img-" in text and "Download it now" in text, True, text)
    job, = await pending(pg)
    same(job in server.held(), True, "still held")
    async with pg.expect_download() as d:
        await pg.click(".output-warn a")
    same((await (await d.value).path()).stat().st_size > 0, True, "download")
    await pg.click(".output-card .item-menu-btn", force=True)
    async with pg.expect_download():
        await pg.click("#item-menu [data-act=download]")
    await cdp.send("Storage.overrideQuotaForOrigin", {"origin": url})               # room again
    await pg.evaluate("S.savePrompt({name: 'x', fields: {}})")                      # any change will do
    await saved(pg, 1)
    await pg.wait_for_selector(".output-warn", state="hidden")
    same(job in server.held(), False, "still held after saving")
    same(await pg.locator(".output-card").count(), 1, "cards")


@check()
async def page_says_when_the_folder_cannot_be_written(ctx, url, server, place):
    pg = await page(ctx, url, place="folder")
    await pg.evaluate("""() => { window.real = FileSystemFileHandle.prototype.createWritable;
        FileSystemFileHandle.prototype.createWritable = async () => { throw new DOMException('disk full', 'QuotaExceededError'); }; }""")
    await generate(pg, "no room", ".output-warn:not([hidden])")
    text = await pg.text_content(".output-warn")
    same("The drive your folder is on is out of space" in text, True, text)
    job, = await pending(pg)
    same(job in server.held(), True, "still held")
    await pg.evaluate("() => { FileSystemFileHandle.prototype.createWritable = window.real; }")
    await pg.reload()                                                              # as the message says
    await loaded(pg)
    await saved(pg, 1)
    same(job in server.held(), False, "still held after saving")


@check()
async def page_can_discard_what_was_not_saved(ctx, url, server, place):
    pg = await page(ctx, url)
    cdp = await ctx.new_cdp_session(pg)
    await cdp.send("Storage.overrideQuotaForOrigin", {"origin": url, "quotaSize": 1})
    await generate(pg, "unwanted", ".output-warn:not([hidden])")
    job, = await pending(pg)
    await pg.click(".output-card .item-menu-btn", force=True)
    await pg.click("#item-menu [data-act=delete]")
    await pg.click(".wapyt-msg-btn-primary")
    await pg.wait_for_selector(".output-card", state="detached")
    await saved(pg, 0)
    same(job in server.held(), False, "still held")


@check()
async def page_waits_for_the_folder(ctx, url, server, place):
    pg = await page(ctx, url, place="folder")
    await generate(pg, "first")
    await saved(pg, 1)
    await pg.close()
    pg = await page(ctx, url, """window.perm = 'prompt'; FileSystemHandle.prototype.queryPermission = async () => perm;
        FileSystemHandle.prototype.requestPermission = async () => perm = navigator.userActivation.isActive ? 'granted' : 'denied';""")
    same("needs permission to use its folder" in await pg.text_content("#store-notice"), True, "notice")
    await generate(pg, "second", ".output-warn:not([hidden])")
    same("is not saved yet" in await pg.text_content(".output-warn"), True, "warning")
    job, = await pending(pg)
    same(job in server.held(), True, "held")
    await open_gallery(pg)
    await pg.click("#gallery-place-btn")
    await saved(pg, 2)
    await pg.click("[data-screen=generate]")
    await saved(pg, 2)
    same((await pg.is_hidden("#store-notice"), await pg.is_hidden(".output-warn")), (True, True), "notices gone")


@check()
async def page_explains_a_refused_folder(ctx, url, server, place):
    pg = await page(ctx, url, "window.showDirectoryPicker = async () => { throw new DOMException('x', 'AbortError'); };")
    await pg.click("#store-notice [data-place=choose]")
    await pg.wait_for_selector("#store-notice code")
    text = await pg.text_content("#store-notice")
    same("No folder was chosen, so your images stay in this browser." in text, True, text)
    same(await pg.text_content("#store-notice code"),
         "flatpak override --user --filesystem=xdg-pictures org.chromium.Chromium", "command")
    await generate(pg, "still kept")
    await saved(pg, 1)
    await pg.click("#store-notice [data-place=dismiss]")
    await pg.reload()
    await loaded(pg)
    same((await pg.is_hidden("#store-notice"), await pg.text_content("#gallery-place-btn")), (True, "Choose a folder…"), "asked once")


@check()
async def page_moves_to_a_folder_later(ctx, url, server, place):
    pg = await page(ctx, url)
    await pg.click("#store-notice [data-place=dismiss]")
    await generate(pg, "one")
    before = await saved(pg, 1)
    await open_gallery(pg)
    await pg.click("#gallery-place-btn")
    await until(pg, "async () => await S.state() === 'folder' && !await S.leftInBrowser() && (await S.items()).length === 1")
    same((await pg.evaluate("names()"), (await pg.evaluate("n => S.meta(n)", before[0]))["task"]), (before, "text2img"), "moved")
    await pg.wait_for_function("document.getElementById('gallery-count').textContent.startsWith('1 item ')")


@check()
async def page_makes_no_second_copy(ctx, url, server, place):
    """The server could not be told that the output was saved: it is collected again."""
    pg = await page(ctx, url)
    calls = []

    async def block(route):
        calls.append(route.request.url)
        await route.abort()
    await pg.route(re.compile("collected"), block)
    await generate(pg, "confirmed later")
    await until(pg, "async () => (await S.items()).length === 1")
    await pg.wait_for_timeout(500)
    same((len(calls) > 0, len(await pending(pg))), (True, 1), "blocked, and still on the list")
    await pg.unroute(re.compile("collected"))
    await pg.reload()
    await loaded(pg)
    await saved(pg, 1)


@check()
async def page_fetches_a_cut_off_file_again(ctx, url, server, place):
    pg = await page(ctx, url)
    tries = []

    async def cut(route):
        tries.append(1)
        if len(tries) == 1:
            r = await route.fetch()
            return await route.fulfill(status=200, body=(await r.body())[:40], content_type="image/png")
        await route.continue_()
    await pg.route("**/held/**", cut)
    await generate(pg, "cut off")
    await saved(pg, 1)
    same((len(tries), await pg.evaluate("document.querySelector('.output-img').naturalWidth")), (2, 320), "tries, picture")


async def rows(pg) -> list[str]:
    return await pg.evaluate("[...document.querySelectorAll('.job-row')].map(r => r.querySelector('.job-what').textContent"
                             " + ' | ' + r.querySelector('.job-text').textContent)")


async def listed(pg, *want: str, seconds: float = 20) -> None:
    """Waits until the list is these jobs: 'the prompt | the start of what is said of it'."""
    end = time.time() + seconds
    while time.time() < end:
        got = await rows(pg)
        if len(got) == len(want) and all(g.startswith("Generate " + w) for g, w in zip(got, want)):
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"the list is {got}, wanted {want}")


async def queue(pg, prompt: str, steps: int = 20) -> None:
    await pg.fill("#g-steps", str(steps))
    await pg.fill("#f-extra", prompt)
    await pg.click("#top-gen-btn")                                                 # waits until it is enabled
    await pg.wait_for_function("p => [...document.querySelectorAll('.job-row')].some(r => r.dataset.job && r.textContent.includes(p))", arg=prompt)


@check(own=True)
async def page_queues_jobs(ctx, url, server, place):
    pg = await page(ctx, url)
    for n in (1, 2, 3):
        await queue(pg, f"HOLD q{n} a lighthouse on a cliff in a storm, seen from a small boat", 10 + n)
    q = "HOLD q{} a lighthouse on a cliff in a storm, seen from a small boat | {}".format
    await listed(pg, q(1, ""), q(2, "Waiting · next"), q(3, "Waiting · 2 jobs ahead"))
    same((await rows(pg))[0].endswith("Waiting"), False, "the first one runs")
    same(await pg.is_disabled("#free-btn"), True, "Free memory while jobs wait")
    if out := os.environ.get("SHOTS"):
        await pg.screenshot(path=f"{out}/queue.png")
        await pg.set_viewport_size({"width": 768, "height": 900})
        await pg.locator("#job-list").scroll_into_view_if_needed()
        await pg.screenshot(path=f"{out}/queue-narrow.png")
        same(await pg.evaluate("(l => l.scrollWidth <= l.clientWidth)(document.getElementById('job-list'))"), True, "fits a narrow page")
        await pg.set_viewport_size({"width": 1280, "height": 720})
    await pg.click(".job-row:nth-child(2) .job-cancel")
    await listed(pg, q(1, ""), q(3, "Waiting · next"))
    await pg.wait_for_selector(".cancelled-card")
    same((await pg.text_content(".cancelled-card")).startswith("Cancelled: “HOLD q2"), True, "which one was cancelled")
    Comfy.released.update(("q1", "q3"))
    await saved(pg, 2)
    await listed(pg)
    same(await pg.evaluate("(async () => Promise.all((await S.items()).map(async i => (await S.meta(i.name)).settings.steps)))()"),
         [13, 11], "each with its own settings, newest first")
    same(await pg.locator(".output-card").count(), 2, "results on the page")
    same(await pg.is_enabled("#free-btn"), True, "Free memory afterwards")
    same(any("q2" in j["text"] for j in Comfy.jobs.values()), False, "the cancelled one reached ComfyUI")
    same(list((server.dir / "app/data/queue").iterdir()), [], "left on the server")


@check(own=True)
async def page_shows_the_queue_in_every_tab(ctx, url, server, place):
    pg = await page(ctx, url)
    for n in (1, 2, 3):
        await queue(pg, f"HOLD t{n}")
    two = await page(ctx, url)
    await listed(two, "HOLD t1 | ", "HOLD t2 | Waiting · next", "HOLD t3 | Waiting · 2 jobs ahead")
    await two.click(".job-row:nth-child(2) .job-cancel")
    await listed(two, "HOLD t1 | ", "HOLD t3 | Waiting · next")
    await listed(pg, "HOLD t1 | ", "HOLD t3 | Waiting · next")
    await pg.reload()                                                              # in the middle of it
    await loaded(pg)
    await listed(pg, "HOLD t1 | ", "HOLD t3 | Waiting · next")
    Comfy.released.update(("t1", "t3"))
    await saved(two, 2)
    await listed(pg)
    await listed(two)
    same(await pg.locator(".output-card").count() + await two.locator(".output-card").count(), 2, "shown once each")
    same(server.held(), [], "still held")


@check(own=True)
async def page_deals_with_each_job_once(ctx, url, server, place):
    """The next jobs end while the first one's file takes longer than a job may go untouched."""
    pg = await page(ctx, url)
    slow = []

    async def held(route):
        if not slow:
            slow.append(route.request.url)
            await asyncio.sleep(24)                                                # QUIET is 15 s, tend() runs every 10
        await route.continue_()
    await ctx.route("**/held/**", held)
    for n in (1, 2, 3):
        await queue(pg, f"HOLD {'BAD' if n == 2 else 'ok'} s{n}")
    two = await page(ctx, url)
    Comfy.released.update(("s1", "s2", "s3"))
    await until(pg, "async () => (await iguanaStore.items()).length === 2", seconds=40)
    await saved(pg, 2)
    same([await p.locator(".error-card").count() for p in (pg, two)], [1, 0], "errors shown")
    same([await p.locator(".output-card").count() for p in (pg, two)], [2, 0], "results shown")


@check(own=True)
async def page_keeps_its_queue_through_a_restart(ctx, url, server, place):
    pg = await page(ctx, url)
    await queue(pg, "HOLD r1")
    await listed(pg, "HOLD r1 | ")
    await queue(pg, "r2")
    await listed(pg, "HOLD r1 | ", "r2 | Waiting · next")
    await asyncio.to_thread(server.stop)
    await pg.wait_for_selector(".lost-card")
    server.start()
    await pg.wait_for_selector(".output-card", timeout=30_000)
    await saved(pg, 1)
    same("Iguana restarted while this job was running" in await pg.text_content(".error-card:not(.lost-card)"), True, "the one that ran")
    same(await pg.locator(".lost-card").count(), 0, "the lost connection is still shown")


@check()
async def page_two_tabs_make_one(ctx, url, server, place):
    pg, two = await page(ctx, url), await page(ctx, url)
    await generate(pg, "HOLD two-tabs", ".job-cancel:not([hidden])")
    await two.wait_for_timeout(500)
    same(await two.is_enabled("#top-gen-btn"), True, "the other tab is free")
    await two.reload()                                                             # and leaves it alone
    await loaded(two)
    Comfy.released.add("two-tabs")
    await pg.wait_for_selector(".output-card", timeout=20_000)
    await saved(two, 1)
    await two.wait_for_function("document.getElementById('gallery-count').textContent.startsWith('1 item ')")


@check(both=True)
async def page_actions_work(ctx, url, server, place):
    pg = await page(ctx, url, place=place)
    await generate(pg, "one cube")
    await pg.wait_for_function("document.querySelectorAll('.output-card').length === 1")
    await pg.fill("#f-extra", "two cubes")
    await pg.click("#top-gen-btn")
    names = await saved(pg, 2)
    await open_gallery(pg)
    await pg.click(".gallery-item >> nth=0 >> .gthumb")
    await pg.wait_for_function("document.getElementById('iv-dims').textContent === '320 × 200'")
    same((await pg.text_content("#iv-name"), await pg.text_content("#iv-count")), (names[0], "1 / 2"), "viewer")
    await pg.wait_for_function("document.getElementById('iv-info').textContent.includes('seed')")
    async with pg.expect_download() as d:
        await pg.click("#iv-bar-x, #iv [data-act=download]")
    same((await d.value).suggested_filename, names[0], "download name")
    async with ctx.expect_page() as tab_:
        await pg.click("#iv [data-act=tab]")
    t = await tab_.value
    await t.wait_for_load_state()
    same(await t.evaluate("document.images[0]?.naturalWidth"), 320, "in its own tab")
    await t.close()
    await pg.keyboard.press("ArrowRight")
    await pg.wait_for_function(f"document.getElementById('iv-name').textContent === '{names[1]}'")
    await pg.click("#iv [data-act=reuse]")                                          # the first prompt
    await pg.click(".wapyt-msg-btn-primary")
    await pg.wait_for_function("document.getElementById('f-extra').value === 'one cube'")
    # Refine from the gallery sends the stored file itself.
    await open_gallery(pg)
    await pg.hover(".gallery-item >> nth=1")
    await pg.click(".gallery-item >> nth=1 >> .item-menu-btn")
    await pg.click("#item-menu [data-act=refine]")
    await pg.wait_for_selector("#refine-thumb:not(.hidden)")
    await pg.fill("#f-extra", "refined")
    sent = len(Comfy.uploads)
    await pg.click("#top-gen-btn")
    await saved(pg, 3)
    original = bytes(await pg.evaluate(f"async () => Array.from(new Uint8Array(await (await S.blob('{names[1]}')).arrayBuffer()))"))
    same(any(original in u for u in Comfy.uploads[sent:]), True, "what ComfyUI was sent")
    # Delete, from the gallery; its result card goes too.
    await open_gallery(pg)
    await pg.hover(".gallery-item >> nth=2")
    await pg.click(".gallery-item >> nth=2 >> .item-menu-btn")
    await pg.click("#item-menu [data-act=delete]")
    dialog = await pg.text_content(".wapyt-msg-overlay")
    same(("your folder" if place == "folder" else "this browser") in dialog, True, dialog)
    await pg.click(".wapyt-msg-btn-primary")
    same(names[1] in await saved(pg, 2), False, "deleted")
    same(await pg.locator(f".output-card[data-file='{names[1]}']").count(), 0, "its card")


@check(both=True)
async def page_keeps_saved_prompts(ctx, url, server, place):
    pg = await page(ctx, url, place=place)

    async def save(text: str, name: str = "") -> None:
        await pg.fill("#f-extra", text)
        await pg.click("#sp-save")
        await pg.wait_for_selector(".wapyt-msg-overlay input")
        if name:
            await pg.fill(".wapyt-msg-overlay input", name)
        await pg.click(".wapyt-msg-btn-primary")
    listed = "[...document.querySelectorAll('#saved-prompts option')].slice(1).map(o => o.value)"
    await save("a castle, at dusk")                                                # named after its text
    await pg.wait_for_function("document.getElementById('saved-prompts').value === 'a castle'")
    await save("a harbour", "sea \"view\" <b>")
    await pg.wait_for_function("document.getElementById('saved-prompts').options.length === 3")
    await pg.reload()
    await loaded(pg)                                                               # they load after the gallery
    await pg.wait_for_function("document.getElementById('saved-prompts').options.length === 3")
    same(await pg.evaluate(listed), ["sea \"view\" <b>", "a castle"], "after a reload, last saved first")
    await pg.select_option("#saved-prompts", "a castle")                           # over another prompt: asks
    await pg.click(".wapyt-msg-btn-primary")
    await pg.wait_for_function("document.getElementById('f-extra').value === 'a castle, at dusk'")
    # Overwriting the picked one asks nothing; a store change elsewhere keeps the pick.
    await save("a castle at noon")
    await until(pg, "async () => (await S.prompts())[0].fields['f-extra'] === 'a castle at noon'")
    two = await page(ctx, url) if place == "browser" else None
    if two:
        same(await two.evaluate(listed), ["a castle", "sea \"view\" <b>"], "another tab")
        await two.evaluate("S.removePrompt('sea \"view\" <b>')")
    else:
        await pg.evaluate("S.removePrompt('sea \"view\" <b>')")
    await pg.wait_for_function("document.getElementById('saved-prompts').options.length === 2")
    same(await pg.input_value("#saved-prompts"), "a castle", "still picked")
    await save("x" * 4001)
    await pg.wait_for_function("document.body.textContent.includes('too long to save')")
    await pg.click("#sp-del")
    await pg.click(".wapyt-msg-btn-primary")
    await pg.wait_for_function("document.getElementById('saved-prompts').options.length === 1")
    same((await pg.evaluate("S.prompts()"), await pg.input_value("#f-extra")), ([], "x" * 4001), "deleted; the text stays")
    other = await ctx.browser.new_context()
    fresh = await page(other, url)
    same(await fresh.evaluate(listed), [], "another profile")
    await other.close()


async def everything(pg) -> dict:
    """All there is in the store, bytes included."""
    if not await pg.evaluate("window.isSecureContext"):      # no crypto.subtle
        return {"items": await pg.evaluate("S.items()")}
    return await pg.evaluate("""async () => { const out = {prompts: await S.prompts(), items: []};
        for (const i of await S.items()) { const h = await crypto.subtle.digest('SHA-256', await (await S.blob(i.name)).arrayBuffer());
          out.items.push({...i, meta: await S.meta(i.name), sha: Array.from(new Uint8Array(h)).join()}); }
        return out; }""")


async def exported(pg, parts: int = 1) -> list[Path]:
    files = []
    pg.on("download", files.append)
    await open_gallery(pg)
    await pg.click("#gallery-export")
    for _ in range(200):
        if len(files) == parts:
            break
        await asyncio.sleep(0.05)
    same(len(files), parts, "exported files")
    pg.remove_listener("download", files.append)
    out = []
    for d in files:
        same(bool(re.fullmatch(rf"iguana-studio-\d{{8}}-\dof{parts}\.zip", d.suggested_filename)), True, d.suggested_filename)
        out.append(Path(await d.path()))
    return out


async def toast_says(pg, text: str) -> None:
    await pg.wait_for_function("t => document.body.textContent.includes(t)", arg=text, timeout=15_000)


async def give(pg, *files) -> None:
    await pg.set_input_files("#import-input", [
        {"name": f"{i}.zip", "mimeType": "application/zip", "buffer": f if isinstance(f, bytes) else f.read_bytes()}
        for i, f in enumerate(files)])


@check()
async def page_exports_and_imports(ctx, url, server, place):
    pg = await page(ctx, url)
    await generate(pg, "exported")
    await saved(pg, 1)
    await pg.evaluate("""async () => { for (let i = 0; i < 3; i++)
        await S.add({name: `ü ${i}.png`, created: 1.7e9 + i}, new Blob([crypto.getRandomValues(new Uint8Array(5000))]));
        await S.savePrompt({name: 'kept', fields: {'f-extra': 'a "quoted" prompt'}}); }""")
    before = await everything(pg)
    one, = await exported(pg)
    with zipfile.ZipFile(one) as z:
        same(z.testzip(), None, "checksums")
        same(sorted(z.namelist()), sorted(["iguana.json"] + ["media/" + i["name"] for i in before["items"]]), "names")
        same({i.compress_type for i in z.infolist()}, {zipfile.ZIP_STORED}, "not compressed")
    # In a cleared browser: the same items, settings, dates and bytes.
    other = await ctx.browser.new_context()
    two = await page(other, url)
    await give(two, one)
    await toast_says(two, "Added 4 items and 1 prompt.")
    same(await everything(two), before, "after the import")
    await give(two, one)
    await toast_says(two, "Added 0 items. 4 were already here.")
    same(await everything(two), before, "after importing twice")
    # Nothing is added from a file that is not whole, or is not ours.
    await two.evaluate("async () => { for (const i of await S.items()) await S.remove(i.name); await S.removePrompt('kept'); }")
    data = one.read_bytes()
    flipped = bytearray(data)
    flipped[data.index(b"\x89PNG") + 20] ^= 1
    stranger = Path(server.dir) / "stranger.zip"
    with zipfile.ZipFile(stranger, "w") as z:
        z.writestr("media/a.png", b"x")
    for what, why in ((bytes(flipped), "damaged"), (data[:-300], "damaged"), (data[300:], "damaged"), (b"hello", "not a zip"),
                      (b"", "not a zip"), (stranger, "not an Iguana Studio export")):
        await two.evaluate("document.querySelectorAll('.wapyt-toast').forEach(e => e.remove())")
        await give(two, what)
        await toast_says(two, "was not imported")
        await toast_says(two, why)
        same(await everything(two), {"items": [], "prompts": []}, f"after a bad file ({why})")
    # A zip that was unpacked and packed again, compressed, is still an export.
    again = Path(server.dir) / "again.zip"
    with zipfile.ZipFile(one) as a, zipfile.ZipFile(again, "w", zipfile.ZIP_DEFLATED) as b:
        for n in a.namelist():
            b.writestr(n, a.read(n))
    await give(two, again)
    await until(two, "async () => (await S.items()).length === 4 && (await S.prompts()).length === 1")
    same(await everything(two), before, "after importing a repacked one")
    await other.close()


STYLE = {"schema": "iguana.image_style", "v": 1, "id": "s1", "name": "<b>Street</b>", "base": "SDXL", "look": "",
         "medium": "street photograph", "shot": "full body shot", "angle": "", "lens": "35mm lens", "depth": "", "film": "",
         "setting": "", "lighting": ["overcast light"], "palette": [], "mood": [], "detail": [], "negative": "illustration",
         "settings": {"width": 832, "height": 1216, "checkpoint": "", "steps": None, "cfg": None}}


@check()
async def page_exports_and_imports_styles(ctx, url, server, place):
    async def give_style(pg, doc):
        await pg.evaluate("document.querySelectorAll('.wapyt-toast').forEach(e => e.remove())")
        await pg.set_input_files("#import-input", [{"name": "s.json", "mimeType": "application/json",
                                 "buffer": doc if isinstance(doc, bytes) else json.dumps(doc).encode()}])
    pg = await page(ctx, url)
    await give_style(pg, STYLE)
    await toast_says(pg, "Added 1 style.")
    await give_style(pg, {**STYLE, "id": "another"})
    await toast_says(pg, "Added 0 items. 1 was already here.")
    await give_style(pg, {**STYLE, "name": "Changed"})                             # its id is taken: a new one
    await toast_says(pg, "Added 1 style.")
    styles = await pg.evaluate("S.styles()")
    same(sorted(s["name"] for s in styles), ["<b>Street</b>", "Changed"], "styles")
    same(len({s["id"] for s in styles}), 2, "ids")
    for bad, why in (({**STYLE, "shot": "x" * 301}, "Shot is too long"), (b"[1", "not an Iguana image style"),
                     ({"schema": "npc_maker.portrait_template"}, "not an Iguana image style"), (b" " * 70_000, "not an Iguana image style")):
        await give_style(pg, bad)
        await toast_says(pg, why)
    await pg.wait_for_function("!document.getElementById('gallery-export').hidden")  # styles alone can be exported
    one, = await exported(pg)
    with zipfile.ZipFile(one) as z:
        same(sorted(z.namelist()), ["iguana.json", "styles.json"], "names")
    other = await ctx.browser.new_context()
    two = await page(other, url, place="folder")
    await give(two, one)
    await toast_says(two, "Added 2 styles.")
    same(await two.evaluate("S.styles()"), styles, "after the import")
    # An export from before there were styles, and one with a style that can't be used among good ones.
    mixed = Path(server.dir) / "mixed.zip"
    with zipfile.ZipFile(one) as a, zipfile.ZipFile(mixed, "w") as b:
        b.writestr("iguana.json", a.read("iguana.json"))
        b.writestr("styles.json", json.dumps([{**STYLE, "base": "SD9"}, {**STYLE, "id": "s9", "name": "Third"}]))
    await give(two, mixed)
    await toast_says(two, "Added 1 style.")
    same(len(await two.evaluate("S.styles()")), 3, "the good one was added")
    await other.close()


@check()
async def page_exports_in_parts(ctx, url, server, place):
    pg = await page(ctx, url)
    await pg.evaluate("""async () => { iguanaZip.part = 10000; for (let i = 0; i < 5; i++)
        await S.add({name: `${i}.png`, created: 1.7e9 + i}, new Blob([crypto.getRandomValues(new Uint8Array(4000))])); }""")
    before = await everything(pg)
    parts = await exported(pg, 3)
    other = await ctx.browser.new_context()
    two = await page(other, url, place="folder")                                   # a folder takes them as well
    await give(two, parts[1])
    await until(two, "async () => (await S.items()).length === 2")                 # each one by itself
    await toast_says(two, "Added 2 items.")
    await give(two, *parts)
    await toast_says(two, "Added 3 items. 2 were already here.")
    same(await everything(two), before, "all parts")
    await open_gallery(two)
    same(await two.is_hidden("#gallery-export"), True, "a folder has no Export")
    await other.close()


# ── image styles ─────────────────────────────────────────────────────────────

SDXL, FLUX, SD15 = MODELS
STARTER = "starter-street-documentary-sdxl"


async def model(pg, name: str) -> None:
    await pg.wait_for_selector("#st-pick:not(.hidden)")
    await pg.select_option("#g-checkpoint", name)


async def text(pg, box: str = "st-prompt") -> str:
    return await pg.input_value("#" + box)


async def sent_graph(pg, count: int) -> dict:
    """The graph of the newest of `count` pictures of this page, as (positive, negative, size, steps)."""
    name = (await saved(pg, count))[0]
    meta = await pg.evaluate("n => S.meta(n)", name)
    mark = json.dumps(meta["settings"]["prompt"])
    graph = next(json.loads(j["text"]) for j in reversed(list(Comfy.jobs.values())) if mark in j["text"])
    texts = [n["inputs"].get("text_g", n["inputs"].get("text", n["inputs"].get("t5xxl"))) for n in graph.values()
             if n["class_type"].startswith("CLIPTextEncode")]
    size = next(n["inputs"] for n in graph.values() if n["class_type"].startswith("Empty"))
    return {"positive": texts[0], "negative": texts[1] if len(texts) > 1 else None, "size": (size["width"], size["height"])}


async def shot(pg, name: str) -> None:
    if os.environ.get("SHOTS"):
        await pg.screenshot(path=f"{os.environ['SHOTS']}/{name}.png")


@check()
async def page_writes_a_prompt_in_a_style(ctx, url, server, place):
    pg = await page(ctx, url)
    await model(pg, SDXL)
    same(await pg.eval_on_selector_all("#st-style optgroup", "e => e.map(g => [g.label, g.children.length])"), [["Starters", 8]], "the list")
    await pg.fill("#f-extra", "a grey heron")
    await pg.select_option("#st-style", STARTER)
    same((await pg.input_value("#g-width"), await pg.input_value("#g-height"), await pg.input_value("#g-steps")), ("1216", "832", "25"), "size")
    same((await text(pg)).startswith("a grey heron, medium-wide shot"), True, await text(pg))
    same("posed" in await text(pg, "st-negative"), True, "negative")
    same((await pg.is_visible("#neg-group"), await pg.is_visible("#preview-box"), await pg.is_visible("#f-pose")), (False, False, False), "hidden")
    await shot(pg, "style-simple")
    await pg.fill("#f-extra", "a white heron")                                       # the simple one follows
    same((await text(pg)).startswith("a white heron, "), True, await text(pg))
    # A dropdown replaces its part.
    await pg.click("#mods-toggle")
    await pg.select_option("#f-camera", "close-up shot")
    same(("close-up shot" in await text(pg), "medium-wide" in await text(pg)), (True, False), await text(pg))
    same(await pg.text_content("#mods-toggle"), "▾ Change parts of the style (1 set)", "the count")
    await pg.wait_for_function("!document.getElementById('st-write').disabled")
    await pg.click("#st-write")
    await pg.wait_for_function("document.getElementById('st-prompt').value.startsWith('AI wrote of a white heron')")
    same(("ai fault" in await text(pg, "st-negative"), "a white heron" in await text(pg, "st-negative")), (True, False), "its negative")
    same(await pg.text_content("#st-note"), "", "note")
    # Changed by hand, it stays when the subject changes, and the page says so.
    await pg.fill("#st-prompt", "my own words about a heron")
    await pg.fill("#st-negative", "")
    await pg.fill("#f-extra", "a black heron")
    same((await text(pg), await text(pg, "st-negative")), ("my own words about a heron", ""), "after a change")
    same("have changed since" in await pg.text_content("#st-note"), True, await pg.text_content("#st-note"))
    await shot(pg, "style-stale")
    await pg.click("#top-gen-btn")
    same(await sent_graph(pg, 1), {"positive": "my own words about a heron", "negative": "", "size": (1216, 832)}, "what was sent")
    await pg.reload()
    await loaded(pg)
    await pg.wait_for_selector("#st-boxes:not(.hidden)")
    same((await text(pg), await text(pg, "st-negative"), await pg.input_value("#st-style")), ("my own words about a heron", "", STARTER), "after a reload")
    await pg.click("#st-simple")
    await pg.click(".wapyt-msg-btn-primary")
    await pg.wait_for_function("document.getElementById('st-prompt').value.startsWith('a black heron, close-up shot')")


@check()
async def page_waits_for_the_ai_only_if_wanted(ctx, url, server, place):
    pg = await page(ctx, url)
    await model(pg, SDXL)
    await pg.select_option("#st-style", STARTER)
    await pg.wait_for_function("!document.getElementById('st-write').disabled")
    await pg.click("#st-write")                                                     # no subject yet
    await toast_says(pg, "Type a subject first")
    await pg.click(".wapyt-msg-btn-primary")
    await pg.fill("#f-extra", "SLOW otter one")
    await pg.click("#st-write")
    await pg.wait_for_selector("#st-stop:not(.hidden)")
    await pg.click("#top-gen-btn")                                                  # the simple one can be used meanwhile
    same((await sent_graph(pg, 1))["positive"].startswith("SLOW otter one, medium-wide"), True, "generated while writing")
    await pg.wait_for_timeout(5500)                                                 # past a heartbeat of the stream
    same(await pg.text_content("#st-write"), "Writing…", "still waiting")
    await pg.click("#st-stop")
    Comfy.released.add("otter one")
    await pg.fill("#f-extra", "SLOW otter two")
    await pg.click("#st-write")
    await pg.wait_for_selector("#st-stop:not(.hidden)")
    same((await text(pg)).startswith("SLOW otter two"), True, "the stopped one's answer was dropped")
    await pg.fill("#st-prompt", "typed meanwhile")
    Comfy.released.add("otter two")
    await pg.wait_for_timeout(700)
    same(await text(pg), "typed meanwhile", "an answer doesn't replace what was typed")
    # An answer that can't be used gives the simple version, and says so.
    await pg.click("#st-simple")
    await pg.click(".wapyt-msg-btn-primary")
    await pg.fill("#f-extra", "BAD otter")
    await pg.click("#st-write")
    await pg.wait_for_function("document.getElementById('st-note').textContent.includes('simple version')")
    same((await text(pg)).startswith("BAD otter, "), True, await text(pg))


@check()
async def page_changes_style_with_the_model(ctx, url, server, place):
    pg = await page(ctx, url)
    await model(pg, SDXL)
    await pg.evaluate("s => S.saveStyle(s)", {**STYLE, "settings": {"width": 768, "height": 1344, "checkpoint": SDXL, "steps": 31, "cfg": 4.5}})
    await pg.wait_for_selector("#st-style option[value=s1]", state="attached")
    same(await pg.text_content("#st-style option[value=s1]"), "<b>Street</b>", "the name is text")
    await pg.fill("#f-extra", "a heron")
    await pg.select_option("#st-style", STARTER)
    await model(pg, FLUX)                                                           # a starter has a version for it
    same(await pg.input_value("#st-style"), "starter-street-documentary-flux", "the same look")
    same((await text(pg)).startswith("Candid street documentary photograph, medium-wide shot"), True, await text(pg))
    same((await pg.is_visible("#st-negative"), await pg.is_visible("#neg-group")), (False, False), "FLUX.1 reads no negative")
    await pg.click("#top-gen-btn")
    same((await sent_graph(pg, 1))["positive"], await text(pg), "sentences")
    await model(pg, SDXL)
    await pg.select_option("#st-style", "s1")                                       # made with this file: its numbers too
    same([await pg.input_value("#" + i) for i in ("g-width", "g-height", "g-steps", "g-cfg")], ["768", "1344", "31", "4.5"], "settings")
    await model(pg, SD15)
    same((await pg.input_value("#st-style"), await pg.is_visible("#st-boxes")), ("", False), "none for it")
    same("“<b>Street</b>” is for SDXL." in await pg.text_content("#st-offer"), True, await pg.text_content("#st-offer"))
    await shot(pg, "style-offer")
    await pg.click("#st-offer [data-act=copy]")
    await toast_says(pg, "now has a version for SD 1.5")
    same("street photograph, reworded" in await text(pg), True, await text(pg))
    same(await pg.evaluate("async () => (await S.styles()).map(s => s.base).sort()"), ["SD 1.5", "SDXL"], "both are kept")
    # Deleted elsewhere: the page goes on without it.
    await pg.evaluate("async () => { for (const s of await S.styles()) await S.removeStyle(s.id); }")
    await pg.wait_for_selector("#st-boxes", state="hidden")


@check(both=True)
async def page_shows_how_a_picture_was_made(ctx, url, server, place):
    pg = await page(ctx, url, place=place)
    await model(pg, SDXL)
    await pg.select_option("#st-style", STARTER)
    await pg.fill("#f-extra", "a heron")
    await pg.click("#top-gen-btn")
    first, = await saved(pg, 1)
    meta = await pg.evaluate("n => S.meta(n)", first)
    seed = str(meta["settings"]["seed"])
    same((meta["made"]["model"], str(meta["made"]["seed"]), "a heron" in meta["made"]["prompt"]), (SDXL, seed, True), "saved with it")
    # From the result's menu, then from the viewer, over which it opens.
    await pg.click(f".output-card[data-file='{first}'] .item-menu-btn")
    await pg.click("#item-menu [data-act=details]")
    await pg.wait_for_selector(".sg-window")
    await pg.click(".ig-modal [data-close]")
    await open_gallery(pg)
    await pg.click(".gallery-item >> nth=0 >> .gthumb")
    await pg.click("#iv [data-act=details]")
    said = await pg.inner_text(".sg-window")
    for part in (first, SDXL, "a heron", "Negative prompt", seed, "steps", "sampler", "scheduler", "Street documentary"):
        same(part.lower() in said.lower(), True, f"{part} in the details")
    await shot(pg, "details")
    await pg.set_viewport_size({"width": 390, "height": 780})
    same(await pg.evaluate("document.querySelector('.ig-modal').scrollWidth <= innerWidth"), True, "fits a phone")
    await shot(pg, "details-phone")
    await pg.set_viewport_size({"width": 1400, "height": 900})
    await pg.keyboard.press("Escape")
    await pg.wait_for_selector(".sg-window", state="detached")
    same(await pg.is_visible("#iv"), True, "Esc closed only the details")
    # The same seed, for a changed prompt; then a new one.
    for again, want in (("same", seed), ("new", "-1")):
        if again == "new":
            await open_gallery(pg)
            await pg.click(".gallery-item >> nth=0 >> .gthumb")
        await pg.click("#iv [data-act=details]")
        await pg.click(f"[data-again={again}]")
        await pg.wait_for_function("v => document.getElementById('g-seed').value === v", arg=want)
        same((await pg.is_visible("#iv"), await pg.is_visible("#ctrl-generate"), await pg.input_value("#st-style"), await text(pg, "f-extra")),
             (False, True, STARTER, "a heron"), f"used again, {again} seed")
    # One from before the settings were saved tells it by itself, and one that knows nothing says so.
    graph = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "old.safetensors"}},
             "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "an old lighthouse"}},
             "4": {"class_type": "KSampler", "inputs": {"seed": 77, "steps": 9, "cfg": 5, "positive": ["2", 0], "latent_image": ["5", 0]}}}
    data = b"prompt\0" + json.dumps(graph).encode()
    plain = png(50, 40, b"abc")
    told = plain[:33] + struct.pack(">I", len(data)) + b"tEXt" + data + struct.pack(">I", zlib.crc32(b"tEXt" + data)) + plain[33:]
    for name, file, words in (("told.png", told, ("old.safetensors", "an old lighthouse", "77", "50 × 40")),
                              ("plain.png", plain, ("Nothing about how it was made",))):
        await pg.evaluate("([n, b]) => S.add({name: n}, new Blob([new Uint8Array(b)], {type: 'image/png'}))", [name, list(file)])
        await open_gallery(pg)
        await pg.click(f".item-menu-btn[data-name='{name}'] >> visible=true", force=True)
        await pg.click("#item-menu [data-act=details]")
        said = await pg.inner_text(".sg-window")
        same([w for w in words if w not in said] + await pg.locator("[data-again]").all_inner_texts(), [], name)
        await pg.click(".ig-modal [data-close]")


@check()
async def page_reuses_a_style(ctx, url, server, place):
    pg = await page(ctx, url)
    await model(pg, SDXL)
    await pg.evaluate("s => S.saveStyle(s)", STYLE)
    await pg.wait_for_selector("#st-style option[value=s1]", state="attached")
    await pg.fill("#neg-prompt", "my own negative", force=True) if await pg.is_visible("#neg-prompt") else await pg.evaluate(
        "() => { const n = document.getElementById('neg-prompt'); n.value = 'my own negative'; n.dispatchEvent(new Event('input', {bubbles: true})); }")
    await pg.fill("#f-extra", "a heron")
    await pg.select_option("#st-style", "s1")
    await pg.fill("#st-prompt", "a heron, my way")
    await pg.click("#top-gen-btn")
    first, = await saved(pg, 1)
    await pg.select_option("#st-style", "")                                         # none: as it always was
    same((await pg.is_visible("#neg-group"), await pg.input_value("#neg-prompt"), await pg.is_visible("#f-pose"), await pg.text_content("#prompt-label"),
          await pg.text_content("#prompt-preview")), (True, "my own negative", True, "Prompt", "a heron"), "without a style")
    await pg.click("#top-gen-btn")
    sent = await sent_graph(pg, 2)
    same((sent["positive"], sent["negative"]), ("a heron", "my own negative"), "sent without a style")

    async def reuse() -> None:
        await pg.click(f".output-card[data-file='{first}'] .item-menu-btn")
        await pg.click("#item-menu [data-act=reuse]")
    await pg.fill("#f-extra", "")
    await reuse()
    await pg.wait_for_selector("#st-boxes:not(.hidden)")
    same((await pg.input_value("#st-style"), await text(pg, "f-extra"), await text(pg), "illustration" in await text(pg, "st-negative")),
         ("s1", "a heron", "a heron, my way", True), "style, subject and texts")
    await pg.evaluate("S.removeStyle('s1')")
    await pg.wait_for_selector("#st-boxes", state="hidden")
    await pg.fill("#f-extra", "")
    await reuse()
    await toast_says(pg, "Its style is no longer here")
    same((await text(pg, "f-extra"), "illustration" in await pg.input_value("#neg-prompt")), ("a heron, my way", True), "its text")
    # The other modes don't know styles.
    await pg.select_option("#st-style", STARTER)
    for tab_ in ("person", "refine", "edit"):
        await pg.click(f".mode-tab[data-mode={tab_}]")
        same((await pg.is_visible("#st-pick"), await pg.is_visible("#st-boxes"), await pg.is_visible("#preview-box"), await pg.is_visible("#f-pose")),
             (False, False, tab_ != "edit", tab_ != "edit"), tab_)   # Edit has a box of its own
    same(await pg.text_content("#prompt-label"), "Prompt", "label")
    await pg.click(".mode-tab[data-mode=generate]")
    same((await pg.is_visible("#st-boxes"), await pg.input_value("#st-style")), (True, STARTER), "back in Generate")


@check()
async def page_makes_and_changes_styles(ctx, url, server, place):
    pg = await page(ctx, url)
    await model(pg, SDXL)
    await pg.fill("#f-extra", "a heron")
    await pg.wait_for_function("document.getElementById('st-edit').disabled")
    await pg.click("#st-new")
    await pg.click("#se-make")
    await pg.wait_for_function("document.getElementById('se-error').textContent === 'Describe the look first.'")
    await pg.fill("#se-describe", "grainy 1970s street photo, full body")
    same(await pg.text_content("#se-error"), "", "the error goes when typing")
    await shot(pg, "style-new")
    await pg.click("#se-make")
    await pg.wait_for_selector("#se-edit:not(.hidden)")
    same([await pg.input_value("#se-" + f) for f in ("name", "medium", "shot", "lighting", "width", "height")],
         ["Grainy street", "1970s street photograph", "full body shot", "hard sun", "832", "1216"], "the draft")
    await shot(pg, "style-draft")
    same(await pg.evaluate("async () => (await S.styles()).length"), 0, "not saved yet")
    await pg.keyboard.press("Escape")                                               # asks; stay
    await pg.wait_for_selector(".wapyt-msg-overlay")
    await pg.click(".wapyt-msg-btn:not(.wapyt-msg-btn-primary)")
    await pg.wait_for_selector(".wapyt-msg-overlay", state="detached")
    same(await pg.is_visible("#se"), True, "still open")
    await pg.fill("#se-width", "1000")
    await pg.click("#se-save")
    await pg.wait_for_function("document.getElementById('se-error').textContent === 'Width must be a multiple of 64.'")
    await pg.click("#se-current")                                                   # with this model's steps and CFG
    await pg.fill("#se-name", "<i>Mine</i>")
    await pg.fill("#se-mood", "restless, loud,, ")
    await pg.click("#se-save")
    await pg.wait_for_selector("#se", state="hidden")
    mine, = await pg.evaluate("S.styles()")
    same((mine["name"], mine["mood"], mine["settings"]), ("<i>Mine</i>", ["restless", "loud"],
         {"width": 1024, "height": 1024, "checkpoint": SDXL, "steps": 25, "cfg": 7}), "saved")
    same((await pg.input_value("#st-style"), "restless, loud" in await text(pg)), (mine["id"], True), "picked and used")
    # Change it: the prompt follows.
    await pg.click("#st-edit")
    await pg.fill("#se-shot", "wide shot")
    await pg.click("#se-save")
    await pg.wait_for_function("document.getElementById('st-prompt').value.startsWith('a heron, wide shot')")
    # To another type, by the AI, and as a file.
    await pg.click("#st-edit")
    async with pg.expect_download() as d:
        await pg.click("#se [data-se=file]")
    file = await d.value
    same(file.suggested_filename, "i-mine-i-sdxl.iguana-style.json", "file name")
    await pg.select_option("#se-to", "FLUX.2")
    await pg.click("#se-copy")
    await pg.wait_for_function("document.getElementById('se-base').textContent === 'for FLUX.2'")
    same(await pg.input_value("#se-medium"), "1970s street photograph, reworded", "reworded")
    await pg.click("#se-save")
    await toast_says(pg, "It is in the list when a FLUX.2 model is picked.")
    same(await pg.input_value("#st-style"), mine["id"], "the picked one stays")
    # A starter can be looked at and copied, not changed.
    await pg.select_option("#st-style", STARTER)
    await pg.click("#st-edit")
    same((await pg.is_disabled("#se-name"), await pg.is_visible("#se-save"), await pg.is_visible("#se-delete")), (True, False, False), "a starter")
    await shot(pg, "style-starter")
    await pg.click("#se-copy")
    await pg.wait_for_function("document.getElementById('se-name').value === 'Street documentary copy'")
    await pg.click("#se-save")
    await pg.wait_for_selector("#se", state="hidden")
    same(await pg.eval_on_selector_all("#st-style optgroup[label=Yours] option", "e => e.map(o => o.textContent)"),
         ["<i>Mine</i>", "Street documentary copy"], "yours")
    # Delete one, and get it back from its file.
    await pg.select_option("#st-style", mine["id"])
    await pg.click("#st-edit")
    await pg.click("#se-delete")
    await pg.click(".wapyt-msg-btn-primary")
    await pg.wait_for_selector("#st-boxes", state="hidden")
    await pg.set_input_files("#import-input", [{"name": file.suggested_filename, "mimeType": "application/json",
                                                "buffer": Path(await file.path()).read_bytes()}])
    await pg.wait_for_function("document.querySelectorAll('#st-style optgroup[label=Yours] option').length === 2")
    # On a phone.
    await pg.click("#st-new")
    await pg.click("#se [data-se=blank]")
    await pg.set_viewport_size({"width": 390, "height": 780})
    same(await pg.evaluate("document.querySelector('.se-panel').scrollWidth <= 390"), True, "fits a phone")
    await shot(pg, "style-phone")


@check()
async def page_never_loses_a_written_prompt(ctx, url, server, place):
    pg = await page(ctx, url)
    await model(pg, UNETS[0])                                                       # Turbo reads no negative
    await pg.fill("#f-extra", "FLAKY badger")
    await pg.select_option("#st-style", "starter-street-documentary-z-image")
    await pg.wait_for_function("!document.getElementById('st-write').disabled")
    await pg.click("#st-write")
    await pg.wait_for_function("document.getElementById('st-prompt').value.startsWith('AI wrote of FLAKY badger')")
    await pg.click("#st-write")                                                     # this time the answer is no use
    await pg.wait_for_function("document.getElementById('st-note').textContent.includes('Your prompt is as it was.')")
    same((await text(pg)).startswith("AI wrote of FLAKY badger"), True, await text(pg))
    # A prompt about another subject is not worth keeping, one the user edited is.
    await pg.fill("#f-extra", "BAD otter")
    await pg.click("#st-write")
    await pg.wait_for_function("document.getElementById('st-note').textContent.includes('This is the simple version.')")
    same("otter" in await text(pg), True, await text(pg))
    await pg.fill("#st-prompt", "mine")
    await pg.fill("#f-extra", "BAD heron")
    await pg.click("#st-write")
    await pg.click(".wapyt-msg-btn-primary")
    await pg.wait_for_function("document.getElementById('st-note').textContent.includes('Your prompt is as it was.')")
    same(await text(pg), "mine", "the user's")
    await pg.fill("#f-extra", "FLAKY stoat")
    await pg.click("#st-write")
    await pg.click(".wapyt-msg-btn-primary")
    await pg.wait_for_function("document.getElementById('st-prompt').value.startsWith('AI wrote of FLAKY stoat')")
    await model(pg, UNETS[1])                                                       # the base model does read one
    same("low quality" in await text(pg, "st-negative"), True, "a negative for the other file")
    # A negative nobody wrote makes way for what the prompt asks for.
    same("watermark" in await text(pg, "st-negative"), True, "before")
    await pg.fill("#st-prompt", "a neon sign with a watermark")
    same("watermark" in await text(pg, "st-negative"), False, "after")
    # Reuse settings asks, from another mode as well.
    await pg.click("#top-gen-btn")
    first, = await saved(pg, 1)
    await pg.fill("#st-prompt", "a better one")
    await pg.click(".mode-tab[data-mode=refine]")
    await pg.click(f".output-card[data-file='{first}'] .item-menu-btn")
    await pg.click("#item-menu [data-act=reuse]")
    await pg.click(".wapyt-msg-btn:not(.wapyt-msg-btn-primary)")
    await pg.click(".mode-tab[data-mode=generate]")
    same(await text(pg), "a better one", "kept")


@check()
async def page_keeps_its_style_while_the_folder_is_away(ctx, url, server, place):
    pg = await page(ctx, url)
    await model(pg, SDXL)
    await pg.evaluate("s => S.saveStyle(s)", STYLE)
    await pg.wait_for_selector("#st-style option[value=s1]", state="attached")
    await pg.fill("#f-extra", "a heron")
    await pg.select_option("#st-style", "s1")
    await pg.fill("#st-prompt", "a heron, my way")
    await pg.click("#store-notice [data-place=choose]")                             # the styles are moved after the switch
    await until(pg, "async () => await S.state() === 'folder' && !await S.leftInBrowser() && (await S.styles()).length === 1")
    same((await pg.input_value("#st-style"), await text(pg)), ("s1", "a heron, my way"), "after the move")
    two = await ctx.new_page()                                                      # a new visit, and no permission yet
    await two.add_init_script("""window.allowed = false; const q = FileSystemHandle.prototype.queryPermission;
        FileSystemHandle.prototype.queryPermission = async function (...a) { return window.allowed ? 'granted' : 'prompt'; };
        FileSystemHandle.prototype.requestPermission = async () => { window.allowed = true; return 'granted'; };""")
    await two.goto(url + "/iguana/")
    await loaded(two)
    await two.wait_for_selector("#st-pick:not(.hidden)")
    same(await two.is_visible("#st-boxes"), False, "not there yet")
    await two.click("#store-notice [data-place=reconnect]")
    await two.wait_for_selector("#st-boxes:not(.hidden)")
    same((await two.input_value("#st-style"), await text(two)), ("s1", "a heron, my way"), "after Reconnect")


@check()
async def page_imports_pictures_when_styles_cannot_be(ctx, url, server, place):
    pg = await page(ctx, url)
    await pg.evaluate("s => S.saveStyle(s)", STYLE)
    await pg.evaluate("async () => { iguanaZip.part = 5000; for (let i = 0; i < 2; i++) await S.add({name: `${i}.png`, created: 1.7e9 + i}, new Blob([crypto.getRandomValues(new Uint8Array(4000))])); }")
    parts = await exported(pg, 2)
    other = await ctx.browser.new_context()
    two = await page(other, url, place="folder")
    await two.evaluate(HELPERS + ";0")
    await two.evaluate("async () => drop(await disk('Iguana Studio', 'iguana-data'), 'styles.json', '[{')")
    await give(two, *parts)
    await toast_says(two, "Added 2 items.")
    await toast_says(two, "The image styles were not all imported")
    # A file with a starter's id becomes a style of the user's own.
    await pg.set_input_files("#import-input", [{"name": "s.json", "mimeType": "application/json",
                             "buffer": json.dumps({**STYLE, "id": STARTER, "name": "Not a starter"}).encode()}])
    await until(pg, "async () => (await S.styles()).length === 2")
    same(STARTER in await pg.evaluate("async () => (await S.styles()).map(s => s.id)"), False, "its id")
    await other.close()


@check()
async def page_style_editor_waits_safely(ctx, url, server, place):
    pg = await page(ctx, url)
    await model(pg, SDXL)
    await pg.click("#st-new")
    await pg.fill("#se-describe", "SLOW look one")
    await pg.click("#se-make")
    await pg.wait_for_selector("#se-stop:not(.hidden)")
    await pg.click("#se [data-se=blank]")
    await pg.fill("#se-name", "Mine")
    await pg.fill("#se-medium", "SLOW linocut two")
    Comfy.released.add("look one")
    await pg.wait_for_timeout(700)
    same((await pg.input_value("#se-name"), await pg.is_enabled("#se-save")), ("Mine", True), "not replaced by the late draft")
    await pg.click("#se-save")
    await pg.wait_for_selector("#se", state="hidden")
    await pg.click("#st-edit")
    await pg.select_option("#se-to", "FLUX.2")
    await pg.click("#se-copy")
    await pg.wait_for_function("document.getElementById('se-copy').textContent === 'Copying…'")
    same(await pg.is_disabled("#se-shot"), True, "nothing can be typed that would be lost")
    Comfy.released.add("linocut two")
    await pg.wait_for_function("document.getElementById('se-base').textContent === 'for FLUX.2'")
    same(await pg.is_enabled("#se-shot"), True, "the copy can be changed")


@check()
async def page_has_a_styles_screen(ctx, url, server, place):
    pg = await page(ctx, url)
    await model(pg, SDXL)
    await pg.evaluate("s => S.saveStyle(s)", STYLE)
    await pg.reload()
    await loaded(pg)
    await model(pg, SDXL)
    await pg.click("#st-guide")
    cards = "e => e.map(x => x.dataset.sgOpen)"
    got = await pg.eval_on_selector_all("[data-sg-open]", cards)
    same((got[0], len(got), sum(g.endswith("-sdxl") for g in got)), ("s1", 9, 8), "the user's own, then the picked model's starters")
    await until(pg, "async () => { const i = document.querySelector('.ig-card img'); return i.complete && i.naturalWidth > 300; }")
    await shot(pg, "styles")
    # A window for each, over the page, with the same look for the other model types.
    await pg.click("[data-sg-open=starter-product-macro-sdxl]")
    await pg.wait_for_selector(".sg-window")
    same(await pg.evaluate("getComputedStyle(document.querySelector('.ig-modal-veil:not([hidden])')).position"), "fixed", "over the page")
    await until(pg, "async () => { const i = document.querySelector('.sg-big'); return i.complete && i.naturalWidth > 300; }")
    await pg.wait_for_timeout(300)
    await shot(pg, "style-window")
    await pg.click(".sg-type[data-sg-type=Z-Image]")
    same("z-image" in await pg.get_attribute(".sg-big", "src"), True, "the other type's picture")
    await pg.keyboard.press("Escape")
    await pg.wait_for_selector(".sg-window", state="detached")
    same(await pg.evaluate("document.getElementById('ig-app').inert"), False, "the page can be used again")
    await pg.click(".ig-pill[data-sg-type=SDXL]")
    await pg.click("[data-sg-open=s1]")
    same((await pg.text_content(".sg-window h2"), await pg.locator(".sg-window img").count()), (STYLE["name"], 0), "the user's own")
    await shot(pg, "style-window-own")
    await pg.click("[data-sg-edit]")
    same(await pg.input_value("#se-name"), STYLE["name"], "its editor")
    size = await pg.input_value("#g-width")
    await pg.fill("#se-width", "512")
    await pg.click("#se-save")
    await toast_says(pg, "Saved “")
    same((await pg.input_value("#st-style"), await pg.input_value("#g-width")), ("", size), "Generate keeps what it had")
    await pg.reload()
    await loaded(pg)
    await pg.wait_for_selector(".ig-pill.on[data-sg-type=SDXL]")       # the models come after the screen
    await pg.click("[data-sg=ai]")
    await until(pg, "async () => { const i = document.querySelector('.sg-pairs img'); return i?.complete && i.naturalWidth > 300; }")
    await pg.wait_for_timeout(300)
    await shot(pg, "styles-ai")
    await pg.click("[data-close]")
    # Using one leads to Generate, with a model of its type.
    await pg.click("[data-sg-open=starter-product-macro-sdxl]")
    await pg.click(".sg-window [data-sg-use]")
    await pg.wait_for_function("document.activeElement.id === 'f-extra'")
    same((await pg.input_value("#st-style"), await pg.is_visible("#ctrl-generate")), ("starter-product-macro-sdxl", True), "picked")
    await model(pg, SD15)
    await pg.click("[data-screen=styles]")
    same((await pg.locator("[data-sg-open]").count(), "There are no starters for SD 1.5" in await pg.text_content("#sg-cards")), (0, True), "SD 1.5")
    await pg.click(".ig-pill[data-sg-type=SDXL]")
    await pg.click("[data-sg-use=starter-film-still-sdxl]")
    await pg.wait_for_function("document.getElementById('st-style').value === 'starter-film-still-sdxl'")
    same((await pg.input_value("#g-checkpoint"), await pg.is_visible("#ctrl-generate")), (SDXL, True), "its model is picked too")
    await pg.click("[data-screen=styles]")
    await pg.set_viewport_size({"width": 390, "height": 780})
    same(await pg.evaluate("document.documentElement.scrollWidth <= 390 && document.querySelector('[data-view=styles]').scrollWidth <= 390"), True, "fits a phone")
    await shot(pg, "styles-phone")
    await pg.click("[data-sg-open=starter-film-still-sdxl]")
    await pg.wait_for_selector(".sg-window")
    same(await pg.evaluate("document.querySelector('.ig-modal:has(.sg-window)').scrollWidth <= 390"), True, "its window fits too")
    await pg.wait_for_timeout(400)
    await shot(pg, "style-window-phone")


@check()
async def page_shows_how_samples_were_made(ctx, url, server, place):
    pg = await page(ctx, url.replace("localhost", "lan.test").replace("127.0.0.1", "lan.test"))      # plain http: no clipboard API
    made = json.loads((APP / "appcode/static/samples/samples.json").read_text())
    await pg.click("[data-screen=styles]")
    await pg.click(".ig-pill[data-sg-type=Z-Image]")
    await pg.click("[data-sg-open=starter-film-still-z-image]")
    r = made["starter-film-still-z-image"]
    said = await pg.text_content(".sg-recipe")
    same([x for x in (r["prompt"], r["model"], "Z-Image Turbo", "qwen_3_4b.safetensors", "1216 × 832, 8 steps, CFG 1", "20261230", "No negative prompt was used") if x not in said], [], "the recipe")
    await pg.click(".sg-text summary")
    await pg.wait_for_timeout(300)
    await shot(pg, "recipe")
    await pg.locator(".sg-recipe").scroll_into_view_if_needed()
    await pg.evaluate("window.got = ''; document.addEventListener('copy', () => { got = String(document.getSelection()) || document.activeElement.value; }); 0")
    await pg.click("[aria-label='Copy the prompt']")
    await toast_says(pg, "Copied.")
    same(await pg.evaluate("got"), r["prompt"], "copied")
    await shot(pg, "recipe-more")
    form = """() => Object.fromEntries(['g-checkpoint', 'g-width', 'g-height', 'g-steps', 'g-cfg', 'g-seed', 'f-extra', 'f-pose', 'st-style', 'st-prompt']
        .map(i => [i, document.getElementById(i).value]))"""
    await pg.evaluate("document.getElementById('f-pose').selectedIndex = 3")
    await pg.click("[data-sg-recreate]")
    await pg.click(".wapyt-msg-btn-primary")                                       # the pose would be lost
    await toast_says(pg, "Press Generate to draw it")
    same(await pg.evaluate(form), {"g-checkpoint": r["model"], "g-width": "1216", "g-height": "832", "g-steps": "8", "g-cfg": "1.0", "g-seed": "20261230",
         "f-extra": "a detective waiting beside a parked car at night", "f-pose": "", "st-style": "starter-film-still-z-image", "st-prompt": r["prompt"]}, "the form")
    await pg.click("#top-gen-btn")
    same((await sent_graph(pg, 1))["positive"], r["prompt"], "what is sent")
    # The AI's own prompt, and a model that isn't installed.
    await pg.click("[data-screen=styles]")
    await pg.click("[data-sg=ai]")
    await pg.click("summary:has-text('SDXL, written by the AI') >> nth=0")
    await pg.wait_for_timeout(300)
    await shot(pg, "recipe-ai")
    await pg.click("details[open] [data-sg-recreate]")
    await pg.click(".wapyt-msg-btn-primary")
    await toast_says(pg, "Juggernaut XL Ragnarok isn't installed")
    r, got = made["ai-golden-landscape-sdxl"], await pg.evaluate(form)
    same((got["g-checkpoint"], got["g-steps"], got["f-extra"], got["st-prompt"], await pg.input_value("#st-negative")),
         (SDXL, "25", "a stone bridge over a mountain river", r["prompt"], r["negative"]), "with the SDXL model there is")
    await pg.set_viewport_size({"width": 390, "height": 780})
    await pg.click("#ig-burger")
    await pg.click("[data-screen=styles]")
    await pg.click("[data-sg-open=starter-film-still-sdxl]")
    await pg.wait_for_selector(".sg-window")
    same(await pg.evaluate("document.querySelector('.ig-modal:has(.sg-window)').scrollWidth <= 390"), True, "fits a phone")
    await pg.locator(".sg-recipe").scroll_into_view_if_needed()
    await pg.wait_for_timeout(300)
    await shot(pg, "recipe-phone")


@check()
async def page_has_screens(ctx, url, server, place):
    # A browser may hold a stylesheet from before this look; the page must not ask for that one.
    await ctx.route("**/istatic/iguana.css*", lambda r: r.fulfill(body="", content_type="text/css"))
    pg = await page(ctx, url)
    same(await pg.evaluate("getComputedStyle(document.querySelector('.ig-app')).display"), "flex", "the current stylesheet")
    same(await pg.evaluate("location.hash"), "#/generate", "the address")
    await pg.evaluate("document.getElementById('sb').scrollTop = 500")
    await pg.click("[data-screen=animate]")
    same(await pg.evaluate("document.getElementById('sb').scrollTop"), 0, "from the top")
    same((await pg.is_visible("#ctrl-animate"), await pg.is_visible("#prompt-card"), await pg.text_content("#mode-title")),
         (True, False, "Animate a picture"), "a mode")
    await pg.click("[data-screen=gallery]")
    same((await pg.is_visible("#gallery-grid"), await pg.is_visible("#output-area"), await pg.is_visible("#top-gen-btn")),
         (True, False, False), "the gallery")
    await pg.go_back()
    await pg.wait_for_selector("#ctrl-animate")
    await pg.go_forward()
    await pg.wait_for_selector("#gallery-grid.open")
    await pg.click("[data-theme=moss]")
    await pg.reload()
    await loaded(pg)
    same((await pg.is_visible("#gallery-grid"), await pg.get_attribute("html", "data-ptheme")), (True, "moss"), "the address and the colours stay")
    await pg.set_viewport_size({"width": 390, "height": 780})
    same(await pg.is_visible("[data-screen=generate]"), False, "the menu is away on a phone")
    await pg.click("#ig-burger")
    await pg.click("[data-screen=generate]")
    await pg.wait_for_selector("#f-extra")
    same((await pg.is_visible("#free-btn"), await pg.evaluate("getComputedStyle(document.getElementById('f-extra')).fontSize")),
         (True, "16px"), "Free memory, and a field a phone doesn't zoom to")
    same(await pg.evaluate("document.documentElement.scrollWidth <= 390 && document.getElementById('workspace').scrollWidth <= 390"), True, "fits a phone")
    await pg.wait_for_timeout(400)
    await shot(pg, "phone")


@check(own=True)
async def page_works_without_the_text_model(ctx, url, server, place):
    await asyncio.to_thread(server.stop)
    server.env["IGUANA_TEXT_URL"] = "http://127.0.0.1:1"
    server.start()
    pg = await page(ctx, url)
    await model(pg, SDXL)
    await pg.fill("#f-extra", "a heron")
    await pg.select_option("#st-style", STARTER)
    await pg.wait_for_function("document.getElementById('st-note').textContent.includes(\"The text model isn't running.\")")
    same(await pg.is_disabled("#st-write"), True, "Write prompt")
    await pg.click("#top-gen-btn")
    same((await sent_graph(pg, 1))["positive"].startswith("a heron, medium-wide shot"), True, "it still generates")
    await pg.click("#st-new")
    await pg.wait_for_selector("#se")
    same((await pg.is_disabled("#se-make"), "You can start blank." in await pg.text_content("#se-new-note")), (True, True), "New style")
    await pg.click("#se [data-se=blank]")
    await pg.fill("#se-medium", "linocut print")
    await pg.click("#se-save")
    await pg.wait_for_function("document.getElementById('st-prompt').value === 'a heron, linocut print'")


@check(both=True)
async def page_copies_the_old_gallery(ctx, url, server, place):
    was = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in server.old.rglob("*") if p.is_file()}
    pg = await page(ctx, url, place=place, legacy=True)
    if place == "browser":
        await pg.click("#store-notice [data-place=dismiss]")
    where = "your folder" if place == "folder" else "this browser"
    text = f"3 images are in the old gallery on the server, and 1 saved prompt. Copy them to {where}?"
    await pg.wait_for_function("t => document.getElementById('store-notice').textContent.includes(t)", arg=text)
    await pg.click("#store-notice [data-move=later]")
    await pg.reload()
    await loaded(pg)
    await open_gallery(pg)
    await pg.wait_for_selector("#gallery-copy:not([hidden])")
    same(await pg.is_hidden("#store-notice"), True, "asked once")
    # One of the three can't be fetched at first.
    await pg.route("**/outputs/old_2.png", lambda r: r.abort())
    await pg.click("#gallery-copy")
    await until(pg, "async () => (await S.items()).length === 2 && (await S.prompts()).length === 1")
    await toast_says(pg, "1 item could not be copied")
    await pg.unroute("**/outputs/old_2.png")
    await pg.wait_for_selector("#gallery-copy:not([hidden])")
    await pg.click("#gallery-copy")
    await until(pg, "async () => (await S.items()).length === 3")
    await pg.wait_for_selector("#gallery-copy", state="hidden")
    all_ = await everything(pg)
    one = next(i for i in all_["items"] if i["name"] == "old_1.png")
    same((one["meta"]["settings"]["seed"], one["created"], one["size"]), (7, 1_700_000_000.5, len(was["old_1.png"][0])), "record")
    same(all_["prompts"], [{"name": "old prompt", "fields": {"f-extra": "from the server"}, "saved": 1_700_000_000}], "prompt")
    # Deleted here is not offered again, and the server's files are as they were.
    await pg.evaluate("S.remove('old_1.png')")
    await pg.reload()
    await loaded(pg)
    await pg.wait_for_timeout(300)
    same(await pg.is_hidden("#gallery-copy"), True, "nothing left to copy")
    same({p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in server.old.rglob("*") if p.is_file()}, was, "the old folder")


@check()
async def page_plays_a_video(ctx, url, server, place):
    if not Comfy.video:
        print("    no ffmpeg here: the video check was skipped")
        return
    pg = await page(ctx, url)
    await pg.click('.mode-tab[data-mode="animate"]')
    await pg.set_input_files("#animate-upload-input", {"name": "s.png", "mimeType": "image/png", "buffer": png(64, 64, b"abc")})
    await pg.fill("#v-motion", "she waves")
    await pg.click("#top-gen-btn")
    await pg.wait_for_function("document.querySelector('.output-card video')?.videoWidth === 160", timeout=20_000)
    name, = await saved(pg, 1)
    same(name.startswith("img2vid-") and name.endswith(".mp4"), True, name)
    await open_gallery(pg)
    await pg.wait_for_function("document.querySelector('video.gthumb')?.videoWidth === 160")
    await pg.click("video.gthumb")
    await pg.wait_for_function("document.getElementById('iv-dims').textContent === '160 × 96'")


@check()
async def page_without_storage_still_shows_results(ctx, url, server, place):
    pg = await page(ctx, url, "IDBFactory.prototype.open = () => { throw new DOMException('no', 'SecurityError'); };")
    same("keeps no data for this page" in await pg.text_content("#store-notice"), True, "notice")
    await generate(pg, "shown anyway", ".output-warn:not([hidden])")
    same(await pg.evaluate("document.querySelector('.output-img').naturalWidth"), 320, "the picture")


@check()
async def page_works_over_plain_http(ctx, url, server, place):
    """As another device on the network opens it: no folders, no locks, no lasting storage."""
    lan = url.replace("localhost", "lan.test").replace("127.0.0.1", "lan.test")
    pg = await page(ctx, lan)
    same(await pg.evaluate("window.isSecureContext"), False, "plain http")
    await open_gallery(pg)
    same((await pg.is_hidden("#store-notice"), await pg.is_hidden("#gallery-place-btn")), (True, True), "no folder is offered")
    await pg.click("[data-screen=generate]")
    await generate(pg, "from the tablet")
    await saved(pg, 1)
    before = await everything(pg)
    one, = await exported(pg)
    await toast_says(pg, "Exported to your downloads.")                            # one thing at a time
    await pg.evaluate("async () => { for (const i of await S.items()) await S.remove(i.name); }")
    await give(pg, one)
    await toast_says(pg, "Added 1 item.")
    await until(pg, "async () => (await S.items()).length === 1")
    same(await pg.evaluate("names()"), [i["name"] for i in before["items"]], "exported and imported")


@check()
async def page_scrolls_a_big_gallery(ctx, url, server, place):
    pg = await page(ctx, url)
    await pg.evaluate("""async () => { const d = await new Promise(ok => { const r = indexedDB.open('iguana_studio'); r.onsuccess = () => ok(r.result); });
        const c = new OffscreenCanvas(600, 400), g = c.getContext('2d'); g.fillStyle = 'teal'; g.fillRect(0, 0, 600, 400); const b = await c.convertToBlob();
        await new Promise(ok => { const t = d.transaction(['items', 'blobs'], 'readwrite'); t.oncomplete = ok;
          for (let i = 0; i < 1000; i++) { t.objectStore('items').add({name: `n${i}.png`, type: 'image/png', size: b.size, created: i}); t.objectStore('blobs').put(b, `n${i}.png`); } }); }""")
    await open_gallery(pg)
    drawn = """() => { const g = document.getElementById('gallery-grid').getBoundingClientRect();
        const v = [...document.querySelectorAll('.gthumb')].filter(e => { const r = e.getBoundingClientRect(); return r.bottom > g.top && r.top < g.bottom; });
        return v.length >= 12 && v.every(e => e.naturalWidth === 420); }"""
    await pg.wait_for_function(drawn, timeout=10_000)
    for to in (0.3, 0.9, 0.5):
        t0 = time.time()
        await pg.evaluate("f => { const g = document.getElementById('gallery-grid'); g.scrollTop = g.scrollHeight * f; }", to)
        await pg.wait_for_function(drawn, timeout=10_000)
        if time.time() - t0 > 3:
            raise AssertionError(f"tiles took {time.time() - t0:.1f}s")
    same(await pg.evaluate("document.querySelectorAll('.gallery-item').length < 200"), True, "only the rows in view")


# ── running them ─────────────────────────────────────────────────────────────

async def main(wanted: list[str]) -> int:
    server, failed = Server(), []
    try:
        async with async_playwright() as p:
            b = await p.chromium.launch(executable_path=CHROME, args=["--host-resolver-rules=MAP lan.test 127.0.0.1"])
            at_once = asyncio.Semaphore(4)

            async def run(name, fn, place):
                async with at_once:
                    ctx, errors = await b.new_context(), []
                    ctx.set_default_timeout(15_000)
                    mine = await asyncio.to_thread(Server) if fn in OWN else server
                    ctx.on("weberror", lambda e: errors.append(str(e.error)))
                    try:
                        async with asyncio.timeout(60):
                            if name.startswith("page_"):
                                await fn(ctx, mine.url, mine, place)
                                same(errors, [], "page errors")
                                print(f"  ok    {name}")
                                return
                            pg = await tab(ctx, server.url)
                            await pg.evaluate("window.fetchBlob = u => new Promise((ok, no) => { const im = new Image(); im.onload = () => ok(im); im.onerror = no; im.src = u; }); 0")
                            if place == "folder":
                                same(await pg.evaluate("S.chooseFolder()"), True, "choosing the folder")
                            await fn(ctx, server.url, pg, place)
                            same(errors, [], "page errors")
                        print(f"  ok    {name}")
                    except Exception as e:  # noqa: BLE001
                        failed.append(name)
                        at = [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == __file__]
                        print(f"  FAIL  {name}, line {at[1] if len(at) > 1 else at}: {type(e).__name__}: {str(e)[:900]}")
                    finally:
                        await ctx.close()
                        if mine is not server:
                            await asyncio.to_thread(mine.close)

            if not server.has_page:
                failed.append("page_*")
                print("  FAIL  page_*: no wapyt wheel in appcode/ and no WAPYT_WHEEL")
            await asyncio.gather(*(run(n, *c) for n, c in CHECKS.items()
                                   if (not wanted or any(w in n for w in wanted))
                                   and (server.has_page or not n.startswith("page_"))))
            await b.close()
    finally:
        server.close()
    print(f"{'FAIL' if failed else 'PASS'}: {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
