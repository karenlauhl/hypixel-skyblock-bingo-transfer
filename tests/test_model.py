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
    def __init__(self, prices, bazaar):
        self.p, self.bzset = prices, bazaar
    def unit(self, i): return self.p[i], "test"
    def stack(self, i): return 64 if i in self.bzset else 1
    def soulbound(self, i): return False


def test_knapsack_compresses_only_when_slots_are_tight():
    prices = {"ENCHANTED_DIAMOND": 1300, "ENCHANTED_DIAMOND_BLOCK": 202_187, "SCYTHE_BLADE": 7_000_000,
              "TITANIC_EXP_BOTTLE": 584_889}
    m = FakeMarket(prices, {"ENCHANTED_DIAMOND", "ENCHANTED_DIAMOND_BLOCK", "TITANIC_EXP_BOTTLE"})
    up = {"ENCHANTED_DIAMOND": [("ENCHANTED_DIAMOND_BLOCK", 160)]}
    pick = b.best_slots(m, {"ENCHANTED_DIAMOND": 3200, "SCYTHE_BLADE": 1}, 15e6, up)
    assert len(pick) <= 10
    items = {s["item"] for s in pick}
    assert "SCYTHE_BLADE" in items and "TITANIC_EXP_BOTTLE" in items
    # 3200 enchanted diamonds = 50 stacks raw; must be compressed to 20 blocks in one slot
    blocks = [s for s in pick if s["item"] == "ENCHANTED_DIAMOND_BLOCK"]
    assert blocks and blocks[0]["count"] == 20
    assert sum(s["value"] for s in pick) == 7_000_000 + 21 * 584_889 + 20 * 202_187
