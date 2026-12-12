# First run and fetching: what other apps do, and a design for Liner Notes

Researched 2026-12-11. Question: what should the first-run and ongoing fetch
experience look like, now that Liner Notes should fetch art (box art, title
screens, gameplay snaps) as well as history for each install, slowly and
responsibly, instead of leaning on a separate bulk scraper?

Read against the working tree as it stood that day, including the uncommitted
Discover rebuild (`linernotes/boxart.py`, and edits to `app.py`, `app.js`,
`app.css`, `store.py`, `server.py`, `history.py`, `wikidata.py`). Nothing here
changes code.

## In short

- Every comparable app asks two separate questions: **which games** (systems,
  a filter such as "only games missing X") and **which kinds of data** (per
  content type). Liner Notes should ask both, in that order, and keep the
  second short.
- The near-universal default is **fill what is missing, never overwrite**
  (Playnite, LaunchBox, ES-DE all ship it on). For Liner Notes that means: the
  scraper's art in the library always wins; fetched art only fills gaps, and
  lives in the data folder, never the library.
- The apps that feel calm (Jellyfin, LaunchBox) finish setup quickly and say
  that collecting carries on in the background. Jellyfin's last wizard screen
  is the model: "That's all we need for now."
- Nobody else explains politeness to the user. Liner Notes already does, in the
  README and on Settings; onboarding should say it once, plainly, and the jobs
  line should show it while it happens.
- Fame ordering costs almost nothing here: the Wikidata catalogue already
  stores `links` (how many Wikipedias cover a game) for every catalogue item,
  and owned games are matched against that catalogue. Today the article step
  reads titles in no particular order (`history.wanted_titles`), so ordering it
  by chosen systems first, then fame, is the single biggest win.
- Art for owned games is nearly free given the Discover work: `boxart` already
  maps (system, qid) to a libretro-thumbnails file name, and owned games carry
  qids. Snaps and title screens sit in the same repositories under the same
  names, so they need no extra listing calls.
- Build it in three or four sessions: ordering and on-demand history first, then
  owned-game art, then the onboarding screens, then settings polish. Defer
  genres, alternative art sources, choosing among pictures, and a shared
  dataset.

## What Liner Notes does today

Grounded in the code as of this date.

- **First run.** `Service._schedule` (`linernotes/app.py`) reads the library on
  start when the `games` table is empty. Discover (`route(/^\/$/` in
  `app.js`) shows a "Welcome to Liner Notes" panel only when there are no games
  at all, and a "History is one step away" banner linking to Settings when no
  contact is set. There is no setup flow; history starts when the user presses
  **Gather history now** on Settings, or at the next scheduled library read if
  `auto_history` is on (default on) and a contact exists.
- **Scheduling.** `_tick` runs every 60 s: re-reads the library every
  `auto_library_hours` (default 6) and, if `auto_history`, starts
  `sync_history()` for every library system.
- **History sync** (`history.sync`): per system, one SPARQL catalogue query
  (kept 30 days), local matching, then credits for all matched items 50 per
  call, then articles one request each. Articles are the slow part (a few
  thousand games: an hour or two). `wanted_titles` selects `DISTINCT enwiki`
  with no `ORDER BY`, so which articles arrive first is arbitrary.
- **Politeness** lives in one process-wide gate (`wiki/client.py`, `Polite` and
  `GATE`): one request at a time, 1 s default interval (floor 0.5 s), 5 s
  after a slow Action API call, Retry-After and back-off, and a closed gate
  with a reason and a reopen time (`gate.closed_until`, `gate.reason`) after a
  403 or repeated failures.
- **Lanes** (`jobs.py`): one job at a time per lane. All history work is in the
  `wiki` lane, so a pin's follow-up read (`Service.pin` submits
  `history.refresh_game`) waits behind a running sync, possibly for an hour.
- **Progress UI.** The rail footer (`#jobs`) shows up to three live jobs with a
  title, the progress string ("Reading Wikipedia: 197 of 5272 (Lego Racers)"),
  a "why" note for the history job ("Articles start after credits."), a rough
  time left from the observed rate, and a bar. Wiki-lane jobs link to
  `#/settings`, which holds the Activity log. A game page without history
  explains itself in a provenance line (`historyNote`).
