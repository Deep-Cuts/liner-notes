# Image sources: where each install may fetch box art, title screens and snaps

Researched 2026-12-11. Question: which sources may a per-user, self-hosted
Liner Notes install fetch game images from (box art, title screens, gameplay
screenshots), under what rules, and in what order should it try them? The
owner never hosts or redistributes images; each install fetches only what its
own user looks at and keeps it in its data folder.

Read against the working tree of that day, including the uncommitted
`linernotes/boxart.py` (lists `Named_Boxarts` per system through the GitHub
tree API once a month, fetches a cover from `raw.githubusercontent.com` when a
page shows it). Nothing here changes code. Sources are primary: official docs,
terms, API specs, and the source code of the clients that use them. Where a
claim rests on something I observed myself (a header, an image size, a 404)
it says "observed" and gives the date. Where I could not find a primary source
it says so.

## In short

- **libretro-thumbnails is the best fit and the only one that needs no
  account.** It has all three kinds (`Named_Boxarts`, `Named_Titles`,
  `Named_Snaps`) as lossless PNG, and snaps and titles of anything up to 512 px
  wide are kept at native size. Fetch it from GitHub (`raw.githubusercontent.com`
  plus the tree API), not from `thumbnails.libretro.com`: that server has been
  down since late November 2026 ("It ran out of space. No current date for it
  coming back"), and nothing says third-party apps may use it.
- **The libretro repos have no licence**, credit MobyGames, Fandom and
  volunteers, and say the art belongs to the publishers. That fits the
  per-user, fetch-on-view, never-rehost model; it does not make the art free.
- **GitHub's limits are the real constraint**: 60 unauthenticated REST calls an
  hour per IP, a `User-Agent` required, serial rather than parallel requests
  recommended, and an unpublished limit on unauthenticated raw downloads
  (tightened in May 2025). Conditional requests only skip the count when
  authenticated, so ETags do not help an anonymous client.
- **Two traps in the libretro trees**: alias files are git symlinks (mode
  `120000`), and `raw.githubusercontent.com` serves the link's text (a file
  name), not a PNG. And not every snap is native: wider-than-512 sources are
  scaled to 512.
- **ScreenScraper** has the richest media (box front/back/3D, `ss`, `sstitle`,
  wheels, video) but needs a developer id issued by its team, is allowed only in
  "fully free and distributed" apps, and must be used with per-user quota
  handling. Each user should bring their own ScreenScraper account. Whether a
  dev password may sit in public source is not documented.
- **IGDB** needs Twitch app credentials, which each user would have to create
  (RomM does this). Its docs say storing is welcome; the Twitch agreement it
  points to says no copies beyond 24 hours without authorization. Its
  screenshot sizes crop to 16:9; only `t_original` is uncropped, and it is
  whatever was uploaded (often JPEG).
- **TheGamesDB** hands out keys through its forum; its "public" key is meant to
  be embedded in an app and is limited per IP. **MobyGames** is paid (from
  $9.99 a month, non-commercial only). **Wikimedia Commons** has no art for
  commercial games at all, and English Wikipedia's covers are non-free and
  not reusable as box art.
- **Recommendation:** library art first, then libretro-thumbnails over GitHub
  (one request at a time, tree listings spread out under the hourly budget,
  symlinks resolved, cache keyed by blob sha), then ScreenScraper as an opt-in
  with the user's own account. IGDB, TheGamesDB and MobyGames only as
  bring-your-own-key extras, if at all.

## 1. libretro-thumbnails

### What it is and who owns the art

