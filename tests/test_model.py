import base64, gzip, struct, sys, types, os
sys.modules.setdefault("requests", types.SimpleNamespace())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bingo_transfer as b


def _s(x):
    e = x.encode(); return struct.pack(">H", len(e)) + e

def _item(iid, count, lore=()):
    lore_list = b"\x08" + struct.pack(">i", len(lore)) + b"".join(_s(l) for l in lore)
    display = b"\x09" + _s("Lore") + lore_list + b"\x00"
    ea = b"\x08" + _s("id") + _s(iid) + b"\x00"
    tag = b"\x0a" + _s("ExtraAttributes") + ea + b"\x0a" + _s("display") + display + b"\x00"
    return b"\x01" + _s("Count") + bytes([count]) + b"\x0a" + _s("tag") + tag + b"\x00"

def _blob(items):
    lst = b"\x09" + _s("i") + b"\x0a" + struct.pack(">i", len(items)) + b"".join(items)
    return base64.b64encode(gzip.compress(b"\x0a" + _s("") + lst + b"\x00")).decode()


def test_nbt_decode_and_soulbound():
    blob = _blob([_item("SUMMONING_EYE", 3), _item("BINGO_TALISMAN", 1, ["§8* Co-op Soulbound *"])])
    keys = [b.item_key(i) for i in b.decode_items(blob)]
    assert keys == [("SUMMONING_EYE", 3, False), ("BINGO_TALISMAN", 1, True)]


class FakeMarket(b.Market):
    def __init__(self, prices, bazaar, npc=None):
        self.p, self.bzset, self.npcp = prices, bazaar, npc or {}
    def unit(self, i): return self.p[i], "test"
    def stack(self, i): return 64 if i in self.bzset else 1
    def soulbound(self, i): return False
    def npc(self, i): return self.npcp.get(i, 0)


def _shop(iid, cost, **kw):
    return {"id": iid, "npc": "Test NPC", "where": "hub", "cost": cost, "value": 0, "src": "bazaar",
            "perDay": 1000, "maxCopies": 10, **kw}


def test_knapsack_compresses_only_when_slots_are_tight():
    prices = {"ENCHANTED_DIAMOND": 1300, "ENCHANTED_DIAMOND_BLOCK": 202_187, "SCYTHE_BLADE": 7_000_000,
              "TITANIC_EXP_BOTTLE": 584_889}
    m = FakeMarket(prices, {"ENCHANTED_DIAMOND", "ENCHANTED_DIAMOND_BLOCK", "TITANIC_EXP_BOTTLE"})
    up = {"ENCHANTED_DIAMOND": [("ENCHANTED_DIAMOND_BLOCK", 160)]}
    res = b.plan(m, {"ENCHANTED_DIAMOND": 3200, "SCYTHE_BLADE": 1}, 15e6, up, [_shop("TITANIC_EXP_BOTTLE", 712_500)])
    pick = res["pick"]
    assert len(pick) <= 10
    items = {s["item"] for s in pick}
    assert "SCYTHE_BLADE" in items and "TITANIC_EXP_BOTTLE" in items
    # 3200 enchanted diamonds = 50 stacks raw; must be compressed to 20 blocks in one slot
    blocks = [s for s in pick if s["item"] == "ENCHANTED_DIAMOND_BLOCK"]
    assert blocks and blocks[0]["count"] == 20
    assert sum(s["value"] for s in pick) == 7_000_000 + 21 * 584_889 + 20 * 202_187


def test_buys_best_shop_item_and_sells_the_rest():
    # a shard returning 1.27x beats Titanic bottles; 30k mutton is sold to NPCs (9M) rather than carried
    prices = {"SHARD_GECKO": 761_751, "TITANIC_EXP_BOTTLE": 584_889, "MUTTON": 2}
    m = FakeMarket(prices, set(prices), npc={"MUTTON": 300})
    shop = [_shop("TITANIC_EXP_BOTTLE", 750_000), _shop("SHARD_GECKO", 600_000)]
    res = b.plan(m, {"MUTTON": 30_000}, 15e6, {}, shop)
    assert res["sale"] == 9_000_000
    assert {s["item"] for s in res["pick"]} == {"SHARD_GECKO"}
    assert sum(s["count"] for s in res["pick"]) == 40   # 24M / 600k


def test_unlock_checks():
    u = b.read_unlocks({"player_data": {"experience": {"SKILL_COMBAT": 30_000}, "visited_modes": ["hub", "crimson_isle"]},
                        "slayer": {"slayer_bosses": {"wolf": {"claimed_levels": {"level_1": True, "level_3": True}}}},
                        "nether_island_player_data": {"selected_faction": "mages"}})
    assert u["skills"]["COMBAT"] == 12 and u["slayers"]["wolf"] == 3
    mixin = _shop("WOLF_FUR_MIXIN", 150_000, req=[{"type": "SLAYER", "slayer_boss_type": "wolf", "level": 8}])
    assert b.lock_reason(mixin, u) == "needs Wolf Slayer 8 (you: 3)"
    assert b.lock_reason(_shop("X", 1, where="foraging_2"), u) == "needs visit foraging_2 first"
    assert b.lock_reason(_shop("X", 1, npc="Barbarian Emissary (NPC)", where="crimson_isle"), u) == "needs Barbarian faction"
    assert b.lock_reason(_shop("TITANIC_EXP_BOTTLE", 1, npc="Mage Emissary (NPC)", where="crimson_isle"), u) == ""
    assert b.lock_reason(mixin, None) == ""
