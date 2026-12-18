# A dump-backed game catalogue

Designed 2026-12-14 for Waybill 8cadcb0e. Question: Wikidata lists games on
systems they never came out on (Plants vs. Zombies on the PSP), so Missing
from your shelf, requests and suggestions offer games that may not exist.
Which games exist on each system should come from the dump lists, with
Wikidata adding the history and our own corrections winning over both. This
note says what that catalogue is built from, how it is stored and merged,
what it costs, what it changes, and how to build it in small steps.

Read against `main` at 313096b. Numbers marked "snapshot" come from a copy of
rime's `catalog` and `known_names` tables exported on 2026-12-14 at 19:03 and
joined again locally with the joining of b9fcb1b (26,587 joined names; rime
reported 27,061 after a later refinement). Numbers marked "measured" come from
files downloaded from GitHub on 2026-12-14 and parsed with the repo's own
`names` and `clones` code. rime's SSH was closed, so nothing was read live.
Nothing here changes code.

Next: Waybill 840e81ce designs user-contributed corrections on top of this.
[Where corrections attach](#where-corrections-attach) says where, and no more.

## In short

- **Build the spine from verified dump lists, not from libretro's compiled
  `rdb`.** libretro-database carries No-Intro's and Redump's DATs in
  `metadat/no-intro/` and `metadat/redump/` as plain clrmamepro text. The
  `rdb` that `names.py` reads today merges them with TOSEC and GoodTools and
  loses where each dump came from: NES has 5,127 titles in the `rdb` and
  2,986 in No-Intro (measured); a sample of the other 2,141 is hacks (`[h]`)
  and pirate carts (`[p]`). The `rdb` stays, for makers, genres and years.
- **Group a system's dumps into games with Retool's clone lists**, which
  `clones.py` already reads for set merges (BSD 3-Clause). They put Ashura,
  Secret Command and Rambo in one game, mark demos and utilities, and list
  the games inside compilations. NES: 2,994 title keys become 2,575 games;
  PS2: 6,619 become 5,404 (measured).
- **Two new tables, one new column.** `dumps` (one row per verified dump:
  hash, serial, region, flags) and `titles` (one game per system, from its
  clone group, with the Wikidata item it joined). `catalog.dumped` says, for
  every Wikidata game on a system, whether a dump backs it. Every existing
  query keeps working; the ones that offer games add one condition.
- **Dumps decide existence, Wikidata tells the history, corrections win over
  both.** A Wikidata game with no dump on a trusted system goes in a "No known
  dump" group. A verified dump with no Wikidata item is a real game with dump
  facts only.
- **The size of the problem (snapshot):** of 28,313 Wikidata games across 32
  systems, 5,776 (20%) join no dump on their system; 2,478 of those have a
  dump on another system. On consoles and handhelds alone: 2,840 of 17,125
  (17%).
- **Cost:** the No-Intro and Redump DATs for every console and handheld Liner
  Notes knows are 24.7 MB in all (measured from GitHub's listing), less than
  a third of the 77 MB of `rdb` files those same systems have. Each parses in
  about 0.1 s here (measured). Read monthly through the GitHub gate that
  pictures and names already use, and only the files whose blob hash
  changed. No new Wikimedia requests; explore mode sends fewer.
- **Eight phases**, filed as Waybill tasks (listed at the end), the first
  three of which change nothing on screen.

## 1. What the catalogue is built from

| Source | What it gives | Where read | Licence |
|---|---|---|---|
| No-Intro DATs (cartridges, PSP UMD and PSN, digital sets) | Every verified dump: name with region and flags, size, crc32, md5, sha1; serials on PSP | `metadat/no-intro/<system>.dat` in libretro-database | No-Intro's Data Usage License: free to use, copy and publish for any lawful purpose, no attribution required ([terms](https://datomatic.no-intro.org/terms.html)) |
| Redump DATs (discs) | The same for disc images, track by track, with the disc serial | `metadat/redump/<system>.dat` | redump.org's downloads page states no licence (checked 2026-12-14) |
| MAME machine list | Every arcade machine: name, year, maker, parent and clone, BIOS and device flags | `-listxml` from each MAME release, which `needs.py` already reads monthly | MAME's own licence (GPL-2.0 or later) |
| Retool clone lists | Which titles across regions are one game; categories (Games, Demos, Applications, BIOS); a compilation's games | `retool-clonelists-metadata`, already read by `clones.py` | BSD 3-Clause |
| libretro `rdb` | Developer, publisher, genre, release year and month by dump | `rdb/<system>.rdb`, already read by `names.py` | CC BY-SA 4.0 |
| Wikidata | Which games Wikidata files under the system, their names in every language, history (credits, articles, fame), foreign IDs (IGDB, MobyGames) | `wikidata.catalog` and `describe`, unchanged | CC0 |

Why the DATs and not the `rdb` (recorded as a decision on 8cadcb0e):

- **Provenance.** The `rdb` is compiled from `dat/` over `metadat/`, with
  No-Intro, Redump, TOSEC, GoodTools and hand-kept DATs merged per key field
  (libretro-database README, "Precedence"). A record has no field saying
  which source it came from. For "this game came out on this system" only the
  verified lists count.
- **Measured on NES** (`rdb` against `metadat/no-intro`): every No-Intro title
  is in the `rdb`; the `rdb` adds 2,141 more. Of those, 190 join a Wikidata
  game today. A random 30 were all hacks (`Super Link Bros. [h][Super Mario
  Bros.]`, 13 Tecmo Super Bowl season hacks), pirate carts (`Aladdin 4
  (Asia)[p]`), revisions under another key (`Faxanadu Rev PRG1`) or fan
  translations. `names.parse_name` skipped `(Hack)` and `(Pirate)` but not
  GoodTools' `[h]` and `[p]`, so these were in search too (fixed under
  6f3225a5: a hacked dump that carries a fan translation stays, for its fan
  language). With the fix, 1,660 of the `rdb`'s 5,127 NES titles drop out.
- **PS2** (`rdb` against `metadat/redump`): close. The `rdb` lacks 294 Redump
  titles and adds 129.
- **Same host, same gate.** Both are on `raw.githubusercontent.com` in the
  repo Liner Notes already reads. DAT-o-MATIC's privacy policy says it blocks
  automated programs, and redump.org would mean a second host to be polite to.

### Coverage per system

| Systems | Spine | Trusted for "No known dump" |
|---|---|---|
| Nintendo, Sega, Atari, NEC, SNK, Bandai, Coleco, Mattel cartridges and handhelds | No-Intro | yes |
| PlayStation, PS2, Saturn, Dreamcast, Mega-CD, PC Engine CD, GameCube | Redump | yes |
| PSP | No-Intro (UMD and PSN) and Redump | yes |
| Arcade, Neo Geo | MAME machine list | yes, from phase 7 |
| C64, Amiga, ZX Spectrum, Amstrad CPC, Atari 8-bit and ST, MSX, DOS, Apple II | TOSEC, No-Intro's partial sets, libretro's own | no: Wikidata-only games show as today |
| Game & Watch, Mac, CoCo, Dragon, SAM Coupé, PDP-1 | none | no |

Computers are left untrusted (a decision recorded on 8cadcb0e): in the
snapshot 46% of C64 Wikidata games, 32% of Apple II and 24% of DOS join no
dump, and TOSEC lists are partial by its own description. A missing dump
there says little.

Digital-only releases: No-Intro has PSP (PSN), Wii (Digital), 3DS and Wii U
(Digital), PS3 (PSN) and Xbox 360 (Digital) sets. Of the systems Liner Notes
knows, only the PSP has one, and it is read with the UMD set. PSX2PSP, UMD
Music and UMD Video are not games and are skipped.

## 2. Data model

Additive: no existing table changes meaning.

```sql
-- One row per verified dump (a DAT game entry). A disc's hash is its first track's.
CREATE TABLE IF NOT EXISTS dumps (
    system TEXT NOT NULL,
    sha1 TEXT NOT NULL,
    name TEXT NOT NULL,              -- the DAT's name: 'Ashura (Japan)'
    crc32 TEXT, size INTEGER,
    serial TEXT DEFAULT '',          -- Redump and PSP: 'SLUS-20062'
    region TEXT DEFAULT '',          -- 'USA, Europe'
    langs TEXT DEFAULT '',           -- as names.languages reads the name ('en,ja')
    flags TEXT DEFAULT '',           -- unl, aftermarket, pirate, proto, beta, demo, addon (space-separated)
    source TEXT NOT NULL,            -- no-intro, redump, mame, tosec
    title INTEGER NOT NULL,          -- titles.id
    PRIMARY KEY (system, sha1)
);
CREATE INDEX IF NOT EXISTS dumps_title ON dumps(title);
CREATE INDEX IF NOT EXISTS dumps_crc ON dumps(crc32, size);
CREATE INDEX IF NOT EXISTS dumps_serial ON dumps(serial) WHERE serial != '';

-- One game per system: a clone group of its dumps.
CREATE TABLE IF NOT EXISTS titles (
    id INTEGER PRIMARY KEY,
    system TEXT NOT NULL,
    grp TEXT NOT NULL,               -- clones.Groups.group's key
    name TEXT NOT NULL,              -- the best dump's title: World, USA, Europe, then the rest
    sort_name TEXT NOT NULL,
    year INTEGER, month INTEGER,     -- the earliest the rdb gives for any of its dumps
    developer TEXT DEFAULT '', publisher TEXT DEFAULT '', genre TEXT DEFAULT '',
    kind TEXT DEFAULT '',            -- '' sold; proto, demo, not_game, compilation, pirate, aftermarket, unlicensed
    qid TEXT,                        -- the Wikidata game it is, once joined
    work_qid TEXT,                   -- a broader item for the same game on this system (below)
    how TEXT DEFAULT '',             -- how it joined: label, alias, other, main, parts, correction
    seen_at REAL NOT NULL,
    gone_at REAL,                    -- left the dump lists: kept, not offered
    UNIQUE (system, grp)
);
CREATE INDEX IF NOT EXISTS titles_qid ON titles(qid);

-- The games inside a compilation dump (Retool's compilations, then Wikidata's P361).
CREATE TABLE IF NOT EXISTS title_parts (
    title INTEGER NOT NULL,          -- the compilation's titles.id
    qid TEXT NOT NULL,               -- a game it carries
    PRIMARY KEY (title, qid)
);

CREATE TABLE IF NOT EXISTS dump_state (
    system TEXT PRIMARY KEY,
    fetched_at REAL NOT NULL,
    files TEXT DEFAULT '{}',         -- {path: GitHub blob sha} as last read
    count INTEGER DEFAULT 0,
    linked_at REAL DEFAULT 0
);

-- On the existing table: whether dumps back each Wikidata game on its system.
ALTER TABLE catalog ADD COLUMN dumped INTEGER;  -- 1 dumped, 2 only inside a compilation,
                                                -- 0 no known dump, NULL system not trusted or not read
```

Built in phase 1 as above, with these differences (`linernotes/dumps.py`):
`dumps`, `titles` and `dump_state` exist now; `title_parts` and `catalog.dumped`
come with phase 2, which fills them. `addon` flags a download's DLC, theme or
update (the PSP's PSN list carries 215 themes). `kind` also says `proto` and
`demo` (every dump of the game is one), and `pirate`. `seen_at` is when a title
was first read, kept across rebuilds.

Phase 2 as built: `title_parts` is keyed by the game's name as the clone list
gives it, since that is known when the lists are read and the item only when
they are joined:

```sql
CREATE TABLE IF NOT EXISTS title_parts (
    title INTEGER NOT NULL,          -- the compilation's titles.id
    name TEXT NOT NULL,              -- a game on it, as the clone list names it
    qid TEXT,                        -- that game's Wikidata item, once joined
    PRIMARY KEY (title, name)
);
```

`titles.how` says `label`, `alias`, `other` or `main`. A catalogue read again
keeps each game's `dumped` until the dumps are joined again, so nothing flickers
back to NULL in between; a game new to the catalogue is NULL until then.

How it fits the store:

- **`catalog` stays the Wikidata layer**, keyed `(system, qid)` as every band,
  rank, box art row and stamp override already is. `dumped` is written when
  titles are joined. Queries that offer games add `AND c.dumped IS NOT 0`;
  NULL keeps today's behaviour for untrusted and unread systems, so nothing
  changes until a system's dumps are read.
- **Foreign IDs stay on the Wikidata item.** IGDB (P5794) and MobyGames
  (P1933, P11688) already arrive in `items.facts` under `identifiers`
  (`history.py:433`); a title reaches them through its `qid`. Nothing from
  IGDB or MobyGames is stored beyond their IDs.
- **`known_names` keeps serving search** until phase 8, when its `libretro`
  rows are made from `titles` and `dumps` instead of the `rdb`'s names
  ([Phase 8 as built](#phase-8-as-built)).
- **Identity.** `titles.id` is local and never leaves the install. Anything
  shared (a link, a correction, a request) names a game by its `(system,
  qid)` when it has one, else by `(system, sha1)` of any of its dumps: every
  dump of a game resolves to that game, on every install, whatever the clone
  lists did since. A page for a dump-only game is `#/item/<system>/d-<first
  12 of a sha1>`, beside today's `#/item/<system>/<qid>`.
- **A title that leaves the lists** (No-Intro renames, merges or drops a
  dump) keeps its row with `gone_at`, so pins, requests and not-interested
  marks don't dangle. A rebuild keeps a title's id when it still holds most
  of its old hashes.

## 3. Merging with Wikidata

### Joining

`names.link` already joins a system's name groups to its catalogue (label,
then aliases, then names in other languages; romanized long vowels; main
title; place of release; year). It is what raised the joined names from
21,310 to 27,061. Phase 2 runs the same joiner over titles, with each
title's names being all of its clone group's titles. A title joins when any
of its names does, so the Japanese release's name brings in the American
game, and the whole group lands on one item.

Additions, each cheap and local:

1. **Compilations.** Retool's `compilations` (`clones.Groups.parts`) name
   the games on a compilation dump. A Wikidata game whose only presence on a
   system is inside one gets `dumped = 2` and a `title_parts` row: "on the PS2
   in Samurai Shodown Anthology", not a game of its own. Wikidata's "part of"
   (P361) is a later fallback, since adding it to `names_query` costs query
   time (that query already takes 27 s on PS2). As built, Retool lists far fewer
   than planned: 26 groups on PS2 and 11 on GBC (2026-12-15), mostly two-game
   cartridges and anthologies whose games have dumps of their own. It does not
   break down the Sega Genesis Collection or Namco Gallery, so Sonic the Hedgehog
   on PS2 and Galaxian on GBC stay "No known dump" until P361 or a correction.
   In the trial below, 4 PS2 games are only on a compilation (Metal Slug X,
   Samurai Shodown, III and IV) and none on NES, SNES, GB, GBC or Mega Drive.
2. **Work and version items.** Wikidata sometimes files a famous game's work
   item under every platform and a separate item for one platform's version.
   Tetris (Q71910, 95 sitelinks) and Tetris for NES (Q67387683, 7 sitelinks)
   are both under NES; the dumps join the version; checked on Wikidata, the
   version has no "edition of" (P629) link to the work. Rule: a Wikidata-only
   game whose name key equals a dumped title's on the same system becomes that
   title's `work_qid`, not a "No known dump" game. The page reads the
   version's article when it has one, else the work's. As built, the work's
   label is compared, not its aliases: with aliases, The Lost Levels (whose
   aliases include "Super Mario Bros. 2") became the work of the NES's Super
   Mario Bros. 2, and Family Trainer of Street Cop. An item marked unreleased is
   never a work. A title's names are every dump's in its group, so a regional
   name finds the other region's item: Tetris Attack beside Panel de Pon,
   Dancing Stage SuperNova beside Dance Dance Revolution SuperNova. Trial: 10
   to 28 works a system.
3. **"Unreleased" never takes a retail dump.** In the snapshot, the SNES
   dumps of SimCity joined Q106936768, an item typed "unreleased" (a
   prototype), on the year tie-break, leaving the real SimCity (Q7798922) with
   no dump. Fixed under ad3bbb59: `names.link` ranks a game with no `kind`
   before one marked unreleased, by name and by main title. An unreleased
   item still takes a name no other item has. The plan was to let it take only
   dumps flagged proto or beta, but `names.parse_name` already drops those,
   and on live data that rule left six names with no game: Spy vs. Spy: The
   Island Caper (Amiga, C64, Spectrum) and The Berlin Wall (Game Gear), both
   sold but typed unreleased in Wikidata; Ultimate Brain Games (Jaguar); and
   Dan-Ku-Ga, a prototype MAME names without a proto tag. The ranking moved
   SimCity and nothing else. Phase 2 keeps the ranking over titles. It adds
   the other half of the old plan on the dumps' side: a title only ever dumped
   as a prototype or demo (`kind` proto or demo) joins only an item marked
   unreleased, by its names with the tags cut. Without it those titles joined
   nothing, since `names.parse_name` drops their names, and every famous
   unreleased game read "No known dump". Trial: NES SimCity, Drac's Night Out,
   Bio Force Ape, Sunman and The California Raisins; Mega Drive Sonic Crackers
   and Baby's Day Out; PS2 100 Bullets. A demo the name rules keep (Japan's
   "Taikenban") takes no sold game either. A pirate or unlicensed cart whose
   every dump is tagged so, which `names.parse_name` drops as well, joins by
   its names with the tags cut too (5e27b056), but only an item no game here
   took and no other system's dumps back, whose names hold one of its own
   as written (not loosely) and which came out where the cart was sold
   (`dumps._own_game`). That lets Somari, Kart Fighter, Dian Shi Mali and
   Tiny Toon Adventures 6 join their items on the NES and keeps bootlegs of
   other games off theirs: Super Mario Bros. 2's Asian carts would take The
   Lost Levels (Japan's, by an alias) and an NES conversion of Zelda would
   take BS The Legend of Zelda (by a loose key). On rime's data on
   2026-12-15 those four moved and nothing else, on any system.
4. **Platforms Liner Notes merges.** `systems.py` reads the Game Boy's
   platform (Q186437) into the Game Boy Color's catalogue, because GBC games
   are often filed under the Game Boy. That is why 569 of GBC's 991 Wikidata
   games join no GBC dump, and 496 of those have a Game Boy dump (snapshot).
   With dumps as the spine a Game Boy item counts on GBC only when a GBC dump
   joins it; otherwise it gets `dumped = 0` on GBC and stays a Game Boy game.
   As built this needs no rule of its own: GBC reads only GBC dumps. The
   Famicom Disk System, which reads the NES's platform, works the same way.
   Trial: 564 of GBC's 993 games have no GBC dump, 469 of them dumped on
   another system.

### What wins on conflict

| Fact | Wins | Why |
|---|---|---|
| The game exists on this system | Dumps (trusted systems) | The point of this design |
| Display name | Wikidata's English label when joined, else the best dump title | Labels read better ("The Legend of Zelda" over "Legend of Zelda, The") |
| Names in other regions and languages | Both, merged | Search and joining want all of them |
| Year on this system | Dumps' year; Wikidata's day only when its year agrees | `catalog.year` is the first release on any platform (the query takes MIN over every P577), so Pac-Man on PSP reads 1980 (recorded decision) |
| Regions and languages it was sold in | Dumps | Already the rule in `names.language_of` |
| Developer, publisher, credits | Wikidata (linked items, people) | The rdb has plain text, used only when Wikidata has none |
| Kind | Dump flags for proto, aftermarket, unlicensed; Wikidata for homebrew and hack | Each knows its own |
| Fame, article, history | Wikidata and Wikipedia | Unchanged |
| Anything a correction covers | The correction | Below |

Each game on a trusted system ends in one of four states:

- **Dumped and joined:** shown as today, with dump facts added.
- **Only in a compilation:** shown on the compilation's page and as a line
  on its own page, not as a game to request.
- **No known dump:** a Wikidata claim the dumps don't back. Shown in its own
  group, after the dumped games, and left out of suggestions, requests,
  explore's reading and the best-known lists (recorded decision).
- **Dump only:** a verified dump with no Wikidata item. NES has 1,451 of
  2,575 (631 Asia-only), PS2 2,765 of 5,404 (1,464 Asia-only) (measured). A
  sample shows homebrew, Japan-only releases and, on PS2, magazine demo discs
  and Action Replay code discs. Shown on the system's page and in search with
  dump facts only, never on Discover or the best-known lists (recorded
  decision). Retool's categories and the dumps' flags drop the demos and
  utilities first.

### Where corrections attach

For 840e81ce, without designing it: corrections are applied after joining and
before `dumped` is computed, so they win over both sources. They can name a
game only by IDs every install shares: `(system, qid)` for a Wikidata claim
("not on this platform", "Japanese title is this English game"), `(system,
sha1)` for a dump ("this dump is Q...", "these two dumps are one game", "this
is a bootleg"). The local overrides that exist today (`matches` pins,
`stamp_overrides`, `need_overrides`) stay as they are; a correction is the
shared form of a pin. `titles.how = 'correction'` records that a join came
from one.

## 4. Fetching and refreshing politely

- **One host, one gate.** Every file comes from `raw.githubusercontent.com`
  through `boxart.GATE`, as names and pictures do today: one request at a
  time, the descriptive User-Agent, and a 429 stopping the host for as long as
  it asks, across restarts.
- **Joining.** `dumps.link` runs in the same names pass, after a system's
  lists are read and whenever its catalogue was read since it last ran
  (`dump_state.linked_at`), and logs the system's count of games with no
  known dump for review. It is local: no request.
- **When.** A system's dumps are read once its Wikidata catalogue is read
  (as `names.refresh` waits for it today), then monthly (`REREAD_DAYS = 30`),
  or on a refresh. Failures back off as names do: ten minutes doubling for
  trouble that passes, a day, a week, a month for a refusal (`names._failure`).
  As built, `names.refresh` reads them in the same pass, right after the
  `rdb`, since years and makers come from its records by sha1 (then crc32).
  So the first pass after phase 1 ships reads each trusted system's `rdb`
  once more than it would have, and after that both keep the same month. A
  dump list's trouble is logged and waits on its own; it never stops the names.
- **Only what changed.** A monthly pass first lists `metadat/no-intro/` and
  `metadat/redump/` through GitHub's contents API (two requests; each entry
  carries its blob sha) and fetches only the files whose sha moved since
  `dump_state.files`. The API allows 60 unauthenticated requests an hour;
  this uses two a month. The same check could spare today's monthly `rdb`
  downloads too. As built: the listing is kept a day, so one pass over every
  system lists once; the sha kept is the one computed from the bytes read (git's
  blob id), so a file that changed between listing and download is fetched
  again next month; and a system's files are fetched together when any of them
  moved (only the PSP, PC Engine and Jaguar have more than one). With nothing
  moved, the games are grouped again from the dumps already kept.
- **Clone lists** are fetched by `clones.load` as today (kept a month in the
  data folder), now for every followed trusted system rather than only for a
  set merge, through the gate. Redump's DATs have Retool lists of their own
  (`Sony - PlayStation 2 (Redump).json`; the Mega-CD's and PC Engine CD's are
  named otherwise, `dumps.REDUMP_LIST`). A list Retool doesn't have (the PSP's
  No-Intro sets, the Jaguar CD) is kept as empty for the month, not asked for
  each pass; the PSP's No-Intro dumps group by its Redump list.
- **MAME** comes from the machine list `needs.py` already downloads monthly
  (about 20 MB zipped); phase 7 reads it once for both. As built, the monthly
  reading first asks GitHub's API for the newest release (one request) and
  downloads the list only when its tag moved since the last reading, so a
  month with no MAME release costs one small request where it cost 20 MB.
- **Wikidata and Wikipedia:** no new requests. Explore mode sends fewer:
  games with no known dump are left out of `explore_order`, so their credits
  and articles are not read.
- **Never** DAT-o-MATIC or redump.org directly.

## 5. Size and cost on rime

| | Amount | Basis |
|---|---|---|
| Download, every console and handheld Liner Notes knows | 24.7 MB (13.3 MB No-Intro, 11.4 MB Redump) | GitHub's folder listings, 2026-12-14 |
| The `rdb` files of the same systems, for comparison | about 77 MB in all | same |
| Monthly refresh | two listing requests, plus whichever files changed | |
| Parse time | 0.08 s NES (13,296 entries), 0.11 s PS2 (13,718), 0.02 s GBC, on this desktop | measured; rime is slower but this is seconds in all |
| `dumps` rows | about 90,000 for every console and handheld (estimate: 24.7 MB at 240 to 310 bytes an entry, as NES and PS2 measured) | NES's No-Intro lists most carts twice, headered and headerless; Redump lists a disc once per serial, kept once (PS2: 13,718 entries, 11,116 dumps) |
| Database growth | about 30 MB with indexes | measured after phase 1 on NES, PS2, PSP, GBC and PC Engine: 34,201 dumps and 14,600 titles took 10.9 MB, 334 bytes a dump |
| Read time | 0.15 s (PC Engine) to 1.1 s (PS2) a system, `rdb` and grouping included | measured after phase 1 on this desktop, files already downloaded |
| Joining | the same `names.link` pass that runs today, over fewer, cleaner names | 0.16 s (GBC) to 0.5 s (PS2) a system, measured after phase 2 |

A server following a handful of systems pays a fraction of this. Nothing is
kept on disk but the rows: the DAT text is parsed and dropped.

## 6. What it changes

### Library mode

- **Missing from your shelf** (`app._missing_where`) lists games with
  `dumped IS NOT 0` as today, then a "No known dump" group under them, with
  a line saying what it means and linking the correction flow once 840e81ce
  exists. Counts per system (`missing_counts`) count the first group only.
- **Requests** are offered only for dumped games: a request for a game no
  dump list has can't be filled. Existing requests are left alone.
- **Suggestions** (Discover's bands drawing from games you don't have, the
  spotlight's archive, "Canon you're missing") skip `dumped = 0`.
- **Owning a game counts by title**, so a Japanese copy counts as owning the
  game, and a game page can list "Around the world" releases from `dumps`.
- **Phase 3 as built.** `app._missing_where` adds `c.dumped IS NOT 0`; with
  `nodump` it gives the "No known dump" group instead (`/api/missing?nodump=1`),
  which Missing from your shelf loads once its own list is done. Across all
  systems that group holds only games no system in view backs, so a game is in
  one group or the other. The system tiles, the home shelf and Canon you're
  missing count the first group. `want`, and a fetch with no request behind it,
  refuse a game whose row is `dumped = 0`; a request already made is fetched as
  before, and one by name alone is not checked. Cards and the item page show no
  Request for those games (the item page says "No known dump for the ...").
  Of the fourteen queries that skip a `kind` (corrections.md), eleven add the
  condition: `gems.candidates`, `spotlight.archive_games`,
  `history.catalog_on_day` (today's spotlight and shelf), the two launch-day
  queries and `_Names.load` (the system a band shows a game you don't have on)
  in `bands.py`, `years.best` and `years._games_by_title` (both keeping your own
  copy), and `machines._catalogue_end` and `machines.life` (a system's life
  chart counted 565 Game Boy games on the Game Boy Color). `bands.flops` and
  Canon's count of a system's canon add it too. The other three
  (`app._explored`, `history.explore_order`, `follow.games_sql`) are explore
  mode's, phase 4; the explore page of best-known games is `missing` and so has
  the group already. Owning counts by title through `titles.work_qid`: a copy
  matched to either of a title's two items owns both (62 such pairs on rime).
  A Japanese copy needs nothing more: a title's regions join one item, and
  phase 6 matches a hashed cartridge to it. Live on 2026-12-15, Missing from
  your shelf before and after: NES 40 to 20 (18 with no known dump), SNES 93 to
  13 (75), PS2 2,108 to 1,749 (356), GBC 158 to 10 (141), all systems 8,578 to
  7,408 (1,137); the rest is owning by title. Requests already made were left
  alone: one, Plants vs. Zombies on the PSP, has no known dump.

  The group reads right for the GBC (Game Boy games filed under it, Oddworld's
  PlayStation games) and the SNES (Satellaview broadcasts, Rondo of Blood,
  cancelled EarthBound 64, the fan-made Crimson Echoes). NES's was mostly pirate
  and unlicensed carts the joiner left out (Somari, Kart Fighter, 7 Grand Dad;
  since 5e27b056 all but 7 Grand Dad, which no list has a dump of, join)
  and misses (Super Mario Bros./Tetris/Nintendo World Cup, Hillsfar). On PS2
  about half are misses, ports under another name (Return to Castle
  Wolfenstein: Operation Resurrection, Shuffle! On the Stage, Kung Fu Panda,
  Virtua Fighter 2 as a Sega Ages disc): the list to review for 840e81ce.
- **Phase 6: identify library files by hash.** `cartridge.py` already
  hashes cartridge files (crc32, sha1, headerless crc32) when their page
  opens. A hash that is in `dumps` names the title, and through it the
  Wikidata item, before `match.py` guesses from the file name. Discs are
  better found by serial (not read today); hashing a 4 GB image is not worth it.

  As built: the hashes are the ones `read_cartridges` already keeps in the
  `cartridge` table for Inside the cartridge, a background job that now also
  reads every cartridge system whose dumps are read (the Atari 2600 and 5200,
  ColecoVision, Jaguar, Neo Geo Pocket and PC Engine had no header to read, so
  were never hashed). It only reads the library. It runs at the lowest CPU
  priority, rests after each file three times as long as the file took (at
  least 0.05 s, and a second while someone uses the page), and stops with
  "Stop for now". A file over 96 MB (a Nintendo DS card) is hashed a megabyte
  at a time with no header read, up to 1 GB. A hash is trusted only while the
  file's size and time are what the library last read. A file is the dump
  whose sha1 it has, else whose crc32 and size its whole or its body has (the
  NES's No-Intro list is headerless, so an NES cartridge with its iNES header
  is found by its body). `history.match_system` then matches it to its game's item,
  `matches.method = 'dump'`, before the name, after a round of the job, after
  the names pass, and whenever a system is matched; a pin still wins.

  A dump's game joins Wikidata by names too, so the join is only as good as
  `names.join`. The item it names wins when the game joined by its label or an
  alias, or when the file's name finds nothing. A game joined only by a name in
  another language or by its main title (`how` other or main) leaves the file to
  its name when its name finds an item: those were wrong more often than not.
  When the name finds the game's broader item (`work_qid`) that stays. Trial on
  rime's data on 2026-12-15, read-only: of the 5,882 cartridges hashed on 13
  systems, 5,742 are verified dumps (sha1 for most, the body's crc32 for 949
  NES, 76 Lynx and 41 Atari 7800 carts) and 4,583 of those joined an item. 4,541
  were already matched to it; 6 unmatched games gain one (Gex: Enter the
  Gecko, The Sims Bustin' Out); 36 were matched to another item, and 28 of those
  move. Most moves fix the name matcher: SNES SimCity leaves the unreleased
  prototype's item, Bonk's Adventure leaves Kirby's, The Last Ninja leaves Last
  Ninja 2, Game Gear's Land and Legend of Illusion trade places. Three follow a
  wrong join (Arcade Classic No. 2 to Centipede, Shifting Gears: Road Trip to
  Gadget Racers, Double Strike to Twin Eagle); the 8 loose joins left to the
  name included four wrong ones (Spider-Man to Return of the Sinister Six,
  Elmo's Number Journey to Elmo's Letter Adventure).

### Explore mode

- `follow.games_sql` (no library) and `history.explore_order` add `AND
  c.dumped IS NOT 0`: "The best-known games" and every band built on them
  tell only games that came out on the systems followed.
- The explore reading skips games with no known dump: on consoles and
  handhelds that is 17% of the catalogue (snapshot), fewer Wikimedia requests
  for the same pages.
- A followed system's page gains the dump-only games under the Wikidata
  ones, so exploring the Famicom shows its Japan-only library too.
- Task b8d8a6e9 (finish explore mode) is independent; whichever lands second
  adds the `dumped` condition to what the other added.
- **Phase 4 as built.** `follow.games_sql`, `history.explore_order` and
  `app._explored` (the Timeline's years and a year's games with no library) add
  `c.dumped IS NOT 0`. b8d8a6e9 landed first and built its ranks, pictures,
  engineers and chips on `games_sql` and `explore_order`, so they follow. Timed
  on rime's data with six systems picked (NES, SNES, GBC, PS2, PlayStation, Mega
  Drive), each query takes as long as before (14, 50 and 32 ms) and the reading
  has 5,158 games instead of 6,239. The dump-only games are not a group at the
  end of the system's games page, which lists 120 Wikidata games at a time and
  would put the NES's behind ten "Show more"s: a followed system with none of
  your games shows a shelf of a dozen under "Best known", and all of them at
  `#/system/<id>/dumps` with a filter (`dumps.unlisted`, `/api/dump_only`). A
  dump-only game is a title joined to no item, sold (`titles.kind` empty) and
  still in the lists, shown by name with those in a language you read first and
  the rest marked on their cards (Settings' other languages switch governs only
  the Wikidata lists). Redump keeps about 850 demo, kiosk, preview and magazine
  discs as sold (Euro Demo 16, Official U.S. PlayStation Magazine Demo Disc 70),
  and its cheat discs as sold or unlicensed, so `dumps._kind` reads their names
  (`dumps.named`: `PROMO_RE` and `CHEATS_RE`, over every dump of the game) and
  makes them demos and no game. The list, search and Missing then agree: none
  of them is a game sold, and a demo disc joins only an item Wikidata marks
  unreleased or names as a demo disc (Football Kingdom: Trial Edition), so it
  backs no sold game. `dumps.LINKING` 4 makes the games kept before so once
  (`dumps._rekind`), with no download. On rime's data on 2026-12-15 that moved
  888 promotional discs and 182 cheat discs; the dump-only lists lost 30
  games the old filter let through (Derby Stallion Magazine's furoku discs,
  shops' otameshi and tentou discs, two cheat discs Redump calls sold) and
  Missing moved one game, Bio Evil on the Mega Drive, into the dumped. Names
  that don't give a disc away (Compilation 01, Analog Controller Service Disc)
  are read by Redump's serial too (7f1c68d1): Sony numbered what it never sold
  apart, SCED and SLED for Europe's demo discs, PAPX, PCPX, PCPD and SCPM for
  Japan's trial and promotional ones (`PROMO_SERIAL_RE`), PUPX, PEPX and PTPX
  for its service and test discs (`UTILITY_SERIAL_RE`, no game). Its pack-ins
  (PBPX) are left to their names, since some are the game itself (Gran Turismo
  3, Final Fantasy XII). More names count as well: PlayStation Underground,
  Jampack, a promotion disc, the 32X's Mars Sample Programs (`PROMO_RE`), and
  start-up, service and kensa discs (`UTILITY_RE`, no game). Promotional discs
  Sony numbered as games (Pizza Hut Disc 1, SCUS-94480; Netz Magazine) are
  `kind not_game` lines on the shared list, and Gran Turismo Concept: 2001
  Tokyo, sold with a PCPX serial, a `kind sold` one. `dumps.LINKING` 6 makes
  the games kept before so once. On rime's data that takes 312 games out of
  the dump-only lists (221 PlayStation, 80 PlayStation 2, the rest Dreamcast,
  32X, GameCube and PSP). Ten more had joined an item: Gran Turismo Concept
  stays sold, Gran Turismo 4 Online Test Version still joins its own item as a
  demo (its `is` line agrees), and the other eight items each keep a sold game.
  Live after the deploy: PlayStation 2,503 to 2,282, PlayStation 2 2,119 to
  2,039. Japan's magazine discs carry their publishers' retail serials
  (SLPM-80071), so their names tell them (1364ef17): Dengeki PlayStation D and
  Dengeki PS2, Hyper PlayStation Re-mix, Tech PlayStation, Famitsu Wave, Weekly
  the PlayStation and Derby Stallion Magazine, with Sony America's launch
  sampler PlayStation Picks (`PROMO_RE`). Dengeki PlayStation counts only at
  the start of a name: the Vita's add-ons carry it after their game's. Sony's
  development tools are numbered DTL (the Programmer Tool's runtime libraries,
  the Net Yaroze's boot discs, `UTILITY_SERIAL_RE`) and boot discs are named so
  (PSY-Q Debugging Station Boot Disk, `UTILITY_RE`), no game. PSone -
  Wherever, Whenever, Forever., Slim Jim and Vans Warped Tour '01, promotional
  discs with game serials, are `kind not_game` lines. Each name was checked
  against every No-Intro and Redump name in libretro-database; over those
  lists the change makes 115 PlayStation and 47 PlayStation 2 games demos and
  7 no game, and `dumps.LINKING` 7 makes the games kept before so once. Phase 5 gave them pages, which their cards open. Live on 2026-12-15: NES 387 (327 in a language
  other than English: the Famicom's library), SNES 529, PS2 2,135, PlayStation
  2,514, GameCube 76. Library mode is untouched: rime follows no system beyond
  its shelf.

### Everywhere

- Game pages show the dumps' year for that system beside the original's
  (Pac-Man's PSP entry reads 1980 today, the arcade original's year) and
  the regions it came out in.
- **Phase 5 as built.** `dumps.facts` gives a page what the lists say of a
  game on its system: the year the rdb gives its dumps there, the regions with
  the names and disc serials each went by, how many dumps are prototypes, demos
  and add-ons, the compilations that carry it (`title_parts.qid`) and, on a
  compilation, the games on it. `/api/item` and `/api/game` carry it as `dumps`
  (a library game by its Wikidata game, else by its file's sha1). The page
  shows the dumps' year and, when the catalogue's is earlier, "first out" with
  it: Battlezone on the PSP reads 2006, first out 1980. Its side has an "Around
  the world" panel, and its title "Also in" the compilations (Super Mario
  Bros. on the NES is in three), or "Out on the PS2 only in" for `dumped = 2`.
  A dump-only game's page is `#/item/<system>/d-<12 of a sha1>`
  (`/api/dump_item`, `dumps.resolve`): any dump's sha1, 12 to 40 digits, names
  it; Liner Notes links by the least of its dumps' (`dumps.ref`). It gives way
  to the Wikidata game's page once the game joins one, and to the library file
  that is one of its dumps (`dumps.owned`, by sha1 or crc32 as phase 6 matches).
  The page is quiet: the year, regions, makers and genre, the languages, Request
  and Not interested, the usual searches, and a look or an add on Wikidata. The
  dump-only cards open it. Where the doc said `not_interested` gains `system`
  and `sha1` with NULL in the rest, the code shows `qid` is its primary key and
  every suggestion query reads `qid NOT IN (SELECT qid FROM not_interested)`,
  which a NULL would make false for every game: a dump-only game's row keeps
  `system` and `sha1` and puts `'<system>:<sha1>'` in `qid`. Requests keep the
  sha1 beside the title, and a wanted one settles when a library file is one of
  its dumps. The dump-only list leaves out the games you passed on, and since
phase 7 the ones you have (a library file is one of their dumps). Timed on
  rime's data on 2026-12-15: a page's facts take under half a millisecond
  (Tetris on the NES, 20 dumps in 7 regions), the owned check scans a system's
  hashed cartridges in 4 ms (955 on the NES), and the dump-only list with its
  page keys takes 3 ms on the NES and 16 on the PlayStation (2 and 12 before).
- The README's Roadmap item "A shared history dataset" is superseded: a
  Wikidata snapshot would carry Wikidata's mistakes. Phase 8 rewrites it.

## 7. Migration

- **Schema:** `CREATE TABLE IF NOT EXISTS` for the new tables and one `ALTER
  TABLE catalog ADD COLUMN dumped`, in `Store.__init__` the way `others` and
  `places` were added. No `reread` is needed: `dumped` stays NULL, which means
  "as before", until a system's dumps are read and joined.
- **First read:** the next names pass reads each followed system's DATs
  after its `rdb`, then joins. Until then every page behaves as today. Phase 2
  joins what phase 1 kept at the next names pass, with no request; the games on
  compilations come with each system's next monthly reading, since reading
  every list again for them would fetch every `rdb` again too.
- **Pins** (`matches.method = 'pinned'`) are keyed by library file and qid
  and are untouched. **Stamp overrides**, **ranks** and **box art** are keyed
  `(system, qid)` and untouched. **Not interested** is keyed by qid; dump-only
  games need a key, so it gains `system` and `sha1` columns (NULL for the
  rows there today; as built, `qid` holds `'<system>:<sha1>'` for them, see
  Phase 5 as built). **Requests** gain a nullable `sha1` for a dump-only game,
  beside the `qid` and title they have.
- **Search:** unchanged until phase 8, which replaces `known_names`' libretro
  rows with rows made from `titles` (bumping `names.READING`, as `settle`
  already does for a new reading). As built, it bumps `dumps.LINKING` instead (Phase 8 as
  built).
- **Rollback:** dropping the condition `dumped IS NOT 0` restores today's
  behaviour; the new tables can stay.

## 8. Build plan

Each phase is one Waybill task in liner-notes, small enough for a session,
and leaves the app working.

1. (b7cb8966, done) **Read verified dump lists into `dumps` and `titles`.** No-Intro and
   Redump DATs per followed system, grouped by Retool's clone lists, makers
   and years from the `rdb` by crc; `dump_state` with blob shas. No change on
   screen. Depends on nothing. Trial on 2026-12-15 data: NES 13,296 dumps make
   3,309 titles (1,429 sold; 809 aftermarket, 377 pirate, 324 unlicensed, 195
   proto, 153 demo, 18 compilations); PS2 11,116 dumps make 5,432 (5,097
   sold); PSP 6,354 make 3,457 (814 not games, 810 of them PSN themes and
   DLC). The 2,575 NES games above counted only names `names.parse_name` keeps.
2. (2687f3dd, done) **Join titles to Wikidata and mark `catalog.dumped`.** `names.link` over
   titles, compilations, work and version items, unreleased items, the
   Game Boy on GBC, a trust flag per system in `systems.py`. Adds `title_parts`
   and `catalog.dumped`. Phase 1 already reads only consoles and handhelds
   (`dumps.trusted`). Depends on 1. As built, `names.join` is the joiner
   `names.link` and `dumps.link` share, and `systems.trusted` the flag. Trial on
   2026-12-15 lists against the catalogue snapshot: no known dump for 99 of
   NES's 1,225 Wikidata games, 187 of SNES's 1,439, 75 of GB's 556, 564 of
   GBC's 993, 164 of Mega Drive's 1,042 and 515 of PS2's 3,107. A sample of the
   best known shows wrong platforms (Pac-Man and Pitfall! on SNES, Doom on Mega
   Drive), games on compilations Retool doesn't break down (Sonic on PS2, Dragon
   Quest on SNES) and names the joiner misses (Street Fighter II on Mega Drive
   is "Special Champion Edition"): the list to review for 840e81ce.
3. (f13f31d9, done) **Library mode from dumped games.** Missing from your shelf with the "No
   known dump" group, requests only for dumped games, suggestions and bands
   skip undumped ones. Depends on 2.
4. (36bf06c5, done) **Explore mode from dumped games.** `games_sql`, `explore_order` and the
   best-known lists; dump-only games on followed systems' pages. Depends on 2.
5. (7df45ec8, done) **Dump facts on game pages.** The system's own year, regions and releases,
   and pages for dump-only games (`#/item/<system>/d-<sha1>`). Depends on 2.
6. (989bd0d6, done) **Identify library files by hash.** Cartridge hashes against `dumps`
   before name matching. Depends on 1. As built (see Phase 6 above), it needs
   the joins of phase 2 too: a dump names its game, and the game its item.
7. (e8a86eb4, done) **Arcade from MAME's machine list.** Parents as titles, clones as their
   dumps, BIOS and devices skipped; arcade and Neo Geo become trusted. Depends
   on 2. As built (`linernotes/mame.py`), below.
8. (aa3ca526, done) **Search from titles, and the README.** `known_names` from `titles` and
   `dumps`, the README's sources and Roadmap. Depends on 3 and 4. As built, below.

The build plan is complete: all eight phases were live on 2026-12-15.

### Phase 7 as built

`needs.read_mame` reads MAME's `-listxml` in one pass for both what games need
and the arcade's games, only when MAME published a release since the last
reading (`needs.MAME_READING` rose with this phase, so the first reading after
it downloads once). `mame.keep` writes the Arcade's and the Neo Geo's `dumps`
and `titles`; the names pass joins them with `dumps.link` as it does a
console's, and `systems.TRUSTED_KINDS` now includes the arcade kind. The names
pass never reads No-Intro or Redump lists for them (`dumps.listed`).

What counts as an arcade game, from the list alone (it has no genres; counts
from the 0.289 list of 50,368 machines): runnable and not a BIOS or device
(7,398 are not); not mechanical, which drops pinball, reels and medal pushers
(15,851); a raster or vector screen, which drops LCD handhelds and chess
computers (5,644); a coin slot, which drops consoles, computers, TV games and
terminals (5,349), except on six boards whose games MAME runs too little of to
know their coins (Namco System 246 and 256, Triforce, Lindbergh, Python 2,
System Y2: Tekken 4, Time Crisis 3, Mario Kart Arcade GP); no gambling, by a
gambling control, a folder of fruit machine and casino makers (Barcrest, BFM,
JPM, Maygay, IGT, Aristocrat) or a name (slots, poker, keno, bingo, pachinko,
Japan's medal games), 4,148; no updater, test ROM, multigame kit or Neo Geo
cabinet (64); no bootleg or hack by name or maker (1,605), though MAME's unsure
"(bootleg?)" stays. That leaves 4,698 games and 5,604 clones; a clone of a game
left out goes with it, and a bootleg clone of a game kept is left out too, so
the doc's "clones as their dumps" holds for the clones that are the game as
sold. A Neo Geo game is one on the `neogeo` BIOS (155), also on the Arcade.

Where the doc's data model assumed a hash per dump, a machine has a romset of
many files: its `sha1` is the sha1 of `mame/<machine>`, the same on every
install, and a dump-only arcade page is `#/item/arcade/d-<12 of it>`. A library
file's name without its extension is its machine (as `needs.machine` always
read it), so the arcade gets phase 6 without hashing: `dumps.identify`,
`of_file` and `owned` find a file's game by its name. A set's region comes from
its tags ("(World 910522)", "(US set 1)"); its name is the parent's unless a
set sold worldwide, in America or in Europe has one. MAME's names that give a
game several ways ("Gran Trak 10/Trak 10/Formula K") join by each part longer
than a numeral.

Trial on rime's data on 2026-12-15, read-only, with the 0.289 list: on the
Arcade 1,686 of the 4,698 games joined Wikidata (1,532 by label, 94 by alias,
36 by another language's name, 24 by main title); 1,579 of the 2,008 Wikidata
arcade games are dumped and 429 have no known dump. The best known of those
are PC-based and recent machines MAME doesn't list (Tekken 7, Street Fighter
IV, BlazBlue), early discrete-logic games it doesn't run (Computer Space, Space
Race, Death Race), Sonic Blast Man, which MAME marks mechanical, and ports
Wikidata files under arcade (Doodle Jump, Tux Racer, Um Jammer Lammy). Neo
Geo: 139 of 148 dumped; of the 8 left, 5 are homebrew (Last Hope, Gunlord, NEO
XYX, Razion, Fast Striker), MAME has Battle Flip Shot as Flip Shot and Idol
Mahjong Final Romance 2 only as a bootleg, and its Neo Geo has no Magical Drop
(only II and III). Of rime's 2,456 arcade files, 1,099 were already
matched to the game their machine names; 50 unmatched gain one (Killer
Instinct, Puzzle Bobble 4, Street Fighter Alpha 2) and 8 move, all to the right
game (Super Pac-Man from Ms. Pac-Man, Puzz Loop from Ballistics, PlayChoice-10
Contra from the PlayChoice-10 item); none lose theirs. Writing the games takes
0.25 s, joining the Arcade 0.56 s, and its dump-only list 51 ms, 26 of them
leaving out the 2,227 games you have.

### Phase 8 as built

`names.refresh` reads the `rdb` as before, then the dump lists, joins their
games (`dumps.link`), and only then writes the system's names: from
`dumps.search_names` where `dumps.kept` (a trusted system whose lists hold
dumps, MAME's included), else from the `rdb` (`names.collapse`), so computers
search as before. Where the doc said rows made from `titles`, the code keeps
one row per name a game was sold under, not one per game: `known_names` is
keyed `(system, key)` and three other readers look a game up by its name's key
(the set merge's `qid_of` and `publisher_of`, **Add it to Wikidata**'s
`newitem.libretro_row`, the owned-name filter in `app.known`), and a row per
name keeps "Panel de Pon" a first-tier hit. A new column, `known_names.title_id`,
says which game a row is; its `qid` is that game's (`titles.qid`), not joined
again by `names.link`, which now only widens such a row's search text with its
Wikidata game's names and adds the catalogue games no row has. Search shows a
game once, by its Wikidata game or else by its `title_id`, and a card for a
game only the lists know carries its page key (`ref`), so it opens
`#/item/<system>/d-...`; one a library file is a dump of is left out
(`dumps.owned_titles`, kept until the library, its hashes or the lists
change). Where two games share a name, the one joined to Wikidata, then the
one sold as is, then the one with more dumps keeps it.

The rows take their languages and size from the dumps that carry each name.
The `rdb` stays for what the lists lack, by name key: fan translations
(`fan_langs`, which `unreadable_sql` reads) and enhancement chips (Inside the
cartridge with no library), and the year and makers when the game has none.
When a game is joined again without the `rdb` being read (the catalogue read
again, MAME's list read), the rows are made again and those facts carry over
from the rows they replace. Left out, besides prototypes, demos and Retool's
non-games: promotional discs and cheat discs (Action Replay, GameShark, Code
Breaker, Xploder), which `_kind` makes demos and no game by their names
(45ea65c1) and Sony's serials (7f1c68d1). Where the doc said to bump
`names.READING`, which would download every system's `rdb` again, the code
bumps `dumps.LINKING` to 2: each system's games are joined again once at the
next names pass and its names made from them, with no request, the `rdb`'s
facts carrying over from the rows already there.

Timed on a copy of rime's database on 2026-12-15, in rime's container, with
the code before and after (median of five, `app.known` with its cards):
`mario` 550 ms before, 554 after; `zelda` 273 and 209; `tetris` 574 and 581;
`super` 3,123 and 3,089; `pac` 3,714 and 3,657; `panel de pon` 119 and 126; a
typo, `zeldo`, 91 both. `names.search` alone takes 2 to 44 ms either way; the
rest is building cards. Live after the deploy, over HTTP from the desktop
(median of five, the network included): `mario` 0.70 s before, 0.55 after;
`zelda` 0.27 and 0.19; `tetris` 0.55 and 0.56; `super` 2.89 and 2.45; `pac`
3.45 and 3.28. The names fell from 96,623 to 91,296, and making them
from the lists takes 0.3 s a system (2.2 s for the Arcade's 5,605). What a
search finds changes as intended: "zelda" no longer lists the Satellaview
broadcasts and GoodTools' names the SNES `rdb` carries, nor a Japanese
release apart from its game ("Zelda no Densetsu: Kaze no Takt" is The Wind
Waker); "pokemon" lists 31 games, not 59, losing hacks the `rdb` carries
(Pokemon Jade and Pokemon Scarlet Version on the GBC) and other regions' names
of games already listed ("Pokemon - Version Rubis"), and its games only the
lists know (Pokemon Crazy Drummer on the Mega Drive) now open their pages.

Two bugs found on the way, filed on their own since they matter today:
GoodTools' `[h]` and `[p]` tags were not skipped by `names.parse_name` (fixed),
and an "unreleased" Wikidata item could take a retail game's dumps (fixed);
6f3225a5 and ad3bbb59.

### Computers' files named by TOSEC, as built (2026-12-17)

Computers' lists are still not read as dumps: they are partial, and say nothing
of which games exist. They do say what a file is. `tosec.py` reads TOSEC's DATs
from the DAT folder (loose, or the pack's `.zip`), keeps the rows whose sha1 a
library file has (`file_names`), and from them names the file, matches it and
says which disk or side it is. Its docstring has the rules.

Measured on the owner's Commodore 64 library (13,027 files, TOSEC 2025-03-13,
560,032 C64 sha1s; the pack is 100 MB, read in 1.2 s on the desktop):

| | Before | After |
|---|---|---|
| Files named by a list | 0 | 11,738 (90%) |
| Matched to a Wikidata game | 1,658 | about 4,200 |

Of the 11,738, 7,090 are games (4,364 titles) and 4,648 are something else:
3,638 disks of collections (most of one 1996 CD), 657 compilations, demos, tools
and music. What no list names is mostly pieces of programs (`01.p00`, `Map5b.p00`).

GameBase64 was turned down: gb64.com allows its data's use elsewhere only with
written permission.

**Folders (2026-12-18).** The Spectrum's 8,508 games, most of the Amiga's and
some of the others' are folders of files (a tape, a disk, snapshots), which were
passed over as having nothing to hash. Now every file in one is hashed
(`folder_files`), and the folder goes by the one TOSEC lists under its own title.
On the owner's library, 33,248 files in 9,441 folders:

| | Named by TOSEC | Matched before | After |
|---|---|---|---|
| Amiga | 552 of 582 | 306 | 407 |
| ZX Spectrum | 7,283 of 8,508 | 1,746 | 1,797 |
| Commodore 64 | 11,797 of 13,027 | 4,192 | 4,279 |
| Apple II | 1,227 of 1,360 | 148 | 150 |

**Copies (2026-12-18).** Naming showed how many files are one game: 1985: The Day
After seven times, 1942 three times. `copies.py` groups them (its docstring has
the rules) and a shelf shows one card, with a setting to show all. A Wikidata
match alone is not enough to call two files copies: Robopon 2's Cross and Ring
are one item, and seven Spectrum games called Alien match the one Wikidata
knows. The title must agree too, and no list or publisher may say otherwise. On
the same library 3,130 of 33,311 files are copies, 2,790 of them on the C64.

**Pieces (2026-12-18).** Those pieces of programs are files somebody copied off
disks one by one. TOSEC lists whole disks, so no list will ever name them, but the
disks are here too: `cbmdisk.py` reads each image's directory and `pieces.py` finds
which disk holds the very bytes of a loose file. On the same library (8,844 disk
images, 3,719 loose files that hold one program) 124 are pieces: 60 of Defender of
the Crown, 51 of Space Taxi, 13 of five others. Being on a disk is not enough. Of
the 242 loose files no list names that are on one, 114 can be started by
themselves, and are mostly whole games on a collection's disk or filling another
game's: the load address tells them apart. 29 files called `MAP1B` to `MAP6E` are
on no disk here and stay.

**Collections (2026-12-18).** After that, 4,250 of the 10,093 cards were still the
numbered disks of 13 collections, 3,082 of them one 1996 CD's. Three rules, all
under the same setting, bring the C64 to about 5,850 cards:

- The sides and disks of one set are copies (copies.py): 20 Games, six files.
- A disk nothing calls a game, nine tenths of whose bytes are one game's files, is
  that game's copy (`pieces.twins`): C64CD'96 Disk 0575 is Space Taxi. It goes by
  bytes, as by number of files a disk with a second, one-file game passes too.
  Three of the files must be no other game's: Infocom's games share an interpreter.
- The rest of a collection is one card (`series.py`) that opens its list. They are
  not hidden outright: 2,670 of 4,205 such disks share no file with a game here,
  so a game may be on them alone.

To come: an install without the pack still shows file names. The pressing should
carry the names (sha1, name, category), with credit to TOSEC (decided 2026-12-18).

## Left open

- **Redump's terms.** Its downloads page states no licence. Each install
  reads the DATs itself and publishes nothing, so this only matters if a
  shared file ever carries Redump data; the corrections file should carry
  only hashes, qids and our own judgments.
- **How many "No known dump" games are real.** The task note's split (wrong
  platform, compilation, cancelled, Japanese title, Game Boy on GBC) was
  hand-sorted for five systems. After phase 2, the remaining group per
  system is the list to review, and the first input to 840e81ce.
- **Dump-only games' fame.** They have no sitelinks, so they sort by name.
  Whether some other signal (release count, regions) is worth it waits until
  they are on screen.

## Sources

- libretro-database: [README](https://github.com/libretro/libretro-database)
  ("Precedence", "Sources"), folder listings of `metadat/no-intro`,
  `metadat/redump`, `metadat/tosec`, `metadat/mame` and `rdb` through GitHub's
  contents API, and the DATs and `rdb` files named above, all 2026-12-14.
- No-Intro: [DAT-o-MATIC terms](https://datomatic.no-intro.org/terms.html),
  2026-12-14.
- Redump: [downloads page](http://redump.org/downloads/), 2026-12-14.
- Retool clone lists: NES (No-Intro) and PS2 (Redump) lists and the folder
  listing of [retool-clonelists-metadata](https://github.com/unexpectedpanda/retool-clonelists-metadata).
- Wikidata: Q67387683, Q106936768 and Q840308 read with `wbgetentities`.
- Code: `linernotes/names.py`, `clones.py`, `store.py`, `history.py`,
  `follow.py`, `wiki/wikidata.py`, `app.py` (`_missing_where`, `missing`,
  `known`), `cartridge.py`, `needs.py`, `systems.py`.
- Task notes: 8cadcb0e (the measured table from 2026-12-13), 840e81ce.
