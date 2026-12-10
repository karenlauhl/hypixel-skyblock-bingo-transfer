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
  return { name, holdings, soulbound, coins, apiOff, unlocks: readUnlocks(me) };
}

// ------------------------------------------------------------------ what the player has unlocked
// cumulative skill XP for levels 1..60 and HotM tiers 1..10
const SKILL_XP = [0, 50, 175, 375, 675, 1175, 1925, 2925, 4425, 6425, 9925, 14925, 22425, 32425, 47425, 67425, 97425, 147425, 222425, 322425,
  522425, 822425, 1222425, 1722425, 2322425, 3022425, 3822425, 4722425, 5722425, 6822425, 8022425, 9322425, 10722425, 12222425, 13822425,
  15522425, 17322425, 19222425, 21222425, 23322425, 25522425, 27822425, 30222425, 32722425, 35322425, 38072425, 40972425, 44072425,
  47472425, 51172425, 55172425, 59472425, 64072425, 68972425, 74172425, 79672425, 85472425, 91572425, 97972425, 104672425, 111672425];
const HOTM_XP = [0, 0, 3000, 12000, 37000, 97000, 197000, 347000, 557000, 847000, 1247000];
const levelFor = (xp, table) => { let l = 0; while (l + 1 < table.length && xp >= table[l + 1]) l++; return l; };

function readUnlocks(me) {
  const exp = (me.player_data || {}).experience || {};
  const skills = {};
  for (const [k, v] of Object.entries(exp)) if (k.startsWith("SKILL_")) skills[k.slice(6)] = levelFor(v, SKILL_XP);
  const slayers = {};
  for (const [boss, d] of Object.entries((me.slayer || {}).slayer_bosses || {})) {
    const claimed = Object.keys(d.claimed_levels || {}).map((k) => Number((k.match(/^level_(\d+)$/) || [])[1]) || 0);
    slayers[boss] = Math.max(0, ...claimed);
  }
  const visited = (me.player_data || {}).visited_modes;
  return {
    skills, slayers,
    hotm: levelFor(((me.mining_core || {}).experience) || 0, HOTM_XP),
    islands: Array.isArray(visited) ? new Set(visited) : null,          // null: the profile doesn't say
    faction: ((me.nether_island_player_data || {}).selected_faction) || "",
  };
}

const SKILL_NAMES = { COMBAT: "Combat", FORAGING: "Foraging", FISHING: "Fishing", FARMING: "Farming", MINING: "Mining", SOCIAL: "Social" };
const SLAYER_NAMES = { wolf: "Wolf", spider: "Tarantula", zombie: "Revenant", enderman: "Voidgloom", blaze: "Inferno", vampire: "Riftstalker" };

// why this player can't buy s, or "" if nothing is known to block it
function lockReason(s, u) {
  if (!u) return "";
  const why = [];
  for (const r of s.req || []) {
    if (r.type === "SKILL" && (u.skills[r.skill] || 0) < r.level) why.push(`${SKILL_NAMES[r.skill] || r.skill} ${r.level} (you: ${u.skills[r.skill] || 0})`);
    else if (r.type === "SLAYER" && (u.slayers[r.slayer_boss_type] || 0) < r.level) why.push(`${SLAYER_NAMES[r.slayer_boss_type] || r.slayer_boss_type} Slayer ${r.level} (you: ${u.slayers[r.slayer_boss_type] || 0})`);
    else if (r.type === "HEART_OF_THE_MOUNTAIN" && u.hotm < r.tier) why.push(`HotM ${r.tier} (you: ${u.hotm})`);
    else if (r.type === "GARDEN_LEVEL") why.push(`Garden ${r.level} (can't check)`);
    else if (!["SKILL", "SLAYER", "HEART_OF_THE_MOUNTAIN"].includes(r.type)) why.push(`${r.type} (can't check)`);
  }
  if (u.islands && s.where && s.where !== "hub" && !u.islands.has(s.where)) why.push(`visit ${where(s.where)} first`);
  if (/^Mage Emissary/.test(s.npc) && u.faction && u.faction !== "mages") why.push("Mage faction");
  if (/^Barbarian Emissary/.test(s.npc) && u.faction && u.faction !== "barbarians") why.push("Barbarian faction");
  if (/Emissary/.test(s.npc) && !u.faction) why.push("pick a Crimson Isle faction");
  return why.length ? "needs " + why.join(", ") : "";
}
let UNLOCKS = null; // from the last profile read; null = unknown (demo, or before the first run)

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
  npc(id) { return (this.meta[id] && this.meta[id].npc_sell_price) || 0; }
  name(id) {
    if (this.meta[id]) return this.meta[id].name.replace(/§./g, "");
    if (id.startsWith("ENCHANTMENT_")) return id.slice(12).toLowerCase().replace(/_(\d+)$/, " $1").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()) + " (book)";
    if (id.startsWith("PET_")) { const [t, tier] = id.slice(4).split("|"); return `${(tier || "").toLowerCase()} ${t.toLowerCase().replace(/_/g, " ")} pet`.trim(); }
    if (id.startsWith("SHARD_")) return id.slice(6).toLowerCase().replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()) + " Shard";
    return id;
  }
  // item rarity (COMMON, RARE, LEGENDARY…), used to colour names like in game
  tier(id) {
    if (id.startsWith("PET_") && id.includes("|")) return id.split("|")[1];
    return (this.meta[id] && this.meta[id].tier) || "COMMON";
  }
}

