// Bingo -> main transfer planner. Runs entirely in the browser.
// Data: Hypixel API (profile needs the visitor's own API key), playerdb.co (name -> uuid),
// Coflnet (median auction sale prices), data/compress.json (compression recipes from the NEU repo).

const SLOTS = 10;
const HYPIXEL = "https://api.hypixel.net/v2";
const $ = (id) => document.getElementById(id);

// ------------------------------------------------------------------ fetch helpers
async function getJSON(url, opts) {
  const r = await fetch(url, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.cause || body.message || `${r.status} from ${new URL(url).host}`);
  return body;
}

const coflCache = new Map();
async function ahMedian(tag) {
  if (coflCache.has(tag)) return coflCache.get(tag);
  let v = 0;
  try {
    const d = await getJSON(`https://sky.coflnet.com/api/item/price/${tag}`);
    v = d.median || 0;
  } catch (_) { /* unpriced */ }
  coflCache.set(tag, v);
  await new Promise((r) => setTimeout(r, 300)); // be polite to Coflnet
  return v;
}

// ------------------------------------------------------------------ NBT
async function gunzip(b64) {
  const bin = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  const stream = new Blob([bin]).stream().pipeThrough(new DecompressionStream("gzip"));
  return new DataView(await new Response(stream).arrayBuffer());
}

function readNBT(dv) {
  let o = 0;
  const td = new TextDecoder();
  const str = () => { const n = dv.getUint16(o); o += 2; const s = td.decode(new Uint8Array(dv.buffer, o, n)); o += n; return s; };
  const payload = (t) => {
    switch (t) {
      case 1: return dv.getInt8(o++);
      case 2: { const v = dv.getInt16(o); o += 2; return v; }
      case 3: { const v = dv.getInt32(o); o += 4; return v; }
      case 4: { const v = dv.getBigInt64(o); o += 8; return Number(v); }
      case 5: { const v = dv.getFloat32(o); o += 4; return v; }
      case 6: { const v = dv.getFloat64(o); o += 8; return v; }
      case 7: { const n = dv.getInt32(o); o += 4 + n; return null; }
      case 8: return str();
      case 9: { const et = dv.getUint8(o++); const n = dv.getInt32(o); o += 4; const a = []; for (let i = 0; i < n; i++) a.push(payload(et)); return a; }
      case 10: { const d = {}; for (;;) { const tt = dv.getUint8(o++); if (tt === 0) return d; const name = str(); d[name] = payload(tt); } }
      case 11: { const n = dv.getInt32(o); o += 4 + 4 * n; return null; }
      case 12: { const n = dv.getInt32(o); o += 4 + 8 * n; return null; }
      default: throw new Error("bad NBT tag " + t);
    }
  };
  const t = dv.getUint8(o++); str();
  return payload(t);
}

function itemKey(it) {
  const tag = it.tag || {};
  const ea = tag.ExtraAttributes || {};
  let id = ea.id;
  if (!id) return null;
  const lore = ((tag.display || {}).Lore || []).join(" ");
  const soul = lore.includes("Soulbound");
  const count = it.Count || 1;
  const ench = ea.enchantments ? Object.entries(ea.enchantments) : [];
  if (id === "ENCHANTED_BOOK" && ench.length === 1) id = `ENCHANTMENT_${ench[0][0].toUpperCase()}_${ench[0][1]}`;
  else if (id === "PET" && ea.petInfo) {
    try { const p = JSON.parse(ea.petInfo); id = `PET_${p.type}|${p.tier}`; } catch (_) {}
  }
  return { id, count, soul };
}

// ------------------------------------------------------------------ profile
async function readBingoProfile(username, key, log) {
  log(`Looking up ${username}…`);
  const pdb = await getJSON(`https://playerdb.co/api/player/minecraft/${encodeURIComponent(username)}`);
  const uuid = pdb.data.player.raw_id;
  const name = pdb.data.player.username;
  log(`Reading ${name}'s SkyBlock profiles…`);
  const data = await getJSON(`${HYPIXEL}/skyblock/profiles?uuid=${uuid}`, { headers: { "API-Key": key } });
  const bingo = (data.profiles || []).find((p) => p.game_mode === "bingo");
  if (!bingo) throw new Error(`${name} has no Bingo profile right now. It is deleted a few days after each event.`);
  const me = bingo.members[uuid];
  const inv = me.inventory || {};
  const holdings = {}, soulbound = {};
  const blobs = ["inv_contents", "ender_chest_contents", "wardrobe_contents", "equipment_contents", "inv_armor"]
    .map((k) => inv[k] && inv[k].data)
    .concat(Object.values(inv.backpack_contents || {}).map((v) => v.data))
    .concat(Object.values(inv.bag_contents || {}).map((v) => v.data))
    .filter(Boolean);
  for (const b of blobs) {
    const root = readNBT(await gunzip(b));
    for (const it of root.i || []) {
      const k = it && itemKey(it);
      if (!k) continue;
      const tgt = k.soul ? soulbound : holdings;
      tgt[k.id] = (tgt[k.id] || 0) + k.count;
    }
  }
  for (const [id, n] of Object.entries(inv.sacks_counts || {})) if (n > 0) holdings[id] = (holdings[id] || 0) + n;
  const coins = ((me.currencies || {}).coin_purse || 0) + ((bingo.banking || {}).balance || 0);
  const apiOff = !blobs.length;
  return { name, holdings, soulbound, coins, apiOff };
}

