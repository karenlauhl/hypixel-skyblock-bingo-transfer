"""
Best 10 slots to carry from a player's Bingo profile to their main profile (Hypixel SkyBlock).

    export HYPIXEL_API_KEY=...        # from https://developer.hypixel.net
    python bingo_transfer.py <username>
    python bingo_transfer.py <username> --json result.json
    python bingo_transfer.py --holdings holdings.json --coins 15000000   # offline / manual
    python bingo_transfer.py --rank                                     # value-per-slot leaderboard

Rules modelled (Hypixel wiki, Dec 2026):
  * When Bingo ends the Bingo NPC sends up to 10 inventory SLOTS to a Classic/Ironman profile
    (claimed from Jerry). Anything not Soulbound can go; a stack counts as one slot.
  * Coins do not transfer. Leftover coins are only worth what you can turn into items.
  * NPC shops sell at most 640 of the same stackable item per NPC per day.

How the pick works:
  1. Read everything on the player's Bingo profile: inventory, ender chest, backpacks, wardrobe,
     equipment, bags, sacks, purse + bank coins. Soulbound items are dropped.
  2. Price each item as it would sell on a main profile: bazaar instant-sell, else Coflnet's
     median auction sale price (not lowest BIN, which thin listings inflate).
  3. For each item, consider every compression path (docs/data/compress.json, built from the NEU
     recipe repo), e.g. Enchanted Diamond -> Enchanted Diamond Block. Compressing saves slots but can lose value.
  4. Coins don't transfer, so they're spent at NPCs on items from docs/data/npc_shop.json (every
     coins-only NPC item worth carrying: shards, Titanic bottles, Abiphones...). Items the profile
     hasn't unlocked (skills, slayers, HotM, islands, Crimson Isle faction) and auction items that
     sell too rarely are skipped. By default everything not carried is sold to NPCs first for more coins.
  5. Every split of the 10 slots between held items and bought items is tried; a group knapsack
     chooses tiers and stacks so the slots hold the most value.

Only needs `requests`.
"""
import argparse, base64, gzip, io, json, os, re, struct, sys, time, zipfile

import requests

UA = {"User-Agent": "bingo-transfer-model/1.2"}
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache")
SLOTS = 10


# ---------------------------------------------------------------- HTTP / data sources

def get_json(url, headers=None, **kw):
    r = requests.get(url, headers={**UA, **(headers or {})}, timeout=60, **kw)
    r.raise_for_status()
    return r.json()


def load_bazaar():
    p = get_json("https://api.hypixel.net/v2/skyblock/bazaar")["products"]
    return {k: v["quick_status"] for k, v in p.items()}


def load_item_meta():
    """Hypixel items resource: soulbound flags and names."""
    items = get_json("https://api.hypixel.net/v2/resources/skyblock/items")["items"]
    return {i["id"]: i for i in items}


def load_neu():
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, "neu.zip")
    if not os.path.exists(path) or time.time() - os.path.getmtime(path) > 86400:
        r = requests.get("https://github.com/NotEnoughUpdates/NotEnoughUpdates-REPO/archive/refs/heads/master.zip",
                         headers=UA, timeout=300)
        r.raise_for_status()
        with open(path, "wb") as f:
            f.write(r.content)
    out = {}
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if "/items/" in n and n.endswith(".json"):
                try:
                    j = json.loads(z.read(n))
                    out[j["internalname"]] = j
                except Exception:
                    pass
    return out


_cofl = {}

def ah_median(tag):
    if tag not in _cofl:
        try:
            d = get_json(f"https://sky.coflnet.com/api/item/price/{tag}")
            _cofl[tag] = (d.get("median") or 0, d.get("volume") or 0)
        except Exception:
            _cofl[tag] = (0, 0)
        time.sleep(0.35)  # be polite to Coflnet
    return _cofl[tag]


# ---------------------------------------------------------------- minimal NBT reader

