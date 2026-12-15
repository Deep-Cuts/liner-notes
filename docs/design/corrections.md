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
  known dump" group gets a one-click **Not on the SNES**.
- **Share opens, never posts.** It opens QuickStatements, a No-Intro or
  Redump page, or a prefilled GitHub issue in the user's own browser and
  account, showing exactly what will be sent: IDs, the value and the
  evidence, never a path or another game.
- **Nine phases**, filed as Waybill tasks (listed at the end). The first two
  need nothing from the catalogue phases: with them, Plants vs. Zombies on
  the PSP can be corrected the day they land.

## 1. What a user can correct

A correction names a game the way the catalogue design says anything shared
must: `(system, qid)` for a Wikidata game, `(system, sha1)` for a dump (any
dump of a title resolves to that title on every install). Written `Q7798922`
or `sha1:` and 40 hex digits.

| Kind | Subject | Value | What it does here | Where it goes upstream |
|---|---|---|---|---|
| `not_on` | qid | none | The game never came out on this system: `catalog.kind = 'elsewhere'` | Wikidata: remove its platform (P400) for this system |
| `is` | sha1 | a qid | This dump is that Wikidata game: the dump's title joins it (`titles.qid`, `how = 'correction'`) | Wikidata: add the platform when the item lacks it; else the shared list |
| `same` | sha1 | a sha1 | Two dumps are one game: their titles merge | The shared list (Retool's clone lists, when it is theirs) |
| `same` | qid | a qid | A version item and its work item are one game here: the first becomes the second's `work_qid` | The shared list; Wikidata's "edition of" (P629) when the user adds it |
| `apart` | sha1 | none | Take this dump out of its group, as a title of its own | The shared list |
| `kind` | qid or sha1 | `sold`, `hack`, `bootleg`, `homebrew`, `unreleased`, `unlicensed`, `aftermarket`, `not_game` | Sets `catalog.kind` or `titles.kind` (`sold` is `''`) | Wikidata's instance of (P31) for the four classes `wikidata.py` reads (hack Q64139617, bootleg Q2910554, homebrew Q123002395, unreleased Q61475894); No-Intro for a dump's flags |
| `name` | qid or sha1 | English text | The name shown on this system (`catalog.label`, `titles.name`) | Wikidata's English label |
| `year` | qid or sha1 | a year | The year it came out on this system (`catalog.year`, `titles.year`) | Wikidata's publication date (P577) with the platform (P400) as qualifier |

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
    state TEXT DEFAULT '',           -- '' applies; agrees (the sources say so now); waiting (subject not read)
    UNIQUE (source, system, kind, subject)
);
CREATE INDEX IF NOT EXISTS corrections_subject ON corrections(system, subject);

-- On the existing table: the source values a correction replaced, {"label": ..., "year": ..., "kind": ...}.
ALTER TABLE catalog ADD COLUMN fixed TEXT DEFAULT '{}';
```

How it fits the store:

- **One row per kind and subject per source.** Saving a second `name` for
  the same game replaces the first (`INSERT OR REPLACE`), as
  `stamp_overrides` does in `Service.set_stamp`. A shared row and yours can
  both exist; yours wins (section 3).
- **`catalog` keeps being read whole.** `history.refresh_catalog` deletes a
  system's rows and inserts what Wikidata gave. New rows arrive with `fixed =
  '{}'`, and the apply pass runs before the transaction commits, so no page
  ever sees an uncorrected row.
- **`titles` gets no new column.** The catalogue design already has
  `titles.how = 'correction'`. Undoing an `is`, `same` or `apart` joins that
  one system again, as **Let Liner Notes decide** re-matches a system today
  (`Service.pin` with `auto` runs `history.match_system`).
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
3. **Dumps** on trusted systems (existence, the system's year, regions).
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
| Pins (`matches.method = 'pinned'`, `history.pin`) | library file | A pin is about your file and wins for it. Once catalogue phase 6 (989bd0d6) knows a file's hash, pinning a file whose hash is a known dump also saves `is` for that dump, so Missing, search and the item page agree (recorded decision). Existing pins are left alone. |
| `stamp_overrides` | `(system, qid)` | Unchanged: a stamp is a judgment of fame, not a fact about the game. |
| `need_overrides` | library file | Unchanged; `needs.py` already calls them "your own corrections" of what a game needs to play. |
| `not_interested` | qid | Unchanged: a taste, not a fact. |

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
  December. Wikidata says 1990."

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
  system again as a background job, as **Let Liner Notes decide** does today.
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
`https://github.com/NathanielInman/liner-notes/issues/new` with a title,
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
  interested stay in their tables. Once phase 8 below lands, a new pin on a
  file with a known hash also saves an `is`.
