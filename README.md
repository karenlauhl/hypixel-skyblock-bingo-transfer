# hypixel-skyblock-bingo-transfer

For any player, this works out which **10 slots** to carry from their Hypixel SkyBlock **Bingo profile** to their main profile so they get the most coins out of it.

## Website (`docs/`)

This is a static page, so it needs no server. A visitor enters a username and their own Hypixel API key, and the page reads that player's Bingo profile straight from the browser.

**Publish on GitHub Pages:** go to Settings → Pages, then under "Build and deployment" pick *Deploy from a branch*, choose `main` and the `/docs` folder. The site goes live at `https://<user>.github.io/hypixel-skyblock-bingo-transfer/`.
Note that GitHub Pages on a **private** repo needs a paid GitHub plan. On a free plan, make the repo public or use Cloudflare Pages.

**Cloudflare Pages later:** create a Pages project from this repo with no build command and `docs` as the output directory.

**Test locally:** run `python -m http.server -d docs 8000` and open http://localhost:8000.

**About API keys:** Hypixel personal keys are meant for the key owner's own use, and development keys expire. If the page is shared publicly, the cleaner setup is a small Cloudflare Worker that holds an *application* key and proxies `/v2/skyblock/profiles`. Then visitors don't need a key at all. To switch, change `HYPIXEL` in `docs/app.js`.

## Command line

```
pip install -r requirements.txt
export HYPIXEL_API_KEY=...            # https://developer.hypixel.net
python bingo_transfer.py <username>   # reads that player's current Bingo profile
```

Illustrative output (made-up holdings):
```
someplayer: best 10 slots to carry, worth ~48.3M on main (coins on Bingo: 15.2M)
 1.  21 x TITANIC_EXP_BOTTLE   @ 584,889 = 12.28M  [bazaar]
 2.   1 x SCYTHE_BLADE         @ 7,000,000 = 7.00M [ah]
 3.  20 x ENCHANTED_DIAMOND_BLOCK @ 202,187 = 4.04M [bazaar]
 ...
```

Other modes:
- `--holdings file.json --coins N` runs offline from a hand-written `{item_id: qty}` file.
- `--rank` prints the value-per-slot leaderboard from live bazaar prices.
- `--sink-cost N` sets your Titanic Exp Bottle price after your Mage reputation discount (`0` turns the coin sink off).
- `--json out.json` saves the result.
- `--rebuild-recipes` regenerates `docs/data/compress.json` from the NEU repo. The website uses the same file.