def _nbt_payload(buf, t):
    if t == 1: return struct.unpack(">b", buf.read(1))[0]
    if t == 2: return struct.unpack(">h", buf.read(2))[0]
    if t == 3: return struct.unpack(">i", buf.read(4))[0]
    if t == 4: return struct.unpack(">q", buf.read(8))[0]
    if t == 5: return struct.unpack(">f", buf.read(4))[0]
    if t == 6: return struct.unpack(">d", buf.read(8))[0]
    if t == 7:
        n = struct.unpack(">i", buf.read(4))[0]; return buf.read(n)
    if t == 8:
        n = struct.unpack(">H", buf.read(2))[0]; return buf.read(n).decode("utf-8", "replace")
    if t == 9:
        et = buf.read(1)[0]; n = struct.unpack(">i", buf.read(4))[0]
        return [_nbt_payload(buf, et) for _ in range(n)]
    if t == 10:
        d = {}
        while True:
            tt = buf.read(1)[0]
            if tt == 0: return d
            name = _nbt_payload(buf, 8)
            d[name] = _nbt_payload(buf, tt)
    if t == 11:
        n = struct.unpack(">i", buf.read(4))[0]; return list(struct.unpack(f">{n}i", buf.read(4 * n)))
    if t == 12:
        n = struct.unpack(">i", buf.read(4))[0]; return list(struct.unpack(f">{n}q", buf.read(8 * n)))
    raise ValueError(f"bad NBT tag {t}")


def decode_items(b64):
    buf = io.BytesIO(gzip.decompress(base64.b64decode(b64)))
    t = buf.read(1)[0]
    _nbt_payload(buf, 8)  # root name
    root = _nbt_payload(buf, t)
    return root.get("i", [])


# ---------------------------------------------------------------- reading a Bingo profile

def item_key(it):
    """Map one NBT item to (price tag, count, soulbound?) or None."""
    tag = it.get("tag") or {}
    ea = tag.get("ExtraAttributes") or {}
    iid = ea.get("id")
    if not iid:
        return None
    lore = " ".join((tag.get("display") or {}).get("Lore", []))
    soul = "Soulbound" in lore
    count = int(it.get("Count", 1))
    if iid == "ENCHANTED_BOOK" and len(ea.get("enchantments") or {}) == 1:
        (ench, lvl), = ea["enchantments"].items()
        iid = f"ENCHANTMENT_{ench.upper()}_{lvl}"
    elif iid == "PET" and ea.get("petInfo"):
        pi = json.loads(ea["petInfo"])
        iid = f"PET_{pi.get('type')}|{pi.get('tier')}"
    return iid, count, soul


def read_bingo_profile(username, api_key):
    uuid = get_json(f"https://api.mojang.com/users/profiles/minecraft/{username}")["id"]
    data = get_json("https://api.hypixel.net/v2/skyblock/profiles", params={"uuid": uuid},
                    headers={"API-Key": api_key})
    bingo = next((p for p in data.get("profiles") or [] if p.get("game_mode") == "bingo"), None)
    if not bingo:
        sys.exit(f"{username} has no Bingo profile right now (it is deleted a few days after the event).")
    me = bingo["members"][uuid]
    inv = me.get("inventory") or {}
    if not inv:
        print("Warning: inventory API looks disabled for this player; only sacks/coins can be read.",
              file=sys.stderr)

    holdings, skipped = {}, {}
    blobs = [inv.get(k, {}).get("data") for k in
             ("inv_contents", "ender_chest_contents", "wardrobe_contents", "equipment_contents",
              "inv_armor")]
    blobs += [v.get("data") for v in (inv.get("backpack_contents") or {}).values()]
    blobs += [v.get("data") for v in (inv.get("bag_contents") or {}).values()]
    for b in filter(None, blobs):
        for it in decode_items(b):
            k = item_key(it)
            if not k:
                continue
            iid, n, soul = k
            target = skipped if soul else holdings
            target[iid] = target.get(iid, 0) + n
    for sid, n in (inv.get("sacks_counts") or {}).items():
        if n:
            holdings[sid] = holdings.get(sid, 0) + int(n)
    coins = (me.get("currencies") or {}).get("coin_purse", 0) + (bingo.get("banking") or {}).get("balance", 0)
    return holdings, skipped, coins, read_unlocks(me)


# ---------------------------------------------------------------- what the player has unlocked

# cumulative skill XP for levels 1..60, and HotM tiers 1..10
SKILL_XP = [0, 50, 175, 375, 675, 1175, 1925, 2925, 4425, 6425, 9925, 14925, 22425, 32425, 47425, 67425, 97425, 147425,
            222425, 322425, 522425, 822425, 1222425, 1722425, 2322425, 3022425, 3822425, 4722425, 5722425, 6822425,
            8022425, 9322425, 10722425, 12222425, 13822425, 15522425, 17322425, 19222425, 21222425, 23322425, 25522425,
            27822425, 30222425, 32722425, 35322425, 38072425, 40972425, 44072425, 47472425, 51172425, 55172425,
            59472425, 64072425, 68972425, 74172425, 79672425, 85472425, 91572425, 97972425, 104672425, 111672425]
