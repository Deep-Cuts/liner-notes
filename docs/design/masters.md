# Masters: where a pressing's data lives

Decided by the owner on 2026-12-16. Question: Picture Disc's frames were to
go through a public repository of their own (`Deep-Cuts/picture-disc-frames`)
before a pressing took them, and the pressing's Wikimedia data was to be read
again every month in GitHub Actions, starting from the previous release.
Where should everything a pressing is made from live, how does it stay
current, and how is a pressing made from it?

This note supersedes the parts of [shared-data.md](shared-data.md) it names
(section 9 below) and Picture Disc's frames dataset and takedowns
(`~/Sites/picture-disc/docs/design.md` sections 10, 11 and 15,
`docs/publishing.md`). The pressing's format and how an install merges it
(shared-data.md sections 2 to 4 and 6) don't change: an install can't tell
a pressing made this way from one made the old way.

## In short

- **One private repository, `Deep-Cuts/masters`, holds everything a pressing
  is made from:** the Wikimedia and dump-list data as plain text, Picture
  Disc's reviewed frames as loose PNGs with a manifest, the owner's review
  verdicts and one takedown log. A pressing plant presses records from
  masters.
- **The public `Deep-Cuts/pressings` holds only what people see:** the
  README, `TAKEDOWN.md`, issues (takedown requests, wrong pictures) and the
  monthly releases. Nothing a pressing is made from is in its git history.
- **The data is committed, and kept current slowly.** Thirty-year-old games'
  pages rarely change, and a game page already reads its article and credits
  again when someone opens it. So once a month, near the end of the month,
  masters' own workflow looks for games and dumps it doesn't have yet and
  reads a twelfth of what it has again, so every entry is refreshed once a
  year. It commits what changed.
- **Pressing is packaging.** On the 2nd, masters' workflow packs a commit of
  masters into a pressing (gzip the text, tar the frames) and publishes it as
  a release of `Deep-Cuts/pressings`. No source is read during a build.
- **No public frames repository.** `Deep-Cuts/picture-disc-frames` is never
  made. Picture Disc is the tool and its review page; it keeps no input or
  output in any repository. Its `publish` copies the takes the owner marked
  good into masters.
- **A person looks at every picture before it ships.** No frame goes out
  unreviewed, and Liner Notes can say so.
- **Fair use, never commercial, takedowns at once** (the owner's ruling,
  section 8).

## 1. Recorded decisions (owner, 2026-12-16)

1. Frames are part of a pressing; the pressing is the dataset and Picture
   Disc is the tool that makes frames for it. They don't need a public home
   of their own.
2. A private repository produces the build for the public one: masters'
   workflow publishes to pressings' releases.
3. The data a pressing carries is committed to masters, not read again in
   full every month.
4. Each entry is read again once a year, spread over the months, on a
   monthly run of its own offset from the pressing (near the end of the
   month). The update commits; the build doesn't read sources.
5. Takedowns keep a changelog of what was removed and why, and a removal
   marker keeps a removed thing out for good, since a frame captured again
   from the same dump is the same frame.
6. Every frame is reviewed by a person (good or bad) before it ships.
7. Pictures ship only as fair use (criticism, review, news reporting,
   teaching), never for commercial use, and always ready for a takedown
   notice, since some rights holders send them by bot (Waybill f75caa64).

## 2. The two repositories

### Deep-Cuts/masters (private)

```
.github/workflows/update.yml      the monthly update (section 4), commits
.github/workflows/press.yml       the pressing (section 5), publishes to pressings
.github/workflows/check.yml       every push: formats parse, nothing withdrawn is present
data/shared.jsonl                 the shared readings (machines, studios, names, years, gems, needs)
data/<system>.jsonl               a system's catalogue, credits, dump lists, names, picture names
data/<system>.articles.jsonl      a system's Wikipedia articles
data/state.json                   when each source and each slice was last read
frames/<system>.tsv               the frames manifest (section 6)
frames/<system>/<sha1>/<take>.png one reviewed frame, as Picture Disc wrote it
verdicts/<system>.tsv             the owner's review marks (Picture Disc's verdict format)
withdrawn.tsv                     the takedown log (section 7)
README.md                         what this is and how the three workflows fit
```

