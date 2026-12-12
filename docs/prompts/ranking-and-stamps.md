# Implementation Prompt: Game Ranking Shields and Wax Stamps

Paste the prompt below into Claude (or point Claude directly at `docs/prompts/ranking-and-stamps.md`) to implement the Hammered Coin rank system (`I` through `V`) and mutually exclusive melted Wax Seal stamps across Liner Notes.

---

Implement a 5-tier game ranking system and mutually exclusive archival wax-stamp markers across Liner Notes, using the finalized assets already saved in this repository.

## 1. Visual Design and Saved Assets

Every game cover can carry up to two bottom corner badges (keeping top-left system pills `.pill` and top-right owned/device status dots `.st` untouched):

- **Bottom-right corner: Rank Crest (`I` through `V`, Hammered Coin style)**
  - `linernotes/web/static/badges/rank-1.png` (`I` - Footnote, wrought iron)
  - `linernotes/web/static/badges/rank-2.png` (`II` - Solid, aged bronze)
  - `linernotes/web/static/badges/rank-3.png` (`III` - Notable, antique pewter shield)
  - `linernotes/web/static/badges/rank-4.png` (`IV` - Essential, struck gold winged shield)
  - `linernotes/web/static/badges/rank-5.png` (`V` - Canon, pale electrum and ivory crowned shield)
- **Bottom-left corner: Mutually Exclusive Wax Seal Stamp (at most one per game)**
  - `linernotes/web/static/badges/stamp-cult.png` (purple melted wax): Cult Classic (modest mainstream fame, deep article / devoted following)
  - `linernotes/web/static/badges/stamp-port.png` (red melted wax): Conversion from an earlier platform
  - `linernotes/web/static/badges/stamp-import.png` (blue melted wax): Region-exclusive / non-localized release
  - `linernotes/web/static/badges/stamp-remake.png` (teal melted wax): Ground-up rebuild or major remaster of an earlier title
  - `linernotes/web/static/badges/stamp-infamous.png` (charcoal and ochre cracked wax): High-notoriety flop or historical disaster despite a low tier
- **Source sheets (for reference or re-extraction)**:
  - `docs/assets/ranking/ranks-hammered-coin.png`
  - `docs/assets/ranking/wax-stamps-specimen.png`

Rules for showing badges:
- **Regular original releases get NO bottom-left stamp.** Leaving normal games unstamped keeps shelves calm so stamps carry clear meaning.
- **Unmatched games (`matches.qid IS NULL`) get neither a rank crest nor a stamp.** Do not default unmatched ROMs to Tier `I`.

## 2. Sizing, Overlap, and CSS Integration

Target the exact corner-overlap look validated in the mocks while adapting cleanly to Liner Notes' responsive card widths:

- **Full-size desktop grid cards (`>= 200px` wide)**: `76px x 76px` icons overlapping the bottom corners by `10px` (`bottom: -10px; right: -10px;` for rank, `bottom: -10px; left: -10px;` for stamp).
- **Narrower shelves and `.shelf-row` (`158px` cards in `linernotes/web/static/app.css:162`)**: A fixed `76px` on both sides of a `158px` sleeve leaves almost no gap (`158 - 66 - 66 = 26px`). Use a responsive size inside `.card .box` (which already sets `container-type: size` at `linernotes/web/static/app.css:187`), such as `width: min(76px, 38cqw); height: min(76px, 38cqw);` with proportional offset `calc(min(76px, 38cqw) * -0.13)`. That gives true `76px` overlap at `200px+` card width and keeps ~`38px` of clean art visible between the left and right badges on `158px` shelf cards (and scale grid cards up slightly if desired).
- **Drop shadow for contrast over bright art**:
  `filter: drop-shadow(0 6px 10px rgba(0, 0, 0, .92)) drop-shadow(0 2px 3px rgba(0, 0, 0, .95));`
- **Important CSS details in `linernotes/web/static/app.css`**:
  1. `.card .box` (`app.css:185-187`) currently sets `overflow: hidden` so `.hov` stays rounded to `var(--sleeve)`. Change `.card .box` to `overflow: visible` so bottom-corner badges can break past the sleeve edge, and move `border-radius: var(--sleeve); overflow: hidden;` onto `.card .hov` instead.
  2. Add clean vertical breathing room below `.card .art` (for example `margin-bottom: 10px;` on `.card > a .art` or `gap: 14px` on `.card > a` at `app.css:167`) so `-10px` bottom overlaps never collide with `.card .t` titles.
  3. Add small horizontal/bottom padding on `.shelf-row` (`app.css:162`, e.g. `padding: 0 8px 16px; margin: 0 -8px;`) so `overflow-x: auto` does not clip the `-10px` edge overlap on the first and last card.
  4. Fade corner badges out alongside `.pill` on hover/focus (`@media (hover: hover)` around `app.css:218-221`: `.card:hover .corner-badge, .card:focus-within .corner-badge { opacity: 0; }`) so hover descriptions and Send/Request buttons stay completely unobstructed.

## 3. Server Static Route Fix (`linernotes/web/server.py`)

- `linernotes/web/server.py:287` currently allows only `(fonts/)?` under `/static/`:
  `if not re.fullmatch(r"(fonts/)?[a-z0-9][a-z0-9._-]*\.(html|css|js|svg|png|woff2|ico|webmanifest)", name):`
