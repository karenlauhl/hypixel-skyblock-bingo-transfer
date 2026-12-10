# hypixel-skyblock-bingo-transfer

For any player, this works out which **10 slots** to carry from their Hypixel SkyBlock **Bingo profile** to their main profile so they get the most coins out of it.

## Website (`docs/`)

This is a static page, so it needs no server. A visitor enters a username and their own Hypixel API key, and the page reads that player's Bingo profile straight from the browser.

**Publish on GitHub Pages:** go to Settings → Pages, then under "Build and deployment" pick *Deploy from a branch*, choose `main` and the `/docs` folder. The site goes live at `https://<user>.github.io/hypixel-skyblock-bingo-transfer/`.
Note that GitHub Pages on a **private** repo needs a paid GitHub plan. On a free plan, make the repo public or use Cloudflare Pages.

**Cloudflare Pages later:** create a Pages project from this repo with no build command and `docs` as the output directory.

**Test locally:** on Windows, double-click `start.bat`, which serves `docs/` on port 8000 and opens the browser (`start.bat 8080` uses a different port). Anywhere else, run `python -m http.server -d docs 8000` and open http://localhost:8000.

If the API shows the wrong coin amount (for example, the banking API is off), type your purse plus bank into "Coins on Bingo": `15m`, `1.5b` and `15,000,000` all work.
The page remembers the username, coins and shop settings in the browser. It keeps the API key only if "Remember" is ticked.

**Getting a Hypixel API key:**
1. Go to https://developer.hypixel.net and click **Login**. It uses your **hypixel.net forums account**.
   No account yet? Register at https://hypixel.net. Your Minecraft account has to be linked to it: join `mc.hypixel.net`, then follow the link steps on the forum's account page.
2. Open the **Dashboard**. Under "Development Key", click to create or regenerate a key.
3. Copy the key (it looks like `xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`) into "Your Hypixel API key" on the page. Tick "Remember" to keep it in this browser.
4. Development keys **expire after a few days**. When the page says the key is invalid, regenerate it on the dashboard and paste the new one.
   For a key that doesn't expire, apply for a **Personal API Key** on the same dashboard. That needs a short description of your project.
5. Also turn on your **SkyBlock API settings** on the Bingo profile: in game, open the SkyBlock Menu → Settings → API Settings, and enable Inventory, Collections, Skills and the rest. Otherwise the page can only see sacks and coins.

**About API keys:** Hypixel personal keys are meant for the key owner's own use, and development keys expire. If the page is shared publicly, the cleaner setup is a small Cloudflare Worker that holds an *application* key and proxies `/v2/skyblock/profiles`. Then visitors don't need a key at all. To switch, change `HYPIXEL` in `docs/app.js`.

## Command line

```
pip install -r requirements.txt
export HYPIXEL_API_KEY=...            # https://developer.hypixel.net
python bingo_transfer.py <username>   # reads that player's current Bingo profile
```

The command line plans the same way as the website: it buys from the whole NPC list, checks unlocks against the profile, and sells everything not carried to NPCs first.

Example output (live prices from 10 Dec 2026, made-up holdings):
```
holdings: best 10 slots to carry, worth ~37.0M on main
Coins on Bingo 15.00M + 4.19M from selling everything left behind to NPCs = 19.19M; 19.19M of it spent at NPCs.
 1.  31 x SHARD_GECKO      @   800,000 = 24.80M  [buy from Kiara (foraging_2) for 600,000 each, sells on bazaar]
 2.   6 x SUMMONING_EYE    @ 1,275,290 =  7.65M  [bazaar]
 3.   1 x WOLF_FUR_MIXIN   @   950,000 =  0.95M  [buy from Bartender (hub) for 150,000 each, sells on ah]
 ...
```

Other options:
- `--holdings file.json --coins N` runs offline from a hand-written `{item_id: qty}` file. No profile is read, so unlocks aren't checked: use `--skip` for anything you can't buy.
- `--price ID=COST` sets your own price for an NPC item, e.g. `--price TITANIC_EXP_BOTTLE=712500` after the Mage reputation discount. An item that isn't on the list gets added. Repeatable.
- `--skip ID` never buys that item. Repeatable.
- `--min-daily N` skips auction items that sell fewer than N a day (default 10).
- `--all` also buys items the profile hasn't unlocked. `--no-shop` buys nothing. `--keep-rest` doesn't plan on selling the leftovers to NPCs.
- `--rank` prints the value-per-slot leaderboard from live bazaar prices.
- `--json out.json` saves the result.
- `--rebuild-recipes` regenerates `docs/data/compress.json` from the NEU repo. The website uses the same file.
- `--rebuild-npc-shop` regenerates `docs/data/npc_shop.json`, the website's list of NPC items worth buying, using live bazaar prices and Coflnet medians. It takes a few minutes.

