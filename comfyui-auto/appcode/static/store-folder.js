/* The gallery as a real folder on the user's computer (BROWSER_GALLERY_PLAN.md D-12, D-14).
   Loaded before store.js, which wraps this and documents the methods.

     Iguana Studio/<name>                              the images and videos
     Iguana Studio/iguana-data/settings/<name>.json    each one's record
     Iguana Studio/iguana-data/prompts.json            saved prompts
     Iguana Studio/iguana-data/styles.json             image styles

   The folder is the truth: whatever images and videos are in it are the gallery, whoever put
   them there. Anything else in it is never touched. `seen` (IndexedDB) only saves reading
   every record again; it can be lost. */
"use strict";
window.iguanaFolder = (dir, { StoreError, typeOf, sameBytes, numbered, get, put }) => {
  const DATA = "iguana-data", PROMPTS = "prompts.json", STYLES = "styles.json";
  const none = e => { if (e?.name === "NotFoundError") return null; throw e; };
  const locked = fn => navigator.locks.request("iguana-folder", fn);

  const data = async create => dir.getDirectoryHandle(DATA, { create }).catch(none);
  const settings = async create => (await data(create))?.getDirectoryHandle("settings", { create }).catch(none);
  /* The file, or null. A folder with that name counts as taken: `false`. */
  const fileIn = async (d, name) => {
    try { return await (await d.getFileHandle(name)).getFile(); }
    catch (e) { if (e?.name === "TypeMismatchError") return false; return none(e); }
  };
  /* The browser writes to a side file and swaps it in on close(), so a file is whole or, if
     it was new, empty; the empty one is taken away again. */
  async function write(d, name, content) {
    const before = await fileIn(d, name), h = await d.getFileHandle(name, { create: true });
    try {
      const w = await h.createWritable();
      try { await w.write(content); await w.close(); } catch (e) { await w.abort().catch(() => {}); throw e; }
    } catch (e) { if (!before) await d.removeEntry(name).catch(() => {}); throw e; }
  }
  const json = async file => { try { return JSON.parse(await file.text()); } catch { return null; } };
  const stampOf = file => `${file.size}:${file.lastModified}`;

  async function mediaNames() {
    const out = [];
    for await (const [name, h] of dir.entries())
      if (h.kind === "file" && typeOf(name) && !name.startsWith(".")) out.push(name);
    return out;
  }
  async function recordOf(name) {
    const file = await (async s => s && fileIn(s, name + ".json"))(await settings(false));
    const rec = file ? await json(file) : null;
    return rec && typeof rec === "object" ? rec : null;
  }
  /* A list kept in one file; one that can't be read is never written over. */
  async function readList(name, valid) {
    const d = await data(false), file = d && await fileIn(d, name);
    if (!file) return [];
    const all = await json(file);
    if (!Array.isArray(all)) throw new StoreError("damaged", `${DATA}/${name} can't be read`);
    return all.filter(valid);
  }
  const editList = async (name, valid, edit) =>
    write(await data(true), name, JSON.stringify(edit(await readList(name, valid)), null, 1));
  const isPrompt = p => p && typeof p.name === "string" && p.fields;
  const readPrompts = () => readList(PROMPTS, isPrompt);
  const isStyle = r => r && typeof r.id === "string" && r.style && typeof r.style === "object";
  const editPrompts = edit => locked(() => editList(PROMPTS, isPrompt, edit));
  const editStyles = edit => locked(() => editList(STYLES, isStyle, edit));

  return {
    place: "folder",
    names: mediaNames,
    async items() {
      const names = await mediaNames(), have = new Set(), s = await settings(false);
      if (s) for await (const k of s.keys()) have.add(k);
      const seen = await get("seen", "folder").catch(() => null) || {}, now = {};
      let fresh = false;
      const one = async name => {
        const file = await fileIn(dir, name);
        if (!file || !file.size) return null;              // deleted meanwhile, or a write in progress
        const stamp = stampOf(file), has = have.has(name + ".json");
        let c = seen[name];
        if (!c || c.stamp !== stamp || c.has !== has) {
          const rec = has ? await recordOf(name) : null;
          c = { stamp, has, created: Number(rec?.created) || file.lastModified / 1000,
                job_id: rec?.job_id || null, meta: !!rec?.meta };
          fresh = true;
        }
        now[name] = c;
        return { name, type: typeOf(name), size: file.size, created: c.created, job_id: c.job_id, meta: c.meta };
      };
      const out = [];
      for (let i = 0; i < names.length; i += 64) out.push(...await Promise.all(names.slice(i, i + 64).map(one)));
      if (fresh || Object.keys(seen).length !== Object.keys(now).length) await put("seen", "folder", now).catch(() => {});
      return out.filter(Boolean).sort((a, b) => b.created - a.created);
    },
    record: recordOf,
    async blob(name) {
      const f = await fileIn(dir, name);
      if (!f) { await mediaNames(); throw new StoreError("missing", `${name} is no longer in the folder`); }
      return f;
    },
    async stamp(name) { return stampOf(await this.blob(name)); },
    /* The file first, its record second; if either fails, neither stays. Never overwrites. */
    add: (item, blob) => locked(async () => {
      for (let n = 1; ; n++) {
        const name = numbered(item.name, n), had = await fileIn(dir, name);
        const again = had && had.size && await sameBytes(had, blob);
        if (had === false || (had?.size && !again)) continue;
        if (!again) await write(dir, name, blob);
        try {
          if ((await fileIn(dir, name))?.size !== blob.size) throw new StoreError("failed", `${name} was not saved whole`);
          if (!again || !await recordOf(name))
            await write(await settings(true), name + ".json", JSON.stringify({ ...item, name }));
        } catch (e) { if (!again) await dir.removeEntry(name).catch(() => {}); throw e; }
        return name;
      }
    }),
    remove: name => locked(async () => {
      if (!typeOf(name)) throw new StoreError("bad", `${name}: not an image or video`);
      await dir.removeEntry(name).catch(none);
      await (await settings(false))?.removeEntry(name + ".json").catch(none);
    }),
    prompts: readPrompts,
    savePrompt: p => editPrompts(all => [...all.filter(q => q.name !== p.name), p]),
    removePrompt: name => editPrompts(all => all.filter(q => q.name !== name)),
    styles: () => readList(STYLES, isStyle),
    saveStyle: r => editStyles(all => [...all.filter(q => q.id !== r.id), r]),
    removeStyle: id => editStyles(all => all.filter(q => q.id !== id)),
  };
};
