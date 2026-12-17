# User-contributed corrections

Designed 2026-12-14 for Waybill 840e81ce. Question: when someone finds that
Liner Notes has a game wrong (a game on a system it never came out on, a dump
given to the wrong item, a hack shown as a game, a bad name or year), how do
they fix it on their own install at once, undo it, keep it across a
reinstall, and get the fix to everyone else, without Liner Notes ever editing
a source on their behalf? This note says what can be corrected, where
corrections live, what wins, how they look on screen, how they travel
upstream, and how to build them in small steps.

Read against `main` at b2701b3. It builds on
[A dump-backed game catalogue](dump-backed-catalogue.md) (Waybill 8cadcb0e)
and its [Where corrections attach](dump-backed-catalogue.md#where-corrections-attach),
and follows the task note of 840e81ce (the 2026-12-13 discussion). Nothing
here changes code.

## In short

- **Fix each error where it was made.** A Wikidata error (wrong platform,
  wrong label, a hack filed as a game) goes to Wikidata as a QuickStatements
  draft the user runs under their own account, as **Not there? Add it**
  (`newitem.py`) does today. A missing dump goes to No-Intro or Redump. Only
  what no source will take (how Liner Notes joins dumps to items, a bootleg
  a source can't express) goes to Liner Notes' own shared list.
- **One new table, one new column.** `corrections` holds every correction,
  yours and the shared list's, keyed by IDs every install shares: `(system,
  qid)` or `(system, sha1)`. `catalog.fixed` keeps the source values a
  correction replaced, so undo is instant and a re-read loses nothing.
- **Corrections are applied, never stored over the sources.** Each time a
  catalogue is read, dumps are grouped or titles joined, the same small pass
  applies the corrections again inside the same write. Nothing that reads
  Wikidata or the DATs ever touches `corrections`.
- **Yours win, then the shared list, then dumps, then Wikidata.** A shared
  correction you disagree with can be set aside on your install.
- **"Not on this system" sets `catalog.kind = 'elsewhere'`.** Fourteen
  queries already offer only rows whose kind is `''`, so one write takes the
  game out of Missing, explore, Discover's bands, years, the spotlight and On
  this day with no query changed, on any system, before the dump phases land.
- **On screen: one quiet link.** The game and item pages' footer line gains
  **Something wrong?**; a corrected value carries a faint dotted underline
  that says what it was; the footer says "Corrected by you" with **Undo** and
  **Share**. The system page lists its corrections in one line, and the "No
  known dump" group gets a one-click **Not on the SNES** (phase 7, as built).
- **Share opens, never posts.** It opens QuickStatements, a No-Intro or
  Redump page, or a prefilled GitHub issue in the user's own browser and
  account, showing exactly what will be sent: IDs, the value and the
  evidence, never a path or another game.
- **Nine phases**, filed as Waybill tasks (listed at the end), all built by 2026-12-15. The first two
  need nothing from the catalogue phases: with them, Plants vs. Zombies on
  the PSP can be corrected the day they land.

## 1. What a user can correct

A correction names a game the way the catalogue design says anything shared
must: `(system, qid)` for a Wikidata game, `(system, sha1)` for a dump (any
dump of a title resolves to that title on every install). Written `Q7798922`
or `sha1:` and 40 hex digits. As built, a game only the dump lists know is
named by the least of its dumps' sha1 (`dumps.sha1s(...)[0]`), the one its
page key `#/item/<system>/d-<first 12>` is cut from (`dumps.ref`) and its Not
interested row keeps; that row's `qid` is `'<system>:<sha1>'`, a key of
`not_interested`'s own, never a correction's subject. An arcade or Neo Geo
game's "dump" is a MAME machine, whose sha1 is the sha1 of `mame/<machine>`
(`dumps.machine_sha`), the same on every install.

| Kind | Subject | Value | What it does here | Where it goes upstream |
|---|---|---|---|---|
| `not_on` | qid | none | The game never came out on this system: `catalog.kind = 'elsewhere'` | Wikidata: remove its platform (P400) for this system |
| `is` | sha1 | a qid | This dump is that Wikidata game: the dump's title joins it (`titles.qid`, `how = 'correction'`) | Wikidata: add the platform when the item lacks it; else the shared list |
| `same` | sha1 | a sha1 | Two dumps are one game: their titles merge | The shared list (Retool's clone lists, when it is theirs) |
| `same` | qid | a qid | A version item and its work item are one game here: the first becomes the second's `work_qid` | The shared list; Wikidata's "edition of" (P629) when the user adds it |
| `apart` | sha1 | none | Take this dump out of its group, as a title of its own | The shared list |
| `kind` | qid or sha1 | `sold`, `hack`, `bootleg`, `homebrew`, `unreleased`, `unlicensed`, `aftermarket`, `not_game` | Sets `catalog.kind` or `titles.kind` (`sold` is `''`; `titles.kind` says `pirate` for a bootleg) | Wikidata's instance of (P31) for the four classes `wikidata.py` reads (hack Q64139617, bootleg Q2910554, homebrew Q123002395, unreleased Q61475894); No-Intro for a dump's flags |
| `name` | qid or sha1 | English text | The name shown on this system (`catalog.label`, put first in `catalog.aliases` so library files match by it; `titles.name`) | Wikidata's English label |
| `year` | qid or sha1 | a year | The year it came out on this system (`catalog.year`, and `catalog.released` emptied when its day is of another year; `titles.year`) | Wikidata's publication date (P577) with the platform (P400) as qualifier |
| `picture` | sha1 | marks, `<kind>:<take or *>:<reason>` | Picture Disc frames of the dump that are wrong leave every page on this install (frames.py); `*` turns down every take of a kind | Nowhere on its own: yours only. Share fills in Picture Disc's wrong-frame form |

Not corrections, and why:

- **Credits** (developer, publisher, people) are linked Wikidata items, not
  single values. A local copy would fork the history instead of fixing it,
  so a wrong credit gets a link to that statement on Wikidata and nothing
  stored (recorded decision on 840e81ce).
- **A game Wikidata lacks** already has **Not there? Add it**
  (`newitem.draft`, commits 9b6d12d and 0e50a3b). After catalogue phase 5 a
  verified dump with no item is a game anyway, with dump facts.
- **A dump no list has** can't be a correction: nobody else can check it.
  The dialog links No-Intro's DAT-o-MATIC and Redump's submission guide.
- **A pattern is a code fix.** When one rule is wrong for every row, the
  rule changes, not thousands of rows.

### The two bugs filed today, as worked examples

Both bugs were fixed before corrections were built (see the catalogue design's
phase 8); they stay as examples of where a rule ends and a correction begins.

**6f3225a5, NES hacks in search.** `names.parse_name` skips `(Hack)` and
`(Pirate)` but not GoodTools' `[h]` and `[p]`, so `Super Link Bros.
[h][Super Mario Bros.]` and `Aladdin 4 (Asia)[p]` are in `known_names` and
search. That is a pattern: 6f3225a5 fixes `parse_name`, and catalogue phase 8
builds search from No-Intro's titles, which list neither. A correction is
for the single case the rules can't see: a hack Wikidata files as an NES
game with no hack class, or a dump whose flags miss that it is a hack. There
`kind = hack` hides it everywhere the app offers games, and Share drafts
`Q…	P31	Q64139617` for the user to add on Wikidata, so the next catalogue
read reads it as a hack for everyone.

**ad3bbb59, SNES SimCity given to a prototype.** In the catalogue snapshot
the SNES dumps of SimCity join Q106936768, an item typed unreleased, on the
year tie-break, and the real SimCity (Q7798922) is left with no dump.
ad3bbb59 fixes the joiner's rank (an unreleased item takes only proto or
beta dumps). Before that lands, or for a pair the rule still gets wrong, one
correction fixes it:

```
snes	is	sha1:<the USA dump's sha1>	Q7798922
```

The title's `qid` becomes Q7798922, `how = 'correction'`, and `dumped` is
worked out after, so SimCity counts as dumped and the prototype doesn't. Its
Share goes to the shared list, not Wikidata: both items are right, only the
join was wrong.

**And the catalogue's own examples.** Plants vs. Zombies on the PSP is a
`not_on` (Share: remove the PSP from its P400 on Wikidata). Faxanadu's
`Rev PRG1` filed under another key is a `same` when a clone list misses it.
A Game Boy game that Wikidata files only under the Game Boy but that came out
for the Game Boy Color in Japan is an `is` on its GBC dump.

## 2. Where corrections are stored

```sql
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,            -- 'yours' or 'shared'
    system TEXT NOT NULL,
    kind TEXT NOT NULL,              -- is, same, apart, not_on, kind, name, year
    subject TEXT NOT NULL,           -- 'Q7798922' or 'sha1:<40 hex>'
    value TEXT NOT NULL DEFAULT '',  -- a qid, a sha1, a kind, a name or a year; '' when none
    aside INTEGER DEFAULT 0,         -- yours only: 1 sets aside the shared row with the same kind and subject
    evidence TEXT DEFAULT '',        -- a link, or the facts Liner Notes read from your copy (below)
    ref TEXT DEFAULT '',             -- shared only: the GitHub issue it came from ('#12')
    at REAL NOT NULL,                -- when it was made (shared: the day it was added to the list)
    state TEXT DEFAULT '',           -- '' applies; agrees (the sources say so now); waiting (subject not read);
                                     -- aside (a shared row you set aside; as built in phase 4)
    UNIQUE (source, system, kind, subject)
);
CREATE INDEX IF NOT EXISTS corrections_subject ON corrections(system, subject);

-- On the existing table: the source values a correction replaced, {"label": ..., "year": ..., "kind": ...}.
ALTER TABLE catalog ADD COLUMN fixed TEXT DEFAULT '{}';
```

Built as above in phase 1. `fixed` also keeps `aliases` (a `name` puts
itself first there) and `released` (a `year` empties a release day of another
year, so On this day doesn't tell another system's launch).

How it fits the store:

- **One row per kind and subject per source.** Saving a second `name` for
  the same game replaces the first (`INSERT OR REPLACE`), as
  `stamp_overrides` does in `Service.set_stamp`. A shared row and yours can
  both exist; yours wins (section 3).
- **`catalog` keeps being read whole.** `history.refresh_catalog` deletes a
  system's rows and inserts what Wikidata gave. New rows arrive with `fixed =
  '{}'`, and the apply pass runs before the transaction commits, so no page
  ever sees an uncorrected row.
- **`titles` gets no new column** for a join: the catalogue design already
  has `titles.how = 'correction'`. As built in phase 6, `titles.fixed` keeps
  what a `kind`, `name` or `year` on a dump replaced, as `catalog.fixed`
  does, and `dumps.grp` keeps the clone group the lists gave each dump, so a
  `same` or `apart` can be put back without reading the lists again. Undoing an `is`, `same` or `apart` joins that
  one system again, as **Let Liner Notes decide** re-matches a system today
  (`Service.pin` with `auto` runs `history.match_system`). As built, joining
  is `dumps.link`, local and quick (0.16 s for the GBC to 0.56 s for the
  Arcade), so it can run when the correction is saved, followed by
  `history.match_system(..., only_new=True)`: a library file matched by its
  hash (`matches.method = 'dump'`) takes its game from the title's `qid`
  (`dumps.chosen`), so it follows an `is` with no rule of its own.
- **Evidence** is free text locally and required for Share. When the user
  has the game, the dialog fills it from what `cartridge.py` already reads
  for the File panel (size, crc32, sha1, header title, serial), never the
  file's name or path. Otherwise it asks for a link: a store listing, a
  manual scan, a magazine review, a MobyGames page.

### Surviving re-reads and the catalogue rebuild

`corrections.py` has one function per layer, each idempotent and each run
inside the write it follows:

| Pass | Runs at the end of | Applies |
|---|---|---|
| `apply_catalog(db, system)` | `history.refresh_catalog`'s transaction; saving or undoing a correction | `not_on`, `kind`, `name`, `year` on qids: first puts back every value in `fixed`, then writes the corrected ones and records what they replaced |
| `apply_groups(system, groups)` | catalogue phase 1's grouping (b7cb8966) | `same` and `apart` on sha1s, as extra edges in Retool's clone groups |
| `apply_titles(db, system)` | catalogue phase 2's join (2687f3dd), after `names.link` and before `dumped` is worked out | `is`, `same` on qids (`work_qid`), `kind`, `name`, `year` on sha1s |

As built in phase 1, one entry point, `corrections.apply(db, system)`, runs
every pass there is, and every write that reads a source again ends in it,
inside its own transaction: `history.refresh_catalog` (a catalogue read),
`dumps._keep` (a dump build: No-Intro and Redump through `dumps.read`, MAME's
Arcade and Neo Geo through `mame.keep`, and the regrouping of kept dumps when
no list moved) and `dumps.link` (the join, `names.join` over titles, both
where it joins and where it marks an untrusted or empty system NULL). Phase 6
brought the dump passes (below, "Phase 6 as built"). Where the table puts the
passes elsewhere, the code shows:

- **Grouping is not a write.** `dumps.group` and `mame.py` build the titles in
  memory and `dumps._keep` writes them, so `apply_groups` belongs in `_keep`,
  before it matches old ids, as the one place every grouping passes.
- **The join is `dumps.link`, not `names.link`.** `names.join` is the joiner
  both share; `dumps.link` works out `titles.qid`, `work_qid` and the
  `dumped` marks in memory and writes them in one transaction. `apply_titles`
  changes its `qid` and `work_qid` before the marks are worked out, so
  `dumped` follows an `is`. Since catalogue phase 8 search is made from
  titles after the join (`dumps.search_names`), so it follows too.

Then `Service.rerank()`, as `set_stamp` and `pin` call it, since ranks read
`catalog.kind`.

- A Wikidata re-read, a monthly DAT refresh, a clone list change or a full
  rebuild of `dumps` and `titles` all end in the same pass, so every
  correction comes back. The catalogue design keeps a title's id across a
  rebuild when it keeps most of its hashes, and corrections don't depend on
  it anyway: they name dumps by sha1.
- **A correction whose subject isn't there** (a system not read yet, an item
  Wikidata merged away, a dump No-Intro dropped) is kept with `state =
  'waiting'` and does nothing. It applies when the subject comes back.
- **A correction the sources now agree with** (Wikidata dropped the PSP
  platform; the joiner now picks Q7798922 on its own) gets `state =
  'agrees'`, shown as "Sources agree now". It is kept: Wikidata can be edited
  back (recorded decision).

## 3. What wins on conflict

From strongest to weakest, per kind and subject:

1. **Your correction**, including a set-aside of a shared one.
2. **The shared list.**
3. **Dumps** on trusted systems (`systems.trusted`: consoles, handhelds and,
   since catalogue phase 7, the Arcade and Neo Geo from MAME) for existence,
   the system's year and regions.
4. **Wikidata** (labels, history, kinds it reads from P31).

This extends the catalogue design's table, whose last row says "anything a
correction covers: the correction". Yours beat the shared list (recorded
decision): the install is yours, and a set-aside is a local row, so undoing
it brings the shared fix back.

Contradictions:

- **Two of yours that can't both hold** (`not_on` Q on the SNES and `is`
  some SNES dump as Q): saving the second replaces the first, and the dialog
  says so before it saves ("This replaces your correction of 3 December:
  not on the SNES").
- **A dump that joins a game you said is not on the system:** the correction
  still wins, and the system's corrections list marks it "a dump joins it,
  check". The shared list's own check refuses such pairs (section 6).
- **Within the shared list**, two lines on one kind and subject fail its
  check, so there is never a tie to break.

Against the local choices that exist today, all kept as they are:

| Today | Keyed by | With corrections |
|---|---|---|
| Pins (`matches.method = 'pinned'`, `history.pin`) | library file | A pin is about your file and wins for it. Catalogue phase 6 (989bd0d6) now knows a file's hash (`dumps.identify`), so pinning a file whose hash is a known dump also saves `is` for that dump, so Missing, search and the item page agree (recorded decision). Existing pins are left alone. |
| `stamp_overrides` | `(system, qid)` | Unchanged: a stamp is a judgment of fame, not a fact about the game. |
| `need_overrides` | library file | Unchanged; `needs.py` already calls them "your own corrections" of what a game needs to play. |
| `not_interested` | qid, or `'<system>:<sha1>'` for a dump-only game | Unchanged: a taste, not a fact. |

## 4. On screen

At a glance and quiet: nothing new until something is wrong, then one line.
The pieces are the ones the pages use today: the `provenance` footer line,
`linkish` buttons, `modal()`, `faint` notes, and the way **Not interested**
turns into **Suggest it again**.

### The game page and the page for a game you don't have

- **Footer.** `gameFoot` today reads "Matched to Wikidata as SimCity. Wrong
  game?". It becomes "Matched to Wikidata as SimCity. Something wrong?".
  The item page's line, "Wikidata lists it among Super NES games, as
  Q7798922.", gains the same link.
- **The dialog**, "What's wrong with SimCity?", is a short list, one line
  each, the likely ones first:
  - *It's a different game*: today's picker (`picker(g)`), unchanged. On a
    dump-only page: "Same game as…", a search among this system's games.
  - *It never came out on the Super NES*
  - *It's a hack, a bootleg, a prototype or homebrew*: a select of kinds
  - *Its name is wrong*: a text field, filled with the current name
  - *It came out on the Super NES in another year*: a year field
  - *A credit is wrong*: a link to the item's statements on Wikidata, no form

  Picking one shows its field and an optional "How do you know?" line
  (filled from the cartridge when you have the game), then **Save**. Nothing
  is shared on Save.
- **After saving**, the footer reads "Corrected by you: never came out on the
  PSP. Undo · Share". A shared one reads "Corrected by Liner Notes' shared
  list (#12). Set aside". Several are joined by " · ".
- **A corrected value** (the name in the header, the year) carries a faint
  dotted underline whose title says what it was: "Corrected by you on 14
  December. Wikidata says 1990." `catalog.fixed` holds what Wikidata says.
  The item page takes its name from the item (`items.label`) before the
  catalogue (`Service.item`), so a corrected `catalog.label` has to win
  there; a library game's page shows its file's name, as today.

### The system page

- **One line** under the games, in the footer style, only when there are
  any: "4 corrections on the Super NES: 3 yours, 1 shared. See them". It opens
  a list: what each says, the game, when, whose, its state (applies, sources
  agree now, waiting, a dump joins it), and Undo, Share or Set aside.
- **The "No known dump" group** (catalogue phase 3, f13f31d9) is the review
  list the catalogue design names as the first input to corrections. Each card
  there gets a quiet **Not on the Super NES** button, which turns into
  **Undo** once pressed, as **Not interested** does. The game leaves the
  group the next time the page is drawn.

### Everywhere else

Nothing changes on Discover, explore or search cards: a corrected game just
reads right, or is gone from what is offered.

## 5. Undo

- **Undo** on a correction of yours deletes its row. `apply_catalog` puts
  back the values in `fixed` at once; an `is`, `same` or `apart` joins that
  system again, as **Let Liner Notes decide** does today (`dumps.link`, under
  a second, section 2).
- **Set aside** on a shared one saves a row of yours with `aside = 1`.
  Undoing that brings the shared correction back.
- Nothing a correction does is lost to undo: the sources are never
  overwritten, `fixed` holds what was replaced until the next read brings
  the sources again anyway.
- Each save, undo and set-aside is written to the events log (`store.log`,
  kind `corrections`), which the Settings page shows. On a shared server that
  is how the owner sees who changed what and when.

## 6. Upstream: Share

The app never edits anything anywhere. Share builds a draft and opens it in
the user's browser, where they read it, change it and send it under their
own account. It shows exactly what will be sent before opening.

### Wikidata errors: QuickStatements, as Not there? Add it

`newitem.link` already turns v1 commands into a QuickStatements URL. Share
reuses it:

| Correction | Draft |
|---|---|
| `not_on` | `-Q…	P400	<the system's platform>` (a leading minus removes the statement) |
| `kind` (hack, bootleg, homebrew, unreleased) | `Q…	P31	Q64139617` (the class `wikidata.py` reads for that kind) |
| `name` | `Q…	Len	"SimCity"` |
| `year` | `Q…	P577	+1991-00-00T00:00:00Z/9	P400	<platform>` (the platform as qualifier) |
| `is`, when the item has no P400 for this system | `Q…	P400	<platform>` |

The platform is the system's first `systems.py` platform, the one its
catalogue is read by, as `newitem.draft` uses. A link given as evidence
goes in as the reference (S854) with the day (S813), as rdb facts do in
`newitem.draft`. The dialog says what happens next: "Once Wikidata has it,
the next catalogue read agrees with you, and your correction shows Sources
agree now."

### Dumps: No-Intro and Redump

A wrong or missing flag on a dump, or a dump that should exist, gets links
to DAT-o-MATIC's submission pages (cartridges) or Redump's guide (discs),
with the hash facts to copy. Neither site is fetched (the catalogue design
reads their DATs only through libretro-database on GitHub).

### Everything else: Report to the shared list

For `is`, `same`, `apart`, and anything Wikidata can't express, **Report**
opens a prefilled GitHub issue on Liner Notes' repository:
`https://github.com/Deep-Cuts/liner-notes/issues/new` with a title,
the `corrections` label, and a body holding the line itself in a code block,
the evidence, and the app's version. No server of Liner Notes, no accounts.

An issue, not a pull request (recorded decision): a pull request would make
each contributor a contributor to the repository, and an issue needs no
fork. Nate reads it, checks it, and commits the line himself; `ref` keeps the
issue number, which is the contributor's credit.

### The shared list

- **Files.** `corrections/<system>.tsv` in the repository, one line per
  correction, tab-separated, after a header line naming the format:

  ```
  # Liner Notes corrections, format 1: system, kind, subject, value, evidence, ref, day
  snes	is	sha1:<the USA dump's sha1>	Q7798922	https://…	#12	2026-12-20
  psp	not_on	Q<Plants vs. Zombies>		https://…	#13	2026-12-20
  ```

  It carries only IDs, our judgments and links: no names copied from the
  DATs, nothing from IGDB (the catalogue design's Left open on Redump's
  terms; the task note on IGDB's).
- **Checks.** `make check` gains an offline test that every file parses,
  every line's system matches its file, every subject and value has the
  right form, every kind is known, and no two lines share a kind and
  subject or contradict (`not_on` beside an `is` for the same item). The
  tests never use the network (README, Development), so whether the IDs
  exist is a second CI job that runs only when `corrections/**` changes: it
  asks Wikidata for the qids, 50 a request with the descriptive User-Agent,
  and reads the sha1s against libretro-database's `metadat` DATs.
- **Fetching.** Each install lists the folder through GitHub's contents API
  (one request; each entry's blob sha says whether it changed), then fetches
  only the changed files of followed systems from `raw.githubusercontent.com`,
  all through `boxart.GATE`, monthly (`names.REREAD_DAYS`), with the backoff
  of `names._failure`. The shas are kept in a setting. A fetched file
  replaces that system's shared rows in one transaction and runs the apply
  passes. A line of a kind this version doesn't know is skipped and counted.

### libretro-database

Until catalogue phase 8 replaces them, search reads libretro's `rdb` names.
A wrong name there gets a link to libretro-database's repository, where its
own contributors take pull requests.

## 7. Export and import

- **Settings** gains one line: "Your corrections: 7. Export · Import".
- **Export** downloads `liner-notes-corrections.tsv`: the shared list's
  format, every correction of yours including set-asides (as `aside:not_on`
  and so on), with the day each was made.
- **Import** reads such a file, shows "12 corrections: 9 new, 2 already here,
  1 for a system not read yet", and saves them. Of two for one kind and
  subject, the newer wins. The upload goes through `BIG_BODIES` in
  `server.py`, as card reads do: `MAX_BODY` is 64 KB.
- **A mirror file.** After each change the same export is written to
  `corrections.tsv` in the data folder. On start, an empty `corrections`
  table with a mirror beside it is filled from it. The database is mostly a
  cache of public data that people delete to rebuild; corrections are the
  work in it worth keeping (recorded decision). Pins, stamps, needs and not
  interested are keyed by library path and stay out for now.

## 8. Who may correct on a shared server

Anyone who can open the page, as for pins, stamps and needs today (recorded
decision). The server has one password and no accounts (`server._authorised`:
HTTP Basic, any user name, `LINER_NOTES_PASSWORD`), or none on localhost and
with `LINER_NOTES_OPEN`. Every correction has Undo and is in the events log.
Share sends nothing from the server: each person's browser opens Wikidata or
GitHub under their own account, and the server stores nothing of theirs.

## 9. Migration

- **Schema:** `CREATE TABLE IF NOT EXISTS corrections` and `ALTER TABLE
  catalog ADD COLUMN fixed`, in `Store.__init__` the way `others` and
  `places` were added. No `reread`: `fixed` starts `'{}'`, which means
  nothing corrected.
- **Nothing to convert.** Pins, stamp overrides, need overrides and not
  interested stay in their tables. Since phase 8, a new pin on a file with
  a known hash also saves an `is` (as built, below).
- **The shared list** started with 359 lines for the Game Boy Color (phase 4
  as built, below); each install reads it at its first start of a version
  that brings it.
- **`kind = 'elsewhere'`** is a new value. Every query that offers games
  tests `COALESCE(kind, '') = ''` and so leaves it out; the item page shows
  it with its footer line. As built, eleven of those queries also test
  `dumped IS NOT 0`, and Missing's "No known dump" group
  (`_missing_where(nodump=True)`) tests the kind too, so a game said not to be
  on a system leaves both groups. Search (`Service.known`) tests no kind: it
  leaves out the games a `not_on` holds for, and a request for one is refused
  (`_need_dump`). `names.join` still joins dumps to an `elsewhere` game (it is
  not in `names.CATALOG_SKIP`), so `dumped = 1` beside `kind = 'elsewhere'` is
  the "a dump joins it, check" of section 3. A set merge (`romsets.merge`) leaves out a dump
  whose item has any kind and lists it among the calls to check, so a dump
  matched to an `elsewhere` game shows there with that reason.
- **Rollback:** delete the rows; `apply_catalog` restores `fixed` and the
  next join undoes the rest.

## 10. Build plan

Each phase is one Waybill task in liner-notes, small enough for a session,
and leaves the app working. Ids are the tasks filed with this note.

1. (d4f52a6d, done) **Store corrections and apply them to the catalogue.** The table, `catalog.fixed`,
   `corrections.py` with `apply_catalog` called at the end of
   `history.refresh_catalog`'s transaction; `not_on`, `kind`, `name`, `year`
   on qids; `POST /api/corrections` and its undo; events; rerank; tests.
   Depends on nothing. As built, below.
2. (dd0c5926, done) **Correct a game from its page.** Something wrong? on the game and item
   pages, the dialog, the corrected-value underline, the footer's Undo; the
   README's matching section. Depends on 1. As built, below.
3. (0288f2f4, done) **Share corrections upstream.** QuickStatements drafts through
   `newitem.link`, the No-Intro and Redump links, Report as a prefilled
   GitHub issue, the "exactly what will be sent" view. Depends on 2. As
   built, below.
4. (0f60006d, done) **The shared corrections list.** `corrections/` with its header, the
   offline check in `make check`, the ID check job on `corrections/**`, the
   monthly fetch into shared rows, Set aside. Depends on 1. As built, below.
5. (85fb9780, done) **Export, import and the mirror file.** Settings' line, the TSV round
   trip, `BIG_BODIES`, filling an empty table from the mirror. Depends on 1.
   As built, below.
6. (83de2457, done) **Correct dumps: is, same, apart.** `apply_groups` in the dump build,
   `apply_titles` in the join, "Same game as…" on dump-only pages, their
   Report. Depends on 3; the catalogue tasks it named (b7cb8966, 2687f3dd and
   7df45ec8) are done. Brings `kind`, `name` and `year` on sha1s too. As
   built, below.
7. (6063d9fc, done) **Corrections on the system page.** The one-line list and its dialog,
   **Not on the …** on the "No known dump" group. Depends on 2 and
   f13f31d9. As built, below.
8. (58b143d5, done) **Pins on known dumps save a correction.** Pinning a file whose hash
   is a known dump saves `is` for that dump. Depends on 6 and 989bd0d6. As
   built, below.
9. (b58536f7, done) **IGDB hint while reviewing (owner's install).** With IGDB set up, the
   "No known dump" review list marks games IGDB knows on that system, as a
   hint only; nothing from IGDB is stored in a correction or the shared list.
   Depends on 7. As built, below.

Phases 2, 4 and 5 can go in any order once 1 is in. Catalogue phases 4
(explore, 36bf06c5), 7 (arcade, e8a86eb4) and 8 (search, aa3ca526) need
nothing from these, nor these from them: the passes run over whatever
titles exist. All eight catalogue phases were live by 2026-12-15.

### Phase 1 as built

`linernotes/corrections.py`. The table and `catalog.fixed` are in
`Store.__init__` as section 2 has them, with the index on `(system,
subject)`. `apply(db, system)` runs at the end of the catalogue read, the
dump build and the join, inside each one's transaction (section 2), and
after each save and undo. `apply_catalog` puts back every row whose `fixed`
is not `'{}'`, then for each game and column takes yours (unless it only sets
a shared one aside), else the shared list's, the newer first; `not_on` and
`kind` both write `catalog.kind`. Each correction's `state` is written as it
goes: `waiting` when its game isn't in the catalogue (or the catalogue was
never read), `agrees` when the source already says so (for `not_on`, when a
catalogue read no longer files the game there). A system with no corrections
costs two small queries a pass.

`POST /api/corrections` takes `{system, kind, subject, value, evidence}` and
saves one of yours (`Service.correct`), or `{undo: id}` and deletes it; the
shared list's rows can't be undone, only set aside (phase 4). Saving a second
of the same kind on the same game replaces the first, as does `not_on` a
`kind` and the other way round, and the answer lists what it replaced, for
the dialog to say. Values are checked: a known catalogue system, a qid, a
kind from the list, a name of 1 to 200 characters, a year from 1947 to two
years ahead. A `sha1:` subject is refused until phase 6. Each save and undo
is in the events log (kind `corrections`) and ranks are worked out again.
Tests: `tests/test_corrections.py`, Plants vs. Zombies on the PSP surviving a
catalogue read, a dump build and a join, and the HTTP round trip.

### Phase 2 as built

`gameFoot` and the item page's footer line end in **Something wrong?**
(`somethingWrong` in `app.js`), which replaces **Wrong game?**; an unmatched
library game keeps **Find it** and **Not there? Add it**. The dialog's
choices are radio lines; picking one shows its field, the optional **How do
you know?** line, a note when it replaces a correction of yours (the same
pairs `corrections.save` replaces) and **Save**. Where the code differs from
section 4:

- **It's a different game** is offered only on a library game's page, where
  it closes the dialog and opens the picker. A game you don't have has no
  file to match, and "Same game as..." on an item waits for phase 6.
- **The other choices need the catalogue's row.** A library game pinned to an
  item its system's catalogue doesn't list would only save a `waiting`
  correction, so its dialog offers the picker and the credit link alone, and
  says why.
- **What the pages carry.** `corrections.of_game` gives both pages a
  `corrected` field: the catalogue's label, year and kind as shown,
  `catalog.fixed`, and the game's corrections with what each says
  (`corrections.says`). `Service.item` takes the corrected `catalog.label`
  over `items.label` when a `name` holds.
- **The underline is on the item page only**: its name and year. A library
  game's page shows its file's name and its gamelist's year, which no
  correction changes, so its footer line is the only mark there. A corrected
  year on an item page replaces the dumps' year beside it.
- **How do you know?** is filled once the dialog's first choice is made,
  from `/api/cartridge`, which now carries `evidence`
  (`corrections.evidence`): the verified dump's name, the header's titles,
  serial, region, version and maker, the size and the hashes, never the file
  name (`cartridge.describe`'s `file`) or its folder.
- **The footer** reads "Corrected by you: is called "Lantern Moth DX". Undo
  · came out on the Game Boy in 1993. Undo", each with its day as a title,
  and "(the sources agree now)" after one whose state is `agrees`. A shared
  row would read "Corrected by Liner Notes' shared list (#12): ..." with no
  button until phase 4 brings **Set aside**. Share is phase 3.

Tests: `tests/test_corrections.py`, both pages' `corrected` before and after
a name and a year, a game the catalogue doesn't list, and evidence that never
names the file.

### Phase 3 as built

`corrections.share(store, id, version)` drafts a correction of yours (the
shared list's rows are already shared) and `GET /api/corrections/share?id=`
serves it; nothing is saved or sent. The footer's line gains **Share** beside
**Undo**, left off once the sources agree. Its dialog says what the
correction says, then shows each draft before its button: the item, each
statement it takes away, adds or sets, the reference, and the commands, for
Wikidata; the title, label and body, for an issue. The buttons are plain
links opening a new tab. Where the code differs from section 6:

- **`not_on` checks the item's platforms first.** A system's catalogue is
  read by all its platforms, so the Game Boy Color's lists games Wikidata
  files only under the Game Boy. When the item's statements were read
  (`items.facts`' P400) and lack the system's first platform, Wikidata is
  right and there is nothing to remove: Share goes to the shared list, and
  says why. When they weren't read, the draft removes the first platform.
- **`kind` also takes away the class Wikidata had wrong.** Correcting a game
  Wikidata files as unreleased to *a game as sold* drafts `-Q… P31
  Q61475894`. Unlicensed, aftermarket and not a game are no class Liner
  Notes reads, so they go to the shared list; when Wikidata had one of the
  four classes, its removal is drafted too, and the issue carries the rest.
  A `kind`'s dialog also links the system's dump lists, in case a dump's
  flags say the same wrong thing.
- **`name` keeps the old label as an English alias** (`Aen`), so a search
  for the name Wikidata had still finds the item.
- **Only added statements carry the reference.** A removal takes none in
  QuickStatements. The reference is the first link in How do you know?; text
  with no link adds no reference.
- **The issue** has the `corrections` label, the title "Correction:
  <Wikidata's name> <what it says>", and a body with the list's header and
  line in a code block (`ref` left empty for the issue's number, the day
  today), the item's Wikidata link, How do you know? and the app's version.
  GitHub keeps the label only for people who can triage the repository;
  everyone else's issue arrives unlabelled.
- **Dumps.** Something wrong? gains **A dump of it is wrong or missing** when
  the system's dumps come from No-Intro or Redump (`corrections.dump_lists`,
  the `dumps` table's `source`, kept an hour): links to DAT-o-MATIC and
  No-Intro's wiki page on submitting, or Redump's forum post on submitting
  and dumping.guide, with your copy's facts to copy. Nothing is saved.
- **`is`** is drafted already (`Q… P400 <platform>` when the item lacks the
  platform, else the shared list), for phase 6; no `is` can be saved yet.

Tests: `tests/test_corrections.py`, the commands each kind drafts and the
links they open, a Game Boy game in the Game Boy Color's catalogue, the
issue's URL and that its body names no other game, the dump lists, and the
HTTP route saving nothing.

### Phase 4 as built

`corrections/<system>.tsv` holds the list, each file the header of section 6
then one line a correction. `corrections.read_list` reads a file as every
install does; `corrections.check_file` adds what only the repository must
meet (the file named for a system Liner Notes reads a catalogue for, the
header exactly, a new line at the end), and `tests/test_shared_list.py` runs it
over every file in `make check`. A line has seven fields: the file's system, a
kind of section 1, a subject and value of the forms that kind takes (`not_on`
names an item, `is` and `apart` a dump, `same` two of one form), evidence with
no tab or doubled space, a ref that is `#` and an issue number or empty, and
the day. Of two lines on one kind and subject, or that can't both hold
(`not_on` and `kind` on one item, `not_on` an item an `is` names), the first
stands and the second fails the check. A kind this version doesn't know is
skipped and counted, never an error at home; a file of a newer format is
skipped whole. Rows of kinds no pass applied yet (`is`, `same`, `apart`) were
stored and waited for phase 6, which applies them; `is` and `same` on one dump
can't both stand in a file either.

`scripts/check_corrections.py --online` is the ID check, run by
`.github/workflows/corrections.yml` when `corrections/**` changes: every qid
asked of Wikidata, 50 a request with a descriptive User-Agent, failing on one
missing or merged into another; every sha1 read against the system's No-Intro
and Redump DATs in libretro-database's `metadat/` (`dumps.files`), MAME's
systems noted as not checked. A `not_on` whose item Wikidata now files under
the system's own platform is printed for a look, not failed, since Wikidata
can change under a line that was right.

Where the code differs from section 6:

- **The list ships with the app.** `corrections.BUNDLED` is the repository's
  `corrections/`, which the Dockerfile copies beside `linernotes/`. At each
  start (`Service.settle_shared`, before the first rerank) a file whose blob
  sha differs from the one the last version brought replaces that system's
  shared rows, unless GitHub's copy of the same bytes was read already; a file
  a version stops bringing goes, unless GitHub's copy was read over it. So a
  new install has the list with no request.
- **Fetching** (`corrections.fetch_shared`) lists `corrections/` through the
  contents API, then fetches, through the GitHub gate, each changed file of a
  followed system or of one already read, and keeps it only when its bytes
  hash to the listing's sha (raw.githubusercontent.com can lag the API; the
  file waits a month). A file gone from the listing takes its rows. It runs
  in the names job (`Service.gather_names`), due monthly
  (`corrections.shared_due`: `names.REREAD_DAYS`, `names._failure`'s backoff,
  kind `shared corrections`). What was read is in the `shared corrections`
  setting: each system's blob sha, the bundled ones, and when. Each file read
  is a line in the events log (kind `corrections`).
- **A 404 is quiet.** The repository is private for now, so GitHub answers
  404 to every install. That is taken as "not published": what came with the
  version stays, no failure is recorded, and it is asked again in a month.
- **Set aside** (`corrections.set_aside`, `POST /api/corrections {aside: id}`)
  saves a row of yours with `aside = 1` for the shared row's kind and subject;
  the shared row's state becomes `aside`. The foot of the page reads
  "Corrected by Liner Notes' shared list (#12): never came out on the Game Boy
  Color. Set aside", and once set aside "Set aside: Liner Notes' shared list
  says it never came out on the Game Boy Color. Bring it back", which is Undo
  on your row. When a correction of yours on the same kind already wins, Set
  aside is refused and not offered. Saving a correction of yours keeps a
  set-aside of the shared list's rival kind (`not_on` beside `kind`), so
  undoing it doesn't bring that one back.

**The first lines.** `corrections/gbc.tsv` began with 359 `not_on` lines, one for
each Game Boy Color catalogue game that all of these prove, on rime's data of
2026-12-15 and checked again against Wikidata and No-Intro that day: Wikidata
files it under the Game Boy (Q186437) and not the Game Boy Color (Q203992)
(the item's P400 as read into `items.facts`, and wbgetentities); a No-Intro
Game Boy dump of a sold title joins it; no Game Boy Color dump does
(`dumped = 0`); and no Game Boy Color dump or title has the name key of its
label or of any of those Game Boy dumps, so it isn't a join the joiner missed.
Each line's evidence names one such Game Boy dump by sha1 and no DAT name.
Left out: 150 whose statements were never read, 29 Wikidata files under the
Game Boy Color too (Wikidata's to fix, or a join missed), 21 with no Game Boy
dump, 3 with a kind and 3 whose name a Game Boy Color dump shares. None had a
ref: they came from no issue.

The same day a second pass added 74 more, for 433. It took all 209 Game Boy
Color catalogue games with no known dump that weren't on the list (the 206 left
out above, and The Bugs Bunny Crazy Castle, Chuck Rock and Super Mario Bros.,
which the catalogue gained when it began reading platforms ranked below a
preferred one), read every one's P400 with wbgetentities through
`wiki.client.Polite`, 50 a request, and applied the same proof on rime's data.
71 whose statements rime never read passed, with Bugs Bunny, Chuck Rock and Arcade
Classic No. 2 (Q63181477), whose Game Boy dump the shared list joins
(`gb.tsv`). Of the 135 that failed, 65 are filed under the Game Boy Color
(Super Mario Bros. among them, for Deluxe), 61 have no Game Boy dump joined, 6
have only an aftermarket Game Boy title (homebrew: Deadeus, Ninja Twins), and
3 share a name key with a Game Boy Color dump (Game & Watch Gallery, Micro
Machines 2, Dragon's Lair).

Tests: `tests/test_shared_list.py`, the committed files, the forms a line may
take, duplicates and contradictions, a load replacing a system's rows, yours
winning, Set aside and Bring it back, the bundled copy read once and dropped
when gone, the monthly fetch asking only for what moved, a file that doesn't
hash to its listing, the quiet 404 and the backoff, and the service's routes.

### Phase 5 as built

`corrections.export` writes every correction of yours in the shared list's
format: the header, a comment line saying what the file is and the day, then
one line each by system and game, a set-aside as `aside:<kind>` with no
value, evidence on one line (`_cell`), `ref` empty, and the day it was made.
`GET /api/corrections/export` serves it as `liner-notes-corrections.tsv`.
`corrections.import_text` reads such a file (`read_export`, each line through
`list_line` for its own system, which takes `aside` for a set-aside) and
`POST /api/corrections/import {text, preview}` saves it or, with `preview`,
counts what it would do inside a write it rolls back. The route is in
`BIG_BODIES`; `IMPORT_MAX` caps the text at 8 MB. After each save, undo, set
aside and import, `Service._write_mirror` writes the export to
`corrections.tsv` in the data folder (a `.part` file renamed over it), and
`Service.__init__` runs `corrections.settle_mirror` before the server can
take a write. Each import and each refill is a line in the events log.

Where the code differs from section 7:

- **Settings has a Corrections panel**, not a line in another: one sentence
  on the data folder's copy, then "Your corrections: 7" with **Export** (only
  when there is one) and **Import**. Import's dialog shows the file's
  sentence, "12 corrections: 9 new, 2 already here, 1 for a system not read
  yet.", and a button saving the new and newer ones.
- **Newer is by day.** A line carries only its day, so a line replaces a
  correction of yours when its day is later; on the same day yours stays.
  The file's own lines go oldest first, so of two in one file the newer
  stays too. A line replaces what saving it would: the same kind on the same
  game, and `not_on` and `kind` each other, keeping a set-aside of the
  shared list's rival. The preview's counts are new, newer than yours,
  already here (the same kind, value and set-aside), older than yours (left
  out), for a system not read yet, kept for a later version, lines that
  would not read, and lines of a kind this version doesn't know.
- **A set-aside is kept with nothing to set aside yet.** A refill runs
  before the shared list is read at start, so an `aside:` line is saved
  whether or not the shared row exists, and holds once it does.
- **Kinds this version doesn't apply** (`is`, `same`, `apart`, and `kind`,
  `name` or `year` on a dump), which a later version's export may hold, are
  saved and wait as the shared list's do.
- **The refill asks for no correction of yours, not an empty table.** It
  runs in `Service.__init__`, before `settle_shared`, so on a new database
  both mean the same; asking for yours also covers a database an older
  version started first, which would read the shared list into it. A start
  with corrections of yours and no mirror (the first of this version) writes
  the mirror; otherwise a start leaves it alone. Ranks are worked out again
  after a refill, at the start of the schedule.

Tests: `tests/test_corrections.py`, the round trip with a set-aside between
two installs, the newer of two (yours, the file's own, and `not_on` over
`kind`), files that aren't corrections, a database deleted and started again
filling from the mirror and applying once the catalogue is read, the first
start writing the mirror, and the HTTP routes with a body over `MAX_BODY`.

### Phase 6 as built

Corrections name dumps now: `is` (a dump is that Wikidata game), `same` (two
dumps are one game, or two items are), `apart` (a dump is a game of its own),
and `kind`, `name` and `year` on a dump's game. `corrections.check` takes the
forms `list_line` reads; a sha1 is kept in small letters. Saving `is` or
`same` on a dump replaces the other, as `not_on` and `kind` do. The passes:

- **`apply_groups(db, system)`** runs inside `apply`, so at the end of
  `dumps._keep` (every No-Intro, Redump and MAME build, and a pressing's
  merge of them through `dumps.keep_into`), of `dumps.link`, of a
  catalogue read and of each save and undo. It first puts every dump back in
  the game its lists gave it (`dumps.grp`, filled from `titles.grp` once for
  existing rows), then applies `apart` (the dump becomes a game of its own,
  `titles.grp = 'apart:<sha1>'`, its name its own, its kind from its flags,
  no year or makers since the rdb gives those for the group) and `same` (the
  first dump's game moves into the second's; its row stays, marked gone and
  `merged` in `titles.fixed`, so its page key leads to the game it joined).
  `_keep` never lets a regrouped game take an apart game's id, and resets
  `titles.fixed` on each game it writes.
- **`apply_titles(db, system)`**, after it: `kind`, `name` and `year` on a
  dump, with what the lists said in `titles.fixed`. A bootleg writes
  `titles.kind = 'pirate'`, never released `proto`, a hack `hack` (left out of
  search and of the dump-only list). A corrected name is a name to search by.
- **`apply_joins(db, system, qid, work_qid)`** is called by `dumps.link` once
  `names.join` has joined, before it works out broader items and `dumped`:
  `is` sets the dump's game to the item, `how = 'correction'`, which counts as
  a firm join (`dumps.FIRM`), so a library cartridge that is the dump follows
  it; then `same` on two items makes the games joined to either take the
  other as `work_qid`, so both count as dumped. A game joined by a correction
  is not given a broader item by its name. `link` writes the states.

Where the code differs from sections 1 to 5:

- **Applying an `is` needs a join**, which reads the whole system. Saving,
  undoing or setting aside any correction of a dump, or one changing how dumps
  join (`corrections.joins_moved`), marks the system's dumps for joining
  (`dump_state.linked_at = 0`), and the service starts `Service.rejoin`, a
  background job (`rejoin:<system>`, lane `corrections`): `names.rejoin`
  (`dumps.link`, then the system's names for search, `names.link`), then
  `history.match_system(..., only_new=True)` and the ranks. A page of that
  system is drawn again when the job ends. A shared-list file read or dropped
  marks the system too, for the next names pass; so does an import.
- **An `is` to an item the system's catalogue doesn't list** applies anyway
  (state `''`): The Bugs Bunny Crazy Castle (Q3986143) is filed under the NES
  at normal rank, which the catalogue query misses (293b44c5). The game stays
  among the system's dump-only games (`dumps.unlisted` keeps a game joined by
  a correction to an item not in the catalogue), and its page says which item
  a correction joined it to, until a catalogue read files the item there.
- **States.** `waiting` when the dump is not in the lists (or, for `same` on
  items, no game is joined to either); `agrees` when the joiner already said
  so, the lists already group the two dumps, or the dump is alone in its group.
- **Dump-only pages.** `Service.dump_item` carries `corrected`
  (`corrections.of_dump`: the game's name, year and kind as shown, what the
  lists said, its dumps, and the corrections on any of them) and `joined`.
  **Something wrong?** there offers *It's the same game as another* (a search
  of the system's Wikidata games and its other dump-only games by every word
  of the name, then by each word left out in turn, `GET
  /api/corrections/same`: a Wikidata game saves `is`, a dump-only game
  `same`), *One of its dumps is another game* (when it has more than one),
  the kind, name and year, and the dump lists. A Wikidata game's page lists
  the `is` corrections that name it ("... is this game") with Undo.
- **Share** for a dump goes to the shared list, as section 6 says, with an
  `is` drafted for Wikidata only when the item's statements lack the
  system's platform (an item the catalogue lists is read by it: only the
  join was wrong). The issue's title names both games.

**The first lines.** 8ca0e53f found dumps joined to the wrong item on rime.
Each is a line now: Game Boy, the 1995 Centipede and Millipede compilation
`apart` from Accolade's Centipede and `is` its own item; Game Boy Advance,
Road Trip: Shifting Gears; NES, Double Strike; Game Gear and Master System,
Spider-Man vs. The Kingpin; Nintendo 64, Elmo's Number Journey; Game Boy
Color, Quest RPG: Brian's Journey; Super NES, Maximum Carnage. Two PlayStation
2 games the joiner missed are too: Return to Castle Wolfenstein's Operation
Resurrection and DreamWorks Kung Fu Panda.

Tests: `tests/test_corrections.py`, the SimCity pair (an `is` agreeing with
the joiner, one overruling it, undo), the Centipede compilation (`apart`
then `is`, a dump build, undo), `same` on two items and on two dumps, `kind`,
`name` and `year` on a dump, waiting, an item the catalogue doesn't list, a
shared `is` and its rejoin, Share, the migration, and the HTTP round trip on
a dump-only page with its rejoin job.

### Phase 7 as built

`corrections.of_system(store, system, who, q, offset, limit)` counts a
system's corrections, yours and the shared list's (a set-aside of yours is
not one: it shows on the shared row it sets aside), and those to check: a
`not_on` that applies while a verified dump joins the game all the same
(`catalog.dumped = 1`), the "a dump joins it, check" of section 3. With a
`limit` it lists them too, those to check first, then yours, the newest
first, then the shared list's by name; `who` keeps yours, the shared list's
or those to check, and `q` those whose game's name or what they say holds
every word. Each row carries the game's name as its source gives it (not the
corrected one, so "Comet Garden: is called "Comet Garden DX"" reads right),
its page key (the qid, or `d-` and 12 hex digits for a dump, none when
nothing here knows it), what it says, its state, and for the shared list's,
`beaten` when one of yours on the same kind and subject wins and `aside_id`,
your set-aside, for **Bring it back**. `GET /api/corrections/system` serves
it; with `limit=0` only the counts, two small queries, so a system with none
costs its page almost nothing.

On screen (`systemFixes`, `systemFixesList` and `noDumpCard` in `app.js`):

- **The line** sits under the system's games, after the page is drawn, in
  the footer's voice: "4 corrections on the Super NES: 3 yours, 1 shared.
  See them", ", all yours" or ", all from the shared list" when there is one
  source, and "2 to check." before **See them** when any are. It is hidden
  when there are none.
- **The list** is a dialog, one row a correction: the game (a link to its
  page), what it says ("never came out here": the dialog names the system),
  whose and when ("Yours, 14 December"; "Shared list #12" only when yours
  are listed too or it came from an issue, so the Game Boy Color's 359 rows
  are one line each), and a state only when it isn't simply applied (a dump joins it,
  sources agree now, waiting, set aside, yours wins), with **Undo** and
  **Share**, **Set aside** or **Bring it back**. Rows set aside or agreed
  with are dimmed. For a long list (the Game Boy Color's 359 shared lines)
  chips filter by whose and to check, each with its count, and a name filter
  shows past a dozen; 60 rows a page. A chip that would be the only one is
  not shown, so a system with two of yours is just the list. Each action
  counts the list and the line again; one of the dumps starts the rejoin job
  as a game's page does.
- **Not on the …** is a faint line under each cover of the "No known dump"
  group, on a system's Missing page and on the page across all systems (the
  card's own system there). It saves a `not_on` of yours and dims the card,
  and turns into **Undo**, which deletes that row. The game leaves the group
  the next time the page is drawn. The group's lede says the line is there.

Where the code differs from section 4: the line is on the system's own page,
and the "No known dump" group is on its Missing page, not the same page, so
the two are linked only through the games themselves. A cover is narrow, so
a system name longer than 14 characters is given by its short name ("Not on
the SNES", as section 4's summary has it) and the title says the whole of it.

Tests: `tests/test_corrections.py`, counts with none, the order (to check,
yours newest first, the shared list's), the source's name and page keys, a
dump's correction, `beaten` and `aside_id`, the filters, a page of them, a
game nothing knows any more, and the HTTP route's counts, list and refusals.

### Phase 8 as built

`Service.pin` asks `dumps.of_key` for the one verified dump the file is, by
`dumps.identify`'s rule (its sha1, else the crc32 and size of its whole or
its body, while the file is as the library last read it; a MAME machine's by
its file's name), and `Service._pin_dump` makes the pin say the same of that
dump:

- **A pin on a game** saves `is` (`sha1:` the dump's sha1, the pinned qid)
  through `corrections.save`, so it replaces an `is` or `same` of yours on
  that dump, is in the events log and the mirror, and starts the system's
  rejoin job, as saving one from a page does. Its evidence is your copy's
  facts from the `cartridge` table with the dump's list and name
  (`corrections.evidence`, which now names MAME's list too), never the
  file's name.
- **Nothing is saved when the join already agrees**: the dump's game is
  joined to the pinned item, or has it as its broader item (`work_qid`).
  Such a row would only read "sources agree now" in the system's list.
- **Moving the pin off a game** (another game, **Not on Wikidata**, or **Let
  Liner Notes decide**) undoes the `is` of yours on that dump that says it is
  the game the pin was on, whoever saved it: the pin and the row said the
  same thing. A pin made before this version saved none, so unpinning it
  changes no correction (existing pins are left alone).
- **The file itself** keeps its pin; other copies of the dump follow the
  `is` when the rejoin job matches the system again. After **Let Liner Notes
  decide** the file is matched at once, by the join as it stood, and again
  when the rejoin ends.
- **On screen.** The game page carries `known_dump` ({name, source}), and the
  picker says, under its lede, "Your copy is No-Intro's SimCity (USA), so the
  game you pick is saved as a correction of that dump too: Missing and search
  follow it, and you can share it.", adding "Let Liner Notes decide takes it
  back." on a pinned game. The `is` shows in the game page's footer as "...
  is this game" with **Undo** and **Share**, as phase 6 has it; Undo there
  leaves the pin. `POST /api/pin` answers the correction and the rejoin
  job's name when one was saved or undone, and the toast says the dump was
  corrected.

One case still saves a row that only agrees: moving a pin back to the game
the joiner chose, after an earlier pin's `is` was applied. The join still
says the earlier game until the rejoin, so the joiner's own choice isn't
known when the pin is saved.

Tests: `tests/test_dumps.py`, `of_key` finding what `identify` finds by sha1,
by a body's crc32, and not for a file changed since it was hashed;
`tests/test_corrections.py`, the pin through `POST /api/pin` saving nothing
when the join agrees, an `is` with the copy's evidence, the rejoin moving the
dump and `dumped`, the same pin twice, Let Liner Notes decide and Not on
Wikidata taking it back, and a pin from before left alone.

### Phase 9 as built

`linernotes/igdb_hint.py`, behind `GET /api/igdb_hint?games=snes:Q1,...`
(`Service.igdb_hint`), which answers `{on, known}`: `on` false and nothing
read when IGDB isn't set up or Twitch refused the keys, else the name IGDB
lists each game by, for those it lists. At most 60 games a request.

- **What counts as the system on IGDB.** Its own platform and the twins
  `igdb.PLATFORMS` lists beside it that are no other system's own: the
  Famicom with the NES, the Super Famicom with the SNES, the MVS with the Neo
  Geo, but not the Game Boy Color with the Game Boy, since a game filed on
  the wrong one of two siblings is what the review is for. The disk system
  alone is set by hand (`OWN`): the Famicom is the NES's twin, not its.
- **Which game.** The Wikidata label or an alias that is an IGDB name on
  those platforms once both are normalized (`igdb.canon`), else the label by
  igdb.py's name rules (`igdb.best`), so "Lantern Moth" finds "Lantern Moth:
  The Long Night" as the library's matching would.
- **The lists** are igdb.py's own `igdb/platform-<id>.json`, read with
  `Client.platform_list`. The library's matching reads a platform's list only
  for library games it can't find by their Wikidata IGDB id, so on rime on
  2026-12-15 the PS2, PSP and PlayStation, three of the four longest review
  lists, had none, nor the Saturn or Dreamcast: a missing or month-old list is read the first time its group is
  shown (about ten requests for the PS2). A month-old list serves while IGDB
  can't give a new one, and a list IGDB couldn't give isn't asked for again
  for an hour.
- **Cost.** A label held against a system's list takes about 50 ms on rime
  (the SNES's 185 games of the group took 10.6 s of CPU in all, the Atari
  2600's 52 took 0.6 s), so the answers are kept in memory until a list file
  changes, and the page asks 40 cards at a time after it has drawn them. The
  group itself is not slowed: it is drawn before the hint is asked for.
  Nothing is kept across a restart, in the database or anywhere else.
- **On screen** (`markIgdb`, `igdbLede` in `app.js`): a faint line with an
  accent dot, **IGDB lists it here**, above **Not on the ...**, whose title
  gives IGDB's name for it and says it is a hint to look again, not proof.
  The group's lede gains a sentence once IGDB answers.

How much it tells apart, read on rime on 2026-12-15 with the lists then kept:
IGDB lists 113 of the SNES's 185 games of the group there, 51 of the NES's
88, 37 of the Mega Drive's 163 and 31 of the Game Boy Color's 202. Most it
doesn't list on the Mega Drive are arcade or other systems' games filed
there (Virtua Fighter, Final Fight, Space Ace, Nintendo World Cup); on the
Game Boy Advance, the NES games of the Classic NES Series (Ice Climber, Kid
Icarus) and remakes under their original names (Super Mario World 2:
Yoshi's Island). Those are the ones to check by hand before **Not on the ...**:
the hint never saves anything itself.

Tests: `tests/test_igdb_hint.py`, nothing asked without IGDB, the games IGDB
lists on the SNES by name, by its name rules and by an alias on the Super
Famicom, a Game Boy Color game not counted on the Game Boy, the lists read
once and kept, bad and too many games refused, a list IGDB can't give and
the month-old one serving, and the route.

### A wrong Picture Disc frame, as built

Waybill b6092782, the `picture` kind of local-capture.md section 10 as
Picture Disc's design section 15 changed it. A correction of yours on a dump
(`sha1:` the dump whose takes a page shows), one a dump, whose value is its
marks, sorted and joined by spaces: `snap:<16 hex>:story` (this take is
wrong, and why) or `title:*:boot` (no take of the kind fits; it stands in
for the kind's other marks). The reasons are those of Picture Disc's
`takes.REASONS` a person gives (`wrong`, `boot`, `text`, `story`, `blank`,
`title`, `other`), the options of its wrong-frame form. Saving again
replaces it whole; with nothing marked the dialog undoes it.

- **Nothing in the database changes.** `corrections.pictures(store)` reads
  your picture corrections once per change (a counter every save, undo,
  set-aside and import moves), and `frames.takes`, `of_title`, `of_item`,
  `of_dump` and `of_game` leave out what they name, so game, item and
  dump-only pages, cards, gems and the spotlight all lose the take at once.
  The next take of its kind fills the slot, else libretro's picture. A dump
  whose takes you turned down is still the dump picked: its pictures give
  way to libretro's, never to another region's takes. `every=True` gives
  them all, which `/media` and `/media/item` use, so the dialog can show a
  turned-down take to bring back. A picture correction joins nothing again
  and reranks nothing. A take written into the library (**Write Picture
  Disc frames too**, ecd5198a) comes back out at the write job's next run,
  while its file is still the one written.
- **Yours only.** `list_line` refuses the kind in the shared list ("a wrong
  frame goes to Picture Disc's verdict list"), so `check_file` fails on it;
  an export or the mirror reads it (`own=True`), so it outlives a rebuilt
  database. Its system needs no catalogue, only to be one Liner Notes knows.
- **On screen.** Pages carry `frame_fix` (`frames.fix`): the dump's sha1,
  every take with the reason you gave or '', the kinds turned down whole and
  your correction. Something wrong? offers **A picture is wrong** wherever
  takes show (`frameFix` in `app.js`): the takes side by side by kind, each
  a button marking it wrong with a reason under it, **None of these** for a
  kind, and an optional **Anything else?**. The foot of the page reads
  "Corrected by you: a gameplay picture is wrong. Undo · Share"; the
  system page's list names a file no dump list holds by the library's name.
  A dump-only page lists it through `frame_fix` only (`of_dump` leaves the
  kind out), so it shows once.
- **Share** (`_share_picture`, `frames.wrong_frame`) opens the wrong-frame
  form on Deep-Cuts/pressings (`pressings/.github/ISSUE_TEMPLATE/
  wrong-frame.yml`; it was Picture Disc's frames repository's until masters,
  2026-12-16) filled in by field id, one issue a mark since the form takes
  one take: `system` in Liner Notes' ids, as masters' verdicts name it,
  `sha1`, `take` (or `*`),
  `reason` as the dropdown's label word for word, and `words` saying what is
  wrong, Anything else? and the app's version. The title names the game by
  the dump lists' name only, else "a nes dump": a library game's name can be
  its file's. Section 15's **Report** is this Share, as for every other kind.

Tests: `tests/test_frames.py` (`WrongFrameTest`, and a game you don't have in
`ElsewhereTest`): a take leaving the page, cards and the spotlight and coming
back on Undo, a kind turned down whole giving its slot to libretro, the marks
checked, the form's address naming no file, the mirror keeping it and the
shared list refusing it, and an item and a dump-only page.

## Left open

- **The first review.** After catalogue phase 2 each trusted system's "No
  known dump" group is the list to sort into `not_on`, `is` and compilations.
  How much of that Nate wants to do by hand, and so how much the shared list
  starts with, waits until the counts are on screen.
- **Other people's reports.** Issues are moderated by hand. If they grow
  past what one person reads, a form that drafts the line and labels the
  issue by system is the next step; nothing about the file changes.
- **Pins and the rest in export.** Pins, stamps and needs are keyed by
  library path, which a reinstall usually keeps. Whether they belong in the
  same export waits for someone to lose them.
- **`elsewhere` and the library.** A file you have that is matched to a game
  you said is not on its system keeps its match: the dialog says the two
  disagree and offers **It's a different game**, but changes neither on its own.

## Sources

- Code at b2701b3: `linernotes/store.py` (schema, `Store.__init__`
  migrations), `history.py` (`refresh_catalog`, `match_system`, `pin`,
  `unpin`), `names.py` (`link`, `parse_name`, `REREAD_DAYS`, `_failure`),
  `newitem.py` (`draft`, `link`), `wiki/wikidata.py` (the P31 classes read
  as kinds), `ranking.py` (`stamp_overrides` read at rerank), `needs.py`
  (`need_overrides`), `app.py` (`Service.pin`, `set_stamp`, `new_item`,
  `not_interested`, `_missing_where`, `_catalog_qid`, `game`, `item`),
  `boxart.py` (`GATE`, the contents API), `cartridge.py`, `systems.py`,
  `web/server.py` (`_authorised`, `MAX_BODY`, `BIG_BODIES`), `config.py`,
  and `web/static/app.js` (`gameFoot`, `picker`, `newItem`, `notInterested`,
  `stampChooser`, the `/system/` routes, `modal`, `toast`).
- The fourteen queries that offer only `COALESCE(kind, '') = ''`: `app.py`
  (2), `bands.py` (3), `follow.py`, `gems.py`, `history.py` (2),
  `machines.py` (2), `years.py` (2), `spotlight.py`.
- Commits 9b6d12d and 0e50a3b (Not there? Add it).
- [A dump-backed game catalogue](dump-backed-catalogue.md) and its tasks
  b7cb8966, 2687f3dd, f13f31d9, 36bf06c5, 7df45ec8, 989bd0d6, e8a86eb4,
  aa3ca526.
- Task notes: 840e81ce, 6f3225a5, ad3bbb59, c01f4bcc.