// base/per: which held item a stack is made from, and how many of it one unit uses (for compressed tiers)
function split(m, id, qty, base = id, per = 1) {
  const st = m.stack(id), [v, src] = m.unit(id), out = [];
  while (qty > 0) { const c = Math.min(st, qty); out.push({ id, count: c, unit: v, value: v * c, src, base, per }); qty -= c; }
  return out;
}

// every compression path for one item: each option = all stacks held if you compress along that path
function tierOptions(m, id, qty, up) {
  const options = [];
  const walk = (cur, q, per, rem, depth) => {
    const stacks = rem.flatMap(([i, n, p]) => split(m, i, n, id, p)).concat(split(m, cur, q, id, per)).sort((a, b) => b.value - a.value);
    options.push(stacks);
    if (depth > 5) return;
    for (const [parent, ratio] of up[cur] || []) {
      if (q < ratio) continue;
      const made = Math.floor(q / ratio);
      walk(parent, made, per * ratio, rem.concat([[cur, Math.round(q - made * ratio), per]]), depth + 1);
    }
  };
  walk(id, Math.floor(qty), 1, [], 0);
  return options;
}

// what is still held after carrying the picked stacks
function leftover(holdings, pick) {
  const used = {};
  for (const s of pick) if (s.base) used[s.base] = (used[s.base] || 0) + s.count * s.per;
  const left = {};
  for (const [id, q] of Object.entries(holdings)) { const n = Math.round(q - (used[id] || 0)); if (n > 0) left[id] = n; }
  return left;
}

const npcValue = (m, left) => Object.entries(left).reduce((s, [id, q]) => s + (m.soulbound(id) ? 0 : m.npc(id) * q), 0);

// Fill k slots with NPC items bought for at most `budget` coins. lam = what a coin is worth on main:
// each slot takes the item with the highest (value − lam × cost). lam = 0 just buys the most value.
function fillShop(m, shop, budget, k, lam) {
  const out = [], copies = {};
  for (let i = 0; i < k; i++) {
    let best = null;
    for (const s of shop) {
      const [unit, src] = m.unit(s.id), st = m.stack(s.id);
      if (!(unit > 0) || (st === 1 && (copies[s.id] || 0) >= s.maxCopies)) continue;
      const c = Math.min(st, Math.floor(budget / s.cost));
      if (c <= 0) continue;
      const score = c * (unit - lam * s.cost);
      if (!best || score > best.score) best = { score, s, c, unit, src };
    }
    if (!best || best.score <= 0) break;
    const { s, c, unit, src } = best;
    out.push({ id: s.id, count: c, unit, value: unit * c, src, base: null, per: 1, buy: s });
    budget -= c * s.cost;
    copies[s.id] = (copies[s.id] || 0) + 1;
  }
  return out;
}