As built (69c567ef): `check.yml` runs `press check-masters` from liner-notes
(`linernotes/masters.py`, tested in `tests/test_masters.py`). It reads
`withdrawn.tsv` with its `why` (six fields; a build still takes five),
every `data/` file through the text reader (`pressing.text_rows`: header,
rows each in a file of its part, in order, each reading as `TABLES` says),
`data/state.json`, each `frames/<system>.tsv` line against its PNG (size,
sha256, the PNG signature) and every PNG against a line, and each
`verdicts/<system>.tsv` line in Picture Disc's verdict format 1. A withdrawn
article, item, dump, picture or frame still present fails it, as does any
file masters doesn't keep. Names starting with a dot are passed over.

It is private because it holds the frames loose and the takedown log's
notes, not because the data is secret. The data is CC0 and CC BY-SA and goes
out in every pressing anyway.

### Deep-Cuts/pressings (public)

```
README.md        what a pressing is, how to use one (as drafted in liner-notes/pressings/)
TAKEDOWN.md      how to ask for something to come out
.github/ISSUE_TEMPLATE/   takedown request, a wrong picture
```

and its releases. No workflow, no data, no frames in git. Until now the
drafts of both lived under `liner-notes/pressings/`; masters' workflows move
to masters, the public files stay as the source of pressings.

## 3. The data as text