- **The shared list** starts empty; the first fetch after phase 6 finds
  whatever Nate has committed by then.
- **`kind = 'elsewhere'`** is a new value. Every query that offers games
  tests `COALESCE(kind, '') = ''` and so leaves it out; the item page shows
  it with its footer line. A set merge (`romsets.merge`) leaves out a dump
  whose item has any kind and lists it among the calls to check, so a dump
  matched to an `elsewhere` game shows there with that reason.
- **Rollback:** delete the rows; `apply_catalog` restores `fixed` and the
  next join undoes the rest.

## 10. Build plan

Each phase is one Waybill task in liner-notes, small enough for a session,
and leaves the app working. Ids are the tasks filed with this note.

1. (d4f52a6d) **Store corrections and apply them to the catalogue.** The table, `catalog.fixed`,
   `corrections.py` with `apply_catalog` called at the end of
   `history.refresh_catalog`'s transaction; `not_on`, `kind`, `name`, `year`
   on qids; `POST /api/corrections` and its undo; events; rerank; tests.
   Depends on nothing.
2. (dd0c5926) **Correct a game from its page.** Something wrong? on the game and item
   pages, the dialog, the corrected-value underline, the footer's Undo; the
   README's matching section. Depends on 1.
3. (0288f2f4) **Share corrections upstream.** QuickStatements drafts through
   `newitem.link`, the No-Intro and Redump links, Report as a prefilled
   GitHub issue, the "exactly what will be sent" view. Depends on 2.
4. (0f60006d) **The shared corrections list.** `corrections/` with its header, the
   offline check in `make check`, the ID check job on `corrections/**`, the
   monthly fetch into shared rows, Set aside. Depends on 1.
5. (85fb9780) **Export, import and the mirror file.** Settings' line, the TSV round
   trip, `BIG_BODIES`, filling an empty table from the mirror. Depends on 1.
6. (83de2457) **Correct dumps: is, same, apart.** `apply_groups` in the dump build,
   `apply_titles` in the join, "Same game as…" on dump-only pages, their
   Report. Depends on 3, b7cb8966, 2687f3dd and 7df45ec8.
7. (6063d9fc) **Corrections on the system page.** The one-line list and its dialog,
   **Not on the …** on the "No known dump" group. Depends on 2 and
   f13f31d9.
8. (58b143d5) **Pins on known dumps save a correction.** Pinning a file whose hash
   is a known dump saves `is` for that dump. Depends on 6 and 989bd0d6.
9. (b58536f7) **IGDB hint while reviewing (owner's install).** With IGDB set up, the
   "No known dump" review list marks games IGDB knows on that system, as a
   hint only; nothing from IGDB is stored in a correction or the shared list.
   Depends on 7.

Phases 2, 4 and 5 can go in any order once 1 is in. Catalogue phases 4
(explore, 36bf06c5), 7 (arcade, e8a86eb4) and 8 (search, aa3ca526) need
nothing from these, nor these from them: the passes run over whatever
titles exist.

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
  disagree and offers **Wrong game?**, but changes neither on its own.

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