// The plan: up to 10 slots split between items held on Bingo and items bought from NPCs with the coins
// (plus, if sellRest, the coins from selling everything not carried). Tries every split k and a range of
// coin values lam, scoring by the real value on main, and keeps the best.
function plan(m, holdings, coins, up, shop, sellRest) {
  const sum = (a) => a.reduce((s, x) => s + x.value, 0);
  const lams = [...new Set([0, 0.5, 0.75, 1, 1.25, 1.5, 2].concat(shop.map((s) => Math.round(m.unit(s.id)[0] / s.cost * 20) / 20)))]
    .filter((l) => l >= 0 && l <= 3);
  const heldCache = new Map();
  const held = (slots, adj) => {
    const key = slots + "|" + adj;
    if (!heldCache.has(key)) {
      const h = bestSlots(m, holdings, up, slots, adj);
      heldCache.set(key, { h, sale: sellRest ? npcValue(m, leftover(holdings, h)) : 0 });
    }
    return heldCache.get(key);
  };
  let best = null;
  for (let k = 0; k <= (shop.length ? SLOTS : 0); k++) {
    for (const lam of shop.length ? lams : [0]) {
      const { h, sale } = held(SLOTS - k, sellRest ? lam : 0);
      for (const l2 of new Set([lam, 0])) {
        const buys = fillShop(m, shop, coins + sale, k, l2);
        const v = sum(h) + sum(buys);
        if (!best || v > best.v) best = { v, pick: h.concat(buys).sort((a, b) => b.value - a.value), sale };
      }
    }
  }
  const spent = best.pick.filter((s) => s.buy).reduce((t, s) => t + s.count * s.buy.cost, 0);
  return { pick: best.pick, sale: best.sale, total: coins + best.sale, spent };
}

function tierParents(holdings, up) {
  const ids = new Set();
  const add = (id, d) => { if (d > 5) return; for (const [p] of up[id] || []) { ids.add(p); add(p, d + 1); } };
  for (const id of Object.keys(holdings)) add(id, 0);
  return [...ids];
}

// group knapsack over the slots
// adj > 0: a stack scores its value minus adj × the NPC coins its items would have sold for
function bestSlots(m, holdings, up, slots = SLOTS, adj = 0) {
  const sc = (s) => s.value - (adj && s.base ? adj * m.npc(s.base) * s.count * s.per : 0);
  const groups = Object.entries(holdings)
    .filter(([id, q]) => q > 0 && !m.soulbound(id))
    .map(([id, q]) => tierOptions(m, id, q, up).map((o) => o.map((s) => ({ s, v: sc(s) })).sort((a, b) => b.v - a.v)));
  let best = Array.from({ length: slots + 1 }, () => [0, []]);
  for (const opts of groups) {
    const next = best.map((b) => [...b]);
    for (const scored of opts) {
      const stacks = scored.map((x) => x.s);
      let run = 0;
      for (let take = 1; take <= Math.min(slots, stacks.length); take++) {
        run += scored[take - 1].v;
        if (run <= 0) continue;
        for (let s = take; s <= slots; s++) {
          const cand = best[s - take][0] + run;
          if (cand > next[s][0]) next[s] = [cand, best[s - take][1].concat(stacks.slice(0, take))];
        }
      }
    }
    best = next;
  }
  return best[slots][1].sort((a, b) => b.value - a.value);
}

// ------------------------------------------------------------------ UI
const fmt = (n) => n >= 1e9 ? (n / 1e9).toFixed(2) + "B" : n >= 1e6 ? (n / 1e6).toFixed(2) + "M" : n >= 1e3 ? (n / 1e3).toFixed(1) + "k" : Math.round(n).toString();

// Hypixel island codes from the NEU repo; unknown ones are shown as-is
const where = (w) => ({ hub: "Hub", crimson_isle: "Crimson Isle", foraging_1: "The Park", foraging_2: "Galatea",
  mining_1: "Gold Mine", mining_3: "Dwarven Mines", combat_3: "The End", garden: "Garden", winter: "Jerry's Workshop",
  fishing_1: "Backwater Bayou" }[w] || w || "location unknown");

