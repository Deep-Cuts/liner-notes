# A shared data pack: the monthly pressing

Designed 2026-12-15. Question: every install of Liner Notes fetches its whole
history itself. A first sync is about 5,700 Wikimedia requests and 2 to 2.5
hours (`docs/research/fetch-priority-and-pacing.md`), pictures come one every
2 s from raw.githubusercontent.com, the app is nearly empty until that data
arrives, and every install repeats the same load on the same sites. On
2026-12-15 the owner decided to build the data once a month and host it for
every install, in the public repository
[Deep-Cuts/pressings](https://github.com/Deep-Cuts/pressings). This note says
what a monthly pack (a **pressing**) holds, how it is laid out, how an install
merges it without losing its own pins and corrections, where it is built, what
the first run looks like, how every source is credited, and how to build it in
small steps.

**Revised 2026-12-16:** [masters.md](masters.md) supersedes this note's
monthly build (section 5, where it runs, publishing), takedowns' home
(section 8) and where frames come from (section 9). The data now lives as
text in the private `Deep-Cuts/masters`, is kept current by a yearly
rotation, and a pressing is packed from it. The format and the merge are
unchanged.

Read against `main` at 9be77e8. Numbers marked "measured" come from NES data
read on 2026-12-15 with the repo's own code (`history.refresh_catalog`,
`history.refresh_facts`, `history.refresh_articles`, `dumps.read`) into a
throwaway store, then written out as pack files and compressed: 21 requests in
all (2 SPARQL queries, 14 Wikidata API calls, 3 Wikipedia articles, 2 GitHub
files), with a User-Agent naming Liner Notes and this repository. Numbers
marked "estimate" are extrapolated from those and from the counts in
`welcome.py` and the research notes; phase 3 replaces them with a real build.
Nothing here changes code.

## In short

- **A pressing is a GitHub release** of Deep-Cuts/pressings, tagged by month
  (`2027-01`): a small `index.json`, one `shared` file, and two files per
  system (its data, its Wikipedia articles; a third for Picture Disc's frames
  from phase 8), plus `CREDITS.md` and `LICENCE.md`. About 120 files for the
  59 systems Liner Notes knows, 180 with frames; GitHub allows 1,000 per
  release and states no limit on total size or bandwidth.
- **Gzipped JSON lines, not SQLite.** On NES's dumps, JSON lines took 612 KB
  gzipped against 718 KB for a gzipped SQLite file (measured), it streams
  with the standard library, and it keeps the pack's schema apart from the
  store's. A pack file can't be attached as a database anyway until it is
  unpacked.
- **About 70 MB for every system, about 25 MB for a 12-system library**
  (estimate); NES is about 0.9 MB of data and 2.6 MB of articles. Wikipedia
  text is about 70% of it.
- **The pressing is a source, never an override.** Its merge writes only the
  tables a source read writes today, newer wins per source, and every merge
  ends in `corrections.apply` as a catalogue read does. Pins, corrections,
  stamps, needs and everything else of the user's are never touched.
- **Integrity by sha256 in the index, HTTPS and immutable releases.** No
  signing key in format 1: the standard library can't check Ed25519, and the
  key would sit with the same account that publishes. Article HTML is reduced
  again through `wikipedia.reduce` on merge (about 1 ms an article, measured),
  so a pack can't bring a tag the app wouldn't keep.
- **Built by GitHub Actions in Deep-Cuts/pressings**, monthly, one job per
  system with `max-parallel: 1` so Wikimedia sees one stream, starting from
  the previous pressing so a month reads only what changed (about 3,500 to
  6,000 requests, 2 to 3 hours, estimate). Published with the workflow's own
  token; nothing is committed. The same command runs on the desktop under
  Switchyard for the first full build or a month Actions can't do.
- **First run takes a minute, not two hours.** The pressing needs no
  Wikimedia contact; after it, an install asks only for what it lacks, so
  routine traffic drops to the hundreds of requests a month. Offline or with
  the host down, today's per-install fetching runs as before.
- **Credit per source in every release and in the app**, each article still
  signed with its title, revision and licence, and a takedown page whose
  entries stay out of every later pressing.
