# What to fetch first, and how fast

Researched 2026-12-11/12. Question: Liner Notes should fetch images (box art,
title screens, gameplay snaps from libretro-thumbnails) and history for each
install itself, slowly and responsibly. How should it decide what to fetch
first, and at what rate?

Read against the working tree as it stood that day, including the uncommitted
Discover work (`linernotes/boxart.py`, and edits to `app.py`, `store.py`,
`history.py`, `wikidata.py`, `server.py`, `README.md`). Line numbers refer to
that tree. Numbers from "the snapshot" come from the dev database at
`/tmp/ln-dev/data/liner-notes.sqlite` (Nate's real library, read-only, 18,290
games on 32 systems). Network checks were a handful of single requests with a
descriptive User-Agent, listed in [Sources](#sources). Nothing here changes code.

Companion note: [onboarding-and-fetch-ux.md](onboarding-and-fetch-ux.md) covers
what the user sees; this one covers order and pace.

## In short

- **Fetching is cheap except for two things: one Wikipedia article per game,
  and one picture per image.** The catalogue (one SPARQL query per system) and
  the credits (`wbgetentities`, 50 items a call) cost about 400 requests for
  the whole library. Ordering only matters for articles and pictures.
- **Rank with what is already stored: zero new requests.** `catalog.links`
  (Wikidata sitelink count) is already fetched for every catalogue game, and
  `catalog.enwiki` says whether an English article exists. In the snapshot,
  sitelinks track article length (Spearman 0.61, n = 1,936). Pageviews are a
  cheap optional refinement only if batched through the Action API (about 106
  requests for 5,272 articles), never one AQS call per article.
- **Rank within each system, not globally.** Raw sitelink counts favour
  Western console games: 25% of NES games on Wikidata have 10 or more
  sitelinks, 12% of arcade games, 9% of ZX Spectrum games. Japan-only releases
  have a median of 1 sitelink against 6 for Western ones.
- **Tiers:** do catalogue + credits for everything first (about 10 to 15
  minutes), then articles in tier order: headliners (top 15% per system, or on
  a handheld, or opened recently), then every other game with an English
  article. Games without an article get credits only; unmatched games get
  pictures only.
- **On demand always wins, and today it can't.** A pin waits behind a running
  sync in the same job lane (`jobs.py:51-91`), and `Polite.get` holds the gate
  lock through its sleeps and back-offs (`client.py:169-206`). Opening a game
  page fetches nothing (`app.py:388`). These three need changing first.
- **Pace:** Wikimedia now publishes 200 requests a minute for an
  unauthenticated client with a compliant User-Agent; the Robot policy asks
  for one Action API request at a time and under 5 a second. Liner Notes'
  default of one request a second plus latency is about 40 to 60 a minute.
  Keep it; add priority, a slower pace while the user is active, and a daily
  ceiling. **A first history sync of Nate's library is about 5,700 requests,
  roughly 2 to 2.5 hours (estimate).**
- **Pictures:** GitHub publishes no number for raw.githubusercontent.com, only
  that unauthenticated limits were tightened in May 2025. The tree API is 60
  calls an hour (observed). Suggest 1 picture every 2 s in the background, at
  most 2 at once on demand (today 4), a stop on 429, and a negative cache.
  `thumbnails.libretro.com` returned an empty index and 404s on 2026-12-12.
- **Storage:** libretro box art is large (median 256 to 564 KB per cover by
  system; 512x512 RGB). Snaps and titles are tiny (3 to 12 KB). All snaps and
  titles for the whole library: about 250 MB (estimate). Box art for every
  Discover game with a cover: about 2.6 GB (estimate). Fetch box art on view.
- **Freshness:** keep everything; revalidate for free. Wikipedia: keep the
  batched 50-title revision check. libretro: the monthly tree listing already
  carries each file's blob SHA, so a changed picture can be spotted with no
  extra request. Both hosts answer `If-None-Match` with 304 (tested).
- **A bug found on the way:** 551 of 9,537 PlayStation box art entries are git
  symlinks; raw.githubusercontent.com returns the link text (27 bytes,
  `Final Fantasy VII (USA).png`), which `boxart.image` silently rejects.

## 1. Fame signals

### What the repo already stores (zero requests)

| Signal | Where | Coverage in the snapshot | Notes |
|---|---|---|---|
| Wikidata sitelink count | `catalog.links` (`store.py:62`), from `wikibase:sitelinks` in the catalogue query (`wikidata.py:90`, parsed at `:123,130`) | every catalogue item, once the catalogue is re-read | Only 6 of 32 systems had been re-read since the column was added; the migration forces a re-read at the next sync (`store.py:220-225`) |
| English article exists | `catalog.enwiki` (`wikidata.py:87`), `items.enwiki` | 5,272 of 6,438 matched items (82%) | |
| Article length | `articles.words` (`store.py:119`, computed `wikipedia.py:206,226`) | only after the article is fetched | Median 565 words, p10 174, p90 2,108 |
| Series / franchise | `items.facts` P179 / P8345 (`wikidata.py:39-40`) | P179 on 1,601 of 6,438 items (25%) | After credits are fetched |
| Awards | `items.facts` P166 (`wikidata.py:50`) | 40 of 6,438 (0.6%) | Useless as a rank |
| Release year | `games.year` (`store.py:28`), `catalog.year` | 15,295 of 18,290 games | Not a fame signal |
| On a handheld | `device_files.game_key` (`store.py:149-158`) | 0 in the snapshot (no device scanned) | Strongest personal signal when present |
| Already has art | `games.cover`, `games.screenshots` (`store.py:33-34`) | cover 17,221 (94%), screenshots 12,535 (69%) | Tells the image queue what to skip |
| Not interested | `not_interested` (`store.py:81-84`) | | Push to the back for Discover art |
| Clone collapse | `matches.qid` | 2,456 arcade sets map to 1,079 items | Queue by item, not by file |

Measured on the six systems whose catalogues carry sitelinks (psx, snes, nes,
megadrive, gb, pcengine; 2,124 matched items):

| Sitelinks | Matched items | Median article words |
|---|---|---|
| 1 to 2 | 210 | 331 |
| 3 to 5 | 616 | 395 |
| 6 to 10 | 632 | 698 |
| 11 to 20 | 355 | 1,374 |
| 21+ | 123 | 3,324 |

Matched items with 10+ sitelinks: 571 of 2,124 (27%). Top of the list: Super
Mario Bros. (79), Grand Theft Auto (55), Final Fantasy VII (49), Metal Gear
Solid (49), The Legend of Zelda (46). Spearman rank correlation between
sitelinks and article words: **0.61** (n = 1,936). So sitelinks predict which
games have the most history to show, which is what Liner Notes is for.

### Wikidata properties (one SPARQL query, 7.5 s, 2026-12-12)

| Platform | Games | enwiki | jawiki | Review score (P444) | Award (P166) | Series (P179) | 10+ sitelinks |
|---|---|---|---|---|---|---|---|
| NES (Q172742) | 1,228 | 1,006 (82%) | 590 | 211 (17%) | 5 | 278 (23%) | 303 (25%) |
| Arcade (Q192851) | 2,016 | 1,504 (75%) | 1,022 | 232 (12%) | 5 | 511 (25%) | 245 (12%) |
| ZX Spectrum (Q23882) | 1,737 | 1,109 (64%) | 168 | 461 (27%) | 11 | 185 (11%) | 150 (9%) |

- **Review scores (P444)** are sparse and uneven (ZX scores come from period
  magazines, NES from later aggregators) and are not comparable across
  reviewers. Not worth a request.
- **Awards (P166)**: under 1%. Useless.
- **Series (P179)**: a quarter of games. Good only as a small boost ("a game
  in a series whose other entries are headliners").
- **Sitelinks** are the best general signal: total coverage, already paid for.

### Wikipedia pageviews

Two ways to get them:

1. **Analytics (AQS) per-article endpoint**:
   `https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/{project}/{access}/{agent}/{article}/{granularity}/{start}/{end}`,
   `access` in all-access/desktop/mobile-app/mobile-web, `agent` in
   all-agents/user/spider/automated, `granularity` daily or monthly,
   timestamps `YYYYMMDDHH`, data from 2015-07-01 (API spec; docs). **One
   article per request**, so 5,272 requests: as many as fetching the articles
   themselves. The access policy says only "wait for each request to finish
   before sending another" and points bulk users at dumps.wikimedia.org.
   Not acceptable as a bulk ranking step for one install.
2. **Action API `prop=pageviews`** (Extension:PageViewInfo): daily views for
   the last 1 to 60 days (`pvipdays`), and it takes `titles=a|b|c`. A test
   with 12 titles returned all 12 in one response with no continuation.
   The extension's default is to make at most 5 AQS calls per API request
   (`PageViewInfoWikimediaRequestLimit`, extension.json), so Wikimedia's
   production setting is evidently higher, but the client must still follow
   `pvipcontinue`. At 50 titles a call: **about 106 requests** for the
   snapshot's articles. Response is `cache-control: private, max-age=0`.

Bias: pageviews measure today's attention, not history. Super Mario Bros. had
41,652 views in 30 days, Jet Set Willy 1,549, River Raid 1,711. Remakes, films
and anniversaries spike them. Redirects matter too: "Donkey Kong (video game)"
showed 355 views, against 15,000+ for its neighbours, because redirects were
not followed; always send the sitelink title (`items.enwiki`) and
`redirects=1`. Verdict: optional tiebreaker within a tier, refreshed monthly,
never the main key.

### Bias, and how to correct it

- **Japan-only games.** Covers flagged Japan-only by `boxart.assign`
  (`boxart.py:155-158`): median 1 sitelink (103 of 1,641 with 10+), against 6
  for Western releases (1,083 of 4,119). Many have a jawiki article but no
  enwiki one, and Liner Notes only reads enwiki. They will sit in the lower
  tiers whatever the ranking; that matches what Liner Notes can show for them.
- **Home computers.** ZX Spectrum: 8,508 games in the library, 1,414 matched
  items, and only 9% of its Wikidata games have 10+ sitelinks. A global
  ranking would leave the Spectrum for last even though it is half the
  library. Use **percentile within system**, then interleave systems.
- **Arcade.** Clones and bootlegs collapse onto one item (2,456 sets, 1,079
  items). Queue by item; one article serves every set.
- **Homebrew, hacks, unreleased.** `catalog.kind` (`store.py:63`) already
  marks them; they are rare (44 of 28,445 catalogue rows) and get the bottom
  tier for Discover art.

## 2. A tiering scheme

### Phase A: everything cheap, for everyone (about 400 requests, 10 to 15 min)

1. Catalogue, one SPARQL query per system (32 in the snapshot),
   `history.refresh_catalog` (`history.py:69-95`). Order systems by how many
   games the user owns.
2. Match, local (`history.py:106-140`).
3. Credits for every matched item, 50 per call: 129 `wbgetentities` calls for
   6,438 items plus label batches (`history.refresh_facts`,
   `history.py:158-192`; `wikidata.describe`, `wikidata.py:227-253`). Label
   batches are not counted anywhere today; estimate 130 to 270.

After phase A every matched game has credits, dates, sitelinks and its enwiki
title, and the ranking below can be computed in SQL.

### Phase B: articles in tier order (one request each)

| Tier | Who | Snapshot estimate |
|---|---|---|
| 0 | The page the user has open, a pin, a search | as it happens |
| 1 | Headliners: top 15% by sitelinks **within their system**, or on a handheld, or opened in the last 30 days, or added in the last 7 days | about 950 items (estimate) |
| 2 | Every other matched item with an English article, in score order | about 4,300 |
| 3 | Matched, no English article | credits only (done in phase A) |
| 4 | Not matched (9,828 games in the snapshot) | no history; pictures by file name |

A score that needs no new requests:

```sql
-- one row per matched item; pct = percentile of sitelinks within the system
WITH m AS (
  SELECT m.qid, g.system, MAX(c.links) AS links, MAX(c.enwiki) AS enwiki,
         MAX(g.added_at) AS added,
         MAX(EXISTS(SELECT 1 FROM device_files d WHERE d.game_key = g.key)) AS on_device
  FROM matches m JOIN games g ON g.key = m.key
  JOIN catalog c ON c.system = g.system AND c.qid = m.qid
  WHERE m.qid IS NOT NULL GROUP BY m.qid)
SELECT qid, enwiki,
       PERCENT_RANK() OVER (PARTITION BY system ORDER BY links) AS pct,
       on_device, added
FROM m;
```

(SQLite has had window functions since 3.25, so this is stdlib-safe.) Order
tier 2 by `pct` descending, then round-robin across systems so each system's
best games arrive early, then by pageviews if fetched. `wanted_titles`
(`history.py:197-200`) returns titles in no particular order today; it is the
one place to change.

### Phase C: pictures (another host, its own budget)

Pictures come from GitHub, not Wikimedia, so they can run alongside phase B
under their own gate without adding to Wikimedia's load. Order:

1. On view, always (Discover cards, game page). `loading="lazy"` already
   limits this to what scrolls into view (`app.js:133`).
2. Snaps and titles for owned games that lack `games.screenshots`, tier order.
   Tiny files, worth having.
3. Box art for owned games that lack `games.cover` (1,069 in the snapshot).
4. Box art for Discover games: on view only.

Never fetch a picture the scraper already put in the library: the existing
"fill what is missing, never overwrite" rule from the companion note.

### On demand always wins

What happens today:

- `Service.game` (`app.py:388`) reads what is stored and fetches nothing;
  `_history_state` (`app.py:522-531`) only reports.
- `Service.pin` (`app.py:667-679`) submits `pin:<key>` to the `wiki` lane.
  `Runner` runs one job per lane in order (`jobs.py:51-91`), so a pin made
  during a two-hour sync waits for the sync.
- `Polite.get` takes `gate.lock` and keeps it through `_wait_turn`, every
  retry and every back-off sleep of up to 300 s (`client.py:169-206`). A
  search (`wikidata.search`, `wikidata.py:256-261`) waits behind any of that.

What to change:

- **`client.Gate`**: replace the plain RLock with a small scheduler: a
  condition variable and a count of waiting interactive callers. A
  background request yields its turn when one is waiting. Sleep outside the
  lock; hold it only to claim the next slot.
- **`Polite.get` / `Polite.json`**: add `interactive: bool`. Interactive calls
  omit `maxlag` (Manual:Maxlag allows that when a user is waiting), take the
  next slot, and are not blocked by the background budget (still blocked by a
  closed gate).
- **`jobs.Runner`**: add a `wiki-now` lane for page-open and pin jobs (or a
  priority queue in `_work`). Both lanes share the one `Polite`, so Wikimedia
  still sees a single stream.
- **`Service.game`**: when the game is matched and its credits or article are
  missing or stale, submit `refresh_game` (`history.py:283-291`) on
  `wiki-now`, keyed by the game (`Job.key` exists for this, `jobs.py:22`) so
  the page can refresh itself.

## 3. Pacing

### What Wikimedia documents

| Rule | Source |
|---|---|
| 200 requests a minute for an unauthenticated bot with a compliant User-Agent; 10 a minute for a client identified only by IP; 2,000 for established editors; "new in 2026", subject to change; applies to Action and REST APIs; 429 with Retry-After when exceeded, otherwise wait at least 5 s or back off | Wikimedia APIs/Rate limits |
| Action API, unauthenticated: concurrency 1, under 5 requests a second; if a request takes over 1 s, wait 5 s; use batch requests | Robot policy |
| REST API, unauthenticated: concurrency 3, under 5 requests a second | Robot policy |
| Always `Accept-Encoding: gzip`; honour Retry-After | Robot policy |
| "There is no hard speed limit on read requests"; make requests in series; use `|` to batch titles; use `maxlag` for non-interactive work; cache what you can | API:Etiquette |
| `maxlag=5` for non-interactive tasks; interactive tasks may omit it; the error comes as HTTP 200 with `code: maxlag`; wait at least 5 s | Manual:Maxlag parameter |
| `wbgetentities` `ids`: at most 50 (500 for clients with higher limits) | wbgetentities API help |
| Query service: 60 s deadline; 60 s of processing per minute per User-Agent + IP; 5 parallel queries per IP; 30 errors a minute; 429 with Retry-After | WDQS User Manual |
| User-Agent `<client>/<version> (<contact>) <library>/<version>`; missing or generic agents get 403 | User-Agent policy |

The existing client already does nearly all of this: contact-bearing
User-Agent (`client.py:84-106`), one request at a time with a 1 s default
interval and a 0.5 s floor (`client.py:39,117,169`), gzip, the 5 s pause after
a slow Action API call (`client.py:166,181`), Retry-After and exponential
back-off (`client.py:197-206`), maxlag handling (`client.py:224-234`), and a
closed gate after a 403 or repeated failures (`client.py:190-193,207-211`).

Two gaps:

- **Slow SPARQL.** The 5 s pause only applies to `/w/api.php`
  (`client.py:166`). A catalogue query for a large platform can take 10 to 30 s
  (mine took 7.5 s), and the next one starts 1 s later. Two 30 s queries in a
  minute use the whole 60 s/min processing budget. After a query-service
  request, hold for `max(5 s, time it took)`.
- **Pace is latency + interval**, because `_hold` runs after the response
  (`client.py:181`). That is fine (it self-slows when Wikimedia is slow), but
  estimates must count it.

### Proposed Wikimedia budget

| Mode | Pace | Per minute |
|---|---|---|
| Interactive (page open, pin, search) | next free slot, 0.5 s floor, no maxlag | bursts of a few |
| Background, user active (any UI request in the last 2 minutes) | 1 request every 3 s | about 20 |
| Background, idle | the setting (default 1 s) + latency | about 40 to 60 |
| Hard ceiling | never above 2 a second (existing floor) | 120 |

Plus:

- **Daily ceiling** for background work: 10,000 Wikimedia requests (a first
  sync of Nate's library fits in one day; a runaway loop cannot do more).
- **After a 429 or 503**: honour Retry-After (as today), then run background
  work at half pace for an hour.
- **Batching stays the rule**: credits 50 per call, revision checks 50 per
  call, pageviews 50 per call.

"Active" can be a timestamp the HTTP handler sets on each `/api/` request
(`server.py:158` already sorts those out). `_tick` reads it.

### How long a first sync takes (estimates)

Request counts for the snapshot library (18,290 games, 6,438 matched items,
5,272 articles):

| Step | Requests | Kind |
|---|---|---|
| Catalogues | 32 | SPARQL, several seconds each |
| Credits | 129 | Action API (Wikidata) |
| Names of credited people and companies | 130 to 270 (estimate) | Action API |
| Articles | 5,272 | REST |
| Pageviews (optional) | about 106 | Action API |
| **Total** | **about 5,700** | |

At the default 1 s interval plus 0.3 to 0.6 s latency, about 1.3 to 1.6 s a
request: **2.1 to 2.5 hours** idle (estimate), or about 5 hours if the user is
active the whole time. Tier 1 (about 950 articles) arrives in the first 20 to
25 minutes after phase A. For a 15,000-game library with the same mix, scale
by about 0.8: **1.7 to 2 hours**. The README's "an hour or two" (`README.md:120`)
holds for a few thousand games, not for this library.

Steady state per month: 106 revision checks, the few percent of articles that
changed, 32 catalogues, and a third of the credits (90-day refresh): **about
300 to 500 requests a month** (estimate).

### Pictures: GitHub

- `raw.githubusercontent.com`: GitHub's 2025-05-08 changelog says it
  tightened unauthenticated limits for "downloading files from
  raw.githubusercontent.com" and gives no number. Community reports describe
  IP-based 429s. Plan for 429 and back off.
- `api.github.com` (the tree listing in `boxart.names`, `boxart.py:134-136`):
  `x-ratelimit-limit: 60` per hour, unauthenticated (observed). `REPOS` has 44
  systems, a few with two repositories, so a forced refresh of all of them
  uses about 48 calls. Adding `Named_Snaps` and `Named_Titles` triples that
  to about 144: more than one hour's allowance. Spread tree reads over the
  month (one system an hour) and send `If-None-Match` with the stored ETag.
  GitHub's REST best practices say a 304 "does not count against your primary
  rate limit"; serial requests; wait for `retry-after` or
  `x-ratelimit-reset`, otherwise a minute, then back off exponentially.
- `thumbnails.libretro.com`: RetroArch still points at it
  (`file_path_special.h`), and the libretro-thumbnails README says it syncs
  from GitHub every two days behind Cloudflare. On 2026-12-12 its root index
  was empty and sample paths returned 404. Not usable now; it is also a small
  project's own server.

Proposed picture budget, with its own gate (separate from Wikimedia's):

| Mode | Pace |
|---|---|
| On view | at most 2 at once (today `_slots = BoundedSemaphore(4)`, `boxart.py:193`) |
| Background, idle | 1 every 2 s, at most 1,000 an hour, 5,000 a day |
| Background, user active | paused: the on-view fetches use the slot |
| 429 / 403 | stop for `max(Retry-After, x-ratelimit-reset, 60 s)`, doubling to 1 h |

Time to fill picture gaps in the snapshot library: 1,069 missing covers plus
snap and title for 5,755 games without screenshots, about 12,600 requests if
libretro had every one (it won't, especially for Amiga and Spectrum): **about
7 hours of idle time at 1 every 2 s, or 3 days under the 5,000-a-day ceiling
(estimate)**. Snaps and titles for every owned game: about 36,600 requests,
about 20 hours idle (estimate).

What `boxart.image` (`boxart.py:196-218`) does today on failure: the
exception reaches `Service.boxart_image`, which logs and returns None
(`app.py:1214-1221`). Nothing remembers it, so every view of a grid asks
again. Add a negative cache like `wiki_failures` (`history.py:46-60`, a day,
a week, a month).

## 4. Caching and freshness

### Conditional requests (tested 2026-12-12)

| Host | Validators | 304? | Cache-Control |
|---|---|---|---|
| `en.wikipedia.org/w/rest.php/v1/page/{t}/html` | `etag: W/"<revid>/<uuid>/view"`, `last-modified`, `content-revision-id` | yes, for both `If-None-Match` and `If-Modified-Since` | `max-age=5` |
| `en.wikipedia.org/w/api.php` (`prop=pageviews`) | none | n/a | `private, must-revalidate, max-age=0` |
| `raw.githubusercontent.com` | `etag` (SHA-256 of the content) | yes, `If-None-Match` | `max-age=300`, served by Fastly |
| `api.github.com` tree | weak `etag` | (per GitHub docs) | `public, max-age=60` |

For articles, keep the batched check: `wikipedia.revisions` asks for 50 titles
a call (`wikipedia.py:248-268`), 106 requests for the library, against 5,272
conditional GETs. Use a conditional GET only when one page is opened and its
check is older than 30 days (store the ETag in `articles`).

For pictures, the tree listing already returns each file's git blob `sha`,
`mode` and `size`. Store the `sha` in `boxart` and use it in the cache file
name instead of `crc32(name)` (`boxart.version`, `boxart.py:187-188`): a
changed picture gets a new name at the next monthly listing with no extra
request, and the browser's immutable cache (`server.py:273-275`) stays right.

### How long to keep things

| Data | Keep | Re-check | Today |
|---|---|---|---|
| Catalogue | until replaced | 30 days | 30 days (`history.py:30`) |
| Credits, names | until replaced | 90 days | 90 days (`history.py:31`) |
| Articles | forever | tier 1: 30 days; tier 2: 90; others: 180 | 30 days for all (`history.py:32`) |
| Pageviews (if used) | one 60-day sum per article | monthly | not stored |
| Pictures | forever | by blob SHA at each monthly tree listing | never |
| Failures | | 1 day, 7 days, 30 days | articles and catalogues only |

Tiered article checks cut the monthly revision checks by about half (estimate)
at no cost to what the user sees: an open page can check its own article.

### Storage (from GitHub tree sizes, 2026-12-12)

| Repository / folder | Files | Median | p90 | Total |
|---|---|---|---|---|
| NES `Named_Boxarts` | 13,422 | 533 KB | 716 KB | 6.6 GB |
| NES `Named_Snaps` | 16,189 | 5 KB | 11 KB | 122 MB |
| NES `Named_Titles` | 16,183 | 4 KB | 8 KB | 98 MB |
| SNES `Named_Boxarts` | 3,117 | 256 KB | 624 KB | 901 MB |
| Mega Drive `Named_Boxarts` | 2,349 | 534 KB | 709 KB | 1.2 GB |
| PlayStation `Named_Boxarts` | 8,986 | 442 KB | 548 KB | 3.7 GB |
| MAME `Named_Boxarts` | 1,064 | 564 KB | 710 KB | 538 MB |
| MAME `Named_Snaps` | 1,843 | 12 KB | 78 KB | 65 MB |
| MAME `Named_Titles` | 1,681 | 7 KB | 40 KB | 31 MB |
| ZX Spectrum `Named_Boxarts` | 3,009 | 100 KB | 131 KB | 333 MB |
| ZX Spectrum `Named_Snaps` | 19,507 | 3 KB | 15 KB | 90 MB |

Single HEAD checks agreed: Mega Man 2 (USA) box 580 KB, snap 2.9 KB, title
1.8 KB; Super Metroid box 314 KB, snap 20 KB. The 85 covers already in the
snapshot's `data/boxart` take 34 MB (median 410 KB, all 512x512 RGB).

Estimates for Nate's library:

- Snaps and titles for every owned game: 18,290 x about 14 KB = **about
  250 MB**.
- Box art only where the scraper left none (1,069 games): **about 500 MB**.
- Box art for every Discover game with an assigned cover (5,760 in the
  snapshot): **about 2.6 GB**, which is why it should stay on view only.
- Article text: 48 MB in SQLite for 5,272 articles (9.2 KB each); credits
  about 400 bytes per item.

The covers are sent to the browser at full size. A stdlib-only app cannot
resize PNGs without writing a decoder (zlib is there, the PNG filters are
not); that would cut Discover's page weight by about 10x and is worth a look
separately.

## Bug: symlinked pictures

`boxart.names` (`boxart.py:134-136`) keeps every tree entry of type `blob`,
which includes git symlinks (`mode: 120000`). Counts: PlayStation box art 551
of 9,537, NES snaps and titles 1,581 each, SNES box art 599, Mega Drive 308.
Fetching one from raw.githubusercontent.com returns the link target as text:
`Final Fantasy VII (USA) (Disc 1).png` is 27 bytes reading
`Final Fantasy VII (USA).png`. `boxart.image` rejects anything that isn't a
PNG and returns None without remembering (`boxart.py:212-213`), so the cover
is missing and is asked for again on every view. `rank` prefers the name with
fewer tags (`boxart.py:114-116`), so many games pick the real file anyway, but
a game whose only match is a symlink never gets a cover. Fix: keep `mode` and
`sha` from the tree, and either skip symlinks or resolve the target from the
same listing.

## Functions to change

| Function | Change |
|---|---|
| `client.Gate`, `Polite.get` (`client.py:66-81,156-212`) | priority slots; sleep outside the lock; `interactive` flag; background budget (active/idle pace, daily ceiling, half pace for an hour after 429/503); hold `max(5 s, took)` after SPARQL |
| `Polite.json` (`client.py:214-238`) | pass `interactive` through; interactive calls drop `maxlag` |
| `jobs.Runner.submit/_work` (`jobs.py:51-91`) | a `wiki-now` lane, or priority within a lane |
| `history.wanted_titles` (`history.py:197-200`) | return titles ranked by tier and per-system percentile, round-robin across systems |
| `history.refresh_articles` (`history.py:211-253`) | fetch in that order; tiered re-check ages; stop at the budget, resume next tick |
| `history.sync` (`history.py:258-280`) | phase A for all systems first, then phase B |
| `history.refresh_game` (`history.py:283-291`) | used on page open, interactive |
| `wikipedia.revisions` (`wikipedia.py:248-268`) | optionally add `prop=pageviews` to the same batched call (one request serves both) |
| `Service.game` (`app.py:388`) | submit `refresh_game` on `wiki-now` when something is missing or stale |
| `Service.pin` (`app.py:667-679`) | `wiki-now` lane |
| `Service._tick` (`app.py:1340-1361`) | a trickle job that runs background work in slices under the budget, using the active/idle timestamp |
| `Service.boxart_image` (`app.py:1214-1221`) | negative cache; picture gate |
| `boxart.names`, `refresh`, `image` (`boxart.py:134-218`) | keep `sha` and `mode`; skip or resolve symlinks; ETag on tree reads; 2 slots; 429 handling; snaps and titles folders |
| `store.SCHEMA` (`store.py:17-202`) | `boxart.sha`; a table for other pictures per game and kind (`sha`, `fetched_at`, `status`); `articles.etag`; optional `articles.views60` |

## Sources

Wikimedia:

- API:Etiquette: https://www.mediawiki.org/wiki/API:Etiquette
- Wikimedia APIs/Rate limits: https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits
- Robot policy: https://wikitech.wikimedia.org/wiki/Robot_policy
- User-Agent policy: https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy
- Manual:Maxlag parameter: https://www.mediawiki.org/wiki/Manual:Maxlag_parameter
- wbgetentities help: https://www.wikidata.org/w/api.php?action=help&modules=wbgetentities
- WDQS User Manual, query limits: https://www.mediawiki.org/wiki/Wikidata_Query_Service/User_Manual
- Pageviews reference: https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/reference/page-views.html
  and its spec, https://wikimedia.org/api/rest_v1/metrics/pageviews/api-spec.json
- Analytics API access policy: https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/documentation/access-policy.html
- Extension:PageViewInfo: https://www.mediawiki.org/wiki/Extension:PageViewInfo and
  https://github.com/wikimedia/mediawiki-extensions-PageViewInfo/blob/master/extension.json

GitHub and libretro:

- GitHub changelog, 2025-05-08, "Updated rate limits for unauthenticated requests":
  https://github.blog/changelog/2025-05-08-updated-rate-limits-for-unauthenticated-requests/
- GitHub REST API best practices: https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api
- libretro-thumbnails README: https://github.com/libretro-thumbnails/libretro-thumbnails
- RetroArch thumbnail server URL: https://github.com/libretro/RetroArch/blob/master/file_path_special.h

Requests made for this note (2026-12-12, User-Agent
`LinerNotesResearch/0.1 (...; https://github.com/NathanielInman/liner-notes) curl/8`):
2 `prop=pageviews` calls (5 and 12 titles); 3 REST article GETs (plain,
`If-None-Match`, `If-Modified-Since`) for Jet Set Willy; 1 SPARQL coverage
query; 11 GitHub tree calls (PlayStation, NES x3, SNES, Mega Drive, MAME x3,
ZX Spectrum x2); about 15 raw.githubusercontent.com HEAD/GET calls; 4
requests to thumbnails.libretro.com; 2 raw README/source reads.

Repository: `linernotes/wiki/client.py`, `wiki/wikidata.py`,
`wiki/wikipedia.py`, `history.py`, `jobs.py`, `store.py`, `app.py`,
`boxart.py`, `web/server.py`, `web/static/app.js`, `README.md`, and the dev
database snapshot named at the top.
