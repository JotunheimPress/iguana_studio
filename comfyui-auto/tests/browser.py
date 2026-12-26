"""The browser's side of the gallery, in a real browser (BROWSER_GALLERY_PLAN.md S-3).

    CHROME=…/chrome uv run --with playwright --with-requirements requirements.txt python tests/browser.py [name…]

Runs its own copy of the server on a free port, so nothing here touches data/ or a gallery.
Checks marked BOTH run once for browser storage and once for a folder. The folder is one of the
browser's private ones, handed to the page instead of the picker (a picker needs a person;
tests/folder-check.html is for that). Each check gets a fresh browser profile; they run
side by side.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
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


class Server:
    def __init__(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="iguana-browser-"))
        skip = shutil.ignore_patterns("data", "outputs", "temp", "venv", ".venv", "__pycache__", "shots")
        shutil.copytree(APP, self.dir / "app", ignore=skip)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        env = {**os.environ, "PORT": str(self.port), "IGUANA_HOST": "127.0.0.1", "COMFY_HOST": "127.0.0.1",
               "COMFY_PORT": "9", "JOTUNHEIM_USER_ROOT": str(self.dir / "root")}
        self.log = open(self.dir / "log", "w")
        self.proc = subprocess.Popen([sys.executable, "service.py"], cwd=self.dir / "app", env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        self.url = f"http://localhost:{self.port}"
        for _ in range(100):
            try:
                urllib.request.urlopen(self.url + "/api/health", timeout=1)
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError((self.dir / "log").read_text()[-2000:])

    def close(self) -> None:
        self.proc.terminate()
        self.proc.wait(10)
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


def check(both: bool = False):
    def add(fn):
        for place in (("browser", "folder") if both else ("browser",)):
            CHECKS[f"{fn.__name__}[{place}]" if both else fn.__name__] = (fn, place)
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


# ── running them ─────────────────────────────────────────────────────────────

async def main(wanted: list[str]) -> int:
    server, failed = Server(), []
    try:
        async with async_playwright() as p:
            b = await p.chromium.launch(executable_path=CHROME)
            at_once = asyncio.Semaphore(4)

            async def run(name, fn, place):
                async with at_once:
                    ctx, errors = await b.new_context(), []
                    ctx.on("weberror", lambda e: errors.append(str(e.error)))
                    try:
                        async with asyncio.timeout(60):
                            pg = await tab(ctx, server.url)
                            await pg.evaluate("window.fetchBlob = u => new Promise((ok, no) => { const im = new Image(); im.onload = () => ok(im); im.onerror = no; im.src = u; }); 0")
                            if place == "folder":
                                same(await pg.evaluate("S.chooseFolder()"), True, "choosing the folder")
                            await fn(ctx, server.url, pg, place)
                            same(errors, [], "page errors")
                        print(f"  ok    {name}")
                    except Exception as e:  # noqa: BLE001
                        failed.append(name)
                        print(f"  FAIL  {name}: {type(e).__name__}: {str(e)[:900]}")
                    finally:
                        await ctx.close()

            await asyncio.gather(*(run(n, *c) for n, c in CHECKS.items()
                                   if not wanted or any(w in n for w in wanted)))
            await b.close()
    finally:
        server.close()
    print(f"{'FAIL' if failed else 'PASS'}: {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
