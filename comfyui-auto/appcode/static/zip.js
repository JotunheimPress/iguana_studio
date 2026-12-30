/* Export and import of browser storage (BROWSER_GALLERY_PLAN.md S-6): plain zip files, nothing
   compressed (images and videos already are). window.iguanaZip.

     media/<name>    the files
     iguana.json     {v: 1, items: [{name, size, created, job_id, meta}], prompts: [...]}
     styles.json     [image styles], when there are any

   A part is made of the stored files by reference, so a big gallery is not read into memory.
   An import is checked whole, checksums included, before anything is added. */
(() => {
"use strict";
const MAX = 0xffffffff, STEP = 8 << 20;                    // no zip64: a part stays far below 4 GB
const fail = (code, message) => Object.assign(new Error(message), { code });

const TABLE = new Uint32Array(256).map((_, n) => {
  for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
  return n;
});
async function crc(blob) {
  let c = MAX;
  for (let at = 0; at < blob.size; at += STEP) {
    const b = new Uint8Array(await blob.slice(at, at + STEP).arrayBuffer());
    for (let i = 0; i < b.length; i++) c = TABLE[(c ^ b[i]) & 255] ^ (c >>> 8);
  }
  return (c ^ MAX) >>> 0;
}

function header(signature, size, fields) {                 // fields: [offset, bytes, value]
  const v = new DataView(new ArrayBuffer(size));
  v.setUint32(0, signature, true);
  for (const [at, n, x] of fields) n === 2 ? v.setUint16(at, x, true) : v.setUint32(at, x, true);
  return new Uint8Array(v.buffer);
}
function dosTime(seconds) {
  const d = new Date((seconds || 0) * 1000), y = Math.max(1980, d.getFullYear());
  return [d.getHours() << 11 | d.getMinutes() << 5 | d.getSeconds() >> 1,
          (y - 1980) << 9 | (d.getMonth() + 1) << 5 | d.getDate()];
}

/** [{path, blob, created}] → a zip as a Blob. */
async function pack(files, progress) {
  const parts = [], central = [];
  let at = 0, n = 0;
  for (const f of files) {
    const path = new TextEncoder().encode(f.path), [time, date] = dosTime(f.created), sum = await crc(f.blob);
    if (at + f.blob.size > MAX) throw fail("failed", "That is too much for one zip file.");
    const common = [[0, 2, 20], [2, 2, 0x800], [4, 2, 0], [6, 2, time], [8, 2, date], [10, 4, sum],
                    [14, 4, f.blob.size], [18, 4, f.blob.size], [22, 2, path.length]];
    parts.push(header(0x04034b50, 30, common.map(([o, b, x]) => [o + 4, b, x])), path, f.blob);
    central.push(header(0x02014b50, 46, [[4, 2, 20], ...common.map(([o, b, x]) => [o + 6, b, x]), [42, 4, at]]), path);
    at += 30 + path.length + f.blob.size;
    progress?.(++n, files.length);
  }
  const size = central.reduce((s, b) => s + b.length, 0);
  const end = header(0x06054b50, 22, [[8, 2, files.length], [10, 2, files.length], [12, 4, size], [16, 4, at]]);
  return new Blob([...parts, ...central, end], { type: "application/zip" });
}

const view = async (blob, from, to) => new DataView(await blob.slice(from, to).arrayBuffer());

/** A zip → Map(path → Blob). Every file in it is checked. */
async function unpack(zip, progress) {
  const bad = why => fail("bad", `it is not a zip file, or it is damaged (${why})`);
  const from = Math.max(0, zip.size - 65557), tail = await view(zip, from, zip.size);
  let e = tail.byteLength - 22;
  while (e >= 0 && tail.getUint32(e, true) !== 0x06054b50) e--;
  if (e < 0) throw bad("no list of files");
  const count = tail.getUint16(e + 10, true), size = tail.getUint32(e + 12, true), start = tail.getUint32(e + 16, true);
  if (start + size > from + e) throw bad("cut off");
  const dir = await view(zip, start, start + size), out = new Map();
  for (let i = 0, at = 0; i < count; i++) {
    if (at + 46 > size || dir.getUint32(at, true) !== 0x02014b50) throw bad("list of files");
    const [method, sum, packed, full, nameLen, extra, note, local] =
      [[10, 2], [16, 4], [20, 4], [24, 4], [28, 2], [30, 2], [32, 2], [42, 4]]
        .map(([o, n]) => n === 2 ? dir.getUint16(at + o, true) : dir.getUint32(at + o, true));
    if (at + 46 + nameLen > size) throw bad("list of files");
    const path = new TextDecoder().decode(new Uint8Array(dir.buffer, at + 46, nameLen));
    at += 46 + nameLen + extra + note;
    if (path.endsWith("/")) continue;
    if (local + 30 > zip.size) throw bad(path);
    const h = await view(zip, local, local + 30);
    if (h.getUint32(0, true) !== 0x04034b50) throw bad(path);
    const data = local + 30 + h.getUint16(26, true) + h.getUint16(28, true);
    let blob = zip.slice(data, data + packed);
    if (method === 8)                                      // someone packed it again
      blob = await new Response(blob.stream().pipeThrough(new DecompressionStream("deflate-raw"))).blob()
        .catch(() => { throw bad(path); });
    else if (method !== 0) throw bad(`${path}: unknown compression`);
    if (blob.size !== full || await crc(blob) !== sum) throw bad(path);
    out.set(path, blob);
    progress?.(i + 1, count);
  }
  return out;
}

window.iguanaZip = {
  part: 1 << 30,                                           // bytes of media in one file
  pack, unpack,
  /** The gallery's names, split into parts of at most `part` bytes. One part at least. */
  async plan() {
    const parts = [[]];
    let size = 0;
    for (const i of (await window.iguanaStore.items()).reverse()) {
      if (parts.at(-1).length && size + i.size > this.part) { parts.push([]); size = 0; }
      parts.at(-1).push(i.name); size += i.size;
    }
    return parts;
  },
  /** One part as a zip that can be imported by itself; every part has all the prompts and styles. */
  async export(names, progress) {
    const S = window.iguanaStore, all = new Map((await S.items()).map(i => [i.name, i])), items = [], files = [];
    for (const name of names) {
      const i = all.get(name);
      if (!i) continue;                                    // deleted since plan()
      items.push({ name, size: i.size, created: i.created, job_id: i.job_id, meta: await S.meta(name) });
      files.push({ path: "media/" + name, blob: await S.blob(name), created: i.created });
    }
    const list = JSON.stringify({ v: 1, items, prompts: await S.prompts() }, null, 1);
    files.push({ path: "iguana.json", blob: new Blob([list]), created: Date.now() / 1000 });
    const styles = await S.styles();
    if (styles.length)
      files.push({ path: "styles.json", blob: new Blob([JSON.stringify(styles, null, 1)]), created: Date.now() / 1000 });
    return pack(files, progress);
  },
  /** Adds what is in an export and is not here yet: {added, skipped, prompts, styles}. The styles
      are handed back as JSON, not added: ui/transfer.py checks them first. An error after some items were
      added carries that count as `added`. */
  async import(file, checking, adding) {
    const S = window.iguanaStore, zip = await unpack(file, checking);
    let list = null;
    try { list = JSON.parse(await zip.get("iguana.json").text()); } catch { /* below */ }
    if (!list || !Array.isArray(list.items) || !Array.isArray(list.prompts))
      throw fail("bad", "it is not an Iguana Studio export");
    if (list.v !== 1) throw fail("bad", "it was made by a newer Iguana Studio");
    for (const i of list.items)
      if (typeof i?.name !== "string" || zip.get("media/" + i.name)?.size !== i.size)
        throw fail("bad", `${i?.name} is missing from it`);
    let styles = [];
    if (zip.has("styles.json"))
      try { styles = JSON.parse(await zip.get("styles.json").text()); } catch { styles = null; }
    if (!Array.isArray(styles)) throw fail("bad", "its styles can't be read");
    const here = new Set((await S.items()).map(i => i.name)), out = { added: 0, skipped: 0, prompts: 0, styles: JSON.stringify(styles) };
    try {
      for (const [n, i] of list.items.entries()) {
        const saved = await S.add({ name: i.name, size: i.size, created: i.created, job_id: i.job_id,
          meta: i.meta && typeof i.meta === "object" ? i.meta : null }, zip.get("media/" + i.name));
        here.has(saved) ? out.skipped++ : out.added++;
        here.add(saved);
        adding?.(n + 1, list.items.length);
      }
      const names = new Set((await S.prompts()).map(p => p.name));
      for (const p of list.prompts) {
        if (names.has(p?.name)) continue;                  // the one here stays as it is
        try { await S.savePrompt(p); out.prompts++; } catch (e) { if (e.code !== "bad") throw e; }
      }
    } catch (e) { throw Object.assign(e, { added: out.added }); }
    return out;
  },
};
})();