- **Fixing matches.** "Wrong game?" / "Find it" on the game page opens a picker
  of Wikidata candidates; a pin is never overwritten; "Not on Wikidata" and
  "Let Liner Notes decide" exist.
- **Art.** Owned games show only what the scraper saved in the library
  (`games.cover`, `games.screenshots`, served by `/media`). The Discover
  rebuild adds libretro-thumbnails box art for games you *don't* have:
  `boxart.refresh` lists each system's `Named_Boxarts` once a month via the
  GitHub trees API (one call per repo) during the history job, `boxart.assign`
  matches names to catalogue qids, and `boxart.image` fetches a PNG from
  raw.githubusercontent.com the first time a page shows it (4 at a time), kept
  in `data/boxart/`. A card with no picture shows its name in a `.noart` panel;
  a want card gets a striped panel.

## How comparable apps handle it

### ES-DE (EmulationStation Desktop Edition)

Source: [ES-DE user guide](https://gitlab.com/es-de/emulationstation-de/-/blob/master/USERGUIDE.md),
sections "Scraping" and "Scraper".

- First run with no games shows a dialog offering to import games, change the
  ROM directory, or create the system directories. No scraping on first run.
- Scraping is a deliberate act from a **Scraper** menu with three top-level
  choices: **Scrape from** (ScreenScraper or TheGamesDB), **Scrape these
  games** (*All games, Favorite games, No metadata, No game image, No game
  video, Folders only*) and **Scrape these systems** (any subset, or all).
- **Content settings** are one toggle per type: game names, ratings, other
  metadata, videos, screenshots, title screens, box covers, box backs,
  marquees, 3D boxes, physical media, fan art, manuals (with a warning that
  manuals "can be quite large").
- **Overwrite files and data** controls replacing earlier scraped or
  hand-entered data; empty fields are filled either way.
- ScreenScraper account settings (username, password, "Use this account")
  are a separate group.
- Matching: the default is non-interactive ("Automatic"), taking the service's
  best guess; **Interactive mode** with **Auto-accept single game matches**
  stops only on ambiguity, offering "refine the search". Per-game **Exclude
  from multi-scraper** flags exist. Retries: **Automatic retries on error**
  (0 to 10) and **Retry attempt timer** (1 to 30 s).
- The single-game scraper lives in the metadata editor (Scrape button).
- Media is stored apart from ROMs in `~/ES-DE/downloaded_media/<system>/<type>`.

### RetroArch (libretro-thumbnails)

Sources: [libretro docs: ROMs, playlists and thumbnails](https://docs.libretro.com/guides/roms-playlists-thumbnails/),
[libretro-thumbnails README](https://github.com/libretro-thumbnails/libretro-thumbnails),
[libretro forum on On-Demand Thumbnail Downloads](https://forums.libretro.com/t/4-3-pc-thumbnail-updater-question/40411).

- Three ways to get art: the playlist thumbnail downloader in the Online
  Updater (all thumbnails for one playlist, the docs' recommended way), a
  per-entry **Download Thumbnails** action (press up to three times to try
  looser name matches), and **On-Demand Thumbnail Downloads**, which fetches
  as you browse (the per-entry action disappears when it is on).
- Types per system: `Named_Boxarts`, `Named_Snaps` (gameplay), `Named_Titles`,
  and `Named_Logos` for some systems. All four share the game's name as the
  file name.
- Matching is by the playlist label, or by file name with **Use filenames for
  thumbnail matching**; restricted characters `&*/:`<>?\|` become `_`.
- Images come from `thumbnails.libretro.com`, which is refreshed from the
  GitHub repositories "about once every two days" and fronted by CloudFlare.
- Missing art: the docs don't describe a placeholder; the menu simply shows no
  image.

### Playnite

Sources: [Playnite manual: metadata](https://api.playnite.link/docs/manual/library/games/metadata.html);
source: [MetadataDownloadWindow.xaml](https://github.com/JosefNemec/Playnite/blob/master/source/Playnite.DesktopApp/Windows/MetadataDownloadWindow.xaml),
[MetadataDownloaderSettings.cs](https://github.com/JosefNemec/Playnite/blob/master/source/Playnite/Metadata/MetadataDownloaderSettings.cs),
[LocSource.xaml](https://github.com/JosefNemec/Playnite/blob/master/source/Playnite/Localization/LocSource.xaml),
[FirstTimeStartupWindow.xaml](https://github.com/JosefNemec/Playnite/blob/master/source/Playnite.DesktopApp/Windows/FirstTimeStartupWindow.xaml).

- First run is a "First Time Configuration" wizard: Welcome, "Library
  Integration" (pick which stores to import from), then "Configuration
  Finished": "Remember that you can change all settings later."
- Metadata is applied automatically on import by default. The bulk
  **Download Metadata** window ("Metadata Import") has two pages:
  **Games selection** (*All games from database*, *All currently filtered
  games*, *Selected games only*) and a **fields** page: "Please select which
  fields should be automatically populated by Playnite and which sources
  should be used". Each field (name, description, cover, background, icon,
  genres, developers, release date, links, and so on) has an on/off and an
  ordered list of sources, with **Apply to all**.
- **Only download missing metadata** ("skip downloading metadata for data
  fields that already contain information") defaults to on
  (`skipExistingValues = true`). **Save as default** stores the choice for
  future imports.
- Per game: Edit, then **Download Metadata…**, a more interactive path where
  the user picks the search result.

### LaunchBox / Big Box

Sources: [Single Platform Imports](https://launchbox.featurebase.app/help/articles/9487759-single-platform-imports),
[Metadata and Media Basics](https://launchbox.featurebase.app/help/articles/7279041-metadata-and-media-basics),
[Region Priority](https://launchbox.featurebase.app/help/articles/1637853-region-priority).

- The import wizard is long (files, platform with "Scrape As", emulator,
  dependencies, copy/move/leave files, **metadata and media**, advanced
  options, review the games found, finish). The media step picks image types
  and an optional **media limit** (one image per type), warning that more
  types mean more storage and longer downloads.
- "Game entries appear as they are imported, and selected media can continue
  downloading in the background. If LaunchBox closes before the queue
  finishes, it resumes the next time LaunchBox opens."
- Later updates: **Update Metadata and Media for Selected/All Games**, with the
  recommended answer "Yes, but do not replace any existing fields or media".
- Fixing a match: Edit, **Search for Metadata**, pick the right database
  entry, then **Download Media** for it.
- Region Priority decides which region's image wins.

### RomM

Source: [RomM docs: first scan (5.0.0)](https://docs.romm.app/5.0.0/getting-started/first-scan/),
[Library management (4.5.0)](https://docs.romm.app/4.5.0/Usage/LibraryManagement/).

- Scanning is started from the web UI: pick metadata sources, pick a scan
  type. Types include **New Platforms**, **Quick** (skip ROMs already
  catalogued, the suggested first run), **Unmatched** (retry ROMs with no
  provider id, for example after adding a provider), and a complete rescan.
- Progress is per platform with live counts of found, matched and unmatched,
  survives a browser refresh, and you can browse matched games while it runs.
- The docs budget about 4 seconds per ROM against IGDB or ScreenScraper.
- Source priority for metadata and artwork is config (`scan.priority.artwork`
  in `config.yml`), not UI.

### Jellyfin

Source: jellyfin-web UI strings, [src/strings/en-us.json](https://github.com/jellyfin/jellyfin-web/blob/master/src/strings/en-us.json);
[Jellyfin docs: libraries](https://jellyfin.org/docs/general/server/libraries/).

- The startup wizard: server name and language, "Tell us about yourself",
  **Set up your media libraries**, **Preferred Metadata Language** ("These are
  your defaults and can be customized on a per-library basis"), **Set up
  Remote Access**, then: "That's all we need for now. Jellyfin has begun
  collecting information about your media library."
- Per library: **Metadata downloaders** and **Image fetchers**, each "Enable
  and rank your preferred ... in order of priority. Lower priority downloaders
  will only be used to fill in missing information." **Save artwork into media
  folders** is a choice (off keeps the library untouched).
- **Refresh metadata** offers a **Refresh mode**: *Scan for new and updated
  files*, *Search for missing metadata*, *Replace all metadata*, plus
  **Replace existing images**.
- Fixing a match: **Identify** ("Enter one or more search criteria").
- Settings changes apply to new items only; old ones need a refresh.

### Plex

support.plex.tv refuses automated fetches (HTTP 403), so this is from search
excerpts of its "Fix Incorrect Matches" article
([support.plex.tv/?p=38873](https://support.plex.tv/?p=38873)) and forum
threads; treat it as secondary.

- Library setup is "add a folder, pick an agent"; matching and art happen in
  the background. An unmatched item offers **Match**; a matched one **Fix
  Match**, then **Refresh Metadata**. Users report fixed matches reverting on
  re-scan when the agent changes, which is why Liner Notes' "pins are never
  overwritten" rule matters.

### Steam and GOG Galaxy

Source: [Steamworks: library assets](https://partner.steamgames.com/doc/store/assets/libraryassets).

- Steam's library art arrives lazily from its CDN. Where an asset is missing,
  Steam falls back rather than showing a hole: no library header means "the
  Store Asset Header Capsule is used"; no hero means "a screenshot from the
  store, with the application name text overlaid in the bottom left corner."
  Non-Steam shortcuts get a plain grey plate with the name.
- I found no official GOG Galaxy documentation on its artwork loading worth
  citing; left out.

## Patterns

| | Who | What it suggests for Liner Notes |
|---|---|---|
| Choose **which games** separately from **which data** | ES-DE (systems; "No game image" filter), Playnite (all / filtered / selected), RomM (platforms + scan type) | Ask "which systems first" and "which pictures" as two short questions |
| Per content type toggles | ES-DE, Playnite (per field), LaunchBox (image types) | Three toggles: covers, title screens, gameplay; history is not optional |
| Default: fill gaps, keep what's there | Playnite (on by default), LaunchBox ("recommended"), ES-DE ("Overwrite" off), Jellyfin ("only to fill in missing information") | Scraper art always wins; no "replace" option in v1 |
| Fetched media stored apart from games | ES-DE `downloaded_media`, LaunchBox `Images/`, Jellyfin unless "Save artwork into media folders" | `data/art/`, never the library (keeps the read-only promise) |
| Finish setup quickly, keep working in the background, resume after restart | Jellyfin wizard end, LaunchBox background queue | Onboarding ends in under a minute; jobs carry on and resume |
| On demand as you browse | RetroArch On-Demand Thumbnail Downloads, Steam | Fetch a game's art and history when its page or card is shown |
| Progress with counts, browsable while running | RomM (found / matched / unmatched per platform) | Keep the rail job line; add which systems and "best known first" |
| Source order is user-visible | Playnite, Jellyfin | Not needed: one source per kind (Wikimedia, libretro). Say so instead |
| Fix a match by searching, then refetch media for it | LaunchBox, Jellyfin Identify, Plex Fix Match, ES-DE refine | Already there ("Wrong game?"); make art follow the pin |
| Missing art falls back to something designed | Steam (header capsule, name over screenshot) | A designed "sleeve" with the title and system colour, never a broken image |
| Politeness explained to the user | nobody; ES-DE exposes retry counts, RomM quotes seconds per ROM | Liner Notes' own voice: say it is slow on purpose and why |

## Proposal for Liner Notes

The tone throughout: a booklet that fills itself in, not a dashboard. Short
sentences, no percentages on the first screen, numbers only where they help.

### a. First run, screen by screen

A single route, `#/welcome`, shown by Discover in place of its current welcome
panel and contact banner while setup is unfinished. It is a narrow reading
column (the same width as an article), one question per screen, a step count
in small type ("2 of 4"), Back and Next. Every screen can be left; whatever was
answered is saved at once, and Discover shows a single line "Finish setting up"
until it is done.

When it shows: the setting `setup_done` is unset **and** (no contact, or no
history has ever been gathered). An existing install that already has a
contact and articles is marked done silently on upgrade, so the owner never
sees it.

**Screen 1: Welcome.**

> **Liner Notes**
> The history behind the games on your shelf.
>
> Liner Notes has read your library: 3,412 games on 14 systems. Next it can
> find each game's Wikipedia article, its credits, and its box and screens.
> That takes a few questions and a little patience.
>
> [Begin]

If the library read is still running, the count fills in as it goes ("Reading
the library: Game Boy, 412 games so far"). If the library is empty, this
screen is today's welcome panel (point `LINER_NOTES_LIBRARY` at a folder, Read
the library), and setup waits.

**Screen 2: Who to say is asking.** (the existing contact, now explained first)

> Wikipedia and Wikidata are run by a nonprofit on donations. They ask every
> program that reads them to say who runs it, so they can write to you rather
> than block you. Liner Notes sends this with every request and nowhere else.
>
> Your contact: [ you@example.org ]
> An email address, a web page, or a wiki User: page.

If `LINER_NOTES_CONTACT` is set, show it read-only with "Set by the server".
Validation uses `wclient.user_agent` as Settings does. Next is disabled until
it validates; "Not now" skips to the end with history off.

**Screen 3: Where to start.**

> Which systems should Liner Notes read first? The rest follow after, at the
> same pace.
>
> [x] Game Boy · 412 games
> [x] Super Nintendo · 389 games
> [ ] Mega Drive · 1,020 games
> ...
>
> Within each, the best-known games come first: the ones the most
> Wikipedias write about.

One checkbox per library system, oldest machine first (as on Systems), with
game counts. Default: none ticked, which means "everything, best known first".
A second, quieter toggle under the list: "Only these systems for now" (off by
default). That covers "I only care about my GBA" without a per-system
include/exclude matrix. Genres are not offered (see Deferred: the genre a user
would pick is not known until credits have been read).

**Screen 4: What gets fetched.**

> For each game, Liner Notes looks for:
>
> **History**, from Wikidata and English Wikipedia: credits, release dates and
> the article. Always.
>
> **Pictures**, from libretro-thumbnails, the collection RetroArch uses, only
> where your library has none of its own:
> [x] The box
> [x] The title screen
> [x] A screen from the game
>
> Pictures your scraper saved always come first, and Liner Notes never writes
> into your library. What it fetches is kept in its data folder.

The three toggles map to `Named_Boxarts`, `Named_Titles`, `Named_Snaps`. All
on by default, since the point is to need no separate scraper. A line under
them states the cost when it is known, measured from the cache rather than
guessed: "Pictures so far: 0 MB."

**Screen 5: Slow on purpose.**

> Liner Notes reads one page at a time, about one a second, and remembers what
> it has read. A library this size takes about two hours the first time; after
> that it asks only about games that are new or articles that changed.
>
> You can read and browse while it works. Opening a game asks for that game
> straight away.
>
> [Start reading]

The estimate is computed: articles still wanted times the configured interval,
plus a margin for slow requests, rounded to "under an hour", "about two
hours", "most of an afternoon". Start reading saves `setup_done`, starts
`sync_history`, and lands on Discover, where the rail job line takes over.
This is the Jellyfin "That's all we need for now" moment.

### b. How fetching proceeds afterwards

Three paths, all through the existing gates, so the request rate never rises.

**1. On demand, when a page opens.** Opening a game whose credits or article
are missing (and that is matched) asks for that one game now:
`refresh_game` for history, and the art fetch for its pictures. To stop it
waiting behind a long sync (today's pin problem), run it in its own lane,
`wiki-now`. Politeness is enforced by the shared `Gate`, not by lanes, so a
second lane only interleaves its requests with the sync's; it never adds a
second stream. The page shows "Reading its article now" and refreshes in
place when the job ends (`pollJobs` already refreshes the open game when a job
with its `key` finishes). Pins use the same lane, which fixes the hour-long
wait after "Wrong game?".

**2. Background history, ordered.** No new tiers table; one ordering applied in
two places:

- `refresh_facts`: chosen systems first. Credits go 50 per call, so ordering
  matters less, but it means the chosen systems' credits land in the first
  minute.
- `wanted_titles` (articles, the slow step): `ORDER BY` chosen system first,
  then `catalog.links DESC`, then name. A game's fame is the catalogue row for
  its qid on its own system. Games not in the catalogue (pinned by search) sort
  last within their system.

The effect, at one request a second: the most-written-about few hundred games
of the chosen systems have their articles within minutes, and the long tail
of obscure games arrives over the next hour or two. The progress string can
name the band without a new concept: "Reading Wikipedia: 197 of 5,272
(Lego Racers)", with the why-line "Game Boy and SNES first, best known first."

"Only these systems for now" simply passes the chosen systems to
`sync_history(systems_)`, which already accepts a list. Clearing the choice
lets the next sync take everything.

**3. Pictures.** On demand first, background second, and only for gaps.

- Names: `boxart.refresh` already lists `Named_Boxarts` once a month per
  system. Titles and snaps share the box's file name in the same repository,
  so no further listing is needed: try the same name under `Named_Titles` and
  `Named_Snaps` and remember a 404 for 30 days, as failed articles are
  remembered today.
- Owned games: look up the file's own stem first (most libraries are No-Intro
  named, which is how libretro names files, the same idea as RetroArch's "Use
  filenames for thumbnail matching"), then the qid's assigned name from the
  `boxart` table. Only when the library has no cover (or no screenshots) for
  that game.
- On demand: a card or page with a gap asks `/media/art?key=...&kind=box`
  (or title, snap); the server fetches once, keeps the file under
  `data/art/<system>/`, and serves it forever after with the existing
  versioned-cache headers. The browser's `loading="lazy"` already limits a grid
  to what is on screen, and `boxart._slots` caps it at 4 at a time.
- Background: a low-priority `art` lane job, after history, that fills covers
  only (not titles or snaps) for chosen systems, best known first, one picture
  every two seconds. Titles and snaps stay on demand. That keeps total
  downloads close to what the reader actually looks at.
- When GitHub or the thumbnail server answers 403 or 429, close an art gate
  (like the Wikimedia one) for an hour and serve placeholders without asking.

**4. Scheduled.** `_tick` keeps its shape: library read every N hours, then
history if `auto_history`. Add the art fill after history when pictures are
on. A restart resumes naturally because every step skips what it already has.

### c. Where progress lives

Keep the existing rail job list (`#jobs`, up to three live jobs, linked to
Settings) as the only progress surface. Changes:

- **History job line**: progress as today, plus the band in the why-line
  ("Game Boy first, best known first."), and when the Wikimedia gate is closed
  say so instead of a stalled bar: "Wikimedia asked for a pause. Back at
  14:20." (from `gate.reason` and `gate.closed_until`, exposed on `/api/jobs`
  or `/api/settings`).
- **On-demand reads** (`wiki-now`, page art) do not appear in the rail; the
  page they serve shows them. Too many short jobs would make the rail flicker.
- **Background art job**: "Box art: 120 of 640 (Game Boy)", same bar, same
  time-left estimate.
- **Settings > Fetching** gains a quiet ledger: "1,204 of 3,310 articles read
  · credits for 2,980 games · pictures for 2,100 games, 410 MB · 1,912
  requests to Wikimedia today". Counts come from the tables; requests from
  `client.requests`.
- **Stop for now**: a button on the Settings panel while a sync runs, wired to
  the existing `/api/jobs/cancel`. It stops after the current request.

Not added: a separate progress page, per-system progress bars on Discover, or
notifications. The Systems page meter ("with liner notes") already shows
per-system progress where someone would look for it.

### d. Settings to change it later

Rename the "History from Wikipedia" panel to **Reading and pictures** and put
the setup choices there, in the order onboarding asked them:

- Your contact; seconds between requests (as today).
- **Start with these systems** (chips you toggle) and **Only these systems for
  now**.
- **Pictures where your library has none**: The box · The title screen · A
  screen from the game.
- **Keep reading in the background** (today's `auto_history`, reworded),
  "Gather now", "Stop for now".
- The ledger from (c).
- **Forget fetched pictures** (deletes `data/art/`, with the size in the
  button), for disk space.
- A link "Run setup again", which only reopens `#/welcome`.

New settings keys: `setup_done`, `first_systems` (JSON list), `only_first`
(bool), `art_kinds` (JSON list, default `["box", "title", "snap"]`). All go
through `update_settings` like the others.

### e. Empty and loading states for art

The rule, from Steam: never a hole, never a broken-image icon, never an
"image missing" badge. A missing picture is a designed sleeve.

- **The sleeve.** The current `.noart` panel becomes a plain record sleeve:
  the system's hue (`hueOf`, already used for tiles) as a dark matte, the title
  in the serif face, the year and system in small caps at the foot. Same
  aspect as the grid's slots, so a grid of sleeves still reads as a shelf.
- **Loading.** A card whose picture can be fetched renders the sleeve and lays
  the `<img>` over it, fading in on `load`. If the fetch fails (404, closed
  gate, timeout), the image is removed and the sleeve is simply what stays; the
  `error` handler in `cover()` already does the removal. No spinner: a shelf
  of spinners is a dashboard.
- **Game page.** With no box, no title and no snaps anywhere, the page opens
  text-first (as `spread()` already does when it has nothing). The footer's
  provenance adds one line: "No pictures: libretro-thumbnails has none under
  this name." With pictures still arriving, the box slot shows the sleeve
  and the stage shows the title screen as soon as it lands; the header tint is
  computed when the cover arrives, not awaited (today the page waits up to
  4 s in `loadImage`).
- **Wrong picture.** Art follows the match, so "Wrong game?" fixes most bad
  pictures. For a right game with a wrong picture, a small "Not this picture"
  in the lightbox hides that fetched file and records a miss. Only fetched
  pictures get it; the scraper's are the library's business.
- **Attribution.** Under the stage, in the same faint type as the Wikipedia
  attribution: "Pictures from libretro-thumbnails" with a link, only when the
  shown picture was fetched.

## Build plan

Small enough for three or four sessions, each shippable alone.

1. **Order and on demand (history).** `wanted_titles` and `refresh_facts`
   ordering by first systems then `links`; `wiki-now` lane for page opens and
   pins; game route triggers it when credits or article are missing; settings
   keys `first_systems`, `only_first`; why-line names the band; closed-gate
   message in the rail. Tests: ordering, lane does not bypass the gate.
2. **Pictures for owned games.** `/media/art` with box, title, snap; file-stem
   then qid lookup; 30-day miss memory; art gate; `data/art/`; `cover()` and
   the game page use it for gaps only; sleeve placeholder and fade-in.
   README: the "never copied" and "holds no game art" lines need rewording
   (fetched pictures are kept in the data folder, never the library or the
   database).
3. **Onboarding.** `#/welcome` with the five screens, `setup_done`, the
   estimate, upgrade path that marks existing installs done, Discover's
   "Finish setting up" line.
4. **Settings and polish.** The renamed panel, ledger, Stop for now, Forget
   fetched pictures, background cover fill in an `art` lane, attribution line,
   "Not this picture".

## Deferred

- **Genres as an onboarding choice.** Wikidata's genre (P136) is known only
  after credits are read, and `gamelist.xml` genres exist only where a scraper
  ran, which is the case this work is meant to make unnecessary. Revisit as a
  filter once credits are in ("Read shoot 'em ups first").
- **Choosing among several pictures**, region priority (LaunchBox), logos,
  marquees, videos, manuals, fan art. libretro gives one picture per kind.
- **Other sources** (ScreenScraper, IGDB, SteamGridDB). They need accounts and
  have their own terms; a source-order UI like Playnite's or Jellyfin's only
  makes sense with more than one source.
- **Replacing the scraper's pictures** ("Overwrite files and data").
- **Background prefetch of titles and snaps.**
- **Per-game "leave this one alone"** flags (ES-DE's Exclude from
  multi-scraper).
- **The shared history dataset** from the README's roadmap, which would make
  the first run fast without any requests; onboarding's screen 5 is where it
  would be offered.

## Conflicts with the Discover rebuild in progress

Listed, not designed around; whoever lands second resolves these.

- **Discover's welcome and contact banner.** The in-progress home route keeps
  the "Welcome to Liner Notes" panel and the "History is one step away"
  banner. Onboarding replaces both with a redirect or a single "Finish setting
  up" line. Touches the same lines of `route(/^\/$/`.
- **Box art names inside the history job.** The rebuild runs
  `refresh_boxart` at the end of `sync_history`, in the `wiki` lane, under the
  progress string "Box art names: ...". This proposal wants art work in its own
  `art` lane, since it talks to GitHub, not Wikimedia, and should not wait
  behind (or delay) article reads. Moving it changes the rebuild's `app.py`.
- **`boxart` table shape.** It is keyed by (system, qid) for catalogue games
  with one `name`. Owned-game art by file stem and the per-kind miss memory
  need either new columns (`kind`) or a sibling table (`art_cache`). A sibling
  table avoids changing the rebuild's schema and migration.
- **Image host.** `boxart.RAW` fetches from raw.githubusercontent.com with a
  fixed User-Agent. RetroArch itself uses `thumbnails.libretro.com` (CloudFlare
  in front, refreshed from the repos every two days), which is the host
  libretro intends clients to hit. Worth deciding once for both missing and
  owned games. Listing via the GitHub trees API is fine either way: one call
  per repo per month, well inside the unauthenticated limit of 60 requests an
  hour per IP ([GitHub docs](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)),
  though a first sync of 40 systems with two repos each would come close in
  one hour; spreading listings across syncs avoids it.
- **`cover()` and `.noart` in `app.js`/`app.css`.** The rebuild just rewrote
  `cover()` to take a `src` (and its `error` handler refers to `g.name`, which
  is not in scope inside `cover()` now; `name` is). The sleeve placeholder
  edits the same function and styles, including the striped `.card.want
  .noart`.
- **Settings "Games you don't have" panel.** Its copy says covers come from
  libretro-thumbnails "fetched when a page first shows one". The proposed
  "Reading and pictures" panel would say the same for owned games; the two
  panels should share one sentence about libretro, or merge.

## Open questions for the owner

- Pictures on by default for all three kinds, or box only until the user says
  otherwise? (The proposal says all three, on demand only.)
- Is "best known first" ordering by Wikipedia sitelinks the right fame signal
  for owned games, or should anything else weigh in (release year, games with
  credits)?
- `thumbnails.libretro.com` or raw GitHub for images?
- Should the onboarding exist for installs where `LINER_NOTES_CONTACT` is set
  in the environment (a Docker deploy), or go straight to systems?

## Sources

- ES-DE user guide: https://gitlab.com/es-de/emulationstation-de/-/blob/master/USERGUIDE.md
- libretro docs, thumbnails: https://docs.libretro.com/guides/roms-playlists-thumbnails/
- libretro-thumbnails README: https://github.com/libretro-thumbnails/libretro-thumbnails
- libretro forum, On-Demand Thumbnail Downloads: https://forums.libretro.com/t/4-3-pc-thumbnail-updater-question/40411
- Playnite manual, metadata: https://api.playnite.link/docs/manual/library/games/metadata.html
- Playnite source: https://github.com/JosefNemec/Playnite (files linked above)
- LaunchBox help, Single Platform Imports: https://launchbox.featurebase.app/help/articles/9487759-single-platform-imports
- LaunchBox help, Metadata and Media Basics: https://launchbox.featurebase.app/help/articles/7279041-metadata-and-media-basics
- LaunchBox help, Region Priority: https://launchbox.featurebase.app/help/articles/1637853-region-priority
- RomM docs, first scan: https://docs.romm.app/5.0.0/getting-started/first-scan/
- RomM docs, library management: https://docs.romm.app/4.5.0/Usage/LibraryManagement/
- Jellyfin web strings: https://github.com/jellyfin/jellyfin-web/blob/master/src/strings/en-us.json
- Jellyfin docs, libraries: https://jellyfin.org/docs/general/server/libraries/
- Plex, Fix Incorrect Matches (search excerpt; site refuses automated fetches): https://support.plex.tv/?p=38873
- Steamworks, library assets: https://partner.steamgames.com/doc/store/assets/libraryassets
- GitHub REST API rate limits: https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api