// ------------------------------------------------------------------ market + model
class Market {
  constructor(bazaar, meta) { this.bz = bazaar; this.meta = meta; this.cache = new Map(); }
  async load(ids, log) {
    const need = [...new Set(ids)].filter((i) => !(i in this.bz) && !this.cache.has(i));
    let n = 0;
    for (const id of need) {
      log(`Auction prices ${++n}/${need.length}: ${this.name(id)}`);
      let tag = id;
      if (id.startsWith("PET_") && id.includes("|")) { const [t, tier] = id.split("|"); tag = `${t}?Rarity=${tier}`; }
      this.cache.set(id, await ahMedian(tag));
    }
  }
  unit(id) { return id in this.bz ? [this.bz[id].sellPrice, "bazaar"] : [this.cache.get(id) || 0, "auction"]; }
  stack(id) { return id in this.bz && !/^(ENCHANTMENT_|ESSENCE_)/.test(id) ? 64 : 1; }
  soulbound(id) { return !!(this.meta[id] && this.meta[id].soulbound); }
  name(id) {
    if (this.meta[id]) return this.meta[id].name.replace(/§./g, "");
    if (id.startsWith("ENCHANTMENT_")) return id.slice(12).toLowerCase().replace(/_(\d+)$/, " $1").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()) + " (book)";
    if (id.startsWith("PET_")) { const [t, tier] = id.slice(4).split("|"); return `${(tier || "").toLowerCase()} ${t.toLowerCase().replace(/_/g, " ")} pet`.trim(); }
    return id;
  }
}

function split(m, id, qty) {
  const st = m.stack(id), [v, src] = m.unit(id), out = [];
  while (qty > 0) { const c = Math.min(st, qty); out.push({ id, count: c, unit: v, value: v * c, src }); qty -= c; }
  return out;
}

// every compression path for one item: each option = all stacks held if you compress along that path
function tierOptions(m, id, qty, up) {
  const options = [];
  const walk = (cur, q, rem, depth) => {
    const stacks = rem.flatMap(([i, n]) => split(m, i, n)).concat(split(m, cur, q)).sort((a, b) => b.value - a.value);
    options.push(stacks);
    if (depth > 5) return;
    for (const [parent, ratio] of up[cur] || []) {
      if (q < ratio) continue;
      const made = Math.floor(q / ratio);
      walk(parent, made, rem.concat([[cur, Math.round(q - made * ratio)]]), depth + 1);
    }
  };
  walk(id, Math.floor(qty), [], 0);
  return options;
}

function tierParents(holdings, up) {
  const ids = new Set();
  const add = (id, d) => { if (d > 5) return; for (const [p] of up[id] || []) { ids.add(p); add(p, d + 1); } };
  for (const id of Object.keys(holdings)) add(id, 0);
  return [...ids];
}

// group knapsack over the slots
function bestSlots(m, holdings, coins, up, sink) {
  const groups = Object.entries(holdings)
    .filter(([id, q]) => q > 0 && !m.soulbound(id))
    .map(([id, q]) => tierOptions(m, id, q, up));
  if (sink.cost > 0 && coins >= sink.cost) groups.push([split(m, sink.id, Math.floor(coins / sink.cost))]);
  let best = Array.from({ length: SLOTS + 1 }, () => [0, []]);
  for (const opts of groups) {
    const next = best.map((b) => [...b]);
    for (const stacks of opts) {
      let run = 0;
      for (let take = 1; take <= Math.min(SLOTS, stacks.length); take++) {
        run += stacks[take - 1].value;
        for (let s = take; s <= SLOTS; s++) {
          const cand = best[s - take][0] + run;
          if (cand > next[s][0]) next[s] = [cand, best[s - take][1].concat(stacks.slice(0, take))];
        }
      }
    }
    best = next;
  }
  return best[SLOTS][1].sort((a, b) => b.value - a.value);
}

// ------------------------------------------------------------------ UI
const fmt = (n) => n >= 1e9 ? (n / 1e9).toFixed(2) + "B" : n >= 1e6 ? (n / 1e6).toFixed(2) + "M" : n >= 1e3 ? (n / 1e3).toFixed(1) + "k" : Math.round(n).toString();

