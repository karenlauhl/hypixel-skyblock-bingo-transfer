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
  4. Leftover coins become a "coin sink" item (default: Titanic Experience Bottle from the
     Mage Emissary, 64 per slot).
  5. A group knapsack chooses tiers and stacks so the 10 slots hold the most value.

Only needs `requests`.
"""
import argparse, base64, gzip, io, json, os, re, struct, sys, time, zipfile

import requests

UA = {"User-Agent": "bingo-transfer-model/1.1"}
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache")
SLOTS = 10

# Leftover-coin sink. Titanic Experience Bottle: Mage Emissary (Crimson Isle, Mage faction),
# 750k base, up to 20% off with Mage reputation. Set cost to 0 to disable.
COIN_SINK = {"id": "TITANIC_EXP_BOTTLE", "cost": 712_500}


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
    return holdings, skipped, coins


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


def split(m, iid, qty):
    st, (v, src) = m.stack(iid), m.unit(iid)
    out = []
    while qty > 0:
        c = min(st, qty)
        out.append({"item": iid, "count": c, "unit": round(v), "value": round(v * c), "price": src})
        qty -= c
    return out


def tier_options(m, item, qty, up, max_depth=5):
    """Every compression path for one item; each option = all stacks you'd hold on that path."""
    options = []

    def walk(cur, q, rem, depth):
        stacks = [s for it, n in rem for s in split(m, it, n)] + split(m, cur, q)
        options.append(sorted(stacks, key=lambda s: -s["value"]))
        if depth >= max_depth:
            return
        for parent, ratio in up.get(cur, []):
            if q >= ratio:
                made = int(q // ratio)
                walk(parent, made, rem + [(cur, int(round(q - made * ratio)))], depth + 1)

    walk(item, int(qty), [], 0)
    return options


def best_slots(m, holdings, coins, up, slots=SLOTS):
    groups = [tier_options(m, i, q, up) for i, q in holdings.items() if q > 0 and not m.soulbound(i)]
    if COIN_SINK["cost"] and coins >= COIN_SINK["cost"]:
        groups.append([split(m, COIN_SINK["id"], int(coins // COIN_SINK["cost"]))])
    best = [(0, [])] * (slots + 1)  # best[s] = (value, stacks) using at most s slots
    for opts in groups:
        new = list(best)
        for stacks in opts:
            run = 0
            for take in range(1, min(slots, len(stacks)) + 1):
                run += stacks[take - 1]["value"]
                for s in range(take, slots + 1):
                    if best[s - take][0] + run > new[s][0]:
                        new[s] = (best[s - take][0] + run, best[s - take][1] + stacks[:take])
        best = new
    return sorted(best[slots][1], key=lambda s: -s["value"])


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
    ap.add_argument("--sink-cost", type=float, help="your Titanic Exp Bottle price (rep discount), 0 = off")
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
    if a.sink_cost is not None:
        COIN_SINK["cost"] = a.sink_cost

    skipped = {}
    if a.username:
        if not a.api_key:
            sys.exit("Set HYPIXEL_API_KEY or pass --api-key to read a profile.")
        holdings, skipped, coins = read_bingo_profile(a.username, a.api_key)
    elif a.holdings:
        holdings, coins = json.load(open(a.holdings)), 0
    else:
        ap.error("give a username, --holdings, or --rank")
    if a.coins is not None:
        coins = a.coins

    m = Market(bz, load_item_meta())
    up = compression_map(load_neu(), bz) if a.rebuild_recipes else compression_map()
    pick = best_slots(m, holdings, coins, up)
    total = sum(s["value"] for s in pick)
    who = a.username or "holdings"
    print(f"{who}: best {SLOTS} slots to carry, worth ~{total/1e6:,.1f}M on main "
          f"(coins on Bingo: {coins/1e6:,.1f}M)")
    for i, s in enumerate(pick, 1):
        print(f"{i:2d}. {s['count']:>3d} x {s['item']:38s} @ {s['unit']:>12,} = {s['value']/1e6:8.2f}M  [{s['price']}]")
    if skipped:
        print(f"Skipped {len(skipped)} soulbound item types.")
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"player": who, "coins": coins, "total": total, "slots": pick,
                       "soulbound_skipped": skipped}, f, indent=2)


if __name__ == "__main__":
    main()