- One GitHub repository per system under the `libretro-thumbnails`
  organisation, each with `Named_Boxarts`, `Named_Snaps`, `Named_Titles` (and
  for some systems `Named_Logos`), all PNG, named after the playlist name
  RetroArch shows ([README, "Overview of RetroArch Thumbnails"](https://github.com/libretro-thumbnails/libretro-thumbnails/blob/7520a614cc637e02253bf7bc90f5dcb2aa94ea6d/README.md#overview-of-retroarch-thumbnails)).
- **No licence.** The GitHub API reports `"license": null` for both the
  umbrella repo and, for example, `Nintendo_-_Nintendo_Entertainment_System`
  (observed 2026-12-11, `gh api repos/libretro-thumbnails/<repo>`).
- **Credits and ownership**, verbatim from the README
  ([Credits, lines 157 to 165](https://github.com/libretro-thumbnails/libretro-thumbnails/blob/7520a614cc637e02253bf7bc90f5dcb2aa94ea6d/README.md?plain=1#L157-L165)):
  "Screenshot(s) via MobyGames", "Fandom", "Volunteer user contributions", and
  "*The game art itself and promotional art originates from the work of each
  respective game's developers and publishers.*"
- **No third-party-use policy exists.** Neither the README nor the libretro
  docs page on thumbnails mentions third-party clients, rate limits or quotas
  ([docs.libretro.com, ROMs, Playlists, and Thumbnails](https://docs.libretro.com/guides/roms-playlists-thumbnails/)).
  An open request asking exactly this ("Is it permitted for an independent
  open-source application to use the Libretro Thumbnails server...", with
  questions on caching, rate limits and attribution) has no answer
  ([issue #173, opened 2026-10-29](https://github.com/libretro-thumbnails/libretro-thumbnails/issues/173)).
  So the terms are **unstated, not permissive**.

### Image rules (why snaps and titles are mostly native)

From the README's image guidelines
([lines 113 to 124](https://github.com/libretro-thumbnails/libretro-thumbnails/blob/7520a614cc637e02253bf7bc90f5dcb2aa94ea6d/README.md?plain=1#L113-L124)):

- "Images with native width larger than 512px should be scaled down to 512px
  wide"; "Images with native width of 512px or less should be added as-is".
- Shaders and bilinear filtering off; GBA/GBC colour correction on.
- Format: PNG only in the repository and on the thumbnail server (line 97).

Observed 2026-12-11 (sizes read from the PNG header):

| File | Size |
| --- | --- |
| NES `Named_Snaps/Mega Man 2 (USA).png` | 256 x 240 (native) |
| NES `Named_Titles/Mega Man 2 (USA).png` | 256 x 240 (native) |
| SNES `Named_Snaps/Super Metroid (Japan, USA) (En,Ja).png` | 256 x 224 (native) |
| PlayStation `Named_Snaps/Final Fantasy VII (USA).png` | 512 x 349 (scaled; not a PlayStation output size) |
| NES `Named_Boxarts/Super Mario Bros. (World).png` | 355 x 512 |

So: 8- and 16-bit snaps and titles are native, uncropped, lossless. Later
systems with wide or interlaced modes are scaled to 512 wide. Box art is a scan
capped at 512 on the long side in practice.

### How RetroArch requests them

Read from `libretro/RetroArch` at commit
[`13d5e18`](https://github.com/libretro/RetroArch/tree/13d5e18dc375c639bc4fd1e625bd8b5ee86c308a):

- **Host**: `https://thumbnails.libretro.com` (or `http://` without SSL)
  ([file_path_special.h L56-L60](https://github.com/libretro/RetroArch/blob/13d5e18dc375c639bc4fd1e625bd8b5ee86c308a/file_path_special.h#L56-L60)).
- **URL layout**: `<host>/<system or database name>/<Named_Type>/<image name>`,
  then the path is percent-encoded
  ([tasks/task_pl_thumbnail_download.c L253-L258](https://github.com/libretro/RetroArch/blob/13d5e18dc375c639bc4fd1e625bd8b5ee86c308a/tasks/task_pl_thumbnail_download.c#L253-L258)).
  The system segment is the database name with spaces, e.g.
  `Nintendo - Nintendo Entertainment System`; the GitHub repos use the same
  name with spaces turned into underscores
  (`Nintendo_-_Nintendo_Entertainment_System`). That mapping is observed, not
  documented.
- **Types fetched**: Snaps (1), Titles (2), Boxarts (3); logos are disabled
  ("TODO/FIXME - Disable fetching of Named_Logos so far")
  ([L110-L136](https://github.com/libretro/RetroArch/blob/13d5e18dc375c639bc4fd1e625bd8b5ee86c308a/tasks/task_pl_thumbnail_download.c#L110-L136)).
- **Name rule**: copy the label, optionally cut at the first `" ("` (the
  "short" name), replace every one of ``&*/:`"<>?\|`` with `_`, append `.png`
  ([gfx/gfx_thumbnail.c L3059-L3087](https://github.com/libretro/RetroArch/blob/13d5e18dc375c639bc4fd1e625bd8b5ee86c308a/gfx/gfx_thumbnail.c#L3059-L3087)).
  The code and the README
  ([line 99](https://github.com/libretro-thumbnails/libretro-thumbnails/blob/7520a614cc637e02253bf7bc90f5dcb2aa94ea6d/README.md?plain=1#L99))
  include the double quote; the docs page lists ``&*/:`<>?\|`` without it.
  Follow the code.
- **Three names per game**: the ROM file name ("full"), the playlist label
  ("standard"), and the label cut at `" ("` ("short"); a name equal to the
  standard one is blanked so it is not asked twice
  ([gfx_thumbnail.c L3497-L3516](https://github.com/libretro/RetroArch/blob/13d5e18dc375c639bc4fd1e625bd8b5ee86c308a/gfx/gfx_thumbnail.c#L3497-L3516)).
  The bulk updater tries every name for every type, "3x3 requests for 1
  playlist entry"
  ([task_pl_thumbnail_download.c L500-L531](https://github.com/libretro/RetroArch/blob/13d5e18dc375c639bc4fd1e625bd8b5ee86c308a/tasks/task_pl_thumbnail_download.c#L500-L531)).
  The docs describe the same three-step match for RetroArch 1.17.0 and later.
- **Pacing**: "Ensure that we only enqueue one transfer at a time"
  ([L494-L498](https://github.com/libretro/RetroArch/blob/13d5e18dc375c639bc4fd1e625bd8b5ee86c308a/tasks/task_pl_thumbnail_download.c#L494-L498)).
  There is no sleep between requests; the next starts when the previous ends.
  "Only download missing thumbnails" unless the user asked to overwrite
  ([L318-L320](https://github.com/libretro/RetroArch/blob/13d5e18dc375c639bc4fd1e625bd8b5ee86c308a/tasks/task_pl_thumbnail_download.c#L318-L320)).
- **User-Agent**: the thumbnail task sets none, so the HTTP layer sends the
  default `User-Agent: libretro`
  ([libretro-common/net/net_http.c L2039-L2044](https://github.com/libretro/RetroArch/blob/13d5e18dc375c639bc4fd1e625bd8b5ee86c308a/libretro-common/net/net_http.c#L2039-L2044)).
  It also sends `Accept-Encoding: identity`.

### thumbnails.libretro.com: down, and not ours to lean on

- Observed 2026-12-12 02:08 UTC: `https://thumbnails.libretro.com/` serves an
  empty "Index of /", and every image path tried returns 404 (NES box art,
  NES snaps, Game Boy box art, the `MAME/` folder), with `User-Agent: libretro`
  or without.
- A libretro contributor confirmed on 2026-12-01: "The thumbnails server is
  down, correct. It ran out of space. No current date for it coming back
  currently." He points users at the GitHub repos instead and plans a
  RetroArch setting to switch the URL
  ([issue #174](https://github.com/libretro-thumbnails/libretro-thumbnails/issues/174)).
- Even when up, it lagged the repos by months: "It takes time to update, and
  we don't have many server administrators"
  ([issue #161](https://github.com/libretro-thumbnails/libretro-thumbnails/issues/161);
  also [#154](https://github.com/libretro-thumbnails/libretro-thumbnails/issues/154)).
  The README still says "about once every two days" and mentions CloudFlare
  ([line 79](https://github.com/libretro-thumbnails/libretro-thumbnails/blob/7520a614cc637e02253bf7bc90f5dcb2aa94ea6d/README.md?plain=1#L79)),
  but the host resolved to a single Hetzner address (5.9.202.203) on
  2026-12-12, not CloudFlare; treat that README section as stale.
- Thumbnail packs are gone: "Thumbnail packs are no longer available"
  ([libretro docs](https://docs.libretro.com/guides/roms-playlists-thumbnails/)).

A small, donation-run server that is out of disk is the last place a
third-party app should add load. Use GitHub.

### GitHub: rate limits and rules

- **REST API, unauthenticated: 60 requests per hour**, tracked per IP
  ([Rate limits for the REST API, "Primary rate limit for unauthenticated users"](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api#primary-rate-limit-for-unauthenticated-users)).
  Observed on a tree call 2026-12-12: `x-ratelimit-limit: 60`,
  `x-ratelimit-remaining`, `x-ratelimit-reset`, `cache-control: public,
  max-age=60`, and an `etag`.
- **Secondary limits**: no more than 100 concurrent requests, 900 points a
  minute (a GET costs 1). When limited: wait for `retry-after` if present,
  else until `x-ratelimit-reset` if remaining is 0, else "at least one
  minute", growing exponentially; "Continuing to make requests while you are
  rate limited may result in the banning of your integration"
  ([same page, "Exceeding the rate limit"](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api#exceeding-the-rate-limit)).
- **Serial, not parallel**: "To avoid exceeding secondary rate limits, you
  should make requests serially instead of concurrently"
  ([Best practices for using the REST API](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api#avoid-concurrent-requests)).
- **Conditional requests only help when authenticated**: a `304` does not
  count "if ... the request was made while correctly authorized with an
  `Authorization` header" ([same page, "Use conditional requests"](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api#use-conditional-requests)).
  An anonymous `If-None-Match` still spends one of the 60.
- **User-Agent required**: "All API requests must include a valid
  `User-Agent` header. Requests with no `User-Agent` header will be rejected"
  ([Getting started with the REST API, "User-Agent"](https://docs.github.com/en/rest/using-the-rest-api/getting-started-with-the-rest-api#user-agent)).
- **Tree listings**: truncation at 100,000 entries / 7 MB is stated for the
  recursive form; the advice is to fetch one sub-tree at a time
  ([Git trees, "Get a tree"](https://docs.github.com/en/rest/git/trees#get-a-tree)).
  `boxart.py` already asks for `master:Named_Boxarts` non-recursively.
  Observed: MAME `Named_Snaps` lists 12,675 entries, `truncated: false`.
- **raw.githubusercontent.com**: GitHub tightened limits for "downloading
  files from raw.githubusercontent.com" without authentication on 2025-05-08,
  citing "an increase in scraping activity", but **publishes no number**
  ([changelog, "Updated rate limits for unauthenticated requests"](https://github.blog/changelog/2025-05-08-updated-rate-limits-for-unauthenticated-requests/)).
  Observed 2026-12-11: raw responses carry no rate-limit headers,
  `cache-control: max-age=300`, `access-control-allow-origin: *`, served
  through Fastly (`via: 1.1 varnish`).
- **Acceptable use**: no "excessive automated bulk activity" or "undue
  burden on our servers through automated means" (Acceptable Use Policies,
  [section 4](https://docs.github.com/en/site-policy/acceptable-use-policies/github-acceptable-use-policies#4-spam-and-inauthentic-activity-on-github));
  usage "significantly excessive in relation to other users" can lead GitHub
  to "throttle your file hosting", which would hit the libretro repos, not us
  ([section 9, "Excessive Service Use"](https://docs.github.com/en/site-policy/acceptable-use-policies/github-acceptable-use-policies#9-excessive-service-use)).
  API abuse can suspend access, and "You may not share API tokens to exceed
  GitHub's rate limitations"
  ([Terms of Service, H. API Terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#h-api-terms)).
  A user entering their own token for their own install is not sharing one.

### Things `boxart.py` should know (findings, not edits)

- **Symlinks.** Of 10,030 entries in PlayStation `Named_Snaps`, 483 have git
  mode `120000` (symlinks); the tree API still reports them as
  `"type": "blob"`. Fetching `Named_Snaps/Final Fantasy VII (USA) (Disc 1).png`
  from raw returns 27 bytes of text, `Final Fantasy VII (USA).png`, not an
  image (observed 2026-12-11). `names()` keeps them; `image()` then drops them
  at the PNG check. Either resolve the link (read the target name, fetch that)
  or map each symlink to its target when listing.
- **Version key.** Each tree entry carries `sha` and `size`. Keying the cached
  file on the blob sha (instead of a CRC of the name) would pick up a replaced
  picture under the same name, which happens often (the README tells
  contributors to keep the old name when replacing).
- **Budget.** About 45 systems, some with two repos, is close to 60 tree calls.
  Refreshing all systems in one burst, from an IP that also runs other GitHub
  clients, can exhaust the hour. Spread them, stop at a low
  `x-ratelimit-remaining`, and resume after `x-ratelimit-reset`.
- **Concurrency.** `_slots = BoundedSemaphore(4)` allows four raw downloads at
  once. RetroArch does one. GitHub publishes no raw-download number; one or two
  at a time is the cautious reading.

## 2. ScreenScraper (screenscraper.fr)

### Terms

From the API v2 page ([webapi2.php, "Qui peut utiliser l'API ?"](https://www.screenscraper.fr/webapi2.php)),
translated from French:

- "The ScreenScraper API may only be integrated into fully free and
  distributed applications, or otherwise with the prior authorisation and
  conditions set by the ScreenScraper team. Any breach of this rule may lead to
  account suspension, or even legal action." (Original: "ne peut être intégré
  que dans les applications entièrement gratuites et distribuées".)
- "If you are a developer and want to integrate our API, contact us via the
  forum to present your software and obtain your identifiers and password to
  give to the API to validate your rights to use it." Every call carries
  `devid`, `devpassword`, `softname`; user credentials `ssid`, `sspassword`
  are optional.
- The API is labelled beta: "modifications may be made at any time ...
  without notice".
- Site footer: "licensed under the terms of Creative Commons
  Attribution-NonCommercial-ShareAlike 4.0 International", and the site
  describes itself as made for "la redistribution communautaire libre
  (Creative Commons) des données et des médias"
  ([faq.php footer and meta description](https://www.screenscraper.fr/faq.php)).
  My reading, not theirs: that licence can only cover what ScreenScraper and
  its contributors own (data, their own captures); publisher box art stays the
  publisher's.

### Quotas and threads

- Threads (simultaneous requests) are granted by contribution level, to the
  database or financial (Tipeee, Patreon). Since mid-2019 a per-minute and
  per-day quota applies per user, by level and donation. "This quota
  management by software is now mandatory so as not to saturate our servers"
  (webapi2.php, "Combien de requêtes a l'API est autorisé par minute et par
  jour ?").
- `ssuserInfos.php` returns `maxthreads`, `maxrequestspermin`,
  `maxrequestsperday`, `maxrequestskoperday` (calls that found nothing),
  `requeststoday`, `requestskotoday` and `contribution` ("2 = 1 extra thread /
  3 and up = 5 extra threads") (webapi2.php, section `ssuserInfos.php`).
- Errors: `401` "API closed for non-members or inactive members" when the
  server is over 60 % CPU; `426` the scraping software is blacklisted
  (non-compliant or obsolete version); `429` thread or per-minute limit
  ("reduce the request rate"); `430` daily quota exceeded; `431` too many
  unrecognised ROMs today (webapi2.php, "Retour d'erreurs").
- **The actual numbers per level are not published anywhere I could read.**
  The API page says "see the FAQ"; the FAQ page as served shows only live
  server statistics (for example "guest threads open : 43 / 256"), not
  per-user limits.

### Media

- Game media types include `ss` (screenshot), `sstitle` (title screen),
  `box-2D`, `box-2D-back`, `box-2D-side`, `box-3D`, `box-texture`, `wheel`,
  `wheel-hd`, `marquee`, `screenmarquee`, `fanart`, `steamgrid`, `support-2D`,
  `manuel`, `flyer`, `video`, per region (webapi2.php, `jeuInfos.php` output
  and media-type table).
- `mediaJeu.php` takes `maxwidth`, `maxheight`, `outputformat` (png or jpg),
  and `crc`/`md5`/`sha1` of the copy you already hold: it answers `CRCOK` etc.
  instead of resending an unchanged image, or `NOMEDIA` (webapi2.php,
  `mediaJeu.php`).
- **Native pixels: not verified.** I did not sign up, so I could not fetch a
  screenshot. The site credits "Screenshots / Marquees : ScreenScraper,
  Progetto Snaps, musee des jeux video" (footer). Whether `ss` is native size
  and lossless is unknown; the media-type table in the `botProposition.php`
  section lists `ss` and `sstitle` as `jpg`, which suggests not always.

### How other clients use it

- **ES-DE** (open source) ships its dev id and password in the public repo,
  obfuscated with a key (`API_DEV_U`, `API_DEV_P`, `API_DEV_KEY`), sends
  `softname` as `ES-DE <version> <platform>`, and adds the user's own
  `ssid`/`sspassword` only when the user turned that on
  ([ScreenScraper.h L48-L56](https://gitlab.com/es-de/emulationstation-de/-/blob/06998993ce3ec9a42034bb0596d3b4a1f7c7441f/es-app/src/scrapers/ScreenScraper.h#L48-L56),
  [ScreenScraper.cpp L855-L907](https://gitlab.com/es-de/emulationstation-de/-/blob/06998993ce3ec9a42034bb0596d3b4a1f7c7441f/es-app/src/scrapers/ScreenScraper.cpp#L855-L907)).
  It reads `requeststoday`/`maxrequestsperday` from each answer
  ([L376-L406](https://gitlab.com/es-de/emulationstation-de/-/blob/06998993ce3ec9a42034bb0596d3b4a1f7c7441f/es-app/src/scrapers/ScreenScraper.cpp#L376-L406)).
  Media it asks for: `box-2D`, `box-2D-back`, `box-3D`, `ss`, `sstitle`,
  `wheel`, `fanart`, `support-2D`, `video`, `manuel`.
- **Batocera** keeps the dev credentials out of the source: they are a
  build-time define, `SCREENSCRAPER_DEV_LOGIN`
  ([ScreenScraper.cpp L26, L841](https://github.com/batocera-linux/batocera-emulationstation/blob/0cacf2fa074aef3d09cdf5c36fdf851512ff9966/es-app/src/scrapers/ScreenScraper.cpp#L26),
  [CMakeLists.txt L282-L283](https://github.com/batocera-linux/batocera-emulationstation/blob/0cacf2fa074aef3d09cdf5c36fdf851512ff9966/CMakeLists.txt#L282-L283)),
  and sizes its thread pool from the user's `maxthreads`
  ([L926-L975](https://github.com/batocera-linux/batocera-emulationstation/blob/0cacf2fa074aef3d09cdf5c36fdf851512ff9966/es-app/src/scrapers/ScreenScraper.cpp#L926-L975)).
- **RomM** (self-hosted, like Liner Notes): users set `SCREENSCRAPER_USER` and
  `SCREENSCRAPER_PASSWORD`; the official Docker images include RomM's dev
  credentials, and other installs set `SCREENSCRAPER_DEV_ID` and
  `SCREENSCRAPER_DEV_PASSWORD`; the docs say "ScreenScraper issues developer
  credentials to registered members on request"
  ([RomM docs, Metadata providers](https://docs.romm.app/latest/getting-started/metadata-providers/)).
- **Skraper**: "All metadata provided by ScreenScraper.fr", with "multithreading
  usage" unlocked by contributing ([skraper.net](https://www.skraper.net/)).
  Closed source, so no code to read.

### May a self-hosted app ship with a dev id?

Ambiguous; there is no written rule either way. What is documented: the app
must be free and distributed (Liner Notes is MIT and free), and the team
issues the id after you present the software on their forum. What projects do:
ES-DE obfuscates it in public source, Batocera and RomM keep it out of source
and inject it into builds. Ask the ScreenScraper team when requesting the id,
and meanwhile let a user paste dev credentials (RomM's escape hatch).

## 3. IGDB (Twitch)

### Access

- A Twitch account with two-factor auth, an application registered in the
  Twitch Developer Portal ("Client Type must be set to Confidential"), then a
  client-credentials token. "The IGDB.com API is free for non-commercial usage
  under the terms of the Twitch Developer Service Agreement"
  ([IGDB API docs, "Account Creation"](https://api-docs.igdb.com/#account-creation)).
  The same docs' FAQ says "The API is free for both non-commercial and
  commercial projects", with a partnership for monetized products
  ([FAQ, Business 1 and 2](https://api-docs.igdb.com/#business-related-faq)).
- "you cannot use user credentials to authenticate API requests"; tokens last
  60 days and an application may hold 25 at once; no browser (CORS) calls
  because "the request would leak your access token"
  ([FAQ, Technical 1, 3, 4](https://api-docs.igdb.com/#technical-related-faq)).
- **Rate limit**: "4 requests per second"; "up to 8 open requests at any
  moment" ([Rate Limits](https://api-docs.igdb.com/#rate-limits)).

**Can each user bring their own credentials?** Yes in practice: nothing forbids
it, and RomM does exactly that (`IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET`, one
Twitch app per install; [RomM docs](https://docs.romm.app/latest/getting-started/metadata-providers/)).
A shared secret in Liner Notes' source is ruled out: the agreement says "You
will not share your account information ... with any third party"
([Twitch Developer Services Agreement, IV.A](https://legal.twitch.com/legal/developer-agreement/),
last modified 12/04/2024), and Twitch requires the "Confidential" client type
for a secret.

### Storing images: the docs and the agreement disagree

- IGDB FAQ: "Am I allowed to store/cache the data locally? Yes. In fact, we
  prefer if you store and serve the data to your end users"
  ([Business FAQ 3](https://api-docs.igdb.com/#3-am-i-allowed-to-storecache-the-data-locally)).
  Images removed from IGDB "exist for 30 days before they are removed. Keep
  that in mind when designing cache logic" ([Images](https://api-docs.igdb.com/#images)).
- Twitch agreement, Schedule 1 (Twitch APIs), C. Storage: "Do not store copies
  of Twitch Content or Program Materials, unless you: (a) obtain prior written
  authorization from Twitch (through these terms or otherwise); (b) control the
  rights associated with such content; or (c) cache such information for only
  a twenty-four hour time period"; also "Re-syndication and re-distribution of
  Program Materials ... is prohibited", and cached results must be updated and
  deleted when Twitch reports them deleted
  ([Developer Services Agreement, Schedule 1, C](https://legal.twitch.com/legal/developer-agreement/)).
- **Ambiguous.** Schedule 1 defines "Twitch APIs" as materials "found here:
  https://dev.twitch.tv"; IGDB lives at api.igdb.com but its docs place it
  under this agreement. The IGDB FAQ may count as authorization "through these
  terms or otherwise". I found no Twitch statement settling it.
- **Attribution**: the agreement asks for "a clear path to the source from
  displays of Program Materials" and to "Appropriately attribute"
  ([VII.C](https://legal.twitch.com/legal/developer-agreement/)). IGDB's own
  attribution request is framed for commercial partners: "attribution that is
  visible to your users and located in a static location"
  ([Business FAQ 4](https://api-docs.igdb.com/#4-regarding-user-facing-attribution-relating-to-the-commercial-partnership-any-specific-guidelines)).
  A visible "Images from IGDB.com" with a link is the safe reading.

### Sizes

From [Images](https://api-docs.igdb.com/#images): URL
`https://images.igdb.com/igdb/image/upload/t_{size}/{hash}.jpg`; "The image
sizes are all maximum size"; `_2x` gives retina sizes.

| Size | Box | Mode |
| --- | --- | --- |
| `cover_small` | 90 x 128 | Fit |
| `cover_big` | 264 x 374 | Fit |
| `screenshot_med` | 569 x 320 | Lfill, Center gravity |
| `screenshot_big` | 889 x 500 | Lfill, Center gravity |
| `screenshot_huge` | 1280 x 720 | Lfill, Center gravity |
| `720p` | 1280 x 720 | Fit, Center gravity |
| `1080p` | 1920 x 1080 | Fit, Center gravity |
| `thumb`, `micro` | 90, 35 square | Thumb |

- `Lfill` fills the box and crops the overflow, so `screenshot_*` crops a
  256 x 240 NES frame to 16:9. That matches what romart saw.
- **`t_original` is not in the current table.** It works (observed
  2026-12-11): for the docs' example image `mnljdjtrh44x4snmierh`,
  `t_original` returned the 1920 x 1080 upload as JPEG even when asked for
  `.png`; `t_1080p` returned 1920 x 1080 PNG; `t_screenshot_big` returned
  940 x 529, not the documented 889 x 500. The CDN (CloudFront) sends
  `cache-control: public, max-age=31536000, immutable`.
- **Native pixels**: only `t_original` is uncropped and unscaled, and it is
  whatever the contributor uploaded. I could not sample retro uploads (igdb.com
  refused automated page reads with 403, and the API needs credentials), so
  how many are native, lossless captures is unknown.

## 4. Other sources

### TheGamesDB

- API spec: [api.thegamesdb.net/spec.yaml](https://api.thegamesdb.net/spec.yaml)
  (Swagger UI at [api.thegamesdb.net](https://api.thegamesdb.net/)). Every call
  needs `apikey`. `/v1/Games/Images` serves `fanart`, `banner`, `boxart`,
  `screenshot`, `clearlogo`, `titlescreen`, with base URLs for `original`,
  `small`, `thumb`, `cropped_center_thumb`, `medium`, `large` on
  `cdn.thegamesdb.net`. Responses report `remaining_monthly_allowance`,
  `extra_allowance` and `allowance_refresh_timer` (2,592,000 s, 30 days, in the
  examples).
- Keys, from the key page source
  ([API/key.php](https://github.com/TheGamesDB/TheGamesDBv2/blob/df83194004b5e62fd2a810d595415f2559e16c97/API/key.php#L65-L95)):
  "You must request access to the api via the forum". The **public key** "has
  a limit per IP" and "should be used in your application"; the **private
  key** has a one-time 6,000-request allowance, "must not be made available to
  the general public, as it has a shared limit and not an IP based one", and is
  meant to build an initial mirror server-side. The monthly per-IP number lives
  in the database (`api_allowance_level`), not in the source
  ([APIAccessDB.class.php L26-L40](https://github.com/TheGamesDB/TheGamesDBv2/blob/df83194004b5e62fd2a810d595415f2559e16c97/API/include/APIAccessDB.class.php#L26-L40)).
- **Terms**: the spec is GPL-3.0 (the code). I found no terms of use or image
  policy on thegamesdb.net; the home page links none. The GitHub repo was last
  pushed 2023-02-05; the site now links a `TheGamesDB2/Website` repo that does
  not exist publicly (404 on 2026-12-11).
- **Native pixels**: sampled one screenshot (`screenshots/53-1.jpg`): JPEG
  everywhere, `original` 1024 x 577, `large` 1916 x 1080, `medium` 1277 x 720
  (so "large" is an upscale). Not lossless; native size not guaranteed.
- Fit for Liner Notes: a per-IP public key is the one model here designed to
  be embedded in a distributed app. Worth asking for a key if libretro gaps
  prove large; not otherwise.

### MobyGames

- The live pages (`/info/api/`, `/api/subscribe/`, `/info/terms/`) answered
  with a Cloudflare challenge (403) on 2026-12-11. What follows is from Wayback
  Machine captures of 2026-09-12 of those primary pages:
  [API docs](https://web.archive.org/web/20260912233428/https://www.mobygames.com/info/api/),
  [subscribe](https://web.archive.org/web/20260912233255/https://www.mobygames.com/api/subscribe/),
  [terms](https://web.archive.org/web/20260912233429/https://www.mobygames.com/info/terms/).
- **Paid**: Hobbyist $9.99 a month, 1 request/s, "For non-commercial use only";
  MobyPlus + Hobbyist bundle $12.99, 0.2 requests/s; Bronze $99.99 (commercial,
  1/s); Silver $499.99 (4/s, adds "Original full sized images"); Gold $4,999.99.
  The API docs page itself says non-commercial requests are "limted to 720 per
  hour (one every five seconds) with a max request rate of 1 per/second".
- Conditions: "Must include credit to MobyGames wherever the data is used
  ("Data by MobyGames.com")", "Cannot compete directly with MobyGames",
  "Cannot repackage or resell the data". Storing: "Can I store data on my
  server? Yes." Free access exists only "for non-commercial research purposes"
  by application.
- Site terms forbid automated access "except ... with MobyGames' prior
  written permission", so no scraping of the website.
- **Native pixels**: only Silver and up get "Original full sized images"; the
  hobbyist tiers get resized images. Endpoints exist for
  `/games/{id}/platforms/{pid}/screenshots` and `/covers`.
- Fit: bring-your-own-key at most, as RomM does ("Access to the MobyGames API
  is a paid feature"; [RomM docs](https://docs.romm.app/latest/getting-started/metadata-providers/)).
  Note that libretro already carries many MobyGames screenshots (its README
  credits them).

### Wikimedia Commons and English Wikipedia

- Commons takes only free content: it "does *not* accept fair use
  justifications", nor "non-commercial only" licences
  ([Commons:Licensing](https://commons.wikimedia.org/wiki/Commons:Licensing));
  "Fair use" files "will be deleted on sight", including "non-free logos,
  covers, screenshots" ([Commons:Fair use](https://commons.wikimedia.org/wiki/Commons:Fair_use)).
  Screenshots of video games "*cannot* be uploaded to Commons unless the
  software is released under a free software license ... or there is formal
  permission" ([Commons:Screenshots](https://commons.wikimedia.org/wiki/Commons:Screenshots)).
  So Commons has hardware photos, people, logos below the threshold of
  originality, and screenshots of free or public-domain games, but no box art
  or screenshots of commercial games.
- English Wikipedia's infobox covers are local non-free files. Example:
  `File:Megaman2_box.jpg` reports `LicenseShortName: Fair use`,
  `NonFree: true`, 250 x 347 (observed via `prop=imageinfo&iiprop=extmetadata`).
  They exist under the Exemption Doctrine Policy: "Low-resolution, rather than
  high-resolution", "allowed only in articles ... and only in the article
  namespace", "not used in a manner that is likely to replace the original
  market role" ([WP:NFCC 2, 3b, 9](https://en.wikipedia.org/wiki/Wikipedia:Non-free_content_criteria)).
  For reusers: "what is fair use for Wikipedia may not be considered a fair
  use for your intended use"
  ([Wikipedia:Reusing Wikipedia content, "Fair use materials"](https://en.wikipedia.org/wiki/Wikipedia:Reusing_Wikipedia_content#Fair_use_materials_and_special_requirements)).
  A cover shelf in a library app is not the commentary use the rationale
  covers, so Liner Notes should not reuse them as box art.
- Guard: the PageImages API defaults to `pilicense=free` ("Only free images";
  `any` adds non-free) (`action=paraminfo&modules=query+pageimages` on
  en.wikipedia.org). For Mega Man 2, `free` returns no image and `any` returns
  the box. Keep the default, or check `NonFree` in `extmetadata`.
- Clients must send a descriptive User-Agent:
  `<client name>/<version> (<contact information>) <library>/<version>`;
  missing or generic ones "will fail with an HTTP 403 error"
  ([Wikimedia User-Agent Policy](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy)).
  `linernotes/wiki/client.py` already enforces this.

## 5. Native, uncropped screenshots by source

| Source | Snaps / titles native? | Evidence |
| --- | --- | --- |
| libretro-thumbnails | Yes up to 512 px wide (lossless PNG); wider sources scaled to 512 wide | README rule; NES/SNES samples native, PlayStation sample 512 x 349 |
| ScreenScraper | Unknown | Not sampled (needs an account); proposal table lists `ss`/`sstitle` as jpg |
| IGDB | `screenshot_*` cropped (Lfill to 16:9); `t_original` unscaled but as uploaded, often JPEG | Size table; observed JPEG original |
| TheGamesDB | No guarantee; JPEG; `large` can upscale | One sample observed |
| MobyGames API | Resized below Silver ($499.99/mo); originals above | Subscribe page (archived) |
| Wikimedia | Only free/PD games; none for commercial ones | Commons:Screenshots |

## Comparison

| Source | What it has | Auth | Limits | Self-hosted app may use? | Native pixels? |
| --- | --- | --- | --- | --- | --- |
| libretro-thumbnails via GitHub raw + tree API | Box front, title, snap (logos for some systems); No-Intro / Redump names | None (User-Agent required for API) | API 60/h per IP unauthenticated; raw: unpublished, tightened 2025; serial requests advised | No stated policy; repos unlicensed, art belongs to publishers; GitHub rules allow API use within limits | Yes up to 512 wide, PNG |
| thumbnails.libretro.com | Same set, lagging | None | None published | Built for RetroArch; no third-party policy; **down since late Nov 2026** | Same files |
| ScreenScraper | Box 2D/3D/back/side/texture, ss, sstitle, wheel, marquee, fanart, video, manual | Dev id + password from the team; user account optional but needed for useful quotas | Threads, per-minute, per-day and KO-per-day by user level; numbers unpublished | Yes if "fully free and distributed"; must request a dev id; shipping it in public source undocumented | Unknown |
| IGDB | Covers, screenshots, artworks, logos | Twitch app (client id + secret) per install | 4 req/s, 8 open | Yes with each user's own Twitch app; storage beyond 24 h contested between IGDB FAQ and Twitch agreement; attribution | Only `t_original` (as uploaded) |
| TheGamesDB | Box, title screen, screenshot, fanart, banner, clear logo | API key from forum request | Per-IP monthly allowance (public key); 6,000 one-time (private) | Public key designed for embedding; no terms found | No guarantee; JPEG |
| MobyGames | Covers, screenshots, promo | Paid key | 0.2 to 1 req/s on hobby tiers | Only with the user's own paid key; non-commercial; credit "Data by MobyGames.com" | Resized below $499.99/mo |
| Wikimedia Commons | Free images only (hardware, people, free games) | None (User-Agent) | Wikimedia etiquette | Yes, with licence attribution | N/A for commercial games |
| enwiki non-free covers | Low-res box art | None | Wikimedia etiquette | No: fair use is per use; NFCC limits to articles | Low-res by policy |

## Recommendation for Liner Notes

**Order**

1. **The library's own art** (gamelist.xml images). Always wins; fetched art
   only fills gaps and lives in the data folder, never the library.
2. **libretro-thumbnails over GitHub**, for all three kinds: `Named_Boxarts`
   for covers, `Named_Titles` and `Named_Snaps` for the game page. No account,
   native pixels for the systems most libraries are about, No-Intro names that
   match what `boxart.py` and the DAT matching already do. Do not use
   `thumbnails.libretro.com`.
3. **ScreenScraper**, opt-in, only for games libretro lacks or for media it
   does not have (back covers, `box-3D`): needs a Liner Notes dev id (request
   it on their forum, and ask there whether it may live in public source) and
   each user's own ScreenScraper account.
4. **IGDB, TheGamesDB, MobyGames**: not by default. If ever, as
   bring-your-own-credentials extras on Settings, IGDB covers only (its
   screenshots are cropped), with a visible "Images from IGDB.com" link, and
   only after the Twitch storage question is settled.
5. **Wikimedia**: no box art. Commons only for free images (consoles,
   people), with licence lines; keep `pilicense=free`.

**Pacing for libretro over GitHub** (recommendations, grounded in the limits
above)

- Tree listings: one call per repo, at most monthly, **serially**, spread so a
  full refresh never takes more than about 40 of the 60 hourly calls; stop at
  `x-ratelimit-remaining` below about 10 and resume after `x-ratelimit-reset`.
  On 403/429: honour `retry-after`, else wait for reset, else back off from 60 s
  exponentially. Never poll.
- Pictures: fetched only when a page shows one, **one at a time** (two at most),
  like RetroArch; never prefetch a whole system. Keep them forever, keyed by
  the blob `sha` from the listing so a replaced picture refreshes at the next
  monthly listing without extra calls.
- Resolve symlinks (mode `120000`) from the listing rather than fetching the
  link and then the target.
- Remember negative results (no picture for this game) until the next listing.
- On repeated 429s from raw, close the gate for the session, the way the
  Wikimedia client does, and say so on the jobs line.
- Optional: let a user paste their own GitHub token for higher limits. GitHub
  forbids sharing tokens to exceed limits, so never ship one.

**User-Agent**

Use one string for GitHub (and later ScreenScraper), shaped like the Wikimedia
one the app already builds, with the version and a link to the project:

```
LinerNotes/<version> (+https://github.com/NathanielInman/liner-notes) Python-urllib/<ver>
```

GitHub only requires that a User-Agent be present and valid; naming the app
and its homepage lets GitHub or libretro trace the traffic to us. Sending
RetroArch's `libretro` would pass our traffic off as RetroArch's; don't.
`boxart.py` currently sends `LinerNotes (https://github.com/NathanielInman/liner-notes)`,
which already meets GitHub's rule; adding the version helps.

**Credits shown in the app**

Next to fetched libretro art: "Pictures from libretro-thumbnails (volunteers,
MobyGames, Fandom). Game art belongs to its publishers." That mirrors the
repo's own credits and its ownership line.

## Open questions and gaps

- libretro's maintainers have not answered whether third-party apps may use
  the thumbnails ([#173](https://github.com/libretro-thumbnails/libretro-thumbnails/issues/173)).
  Worth asking (as the owner, not an agent) with this design: fetch on view,
  from GitHub, one at a time, cached, credited.
- GitHub does not publish the unauthenticated raw-download limit.
- ScreenScraper's per-level quota numbers and its stance on dev credentials in
  open-source code are not published.
- Whether IGDB's "store/cache" FAQ overrides the Twitch agreement's 24-hour
  rule is not stated by either.
- MobyGames' current pages could only be read through Wayback captures from
  2026-09-12; prices may have changed.
- Not sampled: ScreenScraper media, IGDB retro uploads.