- **Pictures come later and in order:** Picture Disc's captured frames, then
  (after the owner's lawyer) small libretro copies, then full size from the
  source on demand as today. Full-size third-party art is never in a pressing.
- **Nine phases and one owner task**, filed in Waybill (section 11).

## 1. Recorded decisions

Made by the owner on 2026-12-15; recorded here, not reopened.

- **In the pack, with credit and licence per source:** Wikidata's catalogue,
  credits and external IDs (CC0); Wikipedia article text, each article signed
  with title, revision and licence as game pages already are (CC BY-SA 4.0;
  the pack file is CC BY-SA, the code stays MIT); libretro-database names and
  years (CC BY-SA 4.0); No-Intro dump lists (free to publish,
  [their terms](https://datomatic.no-intro.org/terms.html)); Redump dump
  lists ([redump.info/about](https://redump.info/about): "This information
  is considered public domain to be used however people see fit"; the admin
  also gave bundling permission on the forum in 2018); Retool clone lists
  (BSD 3-Clause, its notice kept); facts extracted from MAME's `-listxml`;
  and the index of which libretro-thumbnails picture names exist (names
  only).
- **Redump moved** from redump.org to redump.info on 2026-06-20, and
  redump.info's robots.txt disallows `/datfile/`, `/downloads/*` and `/api/`.
  The build never crawls them: it keeps reading libretro-database's
  `metadat/redump` copy, as `dumps.py` does now. An account's authenticated
  export is a later option (Left open).
- **IGDB is not in the pack.** The Twitch Developer Services Agreement
  forbids keeping copies past 24 hours without written authorisation and
  forbids re-syndication; bulk dumps are for IGDB Data Partners only. IGDB
  stays bring-your-own-key per install, with its visible "Data from
  IGDB.com" link. Asking partner@igdb.com in writing is the path to change
  this, and the owner sends it, not an agent.
- **Pictures, in this order:** (1) frames captured by the public Picture Disc
  suite (Deep-Cuts/picture-disc, designed in parallel: frames keyed by
  verified dump hash, native resolution, several takes per game, published
  by that suite); (2) small copies, about 200 px, of libretro-thumbnails
  pictures with a credit on each, only for games no capture covers; (3) full
  size fetched from the source on demand, as today. A takedown page, and
  anything taken down stays out of every later pack. Full-size third-party
  art is never in the pack. The owner consults a lawyer before the small
  copies ship, so they come in a later phase than the data. This reverses
  local capture's "never shared" (docs/design/local-capture.md) for Picture
  Disc's frames.
- **After the pack, an install asks only for what the pack lacks** (games not
  in it, newer Wikipedia revisions through the existing 50-titles-a-call
  revision check), so routine traffic drops to the hundreds a month.
- **The monthly build may pace faster than an install.** Wikimedia publishes
  200 requests a minute for an unauthenticated client with a compliant
  User-Agent; the build still sends one request at a time to the Action API.

## 2. What a pressing holds

Each row is a table an install fills today, and the code that fills it.

| Source | Store tables | Filled today by | Licence | In a pressing |
|---|---|---|---|---|
| Wikidata catalogue (three to five SPARQL queries a system) | `catalog`, `catalog_state` | `history.refresh_catalog`, `wikidata.catalog` | CC0 | yes, without `dumped` and `fixed` (local) |
| Wikidata credits, dates, external IDs | `items`, `labels` | `history.refresh_facts`, `wikidata.describe` | CC0 | yes, for every catalogue game, not only matched ones |
| Wikidata studios and machines | `studios`, `machines` | `studios.py`, `machines.py` | CC0 | yes, in `shared` |
| Wikipedia game articles | `articles` | `history.refresh_articles`, `wikipedia.fetch` | CC BY-SA 4.0 | yes, with title and revid per article |
| Wikipedia machine and year articles ("1991 in video games") | `articles`, `machines.infobox` | `machines.py`, `years.py` | CC BY-SA 4.0 | yes, in `shared` |
| Wikipedia hidden-gem search, category needs | `gems`, `needs_found` (wikipedia) | `gems.py`, `needs.py` | CC BY-SA 4.0 | yes, in `shared` |
| No-Intro and Redump DATs (libretro-database `metadat/`) | `dumps`, `dump_state` | `dumps.read` | No-Intro terms; Redump public domain statement | yes, parsed rows, with `grp` |
| Retool clone lists | `titles`, `title_parts` (grouping) | `clones.load`, `dumps.group` | BSD 3-Clause | yes, as the groups they gave (`grp`, kind, parts) |
| libretro-database `rdb` (names, years, makers, genres) | `known_names`, `titles` years and makers | `names.refresh` | CC BY-SA 4.0 | yes |
| MAME `-listxml` facts | `dumps`, `titles` (arcade, Neo Geo), `needs_found` (mame) | `mame.keep`, `needs.py` | MAME is GPL-2.0 or later; only facts are kept | yes |
| libretro-thumbnails picture names | `boxart`, `boxart_regions` (derived) | `boxart.names` tree listing | names only | yes, the name index; installs derive their own `boxart` |
| Picture Disc frames (`Deep-Cuts/picture-disc-frames`) | `<data>/frames/` (no table) and `pressed` | `pressing.merge_frames` (phase 8) | Picture Disc's terms: text CC0, frames credited, no licence claimed | from phase 8, in their own file |

Derived on the install, never shipped: `matches`, `catalog.dumped`,
`titles.qid` and `work_qid` (the joins, `dumps.link`, 0.16 to 0.56 s a system
as built), `known_names` joins, `article_tags`, `ranks`, `boxart`. Shipping
the inputs keeps one joiner, and corrections apply to its output as they do
now.

### Not in a pressing

- **IGDB**, anything from it (section 1).
- **Full-size third-party art**, ever. Small copies only from phase 9.
- **The shared corrections list.** It ships with the app and is read monthly
  from liner-notes' own `corrections/` (`corrections.fetch_shared`), with its
  own review on GitHub issues. The pressing carries sources as they are; the
  list corrects them on each install. That is what answers the README's old
  worry that a shared dataset "would have handed Wikidata's mistakes to every
  install": a mistake in a pressing is fixed by the same correction that fixes
  it in a first-hand read.
- **Anything of a user's**: library paths, pins, stamps, needs, requests,
  devices.

## 3. Layout and format

### Files of a release

```
index.json                 the release's table of contents (uncompressed, about 15 KB)
shared.jsonl.gz            labels, studios, machines, year articles, gems, Wikipedia needs
nes.jsonl.gz               the NES's catalogue, credits, dumps, titles, rdb names, picture names
nes.articles.jsonl.gz      the NES's game articles
nes.frames.tar             Picture Disc's frames for the NES's titles (from phase 8)
... two files for each system with any source ...
CREDITS.md                 every source: what was taken, from where, which version, its licence
LICENCE.md                 the pack's licence (CC BY-SA 4.0) and the freer terms of its parts
```

`index.json`:

```json
{"pressing": 1, "tag": "2027-01", "built": "2027-01-02T09:14:00Z",
 "app": "liner-notes@<commit>", "min_app": "0.2.0",
 "sources": {"wikidata": {"licence": "CC0-1.0", "url": "https://www.wikidata.org"},
             "libretro-database": {"licence": "CC-BY-SA-4.0", "commit": "<sha>"},
             "mame": {"licence": "GPL-2.0-or-later (facts only)", "release": "mame0284"}, "...": {}},
 "files": [{"name": "nes.jsonl.gz", "system": "nes", "part": "data", "format": 1,
            "sha256": "<hex>", "bytes": 951204, "rows": {"catalog": 1225, "dumps": 13296},
            "read_at": {"wikidata": 1798790400, "no-intro": 1798794000}}],
 "withdrawn": [{"kind": "article", "key": "Some title", "day": "2027-01-04", "ref": "#3"}],
 "withheld": {"nes": "0fa1a98dd65c 405906c9d5be"}}
```

`withheld` names the adult games each system's files leave out, by the first 12
characters of the sha1 of their Wikidata item or their group in the dump lists.
An install that holds one keeps its own rows of it, so a merge neither brings a
hidden game back nor takes away one the owner said is not adult.

A data file is one JSON object a line. The first line is a header (`{"pressing":
1, "tag": "2027-01", "system": "nes", "part": "data"}`; `shared`'s system is
null); each row after it names its table in `t` and carries the store's column
names (`{"t":"catalog","qid":"Q…",…}`). An article row carries `title`,
`revid`, `lead`, `sections` and `words`, which is everything the signature on a
game page needs.

As built in phase 1 (`linernotes/pressing.py`, `TABLES` is the one definition
the writer and the reader share):

- Columns the store keeps as JSON text (`aliases`, `others`, `facts`,
  `infobox`, `sections`) are plain JSON in the pack, and `catalog.places` is a
  list of ids, so the pack's fields don't follow the store's encodings.
- A row read at its own time carries it: `items`, `labels`, `studios` and
  `machines` their `fetched_at`, `articles` their `fetched_at` and
  `checked_at`. The merge weighs each row by its own time, since a build that
  starts from last month's pressing reads only what moved; a row without one
  takes its file's `read_at` for that source. The catalogue has no time per
  row: it takes `read_at.wikidata`, the system's catalogue read.
- `sources.wikidata` names the readings the build used (`catalog_reading`,
  `identifiers_read`, as `wikidata.py` numbers them), so an install whose
  reader asks for more reads that again itself (section 4).
- A catalogue row is written as the source gave it: what corrections replaced
  (`catalog.fixed`) is put back before it is written, so a pressing exported
  from a corrected store carries Wikidata's values, never the corrections.

As built in phase 2 (the same `TABLES`):

- A system's data file carries its dump lists as read: `dumps` (each dump with
  the clone group its lists give it, `grp`, never a `titles.id`), `titles` (one
  a group, with what corrections replaced in `titles.fixed` put back, and no
  game a correction made, `apart:...`), `title_parts` (by the compilation's
  `grp`) and one `dump_state` row with the files read (their blob shas, or
  MAME's release). Their time is `read_at.dumps`.
- `known_names` rows are libretro-database's names for the system
  (`names.collapse` of its rdb: key, title, year, makers, languages, fan
  languages, chip, size), never `qid` or `title_id`. Where the system's dump
  lists are read they give what the lists lack (fan translations, chips, a
  year), as the rdb does in a names pass. Their time is `read_at.names`.
- `art_repos` and `art_names` are the picture-name index: each
  libretro-thumbnails repository the build read, then each of its names by
  kind (box, title, snap), a link given as the file it leads to (`target`, in
  the same folder). Their time is `read_at.pictures`. A tree GitHub's trees
  API cuts short (it stops at 100,000 entries; the C64's `Named_Snaps` has
  119,217) is read whole through git instead: one shallow clone of the
  repository's trees with no blobs (`pressbuild.git_trees`), so the build
  needs `git`, which Actions and the desktop have.
- `shared` adds `needs_found` (MAME's and Wikipedia's, by `source`) and `gems`
  (title, snippet, fetched, why, why_rev; never `warmed` or `shown`), timed by
  `read_at.mame`, `read_at.wikipedia-needs` and `read_at.gems`.
- `sources` names the readings the build used beside Wikidata's:
  `libretro-database.names_reading` and `dumps_reading` (`names.READING`,
  `dumps.READING`), and `mame.release` and `mame.reading`
  (`needs.MAME_READING`). The joins' versions (`dumps.LINKING`, 6 at phase 2,
  and `names.LINKING`, 3) are not in a pressing: the joins are the install's,
  made by its own code.
- Validation by form: sha1s are 40 small hex digits, crc32s 8, a dump's source
  is `no-intro`, `redump` or `mame`, a group never starts `apart:`, a picture
  name is a `.png` with no folder in it, a need and its level are ones
  `needs.py` knows. A dump or name row in `shared`, a need or gem in a
  system's file, or a row naming another system is skipped and counted.

### One file per system, and a shared one

- **Per system**, because an install follows a handful of systems and should
  download only those. The articles get their own file so the catalogue,
  credits and dumps (about 0.9 MB gzipped for NES, estimate) land and light
  up the app before the larger text (about 2.6 MB for NES, estimate).
- **A game on several systems** has its article in each of their files. The
  merge skips an article whose revid it already has, so the store holds it
  once; the duplication costs download only (Left open, with deltas).
- **`shared`** holds what every system points into: the labels of people and
  companies credits name, studios, the machines and their articles, the year
  articles, the hidden-gem candidates and the needs read from Wikipedia's
  categories.
- About 120 assets a release, 180 once frames come: well under GitHub's
  1,000, and each far under its 2 GiB a file.

Masters (docs/design/masters.md section 3) keeps these same rows as text:
uncompressed, the header without its tag, rows sorted by table and key, the
read times and sources in `data/state.json`. `press export --text` writes
that tree and `press pack` makes a pressing of it, byte for byte the same
each time; an install can't tell a packed pressing from a built one.

### JSON lines, gzip

Measured on the NES (2026-12-15), the same rows written both ways, in bytes:

| Table | Rows | SQLite | SQLite gzip | SQLite xz | JSON lines | JSON lines gzip | JSON lines xz |
|---|---|---|---|---|---|---|---|
| catalog | 1,225 | 200,704 | 68,206 | 58,528 | 325,770 | 58,382 | 48,668 |
| items (the 50 best known) | 50 | 65,536 | 8,459 | 7,360 | 59,378 | 7,461 | 6,696 |
| labels | 271 | 20,480 | 6,312 | 5,772 | 18,189 | 4,704 | 4,320 |
| articles (3) | 3 | 94,208 | 25,108 | 22,488 | 86,567 | 24,641 | 22,276 |
| dumps | 13,296 | 2,084,864 | 718,103 | 554,376 | 3,428,661 | 611,609 | 510,352 |
| titles | 3,309 | 311,296 | 104,794 | 86,992 | 676,038 | 89,286 | 79,636 |
| title_parts | 117 | 8,192 | 1,886 | 1,792 | 4,533 | 1,114 | 1,140 |

The three articles were Tetris (6,707 words), Lagrange Point (281) and
Higemaru Makaijima (970): about 9 to 11 bytes of reduced HTML a word, gzip to
about 29%.

Recommendation: **JSON lines, gzip level 9.**

- Smaller than SQLite on every table that matters (15% on dumps, measured).
- Streams: `gzip.open` and `json.loads` a line at a time. 17,830 NES rows
  (773 KB gzipped) parsed in 44 ms here (measured). SQLite would have to be
  unpacked to a file before `ATTACH`.
- The pack's fields are a public format of their own, versioned apart from
  the store's columns, which change often (`Store.__init__` has over 20
  `ALTER TABLE`s). One module maps the one to the other.
- Text like the shared corrections list: readable, diffable, checkable with
  `zcat | head`.
- **gzip over xz:** xz saves 10 to 17% (measured above), but the README
  supports a bare `python3` 3.11 or later, and some Python builds lack the
  `_lzma` module, while `zlib` is always there. If size ever matters more,
  xz is a format change the index can announce (section 4).

### Sizes

| Part | Rows | Gzipped | Basis |
|---|---|---|---|
| NES, data file | 1,231 games, 13,296 dumps, 3,309 titles, 2,981 rdb names, 44,190 picture names | 1.69 MB | measured, 2026-12-25 first full build |
| NES, articles file | 1,010 articles | 2.75 MB | measured, 2026-12-25 first full build |
| All 59 systems, data files | 45,240 catalog rows (26,779 distinct items), 45,238 item rows, 152,093 dumps, 85,759 titles, 130,736 rdb names, 514,372 picture names across 57 repos | 29.9 MB | measured, 2026-12-25 first full build |
| All 59 systems, game articles | 33,234 article rows (17,679 unique game articles) | 105.1 MB | measured, 2026-12-25 first full build |
| `shared` | 57 machines, 1,687 studios, 13,134 labels, 125 articles, 18,060 needs, 361 gems | 1.46 MB | measured, 2026-12-25 first full build |
| **Every system (`full`, without TOSEC)** | **119 files** | **136.5 MB** | measured, 2026-12-25 first full build (`136,455,956` B) |
| TOSEC computer files (10 systems) | 543,341 files | 17.1 MB | measured, packed from masters (`17,115,617` B) |
| **Every system (packed from masters, with TOSEC)** | **130 files** | **153.6 MB** | measured, 2026-12-25 first full build (`153,559,084` B; 672.4 MB uncompressed in `masters/data/`, largest file `c64.tosec.jsonl` at 39.2 MB, largest articles file `ps3.articles.jsonl` at 32.8 MB) |
| **A 12-system library** (`nes, snes, n64, gb, gbc, gba, megadrive, mastersystem, psx, ps2, arcade, c64` + `shared`) | **25 files (26 with C64 TOSEC)** | **49.6 MB (59.5 MB with C64 TOSEC)** | measured, 2026-12-25 first full build |

For comparison, an install today downloads up to 77 MB of `rdb` files, 24.7 MB
of DATs and a 20 MB MAME list zip from GitHub for the same systems (catalogue
design), besides its 5,700 Wikimedia requests.

## 4. Merging into an install

`linernotes/pressing.py` reads a file and merges it, one transaction per file,
the way `history.refresh_catalog` writes a catalogue:

1. Check the file's sha256 against the index; refuse it whole on a mismatch.
   A file whose sha256 the `pressing` setting already holds was merged and is
   skipped.
2. Read the header; refuse a format newer than this version knows, or a header
   that names another file than the index's entry.
3. For each source in the file, compare the index's `read_at` with what the
   install holds, and keep the newer:
   - `catalog`: when the pack's read is newer than `catalog_state.fetched_at`,
     replace the system's rows as `refresh_catalog` does (keeping `dumped`,
     resetting `linked_at`), and set `fetched_at` to the pack's read time, not
     now, so the age of the data stays true. A catalogue read with an older
     `catalog_reading` than the install's is marked `reread`, so the install
     reads it again for what that reading lacks.
   - `items`, `labels`, `studios`, `machines`: per row, when the local row is
     missing or its `fetched_at` is older than the pack's read.
   - `articles`: per title, when missing or the pack's `revid` is higher;
     `checked_at` becomes the pack's read time, and `fetched_at` the time of
     the merge, because `techniques.index` reads the articles fetched since its
     last pass and would miss an article dated a month back. An article the
     install holds at the same revision takes the pack's `checked_at` when it
     is later. The HTML goes through `wikipedia.reduce` again before it is
     stored: the stored form is turned back into the Parsoid form `reduce`
     reads (a Wikipedia link as `rel="mw:WikiLink" href="./Title"`, a link out
     as `mw:ExtLink`, no other attribute), so a stored article reduces to
     itself or a tidier copy and a forged one keeps only what `reduce` would
     keep from Wikipedia. Measured on rime's store on 2026-12-15 (read only):
     823 of 840 NES articles came back unchanged; the other 17 lost only
     empty paragraphs, a doubled space or a heading with nothing under it.
     Exporting the NES (1,229 games, 897 credits, 815 articles: 145 KB of
     data and 2.4 MB of articles gzipped, 135 KB shared) took 0.7 s and
     merging it into an empty store 3.7 s, its catalogue identical to the
     source's; the SNES was 0.6 s and 3.5 s.
   - `dumps`, `titles`, `title_parts`: when the pack's `read_at.dumps` is
     newer than `dump_state.fetched_at`, through `dumps.keep_into`, the body of
     `dumps._keep` inside the file's transaction (update by `(system, grp)`,
     `gone_at` for titles gone, the local `titles.id` kept, since
     `known_names.title_id` and requests point at it, corrections applied).
     `dump_state.fetched_at` is the pack's read and `linked_at` is reset. Lists
     read by an older `dumps_reading` are kept and marked to read again.
   - `known_names`: when `read_at.names` is newer than
     `known_state.fetched_at`, through `names.keep_into` (`names._keep`'s
     body), with the pack's read time.
   - `art_names`: per repository, when `read_at.pictures` is newer than
     `art_names_state.read_at`; the system's `boxart_state` is reset so its
     covers are picked again from the index, with no request, and the
     pictures libretro lacked for the system's games (and its games you
     don't have) are forgotten, so they are looked for again under the new
     names. Only those the index has cost a request.
   - `needs_found` (shared), per source, when newer than the source's state
     setting (`needs_wikipedia_read`, `needs_mame_read`), as `needs._replace`
     does; `gems` when newer than `gems_read`, keeping each gem's `warmed`,
     `shown`, and its `why` unless the pack's comes from a newer revision.