## Rules modelled (Hypixel wiki, Dec 2026)
- When Bingo ends, the Bingo NPC sends **up to 10 slots** to a Classic or Ironman profile, and you claim them from Jerry. Anything that isn't Soulbound can go, and a stack counts as one slot (64, 16 or 1). The NPC stays for 3 days after the event. ([wiki](https://hypixelskyblock.minecraft.wiki/w/Bingo))
- **Coins don't transfer.**
- **NPC shops sell at most 640 of the same stackable item per NPC per day.** Unstackable items have no limit. ([wiki](https://hypixelskyblock.minecraft.wiki/w/Shop))

## How the pick works
1. It reads the player's Bingo profile from the Hypixel API: inventory, ender chest, backpacks, wardrobe, equipment, bags, sacks, purse and bank. It drops Soulbound items, using both the item lore and Hypixel's item flags.
2. It prices each item as it would sell on a main profile. That's the bazaar instant-sell price, or else **Coflnet's median auction sale price**. It doesn't use lowest BIN, because thin listings inflate it.
3. For every item, it considers each compression tier from the [NEU repo](https://github.com/NotEnoughUpdates/NotEnoughUpdates-REPO) recipes. Compressing saves slots but can lose value. For example, raw Mutton is currently worth more than Enchanted Mutton.
4. Coins don't transfer, so they're spent at NPCs. `docs/data/npc_shop.json` lists every coins-only NPC item (from the NEU repo) that is worth at least 0.75× its cost on main: attribute shards, Titanic Experience Bottles, Abiphones, mixins and more. The planner tries every split of the 10 slots between items you hold and items you buy, and picks the best mix.
   With "sell everything I don't carry", every item you don't carry is sold to an NPC on Bingo (at its `npc_sell_price`) and those coins are spent too.
   - **Unlocks:** by default the planner only buys what the Bingo profile shows is unlocked. It checks skill levels, slayer levels, Heart of the Mountain, the Crimson Isle faction and the islands visited (`player_data.visited_modes`, if the profile has it), against Hypixel's item requirements. Locked items show why, e.g. "needs Wolf Slayer 8 (you: 3)". Quest and reputation gates aren't in the API, so untick anything else you can't buy.
   - **Thin markets:** auction items selling fewer than 10 a day are skipped by default, and the number can be changed. The planner buys at most one copy per 5 daily sales, because a few odd sales can inflate a median, and many players sell the same NPC items when Bingo ends.
   Rebuild the list with `python bingo_transfer.py --rebuild-npc-shop`. That takes a few minutes, because Coflnet is rate-limited.
5. A group knapsack picks the tiers and stacks so the 10 slots hold the most value.

## What tends to be worth carrying (prices from 10 Dec 2026)
| Item | Route on Bingo | Unit value | Full slot |
|------|----------------|-----------:|----------:|
| Titanic Experience Bottle | Superpairs, or bought with coins (see the NPC table below) | 585k | 37.4M |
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
| Abiphone Flip+ Clockwork | Udel (Crimson Isle) | 100M | 129M (auction, ~1/day: skipped by default as too thin) | 1.29× |
| Abiphone XI / XII | Udel (Crimson Isle) | 0.5–1M | 2.0–2.3M (auction) | 2–4× |
| Titanic Experience Bottle | Mage Emissary (Crimson Isle) | 712.5k | 585k (bazaar) | 0.82× |

There are also many cheap gear and misc items that sell for 50–950k on the auction house: Bartender mixins (these need Slayer 8), Zog pet items, Rosetta and Celeste armour, travel scrolls. They're only worth it when you have spare slots.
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
- NPC shop auction prices are a snapshot from when `npc_shop.json` was built. Bazaar prices are live.
- Garden level isn't in the profile API, so items that need it count as locked.

## Tests
`python -m pytest tests` runs the model and NBT tests. `node tests/web.test.mjs` runs the website logic headless, with the APIs mocked.

## License
The code is under the [MIT License](LICENSE). Item data and prices come from the Hypixel API, the [NEU repo](https://github.com/NotEnoughUpdates/NotEnoughUpdates-REPO) and [Coflnet](https://sky.coflnet.com), and stay under their own terms. Not affiliated with Hypixel or Mojang.