- **The pressing's own rows, uncompressed.** Each file is the JSON lines a
  pressing already carries (shared-data.md section 3: a header, then one row
  a line naming its table in `t`), without gzip, with rows in a fixed order
  (by table, then by the table's key). A month's diff is then the rows that
  changed and nothing else, and packing a pressing is gzip.
- **Sizes.** A pressing is about 70 MB gzipped for every system (estimate),
  70% Wikipedia text; uncompressed it is a few hundred MB. That is well
  inside GitHub's guidance for a repository, and history grows by what
  changes, which is little. GitHub refuses a file over 100 MB; NES's
  articles are about 2.6 MB gzipped, so no system's file comes near it. A
  system whose articles do is split by the first letter of the title.
- **Article revisions stay on each row,** as they are now, so the credit
  still names the revision the text came from.

As built (7a6f12e5, `linernotes/pressing.py`, tests in
`tests/test_pressing_text.py`):

- `press export --systems ... --text DIR` writes an install's store into the
  masters tree `DIR` as `data/shared.jsonl`, `data/<system>.jsonl` and
  `data/<system>.articles.jsonl` (`TextWriter`), replacing those systems'
  files and `shared.jsonl`. The header is `{"pressing": 1, "system", "part"}`
  with no tag. Rows go by table in `TABLES`' order, then by `ROW_KEY` (a
  table's key, numbers before text), then by the line; each row's fields in
  `TABLES`' order, compact JSON, UTF-8 as is. Rows the store gives in another
  order make the same text.
- An articles file over 90 MB (`TEXT_SPLIT`) is written as
  `<system>.articles.<a-z or 0>.jsonl` by the title's first letter; a file
  over 100 MB stops the export. Exporting it again unsplit removes the split
  files.
- `data/state.json` keeps what the index needs and rows can't carry: each
  file's `read_at`, the sources as the index says them (`sources_said`), and
  `retool_licence` for CREDITS.md. Other keys (the update's slices, to come)
  are kept. Written sorted, so it diffs too.
- `press pack DIR OUT --tag YYYY-MM` refuses a tree `press check-masters`
  finds anything wrong in, then gzips each file into the pressing's file of
  the same name (a split file joined again in order, so it packs to the same
  bytes as an unsplit one), and writes `index.json` (state.json's read times
  and sources, withdrawn.tsv's lines without their why), `CREDITS.md` and
  `LICENCE.md`. The index's `built` is the newest read time the tree holds,
  so the same tree and tag make the same bytes. A packed pressing merges
  into an install exactly as one written by `press export` or `press build`
  from the same rows. Frames are not packed yet (section 5 step 3, Waybill
  28faeeeb).
- `press tosec PACK DIR` (Waybill 34a3c5cf) writes TOSEC's lists of each
  home computer's games, educational programs, compilations and collections
  as `data/<system>.tosec.jsonl`: one `tosec` row a file, its sha1 cut to 16
  hex digits, TOSEC's name and the list's category (two files sharing a
  prefix are both left out). TOSEC's release goes in state.json's sources.
  Run it by hand when TOSEC publishes a new pack (about yearly). From the
  2025-03-13 pack: 543,341 files, 66 MB as text, 17 MB packed (C64 9.9 MB).
  An install merges `<system>.tosec.jsonl.gz` into `data/tosec/` as it is
  (`pressing.merge_tosec`) and names its files by it where it has no DAT
  folder of its own (`tosec.refresh`); it named 11,443 of the 13,026 C64
  files on rime.

## 4. The monthly update (`scripts/masters-update.sh`)

The owner's repositories run no GitHub Actions (2026-12), so the monthly
update runs on the desktop via Switchyard (`masters-update`, on the 25th at
03:00 local time, `catch_up = true`) using `scripts/masters-update.sh --push`,
which invokes `python3 -m linernotes press update`. It reads with Liner Notes'
own readers and the same pacing as the full build (`wiki/client.Polite`, one
request at a time, `maxlag=5`, the build's User-Agent and contact), verifies
with `press check-masters`, and commits and pushes to `main`.

- **New games and dumps, every month.** The catalogue queries for every
  system (about 120 to 200 SPARQL queries), the dump lists and names from
  GitHub by blob sha, MAME's release, libretro-thumbnails' trees. Items and
  titles not in `data/` yet get their credits, labels and articles read.
- **A twelfth of the rest, every month.** An entry (an item, an article, a
  machine, a studio, a year) is in slice `n` when a stable hash of its key
  modulo 12 is `n`; the run reads slice `month - 1`. For articles it makes
  the 50-titles revision check first and fetches only those that moved since
  the committed revision; for items, the `lastrevid` check first. So every
  entry is looked at once a year, and only real changes are fetched.
- **Cost (measured 2026-12-26, slice 11 of 12, commit `fd3f7a1`).** 422
  Wikimedia requests, 184 GitHub requests (137.1 MB), and 39.3 minutes
  (2,360.3 s) across all 59 systems (53 libretro-database systems unmoved):
  credits 4 new / 2,276 checked / 33 moved / 0 failed; machines 0 new / 4
  checked / 2 moved; studios 2 new / 166 checked / 8 moved / 0 failed;
  articles 1 new / 1,470 checked / 29 changed / 0 failed (85 files changed,
  3,481 insertions, 3,466 deletions). This ran one day after the 2026-12-25
  first fill, so monthly `wikipedia-needs` and `gems` searches were not yet
  due and fewer entries moved than over a 30-day gap. Against the full
  re-read it replaces (3,500 to 6,000 requests and 2 to 3 hours), it stays
  well under an hour.
- **It commits** the changed files and `data/state.json` in one commit on
  `main`, authored as the local git user (never `github-actions[bot]`).
  Nothing withdrawn is written (section 7). Source errors exit 3 from
  `press update`: the script still checks, commits valid updates with the
  errors noted, pushes, and exits 1 so Switchyard shows red.
- **The first fill** is the full build (9 to 10 hours, about 21,000 to
  23,000 requests) run once on the desktop under `lowprio` through
  Switchyard, written as text into masters and committed by the owner.

## 5. Making a pressing (`scripts/press-release.sh`)

The owner's repositories run no GitHub Actions (2026-12), so a pressing is
pressed on the desktop from a liner-notes checkout, from a pushed commit of
masters' `main`:

    scripts/press-release.sh [--tag YYYY-MM[.N]] [--publish] [~/Sites/masters]

1. Masters must be clean at `origin/main`. `press pack` refuses a tree
   `press check-masters` finds anything wrong in (everything parses,
   nothing in `withdrawn.tsv` is in `data/` or `frames/`).
2. `press pack` gzips each data file into the pressing's file of the same
   name and writes `index.json` (with the sha256 of every file and the
   withdrawn list), `CREDITS.md` and `LICENCE.md`.
3. It tars each system's frames its manifest lists into
   `<system>.frames.tar` (`<system>/<sha1>/<take>.png`, sorted, no times
   or owners, so the same frames always make the same bytes), with the
   system's `adult/` lines, and writes their `frames` rows at the end of the
   system's data file: the manifest's columns, the title's clone group from
   the file's own `dumps` rows, and the pressing's tag. A system with frames
   and no data gets a data file of its frames rows. The frames' read time is
   the newest day a take was made, so a checkout packs the same.
4. `press check` reads it back, then `gh release create --draft` attaches
   every file to a draft release of `Deep-Cuts/pressings` as whoever is
   signed in to `gh` here, so the release names the owner. Nothing is public.
5. With `--publish` the release goes public and latest, the released
   masters commit is given an annotated tag `pressing/<tag>` and pushed to
   masters' `origin`, and the frames tars of every older release are
   deleted, so a frame taken down is gone from GitHub when the next release
   comes out (`--keep-frames` skips that). If a draft is published later
   via `gh release edit`, run `git -C ~/Sites/masters tag -a pressing/<tag>
   -m "Pressing <tag> published on Deep-Cuts/pressings" <commit>` and push
   `refs/tags/pressing/<tag>`.

A pressing needs no source and no network but GitHub's: minutes, not hours.
A takedown that can't wait is `YYYY-MM.N`, made the same way at once. The
monthly run waits for the owner's word on the first public release
(Waybill 44ad39aa); after that it can be a Switchyard task on the 2nd. Tried
2026-12-24 with masters holding only TOSEC's names: the draft's files
downloaded again passed `press check`, and the draft was deleted.

## 6. Frames in masters

- **Picture Disc stays a tool.** Anyone can run it on their own ROMs and
  review their own takes; nothing it makes goes into its repository. The
  review page (the contact sheet) is its frontend.
- **`picture-disc publish --repo ~/Sites/masters`** replaces the frames
  release. It takes every take that passes publishing.md's rules (listed,
  reviewed good or best, pinned core, a recipe, the credit in the PNG, not
  withdrawn), copies its PNG to `frames/<system>/<sha1>/<take>.png`, writes
  `frames/<system>.tsv` and the owner's verdicts to `verdicts/<system>.tsv`,
  and removes the PNGs of takes that no longer pass. The owner commits and
  pushes.
- **The manifest** is Picture Disc's index format 1 (system, sha1, list,
  kind, rank, take, width, height, bytes, frame, recipe, by, day) with the
  PNG's sha256 added, sorted by system, sha1, kind and rank. Frames and
  verdicts are named by Liner Notes' system ids (Picture Disc's `zx` is
  `zxspectrum`), which `press check-masters` requires.
- **Every take is reviewed** good or bad by a person; `unreviewed` stays a
  reason to leave a take out. The contact sheet gets a quick mode for this:
  one game at a time, G for good and B for bad, frames loaded as they come.
- **Contributed takes** (`capture --share`, `verify`) are sent as an issue
  form on Deep-Cuts/pressings instead of the frames repository; the owner
  still makes each one again from his own copy before it is taken in.
- **Scale.** A frame is 1 to 3.3 KB; the whole C64 library is about 17,000
  takes, about 50 MB. Frames don't change once made, so history barely grows.

## 7. Takedowns

- **Requests** come as an issue on Deep-Cuts/pressings (its "Take
  something out" form) or to the address shown on the Deep-Cuts organization
  page (https://github.com/Deep-Cuts), which `TAKEDOWN.md` points to rather
  than spelling out (the owner, 2026-12-15, 43da9f4a).
- **One log, `withdrawn.tsv` in masters,** for text and frames alike, kept by
  hand: `kind, system, key, day, ref, why`, the format drafted in
  `liner-notes/pressings/withdrawn.tsv` with `why` added. Picture Disc's
  separate `takedowns.tsv` is folded in: its `sha1:`, `take:` and `program:`
  subjects become `frame` lines with a sha1, a `sha1/take` or a DOS program
  (`program:<crc32>:<size>`). The system is Liner Notes' id or empty for
  every system.
  The ref is an issue number or a short note; the notice's sender and
  details stay in masters, which is private.
- **A line is a marker for good.** Picture Disc's `publish` refuses to copy
  in a frame it covers, the update refuses to write a row it covers, and
  `check.yml` fails a push that has one (a `program:` line only reads there:
  masters doesn't say which programs start a dump, so that one is
  `publish`'s alone). That is what keeps a frame out when
  the same dump is captured again and makes the same picture.
- **Removing it.** The same commit deletes the PNG or rows; git history and
  the commit message are the changelog. The private history keeps the old
  file; if a notice ever demands every copy go, that history is rewritten.
- **Shipping the removal.** The next pressing leaves it out and its
  `index.json` lists it, so installs delete their copy (shared-data.md
  section 8). An urgent one gets a `YYYY-MM.N` release the same day, and the
  older releases' frames tars are deleted.

## 8. Fair use

The owner's ruling (f75caa64): pictures ship only as fair use, for
criticism, review, news reporting or teaching; never for commercial use; and
ready for takedowns at all times. For pressings and Liner Notes that means:

- Frames reach the public only inside a pressing, the data pack of a
  reference app that shows them beside a game's history, never as an image
  set of their own.
- Each PNG keeps its credit line, and `CREDITS.md`, the README and
  `TAKEDOWN.md` say what the pictures are for (identification and history
  beside the article), that no rights are claimed in them, that they are not
  for commercial use, and how to have one taken down.
- Liner Notes says under a frame that a person chose it: "Captured by Picture
  Disc from a verified dump and chosen by a person. The game belongs to its
  publisher."
- `CLEARED` in Picture Disc's `publish.py` becomes a check that this framing
  is in place before anything is copied into masters for a public pressing.

## 9. What this changes

- shared-data.md section 5 (the monthly build reads everything again from
  the previous pressing): replaced by sections 4 and 5 here.
- shared-data.md "Where it runs" and "Publishing and authorship": the
  workflows run in masters and publish to pressings with the owner's token.
- shared-data.md section 8: `withdrawn.tsv` moves to masters and gains
  `why`; it covers frames.
- shared-data.md section 9's frames: read from masters' `frames/`, not a
  frames release.
- Picture Disc's design sections 10, 11 and 15 and `docs/publishing.md`: no
  frames repository; `publish` writes into masters; verdicts and takedowns
  live there.
- `liner-notes/pressings/`: `press.yml` becomes masters' `update.yml` and
  `press.yml`; README, `TAKEDOWN.md` and issue forms stay for the public
  repository; `TAKEDOWN.md` loses its line about Picture Disc's own list.
- shared-data.md "Left open: the month's edit rate": settled by the yearly
  rotation; the rate only decides how many fetches a slice makes.

## 10. Build plan

Each step is a Waybill task, filed with this note.

1. (69c567ef) Create `Deep-Cuts/masters`, private, with the layout of section 2, its
   README and `check.yml`.
2. (7a6f12e5) Keep the pressing's data as sorted text in masters (writer and reader in
   `linernotes/pressing.py`, `press export --text`, `press pack`).
3. (b9a81e21) Fill masters from the first full build on the desktop (was "Run the first
   full pressing build on the desktop").
4. (a72a15c8) The monthly update: new games and dumps, and a twelfth of the rest.
5. (28faeeeb) Make and publish a pressing from masters; move the workflows; slim
   pressings to its public files.
6. (3dee2300) One takedown log in masters, with `why`, enforced by `publish`, the
   update and `check.yml`.
7. (54c190ed) Picture Disc: publish reviewed frames into masters; verdicts and
   takedowns there; docs.
8. (3cf91512) Picture Disc: a quick review mode on the contact sheet.
9. (52904535) Liner Notes: say a person chose every picture; fair-use wording in
   README, `CREDITS.md` and `TAKEDOWN.md`.

## Left open

- **Where Picture Disc's work folder lives.** It is a cache that can be made
  again exactly (`/scratch/picture-disc`); what can't be made again, the
  verdicts and the reviewed frames, is in masters.
- **Older pressings.** Section 5 deletes older releases' frames tars; whether
  to keep older releases' data files at all is the owner's call.