function render(m, who, res, coins, soulbound, holdings, sellRest) {
  const { pick } = res;
  const total = pick.reduce((s, x) => s + x.value, 0);
  const buys = pick.filter((s) => s.buy);
  $("summary").innerHTML = `<b>${who}</b>: the best ${SLOTS} slots are worth about <b>${fmt(total)}</b> on a main profile. ` +
    (sellRest ? `Coins on Bingo: ${fmt(coins)}, plus <b>${fmt(res.sale)}</b> from selling everything left behind to NPCs = <b>${fmt(res.total)}</b> to spend. `
      : `Coins on Bingo to spend: ${fmt(coins)}. `) +
    (buys.length ? `The plan spends <b>${fmt(res.spent)}</b> of it at NPCs (${fmt(res.total - res.spent)} left over), and those buys are worth <b>${fmt(buys.reduce((t, s) => t + s.value, 0))}</b> on main.`
      : `Nothing on the NPC list is worth buying with that.`);
  $("chest").innerHTML = Array.from({ length: SLOTS }, (_, i) => {
    const s = pick[i];
    if (!s) return `<div class="slot"></div>`;
    const name = m.name(s.id), tier = m.tier(s.id);
    return `<div class="slot r-${tier}" tabindex="0" aria-label="${s.count} × ${name}">` +
      `<span class="glyph">${name.replace(/^\W+/, "").slice(0, 2)}</span>${s.count > 1 ? `<span class="count">${s.count > 999 ? fmt(s.count) : s.count}</span>` : ""}` +
      `<div class="tip"><div class="tname">${name}</div>` +
      `<div class="lore">Amount: <i>${s.count.toLocaleString()}</i></div>` +
      `<div class="lore">Each: <span class="gold">${fmt(s.unit)} coins</span></div>` +
      `<div class="lore">Slot value: <span class="gold">${fmt(s.value)} coins</span></div>` +
      (s.buy ? `<div class="lore">Buy from <i>${s.buy.npc.replace(" (NPC)", "")}</i> for <span class="gold">${fmt(s.buy.cost)}</span> each</div>` : "") +
      `<div class="lore">Sells on <i>${s.src}</i></div>` +
      `<div class="rarity">${tier.replace(/_/g, " ")}</div></div></div>`;
  }).join("");
  $("slots").innerHTML = pick.map((s, i) => `<tr><td>${i + 1}</td><td>${s.count} × <span class="r-${m.tier(s.id)}">${m.name(s.id)}</span></td>` +
    `<td class="num">${fmt(s.unit)}</td><td class="num"><b>${fmt(s.value)}</b></td><td>${s.buy
      ? `<b>buy</b> from ${s.buy.npc.replace(" (NPC)", "")} (${where(s.buy.where)}) for ${fmt(s.buy.cost)} each = ${fmt(s.buy.cost * s.count)}; ` +
        `sells on ${s.src}${s.buy.perDay ? `, ~${Math.round(s.buy.perDay).toLocaleString()}/day` : ""}`
      : s.src}</td></tr>`).join("") ||
    `<tr><td colspan="5">Nothing worth carrying was found.</td></tr>`;
  const rest = Object.entries(leftover(holdings, pick)).filter(([id]) => !m.soulbound(id))
    .map(([id, q]) => [id, q, m.unit(id)[0] * q, m.npc(id) * q]).filter((r) => r[2] > 0 || r[3] > 0)
    .sort((a, b) => b[2] - a[2] || b[3] - a[3]);
  $("rest").innerHTML = rest.map(([id, q, v, n]) => `<tr><td class="r-${m.tier(id)}">${m.name(id)}</td><td class="num">${q.toLocaleString()}</td>` +
    `<td class="num">${v ? fmt(v) : "?"}</td><td class="num">${n ? fmt(n) : "can't"}</td></tr>`).join("") ||
    `<tr><td colspan="4">Nothing left over.</td></tr>`;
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

// ------------------------------------------------------------------ NPC shop list (docs/data/npc_shop.json)
let CATALOG = [], CATALOG_DATE = "";
const shopOff = new Set(JSON.parse(localStorage.getItem("shopOff") || "[]"));
const prettyId = (id) => id.startsWith("PET_") && id.includes("|")
  ? `${id.split("|")[1].toLowerCase()} ${id.slice(4).split("|")[0].toLowerCase().replace(/_/g, " ")} pet`
  : id.toLowerCase().replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

// auction items selling fewer than this per day are too risky: one listing or an after-Bingo dump moves the price
const minDaily = () => { const n = Number($("minDaily").value); return Number.isFinite(n) && n >= 0 ? n : 10; };
const tooThin = (s) => s.src === "auction" && s.perDay < minDaily();

const locked = (s) => $("onlyUnlocked").checked ? lockReason(s, UNLOCKS) : "";
const usable = (s) => !shopOff.has(s.id) && !tooThin(s) && !locked(s);

function renderShop() {
  $("shopCount").textContent = `${CATALOG.filter(usable).length} of ${CATALOG.length} in use`;
  $("shopRows").innerHTML = CATALOG.map((s) => {
    const why = locked(s) || (tooThin(s) ? "sells too rarely" : "");
    return `<tr${why ? ' class="thin"' : ""}>` +
      `<td><input type="checkbox" data-id="${s.id}"${shopOff.has(s.id) ? "" : " checked"}></td>` +
      `<td>${prettyId(s.id)}</td><td>${s.npc.replace(" (NPC)", "")}</td><td>${where(s.where)}</td>` +
      `<td class="num">${fmt(s.cost)}</td><td class="num">${fmt(s.value)}</td><td class="num">${(s.value / s.cost).toFixed(2)}×</td>` +
      `<td>${s.src === "bazaar" ? `bazaar, 64/slot, ~${Math.round(s.perDay).toLocaleString()}/day` : `auction, 1/slot, ~${s.perDay}/day`}</td>` +
      `<td>${why ? `<span class="why">${why}</span>` : (s.req || []).length ? "unlocked ✓" : ""}</td></tr>`;
  }).join("");
}

const catalogReady = getJSON("data/npc_shop.json").then((d) => {
  CATALOG = d.items.slice().sort((a, b) => b.value / b.cost - a.value / a.cost);
  CATALOG_DATE = d.built;
  $("shopDate").textContent = d.built;
  renderShop();
}).catch(() => { $("shopCount").textContent = "list failed to load"; });

// the ticked list, plus the "add or override" item
function activeShop() {
  // at most one copy of an auction item per 5 daily sales, so you aren't stuck listing a pile of them
  const shop = CATALOG.filter(usable)
    .map((s) => ({ ...s, maxCopies: s.src === "bazaar" ? SLOTS : Math.max(1, Math.min(SLOTS, Math.floor(s.perDay / 5))) }));
  const id = ($("sinkId").value || "").trim().toUpperCase().replace(/\s+/g, "_"), cost = Number($("sinkCost").value) || 0;
  if ($("sinkOn").checked && id && cost > 0) {
    const i = shop.findIndex((s) => s.id === id);
    if (i >= 0) shop[i] = { ...shop[i], cost };
    else if (!CATALOG.some((s) => s.id === id)) shop.push({ id, npc: "the NPC you named", where: "", cost, value: 0, src: "", perDay: 1, maxCopies: SLOTS });
  }
  return shop;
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
    await catalogReady;
    UNLOCKS = p.unlocks || null;
    renderShop();
    const shop = activeShop();
    for (const s of shop) if (!(s.id in bz) && s.value > 0) m.cache.set(s.id, s.value); // snapshot auction price
    await m.load(Object.keys(p.holdings).concat(tierParents(p.holdings, up), shop.map((s) => s.id)), log);
    const sellRest = $("sellRest").checked;
    const res = plan(m, p.holdings, p.coins, up, shop, sellRest);
    render(m, p.name, res, p.coins, p.soulbound, p.holdings, sellRest);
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
  localStorage.setItem("sellRest", $("sellRest").checked ? "1" : "0");
  localStorage.setItem("sink", JSON.stringify({ id: $("sinkId").value, cost: $("sinkCost").value, on: $("sinkOn").checked }));
  localStorage.setItem("shopOff", JSON.stringify([...shopOff]));
  run((log) => readBingoProfile(user, key, log));
});