- Update that allowlist to `((fonts|badges)/)?` so `/static/badges/rank-*.png` and `/static/badges/stamp-*.png` serve cleanly instead of returning 404.

## 4. Ranking and Mutually Exclusive Stamp Logic (`linernotes/ranking.py`)

Implement ranking and stamp classification in a dedicated pure-Python module (`linernotes/ranking.py`, stdlib only) using **zero extra network requests** (compute strictly from data already stored in SQLite).

### A. Per-system Rank (`1` to `5`)

Never rank using raw global sitelink counts (`docs/research/fetch-priority-and-pacing.md` notes Western console games average far higher sitelinks than arcade, ZX Spectrum, or Japan-only libraries). Always rank **within each system**:

1. Combine available signals per `(system, qid)`:
   - **Required baseline (available for all matched/catalog games)**: `catalog.links` (Wikidata sitelink count) percentile within that `system`.
   - **Depth refinement (when fetched)**: `articles.words` percentile within that `system` and `P166` (`Award received` count in `items.facts`).
   - Blend them cleanly (for example, 65% sitelink percentile + 25% article-depth percentile when an article exists + small award bonus, falling back to sitelink percentile alone when `articles.words` is missing, such as in "Missing from your shelf").
2. Map the per-system score into selective tiers (`1`..`5`), ensuring `V` stays genuinely rare and meaningful:
   - Suggested targets: `V` = top ~4-5%, `IV` = next ~13-15%, `III` = next ~25%, `II` = next ~35%, `I` = remaining ~20%.
   - Guard against tiny catalogs (like `pdp1`) and zero-sitelink ties so games with `0` sitelinks and no article never falsely land in `IV` or `V`.
   - Keep `INFAMOUS` games capped at Tier `I` or `II` so high-notoriety disasters (like *E.T.*) do not climb into `IV` or `V` purely on Wikipedia word count.

### B. Mutually Exclusive Stamp Classification (Default `None` = Original)

Evaluate in strict priority order so at most one stamp applies per game:

1. **`infamous`**: High `catalog.links` or `articles.words` combined with clear negative-reception signals (for example lead/summary patterns like "worst video game", "commercial failure", "critical panning", "video game crash", "notorious", or explicit manual override), capping rank at `II` or `I`.
2. **`remake`**: `items.facts` `P144` (`Based on`) pointing to an earlier video game, or Wikipedia lead clearly naming it a remake/remaster/rebuilt version rather than a straight port.
3. **`port`**: `items.facts` `P577` release statements (parsed like `linernotes/app.py:447-456` using `platform` QID vs the system's `sysdef.platforms`) show a materially earlier release date (for example at least 1 year earlier, or Arcade/PC origin preceding a home port) on a different `P400` platform.
4. **`import`**: `boxart.japan = 1` (`linernotes/store.py:72`) or `P577` release `places` indicate Japan/non-North-America-only release without a Western localization at launch.
5. **`cult`**: Modest per-system fame (`catalog.links` below median or mid-band) paired with unusually high `articles.words` depth (top depth-to-sitelink ratio for its system), or Wikipedia lead/awards citing "cult following" / "cult classic".

Make the stamp logic easy to toggle or extend with manual per-game overrides (similar to `pin` in `store.py` / `app.py`) in case a user wants to override or strip a stamp on a specific game.

## 5. Backend and UI Wiring

- **`linernotes/app.py`**:
  - Enrich `_cards` (`app.py:167`), `_want_card` (`app.py:1366`), and `game` (`app.py:406`) with optional `rank` (`1`..`5` or `None`), `rank_label` (`"I Footnote"` .. `"V Canon"`), `stamp` (`"cult" | "port" | "import" | "remake" | "infamous" | None`), and human-readable `rank_reason` / `stamp_reason`.
  - Add ranking/stamp sort and filter options where useful (for example sorting owned games or missing games by rank tier, or filtering by stamp on Systems / Missing pages).
- **`linernotes/web/static/app.js`**:
  - Render the bottom-right rank crest and optional bottom-left wax stamp in `card(g)` (`app.js:109`) and `wantCard(g)` (`app.js:153`).
  - On the Game Page, show the rank crest and stamp near the header/credits alongside the short `rank_reason` / `stamp_reason` explanation (for example: *"Ranked IV (Essential) for NES: top 12% by Wikimedia coverage and article depth; stamped PORT (earlier 1993 MS-DOS release)"*).

## 6. Verification and Shipping

- Add thorough unit tests in `tests/test_ranking.py` covering per-system percentile separation, small-system and zero-sitelink edge cases, `INFAMOUS` rank capping, mutual-exclusivity priority across all 5 stamps, and port detection via `P577` platform comparison.
- Add a test in `tests/test_app.py` verifying `/static/badges/rank-1.png` through `rank-5.png` and `/static/badges/stamp-*.png` serve HTTP 200.
- Run `make check` (`unittest`, `compileall`, `node --check`, `scripts/check_js.py`) and confirm zero errors.
- Commit in atomic conventional commits (no co-author trailers, no em/en dashes), push to `main`, and deploy to `rime` per project memory.
