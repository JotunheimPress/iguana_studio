/* What the user makes, kept where their browser runs (BROWSER_GALLERY_PLAN.md S-3).

   window.iguanaStore is the one interface. Behind it is one of two places with the same
   methods: IndexedDB (`browser`, here) or a real folder (store-folder.js). The page never
   needs to know which. Every failure is a StoreError with a `code`:

     full       no room left                 reconnect  the folder needs its permission again
     refused    this browser stores nothing  gone       the folder is no longer there
     short      a download was cut off       missing    no such item
     damaged    prompts or styles can't be   bad        an unusable name, prompt or style
                read from the folder
     failed     anything else (see message)

   Whoever adds an item may delete its own copy only after add() has resolved. */
(() => {
"use strict";

class StoreError extends Error {
  constructor(code, message) { super(message); this.name = "StoreError"; this.code = code; }
}
const TYPES = { png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif",
                webp: "image/webp", mp4: "video/mp4" };
const THUMB_PX = 280, THUMB_QUALITY = 0.8;
const typeOf = name => TYPES[(/\.([a-z0-9]+)$/i.exec(name) || [])[1]?.toLowerCase()] || null;

function wrap(e) {
  if (e instanceof StoreError) return e;
  const code = { QuotaExceededError: "full", NotAllowedError: "reconnect", NotFoundError: "missing",
                 SecurityError: "refused" }[e?.name] || "failed";
  return new StoreError(code, e?.message || String(e));
}

// ── IndexedDB ────────────────────────────────────────────────────────────────
let opening = null;
function open() {
  return opening ||= new Promise((ok, no) => {
    const r = indexedDB.open("iguana_studio", 1);
    r.onupgradeneeded = () => {
      const d = r.result;
      d.createObjectStore("items", { keyPath: "name" }).createIndex("created", "created");
      d.createObjectStore("prompts", { keyPath: "name" });
      for (const s of ["blobs", "thumbs", "config", "seen"]) d.createObjectStore(s);
    };
    r.onsuccess = () => {
      r.result.onversionchange = () => { r.result.close(); opening = null; };
      r.result.onclose = () => { opening = null; };
      ok(r.result);
    };
    r.onerror = () => no(r.error);
  }).catch(e => { opening = null; throw new StoreError("refused", e?.message || "no browser storage"); });
}

/* One transaction. Resolves with the result of the request `fn` returns, once everything is
   written; "strict" because the server deletes its copy on the strength of it. */
async function tx(stores, mode, fn) {
  const d = await open();
  return new Promise((ok, no) => {
    const t = d.transaction(stores, mode, { durability: mode === "readwrite" ? "strict" : "default" });
    let req;
    t.oncomplete = () => ok(req?.result);
    t.onabort = () => no(t.error || new StoreError("failed", "the write was stopped"));
    try { req = fn(t); } catch (e) { no(e); t.abort(); }
  });
}
/* Image styles have a database of their own: a new store in the gallery's would raise its version,
   and an older Iguana could then not open the gallery (IMAGE_STYLES_PLAN.md D-14). */
let openingStyles = null;
async function styleTx(mode, fn) {
  const d = await (openingStyles ||= new Promise((ok, no) => {
    const r = indexedDB.open("iguana_styles", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("styles", { keyPath: "id" });
    r.onsuccess = () => {
      r.result.onversionchange = () => { r.result.close(); openingStyles = null; };
      r.result.onclose = () => { openingStyles = null; };
      ok(r.result);
    };
    r.onerror = () => no(r.error);
  }).catch(e => { openingStyles = null; throw new StoreError("refused", e?.message || "no browser storage"); }));
  return new Promise((ok, no) => {
    const t = d.transaction("styles", mode, { durability: mode === "readwrite" ? "strict" : "default" });
    let req;
    t.oncomplete = () => ok(req?.result);
    t.onabort = () => no(t.error || new StoreError("failed", "the write was stopped"));
    try { req = fn(t.objectStore("styles")); } catch (e) { no(e); t.abort(); }
  });
}
const get = (store, key) => tx([store], "readonly", t => t.objectStore(store).get(key));
const put = (store, key, value) => tx([store], "readwrite", t => { t.objectStore(store).put(value, key); });

async function sameBytes(a, b) {
  if (a.size !== b.size) return false;
  const STEP = 8 << 20;                                    // a long video is not read whole
  for (let at = 0; at < a.size; at += STEP) {
    const [x, y] = await Promise.all([a, b].map(async f =>
      new Uint8Array(await f.slice(at, at + STEP).arrayBuffer())));
    for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  }
  return true;
}
const numbered = (name, n) => n < 2 ? name : name.replace(/(\.[^.]*)$/, `-${n}$1`);

const browser = {
  place: "browser",
  async items() {
    return (await tx(["items"], "readonly", t => t.objectStore("items").index("created").getAll())).reverse()
      .map(({ meta, ...i }) => ({ ...i, meta: !!meta }));
  },
  async record(name) { return await get("items", name) || null; },
  async blob(name) {
    const b = await get("blobs", name);
    if (!b) throw new StoreError("missing", `${name} is not in the gallery`);
    return b;
  },
  /* Item, file and thumbnail together or not at all. Adding the same file again is not a
     second item; another file under a taken name gets -2. */
  async add(item, blob, thumb) {
    for (let n = 1; ;) {
      const name = numbered(item.name, n), had = await get("items", name);
      if (had) {
        if (await sameBytes(await this.blob(name), blob)) return name;
        n++; continue;
      }
      try {
        await tx(["items", "blobs", "thumbs"], "readwrite", t => {
          t.objectStore("items").add({ ...item, name });
          t.objectStore("blobs").put(blob, name);
          if (thumb) t.objectStore("thumbs").put({ blob: thumb, stamp: "" }, `browser:${name}`);
        });
        return name;
      } catch (e) { if (e?.name !== "ConstraintError") throw e; }      // another tab was first: look again
    }
  },
  async remove(name) {
    await tx(["items", "blobs", "thumbs"], "readwrite", t => {
      t.objectStore("items").delete(name); t.objectStore("blobs").delete(name);
      t.objectStore("thumbs").delete(`browser:${name}`);
    });
  },
  async stamp() { return ""; },
  async names() { return (await tx(["items"], "readonly", t => t.objectStore("items").getAllKeys())); },
  async prompts() { return await tx(["prompts"], "readonly", t => t.objectStore("prompts").getAll()); },
  async savePrompt(p) { await tx(["prompts"], "readwrite", t => { t.objectStore("prompts").put(p); }); },
  async removePrompt(name) { await tx(["prompts"], "readwrite", t => { t.objectStore("prompts").delete(name); }); },
  /* A style is kept as {id, saved, style}. */
  async styles() { return await styleTx("readonly", s => s.getAll()); },
  async saveStyle(r) { await styleTx("readwrite", s => { s.put(r); }); },
  async removeStyle(id) { await styleTx("readwrite", s => { s.delete(id); }); },
};

// ── which place ──────────────────────────────────────────────────────────────
const NAME = "Iguana Studio";
let place = "browser", folder = null, known = "", listeners = [];
let asked = false;                                         // to keep browser storage, once per load
const channel = window.BroadcastChannel ? new BroadcastChannel("iguana_store") : null;
const tell = () => { for (const fn of listeners) try { fn(); } catch (e) { console.error(e); } };
const changed = () => { channel?.postMessage("changed"); tell(); };

async function look() {
  let handle;
  try { handle = await get("config", "folder"); } catch { folder = null; return place = "refused"; }
  if (!handle) { folder = null; return place = "browser"; }
  folder = window.iguanaFolder(handle, { StoreError, TYPES, typeOf, sameBytes, numbered, get, put });
  try {
    if (await handle.queryPermission({ mode: "readwrite" }) !== "granted") return place = "reconnect";
    await folder.names();
    return place = "folder";
  } catch (e) { return place = e?.name === "NotAllowedError" ? "reconnect" : "gone"; }
}
let ready = look();

/* Runs fn on the place in use. A folder that stopped answering changes the state, so the
   page can offer Reconnect; it is never swapped for browser storage behind the user's back. */
async function here(fn) {
  await ready;
  if (place === "refused") throw new StoreError("refused", "This browser keeps no data for this page.");
  if (place === "reconnect") throw new StoreError("reconnect", "The folder needs your permission again.");
  if (place === "gone") throw new StoreError("gone", "The folder is no longer there.");
  try { return await fn(place === "folder" ? folder : browser); }
  catch (e) {
    if (place === "folder" && !(e instanceof StoreError)) {
      await (ready = look());
      if (place !== "folder") { tell(); return here(fn); }              // throws the state's own error
    }
    throw wrap(e);
  }
}

async function recheck() {
  const was = place;
  await (ready = look());
  let now = "";
  if (place === "folder") now = (await folder.names().catch(() => [])).sort().join("\n");
  if (place !== was || now !== known) { known = now; tell(); }
}
channel?.addEventListener("message", async () => { await (ready = look()); tell(); });
window.addEventListener("focus", () => { if (place !== "browser") recheck(); });

// ── thumbnails ───────────────────────────────────────────────────────────────
async function makeThumb(blob, type) {
  if (!type?.startsWith("image/")) return null;
  try {
    const bmp = await createImageBitmap(blob);
    const k = Math.min(1, THUMB_PX / Math.min(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(bmp.width * k)); c.height = Math.max(1, Math.round(bmp.height * k));
    const g = c.getContext("2d"); g.imageSmoothingQuality = "high";
    g.drawImage(bmp, 0, 0, c.width, c.height); bmp.close();
    return await new Promise(ok => c.toBlob(ok, "image/jpeg", THUMB_QUALITY));
  } catch { return null; }                                 // not decodable: the item is still kept
}

function checkPrompt(p) {
  const name = String(p?.name ?? "").trim(), f = p?.fields;
  if (!name || name.length > 80) throw new StoreError("bad", "A name is required (up to 80 characters).");
  if (!f || typeof f !== "object" || Object.keys(f).length > 40 ||
      Object.entries(f).some(([k, v]) => k.length > 40 || typeof v !== "string" || v.length > 4000))
    throw new StoreError("bad", "That prompt is too long to save.");
  return { name, fields: { ...f }, saved: Number(p.saved) || Date.now() / 1000 };
}

/* Only what keeping it needs; ui/style_doc.py checks the style itself. */
const STYLES_MAX = 200, STYLE_BYTES = 20_000;
function checkStyle(style) {
  if (!style || typeof style.id !== "string" || !/^[a-z0-9-]{1,64}$/.test(style.id))
    throw new StoreError("bad", "That style has no usable id.");
  if (JSON.stringify(style).length > STYLE_BYTES) throw new StoreError("bad", "That style is too big to save.");
  return { id: style.id, saved: Date.now() / 1000, style };
}

const store = window.iguanaStore = {
  /** "browser", "folder", "reconnect", "gone" (the folder) or "refused" (no storage at all). */
  async state() { await ready; return place; },
  /** [{name, type, size, created, job_id, meta: has settings}], newest first. */
  items: () => here(s => s.items()),
  /** The settings an item was made with, or null. */
  meta: name => here(async s => (await s.record(name))?.meta || null),
  blob: name => here(s => s.blob(name)),
  /** An object URL for the file itself; hand it back to release(). */
  url: async name => URL.createObjectURL(await store.blob(name)),
  /** An object URL for an image's thumbnail, made if needed; null when there can't be one. */
  thumbUrl: name => here(async s => {
    const key = `${s.place}:${name}`, stamp = await s.stamp(name);
    let t = await get("thumbs", key).catch(() => null);
    if (!t || t.stamp !== stamp) {
      const blob = await makeThumb(await s.blob(name), typeOf(name));
      if (!blob) return null;
      t = { blob, stamp };
      await put("thumbs", key, t).catch(() => {});         // a cache: no room is no reason to fail
    }
    return URL.createObjectURL(t.blob);
  }),
  release(url) { if (url) URL.revokeObjectURL(url); },
  /** Saves a file. item: {name, size?, created?, job_id?, meta?}. Resolves with the name it got. */
  async add(item, blob) {
    const name = String(item.name).replace(/[\/\\:*?"<>|\x00-\x1f]/g, "_").replace(/^\.+/, "").slice(-150);
    const type = typeOf(name);
    if (!type) throw new StoreError("bad", `${name}: not an image or video`);
    if (!blob?.size || (item.size != null && item.size !== blob.size))
      throw new StoreError("short", `${name}: the download was cut off`);
    const full = { name, type, size: blob.size, created: Number(item.created) || Date.now() / 1000,
                   job_id: item.job_id || null, meta: item.meta || null };
    const saved = await here(async s => s.add(full, blob, s === browser ? await makeThumb(blob, type) : null));
    if (place === "browser" && !asked) { asked = true; navigator.storage?.persist?.().catch(() => {}); }
    changed();
    return saved;
  },
  async remove(name) { await here(s => s.remove(name)); changed(); },
  /** Saved prompts, last saved first. */
  prompts: () => here(async s => (await s.prompts()).sort((a, b) => (b.saved || 0) - (a.saved || 0))),
  async savePrompt(p) { const c = checkPrompt(p); await here(s => s.savePrompt(c)); changed(); return c; },
  async removePrompt(name) { await here(s => s.removePrompt(name)); changed(); },
  /** Image styles, by name. */
  styles: () => here(async s => (await s.styles()).map(r => r.style)
    .sort((a, b) => String(a.name).localeCompare(String(b.name)))),
  async saveStyle(style) {
    const r = checkStyle(style);
    await here(async s => {
      const all = await s.styles();
      if (all.length >= STYLES_MAX && !all.some(x => x.id === r.id))
        throw new StoreError("bad", `There is room for ${STYLES_MAX} styles. Delete one first.`);
      await s.saveStyle(r);
    });
    changed();
  },
  async removeStyle(id) { await here(s => s.removeStyle(id)); changed(); },
  async usage() {
    const all = await store.items();
    return { count: all.length, bytes: all.reduce((n, i) => n + i.size, 0) };
  },
  onChange(fn) { listeners.push(fn); return () => { listeners = listeners.filter(f => f !== fn); }; },

  // ── the folder ──
  canFolder: () => !!(window.isSecureContext && window.showDirectoryPicker),
  /** Asks for a folder (needs a click). False if none was chosen: cancelled, or the browser
      refused it, which looks the same from here. */
  async chooseFolder() {
    let picked;
    try { picked = await window.showDirectoryPicker({ id: "iguana-studio", mode: "readwrite", startIn: "pictures" }); }
    catch (e) { if (e?.name === "AbortError") return false; throw wrap(e); }
    try {
      const inside = picked.name !== NAME;
      const dir = inside ? await picked.getDirectoryHandle(NAME, { create: true }) : picked;
      await put("config", "folder", dir);
      await put("config", "label", inside ? `${picked.name}/${NAME}` : NAME);
    } catch (e) { throw wrap(e); }
    await (ready = look()); changed();
    return place === "folder";
  },
  /** What to call the folder ("Pictures/Iguana Studio"), or "" when none was chosen. */
  async label() { await ready; return folder ? await get("config", "label").catch(() => null) || NAME : ""; },
  /** Back to browser storage. The folder and what is in it stay as they are. */
  async forgetFolder() {
    await tx(["config"], "readwrite", t => { t.objectStore("config").delete("folder"); }).catch(e => { throw wrap(e); });
    await (ready = look()); changed();
  },
  /** Asks for the folder's permission again (needs a click). */
  async reconnect() {
    const handle = await get("config", "folder");
    if (handle && await handle.requestPermission({ mode: "readwrite" }) !== "granted") return false;
    await (ready = look()); changed();
    return place === "folder";
  },
  /** How many items, prompts and styles are still in browser storage while a folder is in use. */
  async leftInBrowser() {
    await ready;
    return place === "folder" ? (await browser.names()).length + (await browser.prompts()).length + (await browser.styles()).length : 0;
  },
  /** Moves everything from browser storage into the folder. Each one leaves the browser only
      after it was read back from the folder, so it can stop anywhere and be run again. */
  async moveToFolder(progress) {
    return navigator.locks.request("iguana-move", () => here(async to => {
      if (to !== folder) throw new StoreError("failed", "No folder has been chosen.");
      const names = (await browser.items()).reverse().map(i => i.name);
      let done = 0;
      for (const name of names) {
        const rec = await browser.record(name);
        if (rec) {
          const blob = await browser.blob(name), saved = await to.add(rec, blob);
          if (!await sameBytes(await to.blob(saved), blob))
            throw new StoreError("failed", `${name} did not arrive in the folder`);
          await browser.remove(name);
        }
        progress?.(++done, names.length);
      }
      const there = new Map((await to.prompts()).map(p => [p.name, p]));
      for (const p of await browser.prompts()) {
        if (!(there.get(p.name)?.saved >= p.saved)) await to.savePrompt(p);
        await browser.removePrompt(p.name);
      }
      const styles = new Map((await to.styles()).map(r => [r.id, r]));
      for (const r of await browser.styles()) {
        if (!(styles.get(r.id)?.saved >= r.saved)) await to.saveStyle(r);
        await browser.removeStyle(r.id);
      }
      changed();
      return done;
    }));
  },
};
})();