const saveShop = () => { localStorage.setItem("shopOff", JSON.stringify([...shopOff])); renderShop(); };
$("shopRows").addEventListener("change", (ev) => {
  const id = ev.target && ev.target.dataset && ev.target.dataset.id;
  if (!id) return;
  if (ev.target.checked) shopOff.delete(id); else shopOff.add(id);
  saveShop();
});
$("minDaily").value = localStorage.getItem("minDaily") || "10";
$("minDaily").addEventListener("input", () => { localStorage.setItem("minDaily", $("minDaily").value); renderShop(); });
$("onlyUnlocked").checked = localStorage.getItem("onlyUnlocked") !== "0";
$("onlyUnlocked").addEventListener("change", () => { localStorage.setItem("onlyUnlocked", $("onlyUnlocked").checked ? "1" : "0"); renderShop(); });
$("shopAll").addEventListener("click", () => { shopOff.clear(); saveShop(); });
$("shopNone").addEventListener("click", () => { CATALOG.forEach((s) => shopOff.add(s.id)); saveShop(); });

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
$("sellRest").checked = localStorage.getItem("sellRest") !== "0";
try {
  const sk = JSON.parse(localStorage.getItem("sink") || "null");
  if (sk) { $("sinkId").value = sk.id; $("sinkCost").value = sk.cost; $("sinkOn").checked = sk.on; }
} catch (_) {}