4. End in `corrections.apply(db, system)` inside the same transaction, as
   every source read does since corrections phase 1. Once a pressing's files
   are merged, each system whose catalogue, dumps or names moved is joined as
   a names pass joins it after reading (`pressing._join`, what
   `names.refresh` and `names.rejoin` do): `dumps.link` (with
   `corrections.apply_joins`), its names for search made from its games
   (`dumps.search_names`, the pack's rdb names giving what the lists lack),
   then `names.link`. Then its library games are matched again: with
   `history.match_system(store, system)` where the catalogue was replaced, as
   `history._catalogues` does after a first-hand catalogue read (pins are
   never touched; this note said `only_new=True` before phase 1, but a
   replaced catalogue can drop or rename the item a game matched), and with
   `only_new=True` where only the dumps moved, as the names job does. The
   caller ranks again (`Service.rerank`; `press merge` calls
   `ranking.rerank`). The merge first brings the store's readings and joins
   to this version (`names.settle`), so a fresh install doesn't download
   every rdb again to catch up a reading it never had.
   MAME's state (`needs_mame_read`) takes the pack's time and release only
   once the Arcade's and the Neo Geo's games from that release are merged
   too; until then the install reads MAME's list itself when it is due.
5. Record what was merged in a `pressing` setting (`{"tag": ..., "files":
   {name: sha256}, "merged_at": ...}`) and one line in the events log.

### What wins

The order of corrections section 3 is unchanged: **yours, then the shared
list, then dumps, then Wikidata.** The pressing is the dumps and Wikidata
layers, read by someone else. Concretely:

- **Pins** live in `matches` with `method = 'pinned'`; the merge never writes
  `matches`, and `match_system(only_new=True)` leaves pins alone.
- **Corrections** are re-applied after every merge; `catalog.fixed` and
  `titles.fixed` keep working because the merge writes the source values,
  exactly as a first-hand read would.
- **A newer first-hand read wins.** A game refreshed yesterday on its page
  keeps its newer article; next month's pressing replaces it only with a
  higher revid.
- **Never written:** `matches`, `corrections`, `stamp_overrides`,
  `need_overrides`, `not_interested`, `opened`, `requests`, `devices`,
  `cards`, `art` (the library's and fetched pictures), `igdb`, and settings
  other than `pressing`, the source states a first-hand read writes
  (`needs_mame_read`, `needs_wikipedia_read`, `gems_read`) and the reading
  and joining versions `names.settle` keeps.

### What the install still asks for

- A system the last merged pressing covers is not due for its own
  catalogue, credits or article reads while that pressing is under 45 days
  old: a month and a two-week grace for a late build. Past that, the
  install's existing schedule takes over.
- It still reads, as today: games no pressing has (a pin to an item outside
  every catalogue, a system no pressing covers), a page opened past its check
  age (one request, 50 titles a call when a refresh runs in bulk), Refresh
  when a person presses it, and IGDB with the user's own key.
- Routine traffic after the first month: the hundreds of requests a month
  (estimate) the research note gave for steady state, now without the first
  sync in front of it.

### Versioning and schema

- **Releases** are tagged `YYYY-MM`; a fix or a takedown between months is
  `YYYY-MM.1`. Installs follow GitHub's `latest`, read through
  `https://github.com/Deep-Cuts/pressings/releases/latest/download/index.json`,
  which redirects to the newest release's asset without touching
  api.github.com's 60-an-hour limit. The index names its tag, and every file
  after it is fetched from that tag, so a release published mid-download
  can't mix two months.
- **Format numbers.** `pressing: 1` in the index and each header. Adding a
  table or a field is not a new format: a reader skips tables and fields it
  doesn't know and counts them, as the shared list skips unknown kinds. A
  change an old reader would misread (a field's meaning, a key) is format 2;
  for six months a release carries both (`nes.jsonl.gz` and
  `nes.f2.jsonl.gz`), and an install reads the highest it knows. `min_app`
  in the index lets an old install say "this pressing needs a newer Liner
  Notes" in the events log and keep fetching for itself.
- **The store's own migrations** stay in `Store.__init__`. When a new column
  arrives, `pressing.py` fills it from a pack field when the pack has one; an
  older pack leaves it at its default, and `catalog_state.reread` asks for it
  as today.

### Integrity

- **sha256 per file** in the index, checked before a single row is read.
- **HTTPS** to github.com and its release host.
- **Immutable releases** on the repository: once published, a release's
  assets and tag can't change, and GitHub records a release attestation that
  anyone can check with `gh attestation verify`. Installs don't check it
  (no standard-library Sigstore); it is there for people who want to audit.
- **No signatures in format 1.** The standard library has no Ed25519, so a
  signature would need a dependency, and the signing key would live with the
  same GitHub account that publishes. Left open if the threat changes.
- **Rows are validated, never trusted:** qids match `corrections.QID_RE`,
  sha1s are 40 hex digits, years fall in range (1900 to 2100), every value goes
  into SQL as a parameter, and article HTML is reduced again through the app's
  own allow-list (`wikipedia.KEEP`), so even a forged pack can't put a script
  on a page. A row whose key or a required field is bad is skipped; a bad
  optional field takes its default; a row in a system's file that names
  another system is skipped; a line over 8 MiB refuses the file. Each merge
  counts what it skipped in its report and its events line.

## 5. The monthly build

`python3 -m linernotes press build --from PREVIOUS --out DIR [--systems ...]`
reads every source for every system Liner Notes knows, with the repo's own
readers, so a pressing's rows are exactly what an install would have read.
It starts from the previous pressing and reads only what changed.

### What it reads, and at what pace

- **Wikimedia:** through `wiki/client.Polite`, one request at a time, the
  0.5 s floor, the 5 s pause after a slow Action API request, `maxlag=5`,
  Retry-After, a stop on 403, and its own daily ceiling (40,000) in place of
  an install's 10,000. One request at a time stays the rule for the Action
  API and the REST article fetches alike. The User-Agent names the pressings
  build, this repository and the owner's contact (Left open).
- **Catalogues:** two SPARQL queries a system, every month (37 s for the
  NES's pair, measured, the 5 s query-service pause included). Since
  2026-12-15 a third looks for games filed under a platform ranked below a
  preferred one, and two more read those by id when there are any (48 s
  for the NES's five).
- **Credits:** `wbgetentities` with `props=info`, 50 items a call, for each
  item's `lastrevid`; then the full read only for items that moved and the
  labels they name that `shared` lacks. Measured: 50 of the NES's best known
  games took 14 requests and 73 s (one items call, the rest labels; most
  took over a second and drew the 5 s pause).
- **Articles:** the 50-titles revision check `history.refresh_articles`
  already makes, then only moved revisions and new titles.
- **GitHub:** libretro-database's folder listings and only changed DATs and
  `rdb` files by blob sha (as `dumps.listing` does), Retool lists, MAME's
  latest release tag, libretro-thumbnails trees (one recursive tree a
  repository). In Actions these API calls use the workflow token: 1,000 an
  hour against 60 unauthenticated.
- **Never** redump.info's `/datfile/`, `/downloads/` or `/api/`, DAT-o-MATIC
  or thumbnails.libretro.com.
- **`withdrawn.tsv`** from the repository: every listed row is left out.

| | First full build | A normal month | Basis |
|---|---|---|---|
| Catalogue queries | 59 systems read (0 errors) | about 120 | measured for first build; 2 a system estimate for monthly |
| Credits | 26,779 unique items read | about 900 (700 lastrevid checks, about 200 re-reads) | measured for first build; estimate (15% moving a month) for monthly |
| Articles | 17,679 unique game articles + 69 shared fetched (0 failed) | 400 checks, 2,000 to 4,500 fetches | measured for first build; estimate (10 to 25% edited a month) for monthly |
| Machines, years, studios, gems | 57 machines, 1,687 studios, 361 gems | about 100 | measured for first build; estimate for monthly |
| **Wikimedia requests** | **19,740** | **about 3,500 to 6,000** | measured, 2026-12-25 first full build; monthly still estimate |
| **GitHub requests** | **349 (299.3 MB)** | not yet measured | measured, 2026-12-25 first full build |
| **Time** | **4 h 50 m (17,403.3 s)** | **2 to 3 hours** | measured, 2026-12-25 first full build; monthly still estimate |

A normal month costs Wikimedia about what one install's first sync costs
today, once, for every install there is.

### Phase 3 as built

`python3 -m linernotes press build --out DIR [--from PREVIOUS] [--systems
a,b] [--tag YYYY-MM] [--contact C] [--withdrawn withdrawn.tsv] [--work DIR]`,
in `linernotes/pressbuild.py`. It never publishes.

- **A store of its own.** The build reads into a SQLite store in a work
  folder (a temporary one unless `--work` keeps it), never an install's, then
  writes it out with `pressing.export`. With `--from`, the previous pressing
  is merged into that store first (`pressing.merge`), so each reader's own
  rules skip what is held and current. Every system is in the build's store
  at once: `--systems` defaults to every system with a catalogue, an rdb, MAME
  or pictures.
- **Wikimedia** goes through `wiki/client.Polite` with a gate of its own: the
  0.5 s floor (`client.MIN_INTERVAL_FLOOR`), the slow-request pause,
  `maxlag`, Retry-After and the stop on 403 as an install has them, and a
  ceiling of 40,000 a day (`pressbuild.CEILING`). The User-Agent is
  `LinerNotes-pressings/<version> (+https://github.com/Deep-Cuts/liner-notes;
  <contact>)`; the contact is `--contact` or `LINER_NOTES_CONTACT`, and the
  build refuses to run without one. The owner's choice of contact is still
  43da9f4a. A closed gate (`Unavailable`) stops the build; any other failure
  of one source for one system is reported and that source keeps what the
  previous pressing had, with its older read time, so an install reads it
  again itself when due.
- **What each source costs a build:**
  - the catalogue, every build (`history.refresh_catalog`, 2 to 5 queries a
    system);
  - credits: `wikidata.edited` (`wbgetentities props=info`, 50 a call) for
    every item held, then `history.refresh_facts` only for new items, items
    edited since they were read (Wikidata's `modified` against the row's
    `fetched_at`, so no new column), items with no label and items read by
    an older `IDENTIFIERS_READ`; labels read in the last 90 days are not asked
    for again. An item another system of the same build read is neither
    checked nor read again;
  - articles: `history.refresh_articles` with the build's start as `since`:
    the 50-titles revision check, then only moved and new titles;
  - names and dump lists: `names.refresh` with the build's start as `since`,
    the DATs read only when their blob sha moved (`dumps.read`). The rdb
    folder and Retool's clone lists are listed once a build (two contents
    API requests, `pressbuild.blobs`), and the index keeps what each system's
    pass read beside its DATs under `sources.libretro-database.blobs`
    (`{"gb": {"rdb/Nintendo - Game Boy.rdb": sha, "retool/Nintendo - Game
    Boy (No-Intro).json": sha}}`) with `dumps_linking`. A system whose rdb
    files, clone lists and DATs (`dump_state.files`) all kept the previous
    pressing's blobs, read by the same `names.READING`, `dumps.READING` and
    `dumps.LINKING`, is not read again (05902db0): its games and names are
    joined to the catalogue read this build (`names.rejoin`, no download)
    and marked read at the build's start, since they are the same blobs.
    Retool's lists count because they group the dumps (`dumps.group`). A
    listing that fails, or a pressing with no blobs, reads every system as
    before. MAME through `needs.read_mame`, which downloads the list only
    for a new release;
  - picture names: each repository's `Named_Boxarts`, `Named_Titles` and
    `Named_Snaps` trees, one request each (`read_pictures`). A git link's
    blob is the path it holds, so a link to a name in its own folder is
    resolved from its sha with no request; only a link holding anything else
    is asked for on raw.githubusercontent.com. A link to a link is followed
    to the file at its end; a link to nothing, or out of its folder, is left
    out;
  - shared: each machine (`machines._read_one`) and Wikipedia's input-device
    categories and the gem search when last read 20 days or more before the
    build (`pressbuild.MONTH`), the engineers' and the years' articles
    through the revision check, and the studios two games or more of the
    build's systems were developed by when not read for `studios.REFRESH`.
- **GitHub** goes through a `boxart.Gate`, with `GITHUB_TOKEN` sent to
  api.github.com only when it is set (`pressbuild.GitHub`). The build also
  reads libretro-database's and Retool's newest commits for the index and
  `CREDITS.md`, and Retool's `LICENSE`, which `CREDITS.md` reproduces in full.
- **`withdrawn.tsv`** (`--withdrawn`): tab-separated `kind, system, key, day,
  ref`, `#` comments allowed; a line that doesn't parse stops the build. The
  listed rows are deleted from the build's store before it is written
  (`pressbuild.withdraw`: an article by title, an item by qid from the
  catalogue and credits, a dump by sha1, a picture as `repo/name`, with every
  link to it), are never read in that build, and the index's `withdrawn`
  carries the list. A `frame` line's key is a dump's sha1 (every take of it)
  or `<sha1>/<take>` (one take); phase 8 leaves them out of the frames it
  packs.
- **`CREDITS.md` and `LICENCE.md`** are written beside the index, as section
  7 says. No-Intro's terms are linked, not quoted.
- **A pressing built from another is not byte for byte the same** even when
  nothing moved: the merge reduces each article again (section 4), so the
  articles files of the second build below were 0.3 to 0.6% smaller than the
  first's. From then on they are stable.

Measured on this desktop on 2026-12-15 (Virtual Boy and Vectrex, the
throwaway output deleted after):

| | First build | Built from it a minute later |
|---|---|---|
| Wikimedia requests | 108 | 13 |
| GitHub requests | 17 (595 KB) | 15 (569 KB): no DAT read again |
| Time | 197 s | 55 s |
| Items read again | 44 of 44 | 0 (44 edit checks in 2 calls) |
| Articles fetched | 40 games', 11 years' and engineers' | 0 (3 revision checks) |
| Pressing | 202 KB in 5 files | 202 KB |

Both passed `press check` with nothing skipped, and each merged into an empty
store gave the same catalogue, dumps, games and their joins, articles at the
same revisions, names and picture names. The shared file (needs, gems, the 2
machines, 5 studios and 105 labels) was 94 KB of the 202.

Measured on this desktop on 2026-12-25 (first full build of all 59 systems,
`mame0289`, 0 errors, `--frames` off, exported to `Deep-Cuts/masters`):
19,740 Wikimedia requests, 349 GitHub requests (299.3 MB), 17,403.3 s (4 h 50 m),
26,779 unique items read (26,777 with labels), 17,679 unique game articles and
69 shared articles fetched (0 failed), and 136.5 MB gzipped in 119 files
(`136,455,956` B: 29.9 MB data, 105.1 MB articles, 1.5 MB shared). Packed from
`masters` with its 10 TOSEC computer files, the pressing is 130 files and
153.6 MB gzipped (`153,559,084` B; 672.4 MB uncompressed text in `masters/data/`,
largest file `c64.tosec.jsonl` at 39.2 MB, largest articles file
`ps3.articles.jsonl` at 32.8 MB). Merging the 12-system library into an empty
store took 31.5 s (0 skipped); merging all 59 systems took 66.3 s (0 skipped,
all 13 table counts matching `build.db`). `press check-masters` passed and
`press check` passed all 130 packed files with no skipped rows or fields. The
monthly update estimates above stand until a second run measures them.

### Where it runs

| | GitHub Actions in Deep-Cuts/pressings | rime's cron, through `run-logged.py` | This desktop, through Switchyard |
|---|---|---|---|
| Runs when due | always | always | only while the desktop is on |
| Limits | 6 h a job, 35 days a run | none | none |
| Network | a cloud address per job | the home address rime's own install uses | the home address |
| Publishes with | the workflow's own `GITHUB_TOKEN`, no stored secret | an owner token kept on the NAS | `gh`, through broker |
| Reads private liner-notes with | a read-only deploy key (until it is public) | a local checkout | a local checkout |
| Who can see the run | anyone: public logs of exactly what was read | the owner (Discord) | the owner's board |
| Tells the owner of a failure | GitHub's email | Discord | the lamp and an `ops` task |
| Load on the owner's machines | none | rime's CPU is unknown and it serves the app | the workstation |

Recommendation: **GitHub Actions in Deep-Cuts/pressings.** It is the only
place that runs every month without the owner's machines, the public logs
show anyone exactly what the build asked of each source and how fast, and it
publishes to its own repository with no long-lived token.

- `.github/workflows/press.yml` runs on a monthly schedule (the 2nd, 03:00
  UTC) and on `workflow_dispatch`.
- One job per system in a matrix with `max-parallel: 1`: Wikimedia sees one
  stream, and no job comes near the 6-hour limit (the largest, the PS2's,
  about an hour on a first build, estimate). Each job downloads its system's
  file from the previous release, updates it and hands it on as an artifact;
  a last job, the join, makes the shared readings once and writes `shared`,
  the index, `CREDITS.md` and `LICENCE.md` ("Phase 4 as built", below).
- Wikimedia's rate-limit page doesn't say how it treats shared cloud
  addresses. If Actions' addresses draw 429s, the build already backs off;
  if they become the rule, the desktop is the fallback.
- **The same command runs anywhere.** The first full build (9 to 10 hours) is
  run once on the desktop under `lowprio`, queued by Switchyard, in phase 3,
  and its output is the first release, so Actions starts from a full
  pressing. A month Actions can't build is run the same way and published
  with `gh release create` through broker.

### Publishing and authorship

- The last job creates the release as a draft, attaches every file, then
  publishes it, as GitHub advises for immutable releases. `permissions:
  contents: write`, the workflow's own token.
- **Nothing is committed.** The tag points at the commit the workflow ran
  from, so the build adds no commit and no contributor. As built, the tag is
  an annotated one the workflow makes before it publishes, authored as below,
  so the release's one git object names whoever ran it. If a job ever has to
  commit (a manifest, a changelog), it authors the commit as the person who
  triggered it (`git config user.name "$GITHUB_ACTOR"`, `user.email
  "$GITHUB_ACTOR_ID+$GITHUB_ACTOR@users.noreply.github.com"`), never as
  `github-actions[bot]`, per the owner's rule for every repository of his.
  For a scheduled run, GitHub's actor is whoever last changed the schedule:
  the owner.
- The release page lists `github-actions` as its publisher. If the owner wants
  his own name there, a fine-grained token limited to this repository's
  contents does it; it doesn't change contributors either way.
- The first public release waits for the owner's word, like every public
  step of this project.

### Phase 4 as built

The pressings repository's files live in this repository under `pressings/`
until the owner creates Deep-Cuts/pressings and copies them to its root:
`README.md`, `TAKEDOWN.md` (its private address still a placeholder,
`TAKEDOWN-ADDRESS-TO-COME`), an empty `withdrawn.tsv` with its format in
comments, and two workflows. A workflow under `pressings/.github` never runs
here: GitHub reads only a repository's top `.github/workflows`. Both pass
actionlint 1.7.12 with shellcheck.

- **It never runs by itself.** `press.yml` keeps the monthly cron (the 2nd,
  03:00 UTC), but its first job is skipped unless the repository variable
  `PRESS_SCHEDULE` is `on`. A run by hand (`workflow_dispatch`) takes
  `publish` (off by default: the release stays a draft to look over), `tag`,
  `systems` (only these are read, the rest carry over) and `from_scratch`.
- **plan** checks that `PRESS_CONTACT` is set, that `withdrawn.tsv` parses
  (`press withdrawn`), and, when publishing, that `TAKEDOWN.md` has its
  address. It finds the previous pressing (the latest published release;
  with none, it stops unless `from_scratch`), picks the tag (this month, or
  the next free `.N`; drafts count), lists the systems (`press systems`) and
  pins the liner-notes commit every later job checks out.
- **leg**, one a system, `max-parallel: 1`, `fail-fast: false`, 340 minutes
  each: downloads `index.json`, `shared.jsonl.gz` and the system's files from
  the previous release, then `press build --systems <id> --from ... --no-shared`.
  `--no-shared` leaves the readings every system shares (machines, years,
  engineers, studios, Wikipedia's categories, the gems) and the commits
  `CREDITS.md` names to the join: run in each leg, the year articles and the
  gems would be read once a system. MAME's list is still read by the
  Arcade's and the Neo Geo's legs, since their dump lists come from it. The
  leg hands on its pressing and `report.json` (`--report`, written even when
  the build stops, with the requests it sent).
- **The Wikimedia budget** is a run's, not a job's: `PRESS_WIKIMEDIA_BUDGET`
  (40,000 by default, the build's daily ceiling). Each leg downloads the
  reports the run's earlier legs left, adds them up (`press spent`) and runs
  with `--ceiling` set to what is left, less `PRESS_JOIN_RESERVE` (2,000)
  kept for the join. A leg with nothing left doesn't run; its system carries
  over.
- **join** (`press join`): merges each leg's pressing for its own system
  (shared always, for the labels its credits read) and the previous pressing
  for every system no leg finished, which carry over with their older read
  times; reads MAME's list itself when the merged legs left no reading of it
  (an install's merge marks MAME read only once both its systems' lists come
  from one pressing, which no leg's holds); makes the shared readings once;
  and writes the whole pressing, `CREDITS.md` and `LICENCE.md` as `press
  build` does. Then `press check` reads it through, and a pressing where no
  system was read is not released.
- **Release notes** (`pressbuild.release_notes`, written by `--notes`): the
  month, how many systems were read and which carried over, the requests to
  Wikimedia and GitHub and the reading time across every job, the size, the
  rows withdrawn, links to `CREDITS.md`, `LICENCE.md` and `TAKEDOWN.md`, and
  what couldn't be read (40 lines, then a count). The same text goes in the
  run's summary.
- **Publishing:** `gh release create --draft` with every file, then, when
  publishing, the annotated tag authored as `$GITHUB_ACTOR` with the noreply
  address, pushed, and `gh release edit --draft=false --latest`. A draft an
  earlier attempt of the same run left is deleted first. With the optional
  secret `PRESS_RELEASE_TOKEN` the release names its owner as publisher.
- **Failure reporting** is GitHub's email to whoever ran it (for the
  schedule, whoever last changed the workflow). A leg that fails fails its
  job; the join still runs, releases what it has, and its last step fails the
  run when any leg failed or the join reported errors, each listed in the
  notes and the summary.
- `withdrawn.yml` checks `withdrawn.tsv` on every push and pull request that
  touches it, with the same parser the build uses, offline.
- Not tested in Actions: no run has been made, since the repository doesn't
  exist yet. The Python (`press join`, `--no-shared`, `--ceiling`, `--report`,
  `press spent`, `press withdrawn`, `press systems`, the notes) is covered by
  `tests/test_pressbuild.py`, including a join whose pressing merges to the
  same rows as one build of the same sources.

**The owner's steps, in order:**

1. Pick the contact and takedown address (43da9f4a).
2. Create Deep-Cuts/pressings (public) and copy `pressings/` into its root,
   with the address in place of `TAKEDOWN-ADDRESS-TO-COME` in `TAKEDOWN.md`.
3. While liner-notes is private: make a key pair (`ssh-keygen -t ed25519 -N ""
   -f pressings-deploy`), add the public half to Deep-Cuts/liner-notes as a
   read-only deploy key, and the private half to Deep-Cuts/pressings as the
   secret `LINER_NOTES_DEPLOY_KEY`.
4. In Deep-Cuts/pressings, set the variable `PRESS_CONTACT` to the contact.
   Optional: `PRESS_WIKIMEDIA_BUDGET`, `PRESS_JOIN_RESERVE`,
   `LINER_NOTES_REF`, and the secret `PRESS_RELEASE_TOKEN`.
5. Turn on immutable releases (Settings, General, Releases).
6. Run the first full build on the desktop (b9a81e21) and publish it as the
   first release, so the workflow starts from a full pressing.
7. Run **Press** by hand with `publish` off, look over the draft, then
   publish it (or run again with `publish` on).
8. Set the variable `PRESS_SCHEDULE` to `on` to turn on the monthly run.

## 6. First run, offline, and the host down

**Which files.** The index (about 15 KB) is read when the welcome opens, so
the screens can show real sizes; nothing else comes before setup ends, which
keeps the welcome's promise that nothing is read on its own until then. When
setup ends (or **Leave for now**), Liner Notes downloads `shared`, then for
each system of the library, or each system followed when exploring, its data
file, then its articles file, in the order setup's systems screen gave
(`history.system_order`). One download at a time through a GitHub gate, with
the descriptive User-Agent; each file merged as soon as it arrives.

**How big, and how long.** For a 12-system library, about 25 MB (estimate):
seconds to download on a home connection; the merge is seconds a system on
this desktop (44 ms to parse the NES's data rows, about 1 ms to reduce an
article again, measured), longer on rime (unmeasured). Discover's bands,
On this day, Missing and the game pages fill within a minute or two instead
of after two hours.

**What the screens show.**

- **Pace** leads with the pressing: "From this month's pressing: about 24 MB
  for your 12 systems, ready in a minute or two. Then Liner Notes asks
  Wikimedia only for what the pressing lacks: about 300 requests, 10 minutes
  at your pace." `welcome.estimate` counts what the pressing lacks instead of
  `REQUESTS_PER_GAME` for every game.
- **Your contact** stays, but says what it is now for: "Wikimedia asks for a
  contact for the reading Liner Notes does itself. The pressing doesn't need
  one." Skipping it no longer leaves the app empty.
- **The jobs line** says "Merging this month's pressing: NES, 3 of 12".
- **Pictures** and **More pictures** are unchanged until phases 8 and 9.

**Offline, or the host down.** Any failure to read the index or a file (no
network, a 5xx, a 404 while the repository has no release, a hash that
doesn't match) is one line in the events log and a backoff like
`names._failure` (ten minutes doubling for trouble that passes; a day, a
week, a month for a refusal). A 404 is quiet, as the shared list's is. While
there is no pressing, nothing is held back: the history sync and the picture
fill run exactly as today, at today's pace, and the screens show today's
estimate and copy. A pressing that arrives later merges over that work under
the same newer-wins rule, so no reading is wasted or repeated.

**Switches.** `LINER_NOTES_PRESSINGS=off` (or Settings) reads everything first
hand, as today. `LINER_NOTES_PRESSINGS=<url>` reads a mirror;
`LINER_NOTES_PRESSINGS=<folder>` reads a pressing downloaded by hand, for an
install with no internet. The pressing is not baked into the Docker image:
at 25 to 70 MB and monthly, it would make every image stale within weeks.

**Every month after.** The index is read once a month, on a day picked per
install between the 3rd and the 6th so installs don't arrive together; only
files whose sha256 changed are fetched. Most of a system's articles file
changes every month, so a 12-system install downloads about 25 MB a month
from GitHub (estimate) and sends Wikimedia nothing for it.

### Phase 5 as built

`pressing.fetch`, run first in the names job (`Service.refresh_pressing`,
then the shared list of corrections, then the names), with `pressing.due` in
`Service._names_due`. Where this note and the code differ, the code is right
and this section says how:

- **The source** is `LINER_NOTES_PRESSINGS` (or `pressings` in
  `config.json`): empty for
  `https://github.com/Deep-Cuts/pressings/releases/latest/download/index.json`,
  `off`, a mirror's URL (its index, or the folder it sits in), or a folder on
  disk. Files of GitHub's latest release are read from the index's own tag
  (`releases/download/<tag>/<name>`); a mirror's sit beside its index. There
  is no switch on Settings yet: phase 6 shows the pressing on the page.
- **When.** The index is read at once on a new install, then once a month on
  this install's turn: a day between the 3rd and the 6th and an hour, picked
  at random the first time and kept in the `pressing_fetch` setting with the
  last reading (`at`) and what that index named (tag, built, each file's
  system, part and sha256). The merge still writes only `pressing`; this
  setting is the fetch's, as `shared corrections` is the shared list's.
  Between turns the index is read again only for a system followed since:
  when the last index has files for it that aren't merged and that pressing
  is under 45 days old (`FRESH_DAYS`), it is due at once.
- **Which files** (`pressing.wanted`): `shared`, then each followed system's
  data and then its articles file in `history.system_order`, then the
  Arcade's and the Neo Geo's data files where neither is followed, merged for
  their dump lists alone (`merge_file(lists_only=True)`: no catalogue, names,
  pictures or credits of a system nobody follows). MAME's list brings those
  lists to every install, so this is what lets `_mame_read` mark it read. A
  lists-only merge is noted under `pressing.lists`, apart from `files`, so
  following the system later merges the rest. A file whose sha256 is merged
  already is not downloaded.
- **Each file** is fetched through the GitHub gate, its sha256 checked before
  it is written to `data/pressing/`, merged at once, and removed. A folder's
  files are merged where they are. What merged is then joined and matched
  again (`settle_merged`, the tail `merge` had), even when a later file
  fails, and the ranks follow (`Service.rerank`).
- **Trouble.** A 404 on the index (nothing published, or no such
  repository) is quiet: no event, no failure row, read again at next month's
  turn, and nothing is held back meanwhile. An index this version can't read
  (a newer format, `min_app`) is said in the events log and also waits for
  next month. Anything else (the network, a 5xx, a file's 404, a sha256 that
  differs) is said once in the events log and waits as `names._failure`
  does under the kind `pressing`: ten minutes doubling to a day for trouble
  that passes, a day, a week, a month for a refusal. Files merged before it
  stay merged and are not fetched again. A closed gate is the gate's to keep.
- **No due window was needed.** This note planned to hold a covered system's
  catalogue, credits and article reads back for 45 days. The code never reads
  any of them again on a schedule: a catalogue is read once (again only for
  `reread` or a Refresh), credits once a game, articles once and checked
  again only for a page opened past its check age or a Refresh. A merged
  pressing fills exactly what the sync would have read, so the sync finds it
  done and asks only for what is missing. The pressing's `checked_at` on each
  article keeps a page's check age true.
- **Which rows came from a pressing** is the `pressed(kind, key, tag, mark)`
  table, written by `merge_file`: `article` by title with the revid the store
  holds as the pressing gave it, `item` by qid with its `fetched_at`,
  `catalog` and `dumps` by system with the pressing's read time. A
  first-hand read that replaces a row changes its revid or time, so the mark
  goes stale on its own. Phase 7's signature month reads the tag here.
- **Withdrawn rows** (`pressing.withdraw`, at the end of every merge, `press
  merge` too) are deleted only while they are still the pressing's: an
  article at its pressed revid, an item at its pressed time, a catalogue's
  game or a dump while that system's catalogue or lists are the pressing's
  read, and any picture name (the index of names only ever comes from a
  pressing). A row read here since stays: the takedown is the pressing's to
  honour, not the install's own reading of Wikipedia.
- Tested in `tests/test_pressing_fetch.py` against a pressing `press build`
  writes from the Game Boy fixtures of `tests/test_pressbuild.py`, read from
  its folder and from a fake GitHub serving it. No pressing is published, so
  rime's install reads the index once a month, gets a 404 and goes on as
  before.

### Phase 6 as built

Setup's screens (`welcome.py`, the "welcome" section of `app.js`). Where this
note and the code differ, the code is right and this section says how:

- **The index on the welcome.** `Service.pressing_view` reads the index alone
  through the GitHub gate (`pressing.peek`) when `/api/welcome` is asked for,
  and keeps what it found in memory for ten minutes, so stepping through the
  screens asks GitHub once. Nothing is stored: the fetch's monthly turn
  (`pressing_fetch`) is left for the merge to set. It says `ready` with what
  the pressing brings the systems followed (`pressing.plan`: the files not
  merged yet, their size in all and by system, the systems it covers and
  those it lacks, a rough time at 8 s a system and 2 MB a second), `none`
  while nothing is published (a 404), `away` for any other trouble, and
  `off` when switched off.
- **The estimate** (`welcome.estimate(pressed=...)`) counts a covered system
  not yet catalogued at `PRESSED_SHARE` of a first-hand read, 300 / 5,700,
  the ratio this note's Pace copy gave. It is an estimate until the first
  real pressing is measured; the systems it doesn't cover count as before.
- **Pace** is titled "Quick, then slow on purpose" and leads with two boxes:
  "About 24 MB from the January 2027 pressing for your 12 systems, ready in a
  minute or two", then what Wikimedia is still asked "for what the pressing
  lacks, at your pace" (or that it waits for a contact). Beside the reading
  and picture lanes, a pressing lane draws one bar a system, sized by its
  download, and names any followed system it lacks. With none published or
  GitHub out of reach, the lane is dashed and says the reading happens here
  meanwhile and the pressing merges in later without reading anything twice;
  the boxes and the times are today's. Switched off, there is no lane.
- **Your contact** says the contact is for the reading Liner Notes does
  itself and the pressing doesn't need one. Exploring may skip it then, since
  the pressing fills what is followed.
- **When it merges.** Setup ending starts a merge at once
  (`Service.start_pressing`, a `pressing` job of the names kind), and so does
  **Leave for now** (`POST /api/pressing`), before setup is done; both only
  when the pressing is due. The history sync runs `refresh_pressing` as its
  first step when it is due, so **Start reading** never reads first hand
  what the pressing is about to bring: the names job waits while a sync runs,
  and a lock keeps the two from merging at once.
- **The jobs line** counts systems: "Merging this month's pressing: NES, 3 of
  12", and "what every system shares" for `shared`.

## 7. Attribution and licence

**In each release.**

- `CREDITS.md`, generated by the build: one section per source with its name
  and link, what was taken ("game labels, release dates, platforms, credits,
  external IDs"), the version read (libretro-database commit, Retool commit,
  MAME release, the day Wikidata and Wikipedia were read), and its licence.
  Retool's BSD 3-Clause copyright notice and disclaimer are reproduced in
  full, as that licence requires. No-Intro's terms and Redump's public-domain
  statement are quoted with their links. MAME is named as the source of
  machine facts, GPL-2.0 or later, with only facts kept. libretro-thumbnails,
  while the pressing carries only names, is credited for the name index.
- `LICENCE.md`: the pressing's files are licensed as a whole under CC BY-SA
  4.0, because they carry Wikipedia text and libretro-database names under
  it; Wikidata's parts are CC0 and No-Intro's, Redump's and Retool's keep
  their own terms, listed in `CREDITS.md`; Liner Notes' code, which builds
  and reads the pressing, is MIT.
- **Each article** keeps its own attribution in its row (title, revid), which
  is what the game page's signature links to: the revision it came from,
  with its history and authors, and the licence.
- The release notes link both files and the takedown page.

**In the app.**

- **Game pages:** the article signature stays as it is (title, revision,
  CC BY-SA 4.0, a link to that revision) and adds "from the January 2027
  pressing" when the copy came from one.
- **Settings** gains "Where this comes from": the month of the pressing in
  use, each source with its licence and link, the release's `CREDITS.md`,
  and the takedown page.
- **Existing credit lines stay**: libretro-database under every search that
  shows its names, the dump list's name on a game page, "Data from IGDB.com"
  where IGDB is set up.
- **README:** "Licences and credit" describes the pressing and its licence;
  "Being a good guest on Wikimedia" says what the install still sends; the
  Roadmap line that said a shared dataset was replaced by corrections is
  rewritten, since corrections now make one safe.

### Phase 7 as built

- **Settings' "Where this comes from"** (`Service.sources`, `sourcesPanel`)
  sits above Activity: one quiet row a source (`pressing.CREDITS`, one for
  each key of `SOURCES`, so a source added to a pressing without a credit
  fails a test), each with what it gives, its licence and a link to both.
  With a pressing in use (the `pressing` setting's tag) it says that month's
  pressing brought much of what is shown, links the release's `CREDITS.md`
  (GitHub's release of that tag, or beside a mirror's index; a pressing read
  from a folder links GitHub's) and the takedown page (`TAKEDOWN.md` in
  Deep-Cuts/pressings), and says the pressing is CC BY-SA 4.0 as a whole.
  With none in use it lists the same sources as read first hand, and leaves
  out the credits and takedown links, which lead nowhere until phase 4
  publishes. The code's MIT licence and IGDB's absence close the panel.
- **The article signature** on a game page reads the `pressed` table
  (`pressing.article_month`): while the store holds the article at the
  revision a pressing gave, "Read 3 days ago" becomes "from the January 2027
  pressing"; a first-hand read since changes the revid and the line goes back.
  The feature bands' short "From Wikipedia's ... · CC BY-SA 4.0" lines are
  unchanged.
- **Existing credit lines stay** as they were: the dump list's name on a game
  page, libretro-database under searches, "Data from IGDB.com".

## 8. Takedowns

- `TAKEDOWN.md` in Deep-Cuts/pressings says how to ask (a GitHub issue, or
  an address for anyone who can't post publicly) and what happens: the item
  leaves every later pressing, and installs delete their copy at their next
  merge.
- `withdrawn.tsv`, kept by the owner by hand (never by CI), one line a
  withdrawal: `kind, system, key, day, ref` with kinds `article` (a title),
  `item` (a qid), `dump` (a sha1), `picture` (a repository and file name) and
  `frame` (a Picture Disc frame). An offline check in the repository's CI
  makes sure every line parses.
- The build leaves every listed key out, and the index's `withdrawn` carries
  the list, so an install deletes the merged rows and any picture it took
  from a pressing. What an install read first hand is its own and stays.
- An urgent takedown gets a `YYYY-MM.1` release at once, with the item gone.

## 9. Pictures

The order is the owner's (section 1). Each kind comes in its own phase, after
the data:

1. **Picture Disc's frames** (phase 8), carried in the pressing, as Picture
   Disc's design (`~/Sites/picture-disc/docs/design.md`, sections 10, 11 and
   15) leaves for this note to settle. Picture Disc publishes a monthly
   release of `Deep-Cuts/picture-disc-frames` a few days before the pressing
   is built: `index.tsv.gz` (system, sha1, list, kind, rank, take, size,
   recipe), one `<system>.tar` of PNGs (1 to 3.3 KB each, each with its
   credit in a `tEXt` chunk), `takedowns.tsv` and `SHA256SUMS`, only the
   latest release kept. The build:
   - fetches the index, the sums and the tars of the systems it covers, and
     checks every asset against `SHA256SUMS`;
   - joins each sha1 through `dumps` to its title's `grp`, and keeps the
     takes of the title's best-region dump that has any (Picture Disc's
     suggested order), rank 1 first;
   - leaves out every subject in that release's `takedowns.tsv` and in
     `withdrawn.tsv`;
   - writes `<system>.frames.tar` (the chosen PNGs, unchanged, as
     `<system>/<sha1>/<take>.png`, the layout of Picture Disc's own
     `<system>.tar`) and `frames` rows in the system's data file, each one of
     Picture Disc's index lines as it is (`frames.COLUMNS`: system, sha1,
     list, kind, rank, take, width, height, bytes, frame, recipe, by, day)
     with the title's `grp` and the frames release's tag beside it, and names
     Picture Disc in `CREDITS.md`.

   Frames get their own file so an install can take the text without them.
   Size: for the NES's 1,429 sold titles at 2 to 6 takes of 1 to 3.3 KB, 3 to
   28 MB (estimate; Picture Disc's section 14 has better numbers once it
   captures). An install untars the PNGs into `<data>/frames/` and writes the
   rows' index lines to `<data>/frames/index.tsv`, which is the layout
   `frames.py` reads (built 2026-12-15, 6880d0f) and the layout of an
   unpacked Picture Disc release (`picture-disc publish`). This note first
   planned a `frames` table keyed by `(system, grp, kind, rank)`; the code
   keys takes by dump sha1 in that folder instead, so phase 8 fills the folder
   and needs no table. `grp` is what lets a game you don't have find its
   frames through its title's dumps. Frames show by Picture Disc's section 15: the library's own screenshots,
   then frames (rank 1 in the title and snap slots, every gameplay take on
   the Gatefold wall), then libretro's. Because they are keyed by title,
   games you don't have get them too. A wrong frame is a `picture`
   correction of yours and a report on the frames repository (b6092782).
   Frames have no IGDB-style restriction on keeping them, so they may be
   written into the library when writing is on (ecd5198a).

   **Phase 8 as built** (`pressbuild.read_frames`, `pressing.merge_frames`,
   `frames.press`). Where this list and the code differ, the code is right:

   - `press build --frames` names the release: by default Picture Disc's
     latest on GitHub (the tag from `api.github.com/.../releases/latest`, then
     every asset from that tag, so a release cut mid-build can't mix two), a
     URL of a folder holding a release's assets, a release folder on disk, or
     `off`. A 404 on the latest release (none published yet) is quiet. A
     folder built with `picture-disc publish --own` is refused: it holds
     unreviewed and unlisted takes.
   - Every asset it reads (`CREDITS.md`, for the tag; `index.tsv.gz`;
     `takedowns.tsv`; each covered system's tar) is checked against
     `SHA256SUMS`, and the index must be format 1. Any mismatch, or a takedown
     line that doesn't parse, refuses the release: the build reports the
     error and the previous pressing's frames go on as they were (withdrawn
     ones taken out).
   - A take is left out when the release's takedowns or `withdrawn.tsv` name
     it or its dump, or when its PNG isn't in the tar at the size and pixel
     size its line gives.
   - **Which takes.** A dump the build's lists know goes by its title's clone
     group: each title keeps the takes of its best dump that has any, by
     `dumps._best` (sold before not, then World, USA, Europe, the fewest
     tags), every one of that dump's title and gameplay takes in Picture
     Disc's ranks. A dump no list here names (a TOSEC or homebrew dump, or a
     computer's, which Liner Notes reads no dump list for) keeps its own takes
     with an empty `grp`, since an install still finds them by its file's
     sha1.
   - `frames` rows are Picture Disc's columns as they are, with `bytes` the
     PNG's, plus `grp` and `tag` (the frames release's). The one id the two
     name differently is the ZX Spectrum's: Picture Disc's `zx` is
     `zxspectrum` in the rows and the tar's paths
     (`pressbuild.PICTURE_DISC_IDS`). The data file's
     `read_at.frames` is when the build read the release; a data file that has
     it replaces the takes an older pressing gave the system, even with no row.
     The tar has no times or owners in it, so the same takes make the same
     bytes. The index's `sources` gains `picture-disc` (its tag) only when
     frames were read, and `CREDITS.md` a Picture Disc section and
     `LICENCE.md` a paragraph saying the frames are not licensed by the
     pressing.
   - **The install.** Merging a data file writes its rows to
     `<data>/frames/index.tsv` with `grp` and `tag` as two more columns
     (`frames.EXTRA`, which `frames.index` reads), and notes each take in
     `pressed` (kind `frame`, key `<system>/<sha1>/<take>`, mark its size).
     Takes an older pressing gave and this one doesn't lose their line and
     their PNG; a take put in the folder by hand is never touched. The tar
     (`merge_frames`, after the system's articles in `wanted`) writes only the
     PNGs its rows name, at their size, each a PNG under 4 MiB, and never
     extracts a path of its own. A withdrawn `frame` is deleted where a
     pressing gave it.
   - **Large tars** (9adecb48). No frames tar is held whole on either side:
     the computers' frames come to about 330 MB (Picture Disc's section 14),
     past the 64 MB the build reads a file to and the 48 MB an install does.
     The build streams Picture Disc's `<system>.tar` to its work folder a
     MB at a time (`names.stream`, through `pressbuild.GitHub.save`),
     hashing it on the way for `SHA256SUMS`, under `pressing.FRAMES_MAX`
     (1 GiB; GitHub takes 2 GB an asset); a release folder's is hashed and
     read where it is. Each title's pictures are read from the tar again
     only once its best dump is chosen, and written out at once. The
     pressing's `<system>.frames.tar` is written straight to disk from the
     chosen PNGs. An install streams every file of the pressing the same way
     (`fetch_bytes.save`), under the size its index entry gives (at most
     `FRAMES_MAX` for a tar and 48 MB for the rest), checks the sha256 the
     stream gave, and writes each PNG into `<data>/frames/` as it reads it
     from the tar. A download that stops leaves only a `.part`, cleared on
     the next reading.
   - Measured on Picture Disc's homebrew test release (frames-2026.12: Thwaite
     and Nova the Squirrel on the NES, uCity on the Game Boy Color, 6 takes),
     with the NES's and GBC's dump lists read from libretro-database:
     `nes.frames.tar` 20 KB and `gbc.frames.tar` 10 KB, `press check` read both
     through, and an empty install merged all 6 takes onto disk. uCity joined
     its title (`group:ucity`); Thwaite's release build and Nova aren't in
     Liner Notes' No-Intro copy, so they kept their own takes by sha1.

   **Showing them, as built** (0a5f7752, `frames.of_title`, `of_item`,
   `of_dump`). A game you don't have finds its takes through its title in
   the install's dump lists: the takes of its best dump with any
   (`dumps._best`, as the build chooses), by its dumps' sha1s, then the
   sha1s whose lines carry its `grp`, for a dump the install's lists don't
   hold. A Wikidata game's are those of the dump-list titles joined to it
   (the sold one first). Item pages and dump-only pages show them before
   libretro's title and snap, which are asked for only for a slot no take
   fills, with the credit line ("from a dump of it" for an unlisted take);
   a want card or a dump-only card with no box shows the first take,
   served by `/media/item?i=pd-<take>` (`qid`, or `ref` for a dump-only
   game). None of it asks the database anything on a system no take
   covers. A folder made by hand keeps Picture Disc's `zx`;
   `frames.systems` and `frames.takes` read it as `zxspectrum`
   (`frames.PICTURE_DISC_IDS`, which `pressbuild` shares). Gems and the
   spotlight show a game you don't have's takes as its screens, gameplay
   first, before libretro's fetched title and snap (f1a8a44d: the gem's
   `shot` is `item-disc`; the spotlight's `shots` lead with `pd-<take>`
   and keep a fetched kind no take fills), by the same `/media/item`
   address.
2. **Small libretro copies** (phase 9, after the owner's lawyer). Only for
   games no frame covers. Box art scaled to about 200 px on its long side;
   titles and snaps are already native size (3 to 12 KB median, research
   note) and are copied as they are. One bundle per system and kind, each
   picture with its credit (libretro-thumbnails, its repository and file
   name). The size of a 200 px cover depends on the format the build can
   write (Left open).
3. **Full size from the source on demand**, as `art.py` and `boxart.py` do
   today, one at a time through the GitHub gate. The pressing's name index
   means an install no longer lists trees or asks for a name that isn't
   there.

   **TOSEC names** (aa776f2b). libretro-thumbnails files most computers'
   pictures under TOSEC's names (`Joe the Whizz Kid (1985)(Fasoulas,
   Stavros)[cr Triad].png`), which neither a plain ROM name (`Joe the Whizz
   Kid.t64`) nor boxart.py's Wikidata names (No-Intro's only) find. Where the
   index holds a computer's repository, `art.titled` also looks a library
   game's picture up by title: its ROM's, its gamelist's, then its Wikidata
   item's, folded as `names.name_key` folds them (an article moved to the
   end, II as 2), against the title before the first `(` or `[` of each
   name. A title's names group into releases (TOSEC's year and publisher, or
   an undated No-Intro or bare name). The game's own TOSEC name picks its
   release; else its year keeps the releases of that year (a year either
   side) and the undated ones; with no year, two dated releases years apart
   are taken for two games, and only an undated name will do. Of those, the
   plainest dump (fewest `[flags]`, the first disk, No-Intro's preferred
   region), then the nearest year; TOSEC's `19xx` only when nothing else
   will do. Demos and hacks are no match (`names.parse_name`). It comes
   after the ROM's own name and the item's, and costs no request for a name
   the index lacks; a lookup takes about a millisecond once a repository's
   names are read into memory (0.8 s and 10 MB for the C64's snaps). Without
   an index (no pressing merged) it does nothing. A game you don't have
   (9bed070c) goes by its item's label and year the same way when boxart.py
   has no name for its item (`art.item_via`): its page's title screen and
   snap (`item_view`, `item_get`), explore's background fill (`explored`,
   for computer items only) and the games on this day (`today`, on the first
   computer whose names find it). It never brings a cover: those stay
   boxart.py's. A library game's lookups are unchanged.

   Measured 2026-12-16 against the public trees (the C64's read whole
   through git), how many games get any picture:

   | Sample | Before | After |
   |---|---|---|
   | C64: Wikidata's 2,718 games named `Title.t64` as rime names them, matched, with their year | 48.9% (by the item's names) | 82.7% (snaps 46.9% to 82.5%) |
   | The same, unmatched and with no year | 0% | 81.1% |
   | Amstrad CPC: 1,500 TOSEC dumps from libretro-database's DAT, named in full | 56.2% | 85.1% |
   | The same, named by title alone | 48.8% | 85.1% |
   | Atari ST, in full | 83.3% | 89.8% (boxes 21.8% to 60.0%) |
   | Atari ST, by title alone | 48.0% | 89.7% |
   | ZX Spectrum, in full | 33.9% | 72.0% |
   | ZX Spectrum, by title alone | 7.5% | 72.1% |

   Twenty of the C64's new snaps, looked at: eighteen the game, one
   libretro's own snap of a BASIC loading screen (Lucky Luke, under its
   No-Intro name), and one uncertain (Viper as `Viper, The
   (1983)(Compute!)`, a type-in snake game). Amiga, MSX and DOS name few
   pictures TOSEC's way and gain little.

The library's own pictures always win. Small libretro copies are never
written into the library; only Picture Disc's frames are, as above.

## 10. Migration

- **Schema:** none needed for the data: the pressing fills existing tables.
  One new setting (`pressing`); phase 2 added two tables for the picture-name
  index (`art_names`, and `art_names_state` for each repository's read time);
  phase 8 fills `<data>/frames/` (section 9), no table, and notes each take
  it gave in `pressed`.
- **An install that already read everything** merges its first pressing like
  any other: rows it read more recently than the pressing stay; the rest are
  replaced by the same data or newer. Nothing is deleted except withdrawn
  rows.
- **Due windows:** `history.catalog_due`, `refresh_facts` and the article
  checks learn "covered by a pressing under 45 days old". With no pressing
  setting, every rule is today's.
- **Rollback:** switch it off. The data merged stays and is read again first
  hand on today's schedule.

## 11. Build plan

Each phase is one Waybill task in liner-notes, small enough for a session,
and leaves the app working. Ids are the tasks filed with this note.

1. (9fdc4cfc) **Define the pressing format and merge history.**
   `linernotes/pressing.py`: format 1 (index, gzip JSON lines, header,
   validation, HTML reduced again), writer and reader, and the merge of the
   Wikimedia sources (catalogue, credits, labels, articles, machines,
   studios, years) with newer-wins, `corrections.apply`, never the user's
   tables. `press export` writes a pressing from a store for tests, `press
   check` reads one through, `press merge` merges one into a stopped
   install. Depends on nothing. Built 2026-12-15. Left for later phases:
   Wikipedia's hidden gems and category needs (`gems`, `needs_found`) in
   `shared` go with phase 2's needs; deleting withdrawn rows and knowing which
   rows came from a pressing (for the signature's month, phase 7) go with
   phase 5.
2. (406ce6bc) **Merge dumps and names from a pressing.** Dumps, titles and
   parts through the `dumps._keep` path, rdb names, MAME machines and needs,
   the picture-name index; then the joins, corrections and a rerank. Depends
   on 1. Built 2026-12-15, with Wikipedia's needs and the hidden gems, which
   phase 1 left. `press export` writes the lists, names and index a store holds (a
   store has no index of its own until a pressing brings one: phase 3's build
   reads the trees). `boxart.refresh` takes a repository's names from the
   index instead of listing its tree, and `art.get` and `boxart.image` never
   ask for a name the index lacks and ask for a link's target at once.
   Measured on 2026-12-15 against a read-only copy of rime's store (NES,
   SNES, Game Boy, PlayStation, Mega Drive, Arcade, Neo Geo, Commodore 64:
   42,639 dumps, 18,507 games, 25,177 names, 18,060 needs, 361 gems): export
   1.3 s, 4.5 MB gzipped; merged into an empty store with the same 13
   corrections in 6.0 s, its dumps, games, compilations' parts, joins
   (`titles.qid`, `work_qid`, `how`), `catalog.dumped`, names for search,
   corrections' states, needs, gems and both Missing groups identical to the
   source's. Making them identical took one change to `dumps.search_names`:
   where two games share a name (9 of 25,177), the one whose own name it is
   keeps it, then by clone group, not by which an install read first.
3. (baae5611) **Build a pressing from the sources.** `press build` from the
   previous pressing, at the build pace, edit and revision checks,
   `withdrawn.tsv`, `CREDITS.md` and `LICENCE.md`. Depends on 2. Built
   2026-12-15 and tried on the Virtual Boy and the Vectrex ("Phase 3 as
   built", section 5). Wikidata's `modified` from `props=info` stands in for
   `lastrevid`, so the store needs no new column. The first full build on the
   desktop under `lowprio`, whose measured time, requests and sizes replace
   this note's estimates, is its own task.
4. (44ad39aa) **Publish pressings monthly from GitHub Actions.** The
   pressings repository's README, `TAKEDOWN.md`, `withdrawn.tsv` and its
   check, `press.yml` (schedule, matrix, draft then publish), the deploy key,
   immutable releases; the first release from phase 3's build once the owner
   says go. Depends on 3. Built 2026-12-16 under `pressings/` ("Phase 4 as
   built", section 5): the workflow, its legs and join (`press join`), the
   run's Wikimedia budget, the release notes and the takedown files. What is
   left is the owner's checklist there: the contact, the repository and its
   secrets, the first release and the schedule.
5. (8e8de084) **Fetch and merge the monthly pressing.** The monthly index
   read, changed files only, the gate, sha256, the merge in the names job,
   due windows, withdrawn rows deleted, the fallback, the off switch and the
   mirror or folder. Depends on 3 (a local pressing is enough to build
   against; the real host comes with 4). Built 2026-12-15 ("Phase 5 as
   built", section 6): no due window was needed, and the Arcade's and the
   Neo Geo's dump lists come with `shared` for every install.
6. (42977ffa) **Show the pressing on first run.** The Pace and contact
   screens, the estimate, the jobs line, the README's setup paragraph.
   Depends on 5.
7. (c62f1d93) **Credit the pressing's sources in the app.** Settings' "Where
   this comes from", the article signature's month, the README's licences
   and Roadmap. Depends on 5.
8. (5632e42a) **Pack Picture Disc frames into the pressing.** The build
   reads the latest frames release, joins its sha1s to titles, packs each
   title's takes as `<system>.frames.tar` with `frames` rows, honours both
   takedown lists; the install merges them. Depends on 5 and on Picture
   Disc's first frames release (2f3e00ab in picture-disc). Showing them is
   the existing 0a5f7752, **Show Picture Disc frames from the data pack**,
   which now waits on this; its followers b6092782 (a wrong frame) and
   ecd5198a (frames into the library) stay as Picture Disc's design filed
   them. Built 2026-12-16 ("Phase 8 as built", section 9). A system's tar
   was first downloaded whole, under the caps every file has (64 MB for the
   build, 48 MB for an install), which the computers' frames would pass;
   since 9adecb48 (2026-12-16) it streams to disk on both sides ("Large
   tars", section 9).
9. (b09d1809) **Ship small libretro copies in the pressing.** Depends on 8
   and on f75caa64, **Ask a lawyer about small picture copies**, the owner's
   own task.

The owner's open choice of contact and takedown address is 43da9f4a,
**Pick the pressings contact and takedown address**, on his board; phase 4
needs it before the first release.

Phases 6 and 7 can go in either order once 5 is in. Phase 4 and phase 5 can
go in either order once 3 is in.

## Left open

- **The build's contact and the takedown address.** The User-Agent of the
  build and `TAKEDOWN.md` need a contact the owner chooses (a Deep-Cuts
  mailbox, his own address, or GitHub issues alone). An install's contact
  stays the operator's own, as today.
- **When liner-notes goes public.** Until then the pressings workflow reads
  it with a deploy key; after, it needs none.
- **Deltas.** A 12-system install downloads about 25 MB a month, mostly
  articles that didn't change. A per-month "changed articles" file, or
  articles shared across systems instead of copied into each, would cut that
  to a few MB. Worth it only if GitHub's bandwidth or users' complain;
  GitHub states no limit.
- **Redump by account.** An authenticated export from redump.info would read
  Redump first hand instead of through libretro-database's copy, if its
  terms allow an automated build.
- **IGDB.** The owner writes to partner@igdb.com if he wants IGDB data in a
  pressing; nothing changes until a written answer allows it.
- **Signatures.** Format 1 has none (section 4). If a pressing is ever
  served from somewhere other than GitHub, a signature becomes worth its
  dependency.
- **Shared cloud addresses.** Wikimedia's rate-limit page doesn't say how it
  counts clients on shared cloud addresses. Phase 4's first runs will show
  whether Actions draws 429s; requesting a bot flag, or running on Wikimedia
  Cloud Services (exempt from the published limits for clients with a
  compliant User-Agent), are the next steps if it does.
- **The small copies' format.** The app writes PNG with the standard
  library only; a 200 px photographic cover is large as PNG. Whether the
  build may use an image library (it is not the app) decides between PNG and
  JPEG or WebP, and so the size of phase 9's bundles.
- **The month's edit rate.** How many items and articles change in a month
  decides a normal month's cost; the guesses above (15% and 10 to 25%) are
  replaced by phase 3's second run.
- **An organisation or LLC** to hold Deep-Cuts, which the owner raised with
  the lawyer question.

## Sources

- Code at 9be77e8: `linernotes/history.py` (`refresh_catalog`,
  `refresh_facts`, `refresh_articles`, `save_article`, `catalog_due`,
  `match_system`), `wiki/client.py` (`Polite`, `user_agent`, the pacing
  constants), `wiki/wikidata.py` (`catalog`, `describe`), `wiki/wikipedia.py`
  (`reduce`, `fetch`, `revisions`, `KEEP`), `dumps.py` (`listing`, `read`,
  `parse`, `group`, `_keep`, `link`), `clones.py`, `names.py` (`refresh`,
  `_keep`, `_failure`, `REREAD_DAYS`), `mame.py`, `needs.py`, `boxart.py`
  (`GATE`, `names`, `AGENT`), `art.py`, `igdb.py`, `machines.py`,
  `studios.py`, `years.py`, `gems.py`, `corrections.py` (`apply`,
  `fetch_shared`, `QID_RE`), `welcome.py` (`CATALOGUE_GAMES`,
  `REQUESTS_PER_GAME`, `estimate`), `store.py` (the schema), `config.py`,
  `Dockerfile`, and `web/static/app.js` (the welcome screens).
- README: "Being a good guest on Wikimedia", "Running it", "Licences and
  credit", "Roadmap".
- Design and research notes:
  [corrections](corrections.md) (the shared list's fetch and bundling, what
  wins), [dump-backed-catalogue](dump-backed-catalogue.md) (sizes, fetching
  by blob sha), [local-capture](local-capture.md),
  `docs/research/fetch-priority-and-pacing.md` (request counts, Wikimedia and
  GitHub limits, picture sizes), `docs/research/onboarding-and-fetch-ux.md`,
  `docs/research/image-sources.md` (libretro, IGDB terms).
- GitHub docs, read 2026-12-15:
  [About releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)
  (1,000 assets a release, each under 2 GiB, "no limit on the total size of
  a release, nor bandwidth usage"),
  [Actions limits](https://docs.github.com/en/actions/reference/limits)
  (6 hours a job, 35 days a run, `GITHUB_TOKEN` 1,000 requests an hour a
  repository),
  [Immutable releases](https://docs.github.com/en/code-security/supply-chain-security/understanding-your-software-supply-chain/immutable-releases).
- Picture Disc's design, `~/Sites/picture-disc/docs/design.md` as of
  2026-12-15 (sections 10, 11 and 15: the frames release, takedowns, how
  Liner Notes uses them), and its tasks 2f3e00ab, 0a5f7752, b6092782,
  ecd5198a.
- Wikimedia: [Rate limits](https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits),
  read 2026-12-15 (200 a minute for unauthenticated clients with a
  compliant User-Agent, enforced per user; Wikimedia Cloud Services exempt).
- The owner's decisions of 2026-12-15 (section 1), and the source terms they
  cite: [No-Intro](https://datomatic.no-intro.org/terms.html),
  [Redump](https://redump.info/about).
- Measurements: NES on 2026-12-15, 21 requests, throwaway files deleted.
