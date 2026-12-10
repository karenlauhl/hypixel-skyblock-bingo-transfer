// Runs docs/app.js headless with stubbed DOM + fetch. `node tests/web.test.mjs`
import fs from "node:fs"; import vm from "node:vm"; import zlib from "node:zlib"; import assert from "node:assert";

const els = {}; const el = (id) => (els[id] ||= { id, value: "", checked: false, disabled: false, hidden: false, textContent: "", innerHTML: "", addEventListener(t, f) { this["on" + t] = f; } });
const compress = JSON.parse(fs.readFileSync(new URL("../docs/data/compress.json", import.meta.url)));
const bazaar = { lastUpdated: 0, products: Object.fromEntries(Object.entries({
  ENCHANTED_DIAMOND: 1300, ENCHANTED_DIAMOND_BLOCK: 202187, DIAMOND: 8, MUTTON: 390, ENCHANTED_MUTTON: 1406, ENCHANTED_COOKED_MUTTON: 122090,
  ROUGH_JADE_GEM: 2, FLAWED_JADE_GEM: 300, FINE_JADE_GEM: 27634, FLAWLESS_JADE_GEM: 2208526, SUMMONING_EYE: 1300016, TITANIC_EXP_BOTTLE: 584889,
}).map(([k, v]) => [k, { quick_status: { sellPrice: v, sellMovingWeek: 1e6 } }])) };
const items = { items: [{ id: "BINGO_TALISMAN", name: "Bingo Talisman", soulbound: "COOP" }, { id: "SCYTHE_BLADE", name: "Scythe Blade" }] };

// a fake profile with one gzipped NBT inventory
const s = (x) => { const b = Buffer.from(x); const h = Buffer.alloc(2); h.writeUInt16BE(b.length); return Buffer.concat([h, b]); };
const item = (id, n, lore = []) => Buffer.concat([Buffer.from([1]), s("Count"), Buffer.from([n]), Buffer.from([10]), s("tag"),
  Buffer.from([10]), s("ExtraAttributes"), Buffer.from([8]), s("id"), s(id), Buffer.from([0]),
  Buffer.from([10]), s("display"), Buffer.from([9]), s("Lore"), Buffer.from([8]), (() => { const b = Buffer.alloc(4); b.writeInt32BE(lore.length); return b; })(), ...lore.map(s), Buffer.from([0]),
  Buffer.from([0]), Buffer.from([0])]);
const inv = (list) => { const n = Buffer.alloc(4); n.writeInt32BE(list.length);
  return zlib.gzipSync(Buffer.concat([Buffer.from([10]), s(""), Buffer.from([9]), s("i"), Buffer.from([10]), n, ...list, Buffer.from([0])])).toString("base64"); };
const uuid = "abc";
const profiles = { profiles: [{ game_mode: "bingo", banking: { balance: 5_000_000 }, members: { [uuid]: {
  currencies: { coin_purse: 10_000_000 },
  inventory: { inv_contents: { data: inv([item("SCYTHE_BLADE", 1), item("BINGO_TALISMAN", 1, ["§8* Co-op Soulbound *"]), item("SUMMONING_EYE", 6)]) },
    sacks_counts: { ENCHANTED_DIAMOND: 3200, MUTTON: 30000, ROUGH_JADE_GEM: 0 } } } } }] };

const json = (o, ok = true) => ({ ok, status: ok ? 200 : 400, json: async () => o });
globalThis.fetch = async (url, opts) => {
  url = String(url);
  if (url.includes("/skyblock/bazaar")) return json(bazaar);
  if (url.includes("/resources/skyblock/items")) return json(items);
  if (url === "data/compress.json") return json(compress);
  if (url.includes("playerdb.co")) return json({ data: { player: { raw_id: uuid, username: "Tester" } } });
  if (url.includes("/skyblock/profiles")) { assert.equal(opts.headers["API-Key"], "KEY"); return json(profiles); }
  if (url.includes("coflnet")) return json({ median: url.includes("SCYTHE_BLADE") ? 7_000_000 : 0 });
  throw new Error("unexpected " + url);
};
const ctx = { document: { getElementById: el }, localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  fetch: globalThis.fetch, setTimeout: (f) => f(), console, TextDecoder, DataView, Uint8Array, Blob, Response, DecompressionStream, atob, URL, Number, Math, Object, JSON, Map, Set, Array, Promise, Error, BigInt };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(new URL("../docs/app.js", import.meta.url), "utf8"), ctx);

el("user").value = "Tester"; el("key").value = "KEY"; el("sinkOn").checked = true; el("sinkCost").value = "712500";
await el("form").onsubmit({ preventDefault() {} });
await new Promise((r) => setTimeout(r, 200));
console.log(els.status.textContent); console.log(els.summary.innerHTML);
const rows = els.slots.innerHTML.split("</tr>").filter(Boolean);
rows.forEach((r) => console.log(r.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim()));
assert.ok(els.status.textContent.startsWith("Done"), els.status.textContent);
assert.ok(rows.length <= 10);
assert.match(els.slots.innerHTML, /Scythe Blade/);
assert.match(els.slots.innerHTML, /21 × TITANIC_EXP_BOTTLE/);          // 15M coins / 712.5k
assert.match(els.slots.innerHTML, /20 × ENCHANTED_DIAMOND_BLOCK/);     // compressed to save slots
assert.doesNotMatch(els.slots.innerHTML, /Bingo Talisman/);            // soulbound skipped
assert.match(els.soulbound.textContent, /Bingo Talisman/);
console.log("web test passed");