HOTM_XP = [0, 0, 3000, 12000, 37000, 97000, 197000, 347000, 557000, 847000, 1247000]
SLAYER_NAMES = {"wolf": "Wolf", "spider": "Tarantula", "zombie": "Revenant", "enderman": "Voidgloom",
                "blaze": "Inferno", "vampire": "Riftstalker"}


def level_for(xp, table):
    lvl = 0
    while lvl + 1 < len(table) and xp >= table[lvl + 1]:
        lvl += 1
    return lvl


def read_unlocks(me):
    pd = me.get("player_data") or {}
    skills = {k[6:]: level_for(v, SKILL_XP) for k, v in (pd.get("experience") or {}).items() if k.startswith("SKILL_")}
    slayers = {}
    for boss, d in ((me.get("slayer") or {}).get("slayer_bosses") or {}).items():
        lv = [int(m.group(1)) for k in (d.get("claimed_levels") or {}) if (m := re.match(r"level_(\d+)$", k))]
        slayers[boss] = max(lv, default=0)
    visited = pd.get("visited_modes")
    return {"skills": skills, "slayers": slayers,
            "hotm": level_for((me.get("mining_core") or {}).get("experience") or 0, HOTM_XP),
            "islands": set(visited) if isinstance(visited, list) else None,  # None: the profile doesn't say
            "faction": (me.get("nether_island_player_data") or {}).get("selected_faction") or ""}


def lock_reason(s, u):
    """Why this player can't buy shop item s, or "" if nothing known blocks it (u=None: unknown)."""
    if not u:
        return ""
    why = []
    for r in s.get("req") or []:
        t = r.get("type")
        if t == "SKILL" and u["skills"].get(r["skill"], 0) < r["level"]:
            why.append(f"{r['skill'].title()} {r['level']} (you: {u['skills'].get(r['skill'], 0)})")
        elif t == "SLAYER" and u["slayers"].get(r["slayer_boss_type"], 0) < r["level"]:
            b = r["slayer_boss_type"]
            why.append(f"{SLAYER_NAMES.get(b, b)} Slayer {r['level']} (you: {u['slayers'].get(b, 0)})")
        elif t == "HEART_OF_THE_MOUNTAIN" and u["hotm"] < r["tier"]:
            why.append(f"HotM {r['tier']} (you: {u['hotm']})")
        elif t not in ("SKILL", "SLAYER", "HEART_OF_THE_MOUNTAIN"):
            why.append(f"{t} (can't check)")
    w = s.get("where")
    if u["islands"] is not None and w and w != "hub" and w not in u["islands"]:
        why.append(f"visit {w} first")
    npc = s.get("npc", "")
    if npc.startswith("Mage Emissary") and u["faction"] and u["faction"] != "mages":
        why.append("Mage faction")
    if npc.startswith("Barbarian Emissary") and u["faction"] and u["faction"] != "barbarians":
        why.append("Barbarian faction")
    if "Emissary" in npc and not u["faction"]:
        why.append("pick a Crimson Isle faction")
    return "needs " + ", ".join(why) if why else ""


# ---------------------------------------------------------------- pricing / compression / knapsack

class Market:
    def __init__(self, bz, meta):
        self.bz, self.meta = bz, meta

    def unit(self, iid):
        if iid in self.bz:
            return self.bz[iid]["sellPrice"], "bazaar"
        if iid.startswith("PET_") and "|" in iid:
            t, tier = iid.split("|")
            med, _ = ah_median(f"{t}?Rarity={tier}")
            return med, "ah(pet)"
        return ah_median(iid)[0], "ah"

    def stack(self, iid):
        if iid in self.bz and not iid.startswith(("ENCHANTMENT_", "ESSENCE_")):
            return 64
        return 1

    def soulbound(self, iid):
        return bool((self.meta.get(iid) or {}).get("soulbound"))

    def npc(self, iid):
        """What an NPC pays for one (0 if it can't be sold to NPCs)."""
        return (self.meta.get(iid) or {}).get("npc_sell_price") or 0