## Rules modelled (Hypixel wiki, Dec 2026)
- When Bingo ends, the Bingo NPC sends **up to 10 slots** to a Classic or Ironman profile, and you claim them from Jerry. Anything that isn't Soulbound can go, and a stack counts as one slot (64, 16 or 1). The NPC stays for 3 days after the event. ([wiki](https://hypixelskyblock.minecraft.wiki/w/Bingo))
- **Coins don't transfer.**
- **NPC shops sell at most 640 of the same stackable item per NPC per day.** Unstackable items have no limit. ([wiki](https://hypixelskyblock.minecraft.wiki/w/Shop))

## How the pick works
1. It reads the player's Bingo profile from the Hypixel API: inventory, ender chest, backpacks, wardrobe, equipment, bags, sacks, purse and bank. It drops Soulbound items, using both the item lore and Hypixel's item flags.
2. It prices each item as it would sell on a main profile. That's the bazaar instant-sell price, or else **Coflnet's median auction sale price**. It doesn't use lowest BIN, because thin listings inflate it.
3. For every item, it considers each compression tier from the [NEU repo](https://github.com/NotEnoughUpdates/NotEnoughUpdates-REPO) recipes. Compressing saves slots but can lose value. For example, raw Mutton is currently worth more than Enchanted Mutton.
4. Leftover coins become **Titanic Experience Bottles**. The Mage Emissary on the Crimson Isle sells them to the Mage faction for 750k minus up to 20% with reputation. They sell for about 585k on the bazaar and fit 64 to a slot, so every Bingo coin is worth about 0.82 to 0.97 coins on main.
   On the website, coins go further: `docs/data/npc_shop.json` lists every coins-only NPC item (from the NEU repo) that is worth at least 0.75× its cost on main, and the planner picks the best mix of them to buy.
   Untick the ones you haven't unlocked. With "sell everything I don't carry", every item you don't carry is sold to an NPC on Bingo (at its `npc_sell_price`) and those coins are spent too.
   Rebuild the list with `python bingo_transfer.py --rebuild-npc-shop`. That takes a few minutes, because Coflnet is rate-limited. The command line still uses Titanic bottles only.
5. A group knapsack picks the tiers and stacks so the 10 slots hold the most value.

## What tends to be worth carrying (prices from 10 Dec 2026)
| Item | Route on Bingo | Unit value | Full slot |
|------|----------------|-----------:|----------:|
| Titanic Experience Bottle | Leftover coins at the Mage Emissary, or Superpairs | 585k | 37.4M |
| Summoning Eye | Zealots or Voidgloom | 1.30M | 83M |
| Digested Mosquito | Tarantula T4 | 7.5M | 7.5M |
| Scythe Blade | Revenant T4 | 7.0M | 7.0M |
| Flawless gemstones | Crystal Hollows rough gems, compressed | 2.1–3.1M | 128–197M |
| Overflux Capacitor / Superior Dragon Chestplate | Sven T4 / dragon fight | 2.9M / 2.6M | same |
| Enchanted Wet Sponge | Fishing sponge, compressed | 487k | 31M |
| Enchanted Diamond Block | Diamonds, compressed | 202k | 12.9M |
| Hydra Heart / Tarantula Silk / Chili Pepper | Fishing / slayer / Crimson Isle | 300k / 213k / 164k | 19M / 13.6M / 10.5M |

**NPC items that turn Bingo coins into more coins on main**, as of 10 Dec 2026 (full list in `docs/data/npc_shop.json`):
| Item | NPC (island) | Cost | Worth on main | Return |
|------|--------------|-----:|--------------:|-------:|
| Gecko Shard | Kiara (Galatea) | 600k | 762k (bazaar, ~1,200/day) | 1.27× |
| Wolverine Shard | Sanger (`foraging_3` in NEU) | 750k | 905k (bazaar, ~500/day) | 1.21× |
| Abiphone Flip+ Clockwork | Udel (Crimson Isle) | 100M | 129M (auction, ~1/day) | 1.29× |
| Abiphone XI / XII | Udel (Crimson Isle) | 0.5–1M | 2.0–2.3M (auction) | 2–4× |
| Titanic Experience Bottle | Mage Emissary (Crimson Isle) | 712.5k | 585k (bazaar) | 0.82× |

There are also many cheap gear and misc items that sell for 50–950k on the auction house: Bartender mixins, Zog pet items, Rosetta and Celeste armour, travel scrolls. They're only worth it when you have spare slots.
Auction medians can include upgraded copies, so treat the cheap gear prices as optimistic.

Long shots worth carrying if they drop: Judgement Core (about 99M), Warden Heart (about 44M).

Snapshots from 10 Dec 2026 are in `data/`:
- `bazaar_value_per_slot.csv`: the top 400 bazaar items by full-slot value, with NPC cost.
- `npc_unstackables_vs_ah.csv`: unstackable NPC items next to their median auction sale price.

## Caveats
- The profile API needs the player to have their inventory API turned on. If it's off, only sacks and coins can be read.
- Pet prices use Coflnet's median for that pet type and rarity. Treat them as approximate.
- Reforges, recombs and enchantments on gear aren't valued. Gear is priced at the base item's median.
- Single-enchant books map to their bazaar `ENCHANTMENT_*` price. Books with several enchants are priced as plain books.

## Tests
`python -m pytest tests` runs the model and NBT tests. `node tests/web.test.mjs` runs the website logic headless, with the APIs mocked.