function render(m, who, pick, coins, soulbound, holdings) {
  const total = pick.reduce((s, x) => s + x.value, 0);
  $("summary").innerHTML = `<b>${who}</b>: the best ${SLOTS} slots are worth about <b>${fmt(total)}</b> on a main profile. ` +
    `Coins on Bingo: ${fmt(coins)}.`;
  $("slots").innerHTML = pick.map((s, i) => `<tr><td>${i + 1}</td><td>${s.count} × ${m.name(s.id)}</td>` +
    `<td class="num">${fmt(s.unit)}</td><td class="num"><b>${fmt(s.value)}</b></td><td>${s.src}</td></tr>`).join("") ||
    `<tr><td colspan="5">Nothing worth carrying was found.</td></tr>`;
  const chosen = new Set(pick.map((s) => s.id));
  const rest = Object.entries(holdings).map(([id, q]) => [id, q, m.unit(id)[0] * q]).filter((r) => !chosen.has(r[0]) && r[2] > 0)
    .sort((a, b) => b[2] - a[2]).slice(0, 25);
  $("rest").innerHTML = rest.map(([id, q, v]) => `<tr><td>${m.name(id)}</td><td class="num">${q.toLocaleString()}</td><td class="num">${fmt(v)}</td></tr>`).join("") ||
    `<tr><td colspan="3">Nothing left over.</td></tr>`;
  const sb = Object.keys(soulbound);
  $("soulbound").textContent = sb.length ? `Skipped as Soulbound: ${sb.map((i) => m.name(i)).join(", ")}.` : "";
  $("results").hidden = false;
}

// "15000000", "15,000,000", "15m", "1.5b", "750k" -> number; blank or invalid -> null
function parseCoins(text) {
  const s = String(text || "").trim().toLowerCase().replace(/[,\s_]/g, "");
  const mt = s.match(/^(\d+(?:\.\d+)?)([kmb]?)$/);
  if (!mt) return null;
  return Math.floor(Number(mt[1]) * { "": 1, k: 1e3, m: 1e6, b: 1e9 }[mt[2]]);
}

async function run(source) {
  const log = (t) => { $("status").textContent = t; };
  $("go").disabled = $("demo").disabled = true;
  $("results").hidden = true;
  try {
    const [bzRaw, itemsRaw, up] = await Promise.all([
      getJSON(`${HYPIXEL}/skyblock/bazaar`),
      getJSON(`${HYPIXEL}/resources/skyblock/items`),
      getJSON("data/compress.json"),
    ]);
    const bz = Object.fromEntries(Object.entries(bzRaw.products).map(([k, v]) => [k, v.quick_status]));
    const meta = Object.fromEntries(itemsRaw.items.map((i) => [i.id, i]));
    const m = new Market(bz, meta);
    const p = await source(log);
    const typedCoins = parseCoins($("coins").value);
    if (typedCoins !== null) p.coins = typedCoins;
    if (p.apiOff) log("This player's inventory API is off, so only sacks and coins could be read.");
    const sink = { id: "TITANIC_EXP_BOTTLE", cost: $("sinkOn").checked ? Number($("sinkCost").value) || 0 : 0 };
    await m.load(Object.keys(p.holdings).concat(tierParents(p.holdings, up), [sink.id]), log);
    const pick = bestSlots(m, p.holdings, p.coins, up, sink);
    render(m, p.name, pick, p.coins, p.soulbound, p.holdings);
    log(p.apiOff ? $("status").textContent : `Done. Prices as of ${new Date(bzRaw.lastUpdated).toLocaleString()}.`);
  } catch (e) {
    log("Error: " + e.message);
  } finally {
    $("go").disabled = $("demo").disabled = false;
  }
}

$("form").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const user = $("user").value.trim(), key = $("key").value.trim();
  if (!user || !key) { $("status").textContent = "Enter a username and your Hypixel API key."; return; }
  if ($("remember").checked) localStorage.setItem("hypixelKey", key); else localStorage.removeItem("hypixelKey");
  localStorage.setItem("username", user);
  localStorage.setItem("coins", $("coins").value.trim());
  run((log) => readBingoProfile(user, key, log));
});

$("demo").addEventListener("click", () => run(async () => ({
  name: "Demo player",
  holdings: { ENCHANTED_DIAMOND: 3200, ROUGH_JADE_GEM: 900000, SCYTHE_BLADE: 1, SUMMONING_EYE: 6, MUTTON: 30000, RED_CLAW_EGG: 1 },
  soulbound: { BINGO_TALISMAN: 1 },
  coins: 15_000_000,
})));

const saved = localStorage.getItem("hypixelKey");
if (saved) { $("key").value = saved; $("remember").checked = true; }
$("user").value = localStorage.getItem("username") || "";
$("coins").value = localStorage.getItem("coins") || "";