COMPRESS_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "data", "compress.json")


def compression_map(neu=None, bz=None):
    """child_id -> [[parent_id, child units per parent]].

    Uses docs/data/compress.json (shared with the website) unless `neu` is given, in which case it is
    rebuilt from the NEU repo: single-ingredient crafts where both items are on the bazaar and the
    ratio is at least 4 (so armour, decompression and vanilla blocks are left out)."""
    if neu is None:
        with open(COMPRESS_JSON) as f:
            return json.load(f)
    up = {}
    for pid, j in neu.items():
        recs = ([j["recipe"]] if j.get("recipe") else []) + \
               [r for r in j.get("recipes", []) if r.get("type") == "crafting"]
        for r in recs:
            ins = {}
            for s in ("A1", "A2", "A3", "B1", "B2", "B3", "C1", "C2", "C3"):
                v = r.get(s)
                if v:
                    i, q = v.split(":")
                    ins[i] = ins.get(i, 0) + float(q)
            if len(ins) != 1:
                continue
            child, q = next(iter(ins.items()))
            ratio = q / float(r.get("count") or 1)
            if bz is not None and (child not in bz or pid not in bz):
                continue
            if ratio >= 4 and not any(p == pid for p, _ in up.get(child, [])):
                up.setdefault(child, []).append([pid, ratio])
    return up


def split(m, iid, qty, base=None, per=1):
    """Stacks of qty iid. base/per: which held item they're made from, and how many of it one unit uses."""
    st, (v, src) = m.stack(iid), m.unit(iid)
    out = []
    while qty > 0:
        c = min(st, qty)
        out.append({"item": iid, "count": c, "unit": round(v), "value": round(v * c), "price": src,
                    "base": base or iid, "per": per})
        qty -= c
    return out


def tier_options(m, item, qty, up, max_depth=5):
    """Every compression path for one item; each option = all stacks you'd hold on that path."""
    options = []

    def walk(cur, q, per, rem, depth):
        stacks = [s for it, n, p in rem for s in split(m, it, n, item, p)] + split(m, cur, q, item, per)
        options.append(sorted(stacks, key=lambda s: -s["value"]))
        if depth >= max_depth:
            return
        for parent, ratio in up.get(cur, []):
            if q >= ratio:
                made = int(q // ratio)
                walk(parent, made, per * ratio, rem + [(cur, int(round(q - made * ratio)), per)], depth + 1)

    walk(item, int(qty), 1, [], 0)
    return options


def best_slots(m, holdings, up, slots=SLOTS, adj=0):
    """Group knapsack over held items. adj > 0: a stack scores its value minus adj x the NPC coins
    its items would have sold for (used when the rest is sold to NPCs to buy shop items)."""
    def score(s):
        return s["value"] - (adj * m.npc(s["base"]) * s["count"] * s["per"] if adj else 0)

    groups = [tier_options(m, i, q, up) for i, q in holdings.items() if q > 0 and not m.soulbound(i)]
    best = [(0, [])] * (slots + 1)  # best[s] = (score, stacks) using at most s slots
    for opts in groups:
        new = list(best)
        for stacks in opts:
            stacks = sorted(stacks, key=lambda s: -score(s))
            run = 0
            for take in range(1, min(slots, len(stacks)) + 1):
                run += score(stacks[take - 1])
                if run <= 0:
                    continue
                for s in range(take, slots + 1):
                    if best[s - take][0] + run > new[s][0]:
                        new[s] = (best[s - take][0] + run, best[s - take][1] + stacks[:take])
        best = new
    return sorted(best[slots][1], key=lambda s: -s["value"])


def leftover(holdings, pick):
    """What is still held on Bingo after carrying the picked stacks."""
    used = {}
    for s in pick:
        if not s.get("buy"):
            used[s["base"]] = used.get(s["base"], 0) + s["count"] * s["per"]
    return {i: n for i, q in holdings.items() if (n := round(q - used.get(i, 0))) > 0}


def npc_value(m, left):
    return sum(m.npc(i) * q for i, q in left.items() if not m.soulbound(i))


def fill_shop(m, shop, budget, k, lam):
    """Fill k slots with NPC items bought for at most `budget` coins. lam = what a coin is worth on main:
    each slot takes the item with the highest count x (value - lam x cost)."""
    out, copies = [], {}
    for _ in range(k):
        best = None
        for s in shop:
            unit, src = m.unit(s["id"])
            st = m.stack(s["id"])
            if not unit or unit <= 0 or (st == 1 and copies.get(s["id"], 0) >= s["maxCopies"]):
                continue
            c = min(st, int(budget // s["cost"]))
            if c <= 0:
                continue
            sc = c * (unit - lam * s["cost"])
            if best is None or sc > best[0]:
                best = (sc, s, c, unit, src)
        if best is None or best[0] <= 0:
            break
        _, s, c, unit, src = best
        out.append({"item": s["id"], "count": c, "unit": round(unit), "value": round(unit * c), "price": src,
                    "base": None, "per": 1, "buy": s})
        budget -= c * s["cost"]
        copies[s["id"]] = copies.get(s["id"], 0) + 1
    return out


def plan(m, holdings, coins, up, shop, sell_rest=True):
    """Up to 10 slots split between held items and NPC items bought with the coins (plus, if sell_rest,
    the coins from selling everything not carried). Tries every split and a range of coin values."""
    def total(a):
        return sum(s["value"] for s in a)

    lams = sorted({l for l in [0, .5, .75, 1, 1.25, 1.5, 2] +
                   [round(m.unit(s["id"])[0] / s["cost"] * 20) / 20 for s in shop] if 0 <= l <= 3})
    cache = {}

    def held(slots, adj):
        if (slots, adj) not in cache:
            h = best_slots(m, holdings, up, slots, adj)
            cache[slots, adj] = (h, npc_value(m, leftover(holdings, h)) if sell_rest else 0)
        return cache[slots, adj]

    best = None
    for k in range(SLOTS + 1 if shop else 1):
        for lam in lams if shop else [0]:
            h, sale = held(SLOTS - k, lam if sell_rest else 0)
            for l2 in {lam, 0}:
                buys = fill_shop(m, shop, coins + sale, k, l2)
                v = total(h) + total(buys)
                if best is None or v > best[0]:
                    best = (v, sorted(h + buys, key=lambda s: -s["value"]), sale)
    _, pick, sale = best
    spent = sum(s["count"] * s["buy"]["cost"] for s in pick if s.get("buy"))
    return {"pick": pick, "sale": sale, "total": coins + sale, "spent": spent}


def load_shop(unlocks=None, min_daily=10, skip=(), prices=None, log=print):
    """docs/data/npc_shop.json filtered to what this player can buy and what sells often enough.
    prices: {item_id: your cost} to change a listed price or add an item that isn't listed."""
    with open(NPC_SHOP_JSON) as f:
        cat = json.load(f)["items"]
    shop, locked = [], 0
    skip = {s.upper() for s in skip}
    for s in cat:
        if s["id"] in skip or (s["src"] == "auction" and s["perDay"] < min_daily):
            continue
        if lock_reason(s, unlocks):
            locked += 1
            continue
        # at most one copy of an auction item per 5 daily sales, so you aren't stuck listing a pile of them
        shop.append({**s, "maxCopies": SLOTS if s["src"] == "bazaar" else max(1, min(SLOTS, int(s["perDay"] // 5)))})
    for iid, cost in (prices or {}).items():
        iid = iid.upper()
        hit = next((s for s in shop if s["id"] == iid), None)
        if hit:
            hit["cost"] = cost
        elif not any(s["id"] == iid for s in cat) and iid not in skip:
            shop.append({"id": iid, "npc": "the NPC you named", "where": "", "cost": cost, "value": 0,
                         "src": "", "perDay": 1, "maxCopies": SLOTS})
    if locked:
        log(f"Skipped {locked} NPC items this profile hasn't unlocked (use --all to include them).")
    return shop


# ---------------------------------------------------------------- CLI

def leaderboard(bz, top=40, min_weekly=2000):
    rows = sorted(((q["sellPrice"] * (1 if k.startswith("ENCHANTMENT_") else 64), k, q)
                   for k, q in bz.items() if q["sellMovingWeek"] >= min_weekly), reverse=True)[:top]
    for v, k, q in rows:
        print(f"{k:40s} {q['sellPrice']:>14,.0f} each = {v/1e6:9.1f}M per slot  ({q['sellMovingWeek']:,.0f}/week)")


NPC_SHOP_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "data", "npc_shop.json")
PET_TIERS = ["COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "MYTHIC"]


def npc_shop_catalog(neu, bz, meta, min_ratio=0.75, min_daily=1, log=print):
    """Every coins-only NPC shop offer whose item is worth at least min_ratio x its cost on main.

    Bazaar items use the live instant-sell price; everything else uses Coflnet's median auction sale
    (snapshot), kept only if it sells at least min_daily times a day so the price is real.
    Soulbound items are dropped, since they can't leave the Bingo profile."""
    offers = {}
    for npc_id, j in neu.items():
        for r in j.get("recipes") or []:
            if r.get("type") != "npc_shop":
                continue
            cost = r.get("cost") or []
            if len(cost) != 1 or not cost[0].startswith("SKYBLOCK_COIN:"):
                continue  # needs tokens, motes, other items, ...
            coins = float(cost[0].split(":")[1])
            if coins <= 0:
                continue  # free one-off rewards, not purchases
            rid, n = (r["result"].rsplit(":", 1) + ["1"])[:2] if ":" in r["result"] else (r["result"], "1")
            try:
                n = int(float(n)) or 1
            except ValueError:
                continue
            if ";" in rid:
                base, _, tier = rid.partition(";")
                disp = re.sub("§.", "", (neu.get(rid) or {}).get("displayname", ""))
                if tier.isdigit() and int(tier) < 6 and "[Lvl" in disp:
                    rid = f"PET_{base}|{PET_TIERS[int(tier)]}"
                elif base.startswith("ATTRIBUTE_SHARD_") and disp.endswith(" Shard"):
                    rid = "SHARD_" + disp[:-6].upper().replace(" ", "_")  # Crocodile Shard -> SHARD_CROCODILE (bazaar id)
                else:
                    continue  # leveled variants (shards, books) are priced per level elsewhere
            each = coins / n
            name = re.sub("§.", "", j.get("displayname") or npc_id)
            if rid not in offers or each < offers[rid]["cost"]:
                offers[rid] = {"id": rid, "npc": name, "where": j.get("island") or "", "cost": each}
    log(f"{len(offers)} coins-only NPC offers")
    out, todo = [], []
    for o in offers.values():
        if meta.get(o["id"], {}).get("soulbound"):
            continue
        if o["id"] in bz:
            v = bz[o["id"]]["sellPrice"]
            if v >= min_ratio * o["cost"] and bz[o["id"]]["sellMovingWeek"] >= 7 * min_daily:
                out.append({**o, "value": round(v, 1), "src": "bazaar", "stack": 64,
                            "perDay": round(bz[o["id"]]["sellMovingWeek"] / 7, 1)})
        else:
            todo.append(o)
    for i, o in enumerate(todo, 1):
        if i % 25 == 0:
            log(f"  auction prices {i}/{len(todo)}")
        tag = o["id"]
        if "|" in tag:
            t, tier = tag.split("|"); tag = f"{t}?Rarity={tier}"
        med, vol = ah_median(tag)
        if med >= min_ratio * o["cost"] and med > 0 and vol >= min_daily:
            out.append({**o, "value": med, "src": "auction", "stack": 1, "perDay": round(vol, 1)})
    for o in out:  # Hypixel's item requirements (skill / slayer / HotM / garden level); the shops gate on them too
        req = meta.get(o["id"], {}).get("requirements")
        if req:
            o["req"] = req
    out.sort(key=lambda x: x["value"] - x["cost"], reverse=True)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("username", nargs="?")
    ap.add_argument("--api-key", default=os.environ.get("HYPIXEL_API_KEY"))
    ap.add_argument("--holdings", help="JSON {item_id: qty} instead of reading a profile")
    ap.add_argument("--coins", type=float, help="override coins (purse+bank)")
    ap.add_argument("--price", action="append", default=[], metavar="ID=COST",
                    help="your price for an NPC item, e.g. TITANIC_EXP_BOTTLE=712500 (Mage rep discount); "
                         "adds the item if it isn't on the list. Repeatable")
    ap.add_argument("--skip", action="append", default=[], metavar="ID",
                    help="don't buy this NPC item (e.g. a shop you can't use). Repeatable")
    ap.add_argument("--min-daily", type=float, default=10,
                    help="skip auction items that sell fewer than this many per day (default 10)")
    ap.add_argument("--all", action="store_true", help="also buy NPC items the profile hasn't unlocked")
    ap.add_argument("--no-shop", action="store_true", help="don't buy anything from NPCs")
    ap.add_argument("--keep-rest", action="store_true",
                    help="don't plan on selling everything not carried to NPCs first")
    ap.add_argument("--json", help="write the result to this file")
    ap.add_argument("--rank", action="store_true")
    ap.add_argument("--rebuild-recipes", action="store_true",
                    help="rebuild docs/data/compress.json from the NEU repo and use it")
    ap.add_argument("--rebuild-npc-shop", action="store_true",
                    help="rebuild docs/data/npc_shop.json: NPC items worth buying on Bingo to carry (takes minutes)")
    a = ap.parse_args()

    bz = load_bazaar()
    if a.rank:
        return leaderboard(bz)
    if a.rebuild_npc_shop:
        cat = npc_shop_catalog(load_neu(), bz, load_item_meta())
        with open(NPC_SHOP_JSON, "w") as f:
            json.dump({"built": time.strftime("%Y-%m-%d"), "items": cat}, f, separators=(",", ":"))
        print(f"Wrote {NPC_SHOP_JSON} ({len(cat)} items).")
        return
    if a.rebuild_recipes:
        up = compression_map(load_neu(), bz)
        with open(COMPRESS_JSON, "w") as f:
            json.dump(up, f, separators=(",", ":"), sort_keys=True)
        print(f"Wrote {COMPRESS_JSON} ({len(up)} items).")
        if not (a.username or a.holdings):
            return
    prices = {}
    for p in a.price:
        iid, _, cost = p.partition("=")
        try:
            prices[iid.strip()] = float(cost)
        except ValueError:
            ap.error(f"--price wants ID=COST, got {p!r}")

    skipped, unlocks = {}, None
    if a.username:
        if not a.api_key:
            sys.exit("Set HYPIXEL_API_KEY or pass --api-key to read a profile.")
        holdings, skipped, coins, unlocks = read_bingo_profile(a.username, a.api_key)
    elif a.holdings:
        holdings, coins = json.load(open(a.holdings)), 0
    else:
        ap.error("give a username, --holdings, or --rank")
    if a.coins is not None:
        coins = a.coins

    m = Market(bz, load_item_meta())
    up = compression_map(load_neu(), bz) if a.rebuild_recipes else compression_map()
    shop = [] if a.no_shop else load_shop(None if a.all else unlocks, a.min_daily, a.skip, prices)
    if shop and unlocks is None and not a.all:
        print("No profile read, so NPC unlocks aren't checked: --skip anything you can't buy.")
    for s in shop:  # auction prices from the catalog snapshot, so Coflnet isn't asked again for each one
        if s["src"] == "auction":
            t, _, tier = s["id"].partition("|")
            _cofl.setdefault(f"{t}?Rarity={tier}" if tier else t, (s["value"], s["perDay"]))
    res = plan(m, holdings, coins, up, shop, not a.keep_rest)
    pick = res["pick"]
    total = sum(s["value"] for s in pick)
    who = a.username or "holdings"
    print(f"{who}: best {SLOTS} slots to carry, worth ~{total/1e6:,.1f}M on main")
    if res["sale"]:
        print(f"Coins on Bingo {coins/1e6:,.2f}M + {res['sale']/1e6:,.2f}M from selling everything left behind "
              f"to NPCs = {res['total']/1e6:,.2f}M; {res['spent']/1e6:,.2f}M of it spent at NPCs.")
    else:
        print(f"Coins on Bingo {coins/1e6:,.2f}M; {res['spent']/1e6:,.2f}M of it spent at NPCs.")
    for i, s in enumerate(pick, 1):
        b = s.get("buy")
        how = (f"buy from {b['npc'].replace(' (NPC)', '')}" + (f" ({b['where']})" if b.get("where") else "") +
               f" for {b['cost']:,.0f} each, sells on {s['price']}") if b else s["price"]
        print(f"{i:2d}. {s['count']:>3d} x {s['item']:38s} @ {s['unit']:>12,} = {s['value']/1e6:8.2f}M  [{how}]")
    if skipped:
        print(f"Skipped {len(skipped)} soulbound item types.")
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"player": who, "coins": coins, "npc_sale": res["sale"], "spent": res["spent"],
                       "total": total, "slots": pick, "soulbound_skipped": skipped}, f, indent=2)


if __name__ == "__main__":
    main()
