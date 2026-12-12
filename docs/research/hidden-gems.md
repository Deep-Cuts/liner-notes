# Hidden gems: finding cult classics cheaply

Researched 2026-12-12. Question: Discover will get a "Hidden gems" band lower
on the page that shows one random cult classic, picked from every catalogue
game (owned or not), with "Another" to draw again and a line saying why it
counts. How should Liner Notes build that candidate set, cheaply and politely,
and where does the "why" sentence come from?

Read against the working tree at `c12f2d8`. The dev database
`/tmp/ln-dev/data/liner-notes.sqlite` did **not exist** on this machine that
day, and no other copy with catalogue rows was found, so every number below
comes from live requests, not from Nate's library. Network checks were 16
single requests (listed in [Sources](#sources)), one at a time, at least 2.5 s
apart, with `maxlag=5`. The 16th, a SPARQL catalogue query, got a **429** from
the Wikidata Query Service, so the run stopped there as planned: the Wikidata
property check (question 4), the sitelink numbers for the canon cut (question
5) and the page-length test (question 6) are reasoned from the code and from
[fetch-priority-and-pacing.md](fetch-priority-and-pacing.md), not measured.
Nothing here changes code.

## In short

- **Signal: one CirrusSearch query on en.wikipedia.** Six phrases
  ORed together with `hastemplate:"Infobox video game"` find every video game
  article that speaks of a cult following. The three asked-about phrases give
  **330 articles** (174 "cult following", 171 "cult classic", 16 "cult
  status"); adding "cult hit", "cult favorite", "cult favourite" brings it to
  **about 362**; nine phrases give 373. That is 1.3% of the 28,621 articles
  with the infobox.
- **Cost: one request a month.** `srlimit` is 500 for anonymous clients
  (5,000 for bots), so the whole set fits in one response (124 KB with
  snippets). Paging would only start past 500 hits, and the 10,000 offset cap
  is irrelevant at this size. One global query beats a search per system:
  per-system searches found nothing the global one missed (SNES 21 hits, ZX
  Spectrum 8, all already in the global set).
- **Precision: about 81% raw, close to 100% after matching to the
  catalogue.** Of 32 hits judged by hand, 26 say the game itself has a cult
  following. The 6 misses are sequels or franchise pages quoting another
  work's cult status, and a review's prediction. All 6 are modern games or
  franchise pages outside Liner Notes' systems; the 18 sample hits on
  supported systems were all real.
- **Mapping: exact title match on `catalog.enwiki`.** Search returns
  canonical titles with spaces (0 of 373 matched via a redirect), and
  `wikidata.article_title` already turns sitelinks into the same form.
  About 56% of hits sit on a system Liner Notes knows (18 of the 32 sampled),
  so roughly **200 candidates before the canon cut** for a library spanning
  most systems (estimate).
- **Canon: reuse `ranks.rank = 5`.** Tier V in `ranking.py` is already "top
  5% by sitelinks on its system, with at least 8 sitelinks". Drop a gem when
  its item is tier V on any system. A fixed sitelink threshold would cut
  nothing on the ZX Spectrum and too little on the PS2. Expected cuts on SNES:
  EarthBound and Donkey Kong Country. Expected survivors: Hagane, Wild Guns,
  Metal Warriors, Sutte Hakkun, Metal Slader Glory (not measured, see below).
- **Why sentence: from the article, at warm-ahead time.** The section needs
  the article anyway (for its 2 lines of story), so pulling the sentence that
  matches `ranking.CULT_RE` from the stored lead and sections costs nothing
  extra. The search snippet is a stored fallback: only 39% of snippets hold
  the whole sentence, and 23% match only inside a citation title, which the
  stored article drops. At read time it is one SQL row, zero requests.
- **Wikidata: no cult flag** that Liner Notes could use (not checked live
  because of the 429; the existing ranking note found even awards on under 1%
  of items).
- **Fallback score: not needed.** The band draws from one global pool, so a
  system with few hits doesn't leave it empty. Page length is free for owned
  games already (`wikipedia.revisions` sends `prop=info`), but for the whole
  catalogue it would be hundreds of requests a month for a weak signal.
- **Lane: background.** The monthly search, and one article request per
  warmed candidate, go through the background lane under the daily ceiling.
  "Another" never waits on the network.

## 1. CirrusSearch on en.wikipedia

### Counts (2026-12-12, `list=search`, `srnamespace=0`)

| Query (each with `hastemplate:"Infobox video game"`) | Total hits |
|---|---|
| `"cult following"` | 174 |
| `"cult classic"` | 171 |
| `"cult status"` | 16 |
| the three, ORed in one query | **330** |
| `"cult hit" OR "cult favorite" OR "cult favourite" OR "cult game" OR "cult video game" OR "cult audience"` | 58 (43 new) |
| all nine, ORed | **373** |
| `hastemplate:"Infobox video game"` alone | 28,621 |
| `"cult following"` with no template filter (all of enwiki) | 4,682 |

- The OR query equals the union exactly (330 = 330, no title in one and not
  the other), so `hastemplate:` applies to every phrase, not only the last.
  Overlaps are small: 27 articles say both "following" and "classic".
- Of the 43 titles the six extra phrases add, 32 come from "cult hit"
  and "cult favo(u)rite" (counted from highlighted snippets), so the six
  phrases that `ranking.CULT_RE` (`ranking.py:78`) already knows give about
  362. "cult game", "cult video game" and "cult audience" add 11, and they
  are the noisiest: two predictions ("destined to become a cult game") and a
  sequel naming its predecessor. Keep the search aligned with `CULT_RE`.
- Hit articles are long: median 2,539 words (p10 656, p90 7,087), against a
  median of 565 for the library's articles in the earlier note. 23 are under
  500 words.

### Paging cost

- `action=paraminfo` for `query+search`: `limit` max **500**, `highmax`
  5,000 (bots and other `apihighlimits` users); `srprop` and `srinfo` take
  50 values (500 high). So an anonymous client gets 500 hits a request.
- `sroffset` has no declared max, but CirrusSearch stops at offset + limit =
  10,000: `sroffset=9995&srlimit=10` returned 5 results.
- At 373 hits: **1 request**. The client should still follow `continue`
  (`sroffset`) when `totalhits` exceeds what came back. The set would need to
  grow past 10,000 before the cap mattered.

### `insource:` versus a plain phrase

- `insource:"cult following"` gives 190, a strict superset of the 174 for the
  phrase (no title in the phrase set is missing from it). The extra 16 match
  in wikitext the text index doesn't treat as prose, such as citation
  templates; and 9 of them (Wild Guns, P.N.03, Pepsiman...) are in the OR set
  anyway through the other two phrases. `insource:` adds noise, not precision, and
  `insource:/regex/` is expensive for Wikimedia. Use the plain phrase.
- The plain text index still includes reference titles: 86 of 373 snippets
  (23%) are citations ("Pathologic takes to Kickstarter for remake of cult
  classic", VG247). Search can't exclude them; the article-side extraction
  below does.
- **Negations:** 1 of 373. "Play with the Teletubbies": "not likely to
  develop cult status among students unlike the television series". A
  regex looking for "not" before the phrase also flagged WWF No Mercy, which
  is a title, not a negation.
- **Films with a game infobox:** `hastemplate:"Infobox film"` together with
  the game infobox and the phrases: **0** hits. Franchise pages do appear
  ("V (franchise)", quoting the TV series), but they never match a
  catalogue game's `enwiki`, so the mapping drops them.

### Precision, by hand (32 random hits from the 330)

Judged from snippets: does the sentence say *this game* has a cult following?

| Verdict | Count | Examples |
|---|---|---|
| Yes, in prose | 22 | The Lost Golem ("it has become a cult classic among Dreamcast owners"), Metal Warriors, Hagane, Tomba!, Gotcha Force, XIII, Beneath a Steel Sky, Yume Nikki, EZ2DJ |
| Yes, but only in a citation title | 4 | Baroque, Pathologic, Rent a Hero, The World Ends with You |
| No: another work's cult following | 4 | Windjammers 2 and Kirby Air Riders (their predecessors), Deadly Premonition 2, DX-Ball 2 |
| No: a prediction | 1 | Avowed ("the next great cult classic") |
| No: a non-game work | 1 | V (franchise) |

**26 of 32 (81%).** The two per-system lists agree: SNES 17 or 18 of 21
(misses: Speed Racer quoting the anime, Equinox quoting its predecessor
Solstice, Donkey Kong Country's composer; Top Gear's is its soundtrack), ZX
Spectrum 6 of 8 (miss: Deactivators, a prediction; Space Crusade unclear).

Two things raise precision without more requests:

1. **The catalogue.** Of the 32 sampled hits, 18 are games on systems Liner
   Notes has (`systems.py`: up to PS2, PSP, GameCube, DOS, Mac). None of those
   18 was a miss. Every miss was a modern sequel, a Windows or DS game, or a
   franchise page.
2. **The sentence filter** (when the article is read): skip a sentence when
   the phrase is in a citation, follows "not", "never", "could", "may",
   "might", "destined to", "hoping", or sits right before another title
   ("the 1996 cult-classic DX-Ball", "cult hit Kowloon's Gate"), or the
   sentence says "sequel to", "follow-up to" or "predecessor". A hit whose
   article has no surviving sentence falls back to the snippet, and to no
   "why" line at all if the snippet is a citation from another work.

## 2. The sentence that explains why

### From the search snippet (`srprop=snippet`)

- It comes in the same monthly request: free.
- Each snippet is a fragment of up to 168 characters (median 155) with the
  matched words in `<span class="searchmatch">`. It is cut mid-sentence on
  both sides: "obscure and relatively hard to find. Despite poor sales, it has
  become a cult classic among Dreamcast owners. GiantBomb Interview with..."
- **146 of 373 (39%)** hold the whole sentence around the match (a sentence
  start before it and a full stop after it, both inside the snippet). 86
  (23%) are citation text. So the snippet alone gives a clean sentence for
  only about a third of games.

### From the article Liner Notes already stores

- `history` stores each article reduced to prose: `articles.lead` and
  `articles.sections` (JSON list of `{title, level, html}`), `store.py:151-159`.
  `wikipedia.reduce` drops reference sections (`SKIP_SECTIONS`,
  `wikipedia.py:27`), `<sup>` markers and quote boxes (`SKIP_TAGS`,
  `SKIP_CLASSES`). So citation-only hits find no sentence there, which is the
  right answer: a headline is weaker evidence than prose.
- The existing `cult` stamp (`ranking.py:374`) searches only the **lead**.
  Cult mentions usually sit in Reception or Legacy sections, so the gems
  extraction should search lead and sections.
- Articles are fetched only for **owned** games (`history.reading_order`,
  `history.py:221`, starts from `matches`). For a gem you don't own, the
  article is new work: one REST request. But the band shows "2 lines of
  story" and follows the spotlight's readiness rule (article and pictures
  present), so that request is needed anyway.

### Cheapest at read time

Store the result. At warm-ahead time, after the article arrives, pick the
first surviving `CULT_RE` sentence from lead then sections (trimmed of
markup) and keep it with its source (`article` or `snippet`). Drawing a gem
is then one SQL query: zero requests, no text scanning.

Suggested shape (not a decision):

| Table | Columns | Filled by |
|---|---|---|
| `gems` | `title` (PK), `snippet`, `found_at` | the monthly search, replaced whole |
| `gem_why` | `title` (PK), `sentence`, `source`, `revid` | the warm-ahead job, after the article is stored |

## 3. Mapping hits to catalogue games

- **Normalization.** Search (`formatversion=2`) returns titles with spaces.
  `wikidata.article_title` (`wikidata.py:97`) unquotes the sitelink URL and
  turns underscores into spaces. Both come from MediaWiki, with the same
  first-letter case and Unicode form, so `catalog.enwiki = gems.title` is
  enough. Also try `items.enwiki` for owned games, since `items` is fresher
  for them.
- **Redirects.** 0 of 373 hits came through a redirect (`redirecttitle`
  absent on all). Wikidata sitelinks point at the article, not at redirects,
  and follow page moves. The only gap is a page moved between the 30-day
  catalogue refresh (`CATALOG_DAYS`, `history.py:36`) and the search: a
  handful a month at most, and the next catalogue fixes it.
- **One global search beats one per system.** Per-system searches
  (`incategory:"Super Nintendo Entertainment System games"`, `incategory:"ZX
  Spectrum games"`) without the infobox filter found 21 and 8 articles, all
  already in the global 373. A per-system search would cost one request per
  library system (32 for Nate's library) and find nothing more. The join
  against `catalog` does the per-system split for free; a game on three
  systems gets three rows, so draw by `qid`.
- **Overlap with Nate's catalogue: not measured** (no database). From the
  sample, about 56% of hits are on a system Liner Notes knows, so about 200 of
  373 for a library covering most systems (estimate). The per-system hits
  were 21 for the SNES and 8 for the ZX Spectrum. The earlier note counted
  1,109 ZX Spectrum games with an English article, so under 1% of a computer
  catalogue will be gems against roughly 1 to 2% of a console's. To keep
  computers visible, draw a system first (among those with a ready gem),
  then a game.

## 4. Wikidata

Not checked live: the 429 came before it. What is known:

- `P1552` ("has characteristic", formerly "has quality") exists but is a free
  slot; no convention puts "cult following" on video game items, and the
  earlier note found even `P166` (awards) on under 1% of items in three
  platforms.
- `P1343` ("described by source") names encyclopaedias and databases, not a
  status.
- Even a well-used property would cover a few dozen items, against 373
  search hits. Recommendation: skip Wikidata for this. If someone wants to
  confirm, one query (when WDQS is healthy) is enough:
  `SELECT ?v (COUNT(*) AS ?n) WHERE { ?g wdt:P31/wdt:P279* wd:Q7889 ; wdt:P1552 ?v } GROUP BY ?v ORDER BY DESC(?n) LIMIT 20`.

## 5. Canon exclusion

- `ranking.py` already cuts each system into tiers by sitelinks, nudged by
  article depth and awards: tier V (Canon) is the top 5% (`CUTS`,
  `ranking.py:38`), needs at least 8 sitelinks (`FLOOR`, `:41`), and a
  catalogue under 20 games has no V (`SMALL`, `:42`). Every catalogue game is
  ranked (`rerank` walks `catalog`, not just the library). So "the top 5% by
  sitelinks in their system" is `ranks.rank = 5`: no new code, and the cult
  stamp already uses the same cut (`tier < 5`).
- **Any system, not each system.** Exclude an item that is tier V on any of
  its systems. Symphony of the Night may be canon on PlayStation and only
  tier IV on Saturn; it is still the same famous game.
- **Percentile, not a threshold.** The earlier note found 25% of NES games
  with 10+ sitelinks against 9% of ZX Spectrum games, and 123 of 2,124 matched
  items (5.8%) with 21+. A threshold of about 20 would match the 5% cut on big
  consoles and cut nothing on the ZX Spectrum, where Manic Miner and Jet Set
  Willy are the canon. Keep 5%; it was tuned for the crests already.
- **What it cuts (expected, not measured).** From the SNES hits, EarthBound
  (10,008 words) and Donkey Kong Country (12,321 words, also a miss) are
  surely tier V; Another World may be. From the sample: Final Fantasy X and
  Hitman: Blood Money on PS2, Pokémon Snap on N64, Phantasy Star Online on
  Dreamcast. About a fifth of mapped hits (estimate), leaving **roughly 160
  gems** for a library across most systems.
- **What survives (expected).** Hagane, Wild Guns, Metal Warriors, Sutte
  Hakkun, Metal Slader Glory, the Sailor Moon S fighter, Secret of Evermore
  (SNES); La Abadía del Crimen, Deus Ex Machina, Advanced Lawnmower Simulator,
  Emlyn Hughes International Soccer (ZX Spectrum); The Lost Golem, Rent a
  Hero, Gotcha Force, Tomba!, Revelations: Persona elsewhere.

These are worth confirming against the database once it exists again: one
`SELECT` joining `gems` to `catalog` and `ranks`.

## 6. Fallback score: page length against sitelinks

- Not tested (the run had stopped).
- `prop=info` returns `length` (bytes of wikitext) for 50 titles a request.
  `wikipedia.revisions` (`wikipedia.py:248-268`) already sends exactly that
  request for owned games' articles every 30 days, so storing `length` there
  would cost nothing for the library.
- For the whole catalogue it is one request per 50 `enwiki` titles: about 23
  for the ZX Spectrum's 1,109 alone, a few hundred for 32 systems, each month.
- The signal is weak: length includes references and infobox, sitelinks
  already track article words (Spearman 0.61 in the earlier note), and "long
  article, few sitelinks" picks Japan-only games with diligent fans as much
  as cult classics.
- And it isn't needed: the band draws from one pool across systems, so a
  system with 8 hits doesn't leave the band empty. **Skip it.** If a library
  ever ends up with no gems at all (one small system), hide the band, as the
  readiness rule already does.

## 7. Refresh and cost

| Work | Requests | When | Lane |
|---|---|---|---|
| Cult search (6 phrases, `srlimit=500`, `srprop=snippet`) | 1 (2 past 500 hits) | every 30 days, after catalogues | background |
| Article for a candidate not in `articles` | 1 each (REST) | warm-ahead, a few ahead | background |
| Pictures for a candidate | cover + a snap | warm-ahead | the GitHub picture gate, not Wikimedia's |
| Drawing "Another" | 0 | on click | none: reads ready gems only |

- Keep 3 to 5 candidates ready. Each draw that uses up a ready gem queues one
  more: one Wikimedia request per draw for games you don't own, zero for owned
  games with stored articles. Thirty draws a month is about 30 requests. A
  cap of 20 warm-ups a day keeps a click-happy session from becoming a sync.
- The background lane fits: nothing waits on it, it counts against the 10,000
  a day ceiling (`DAILY_CEILING`, `client.py:66`), slows to one request in 3 s
  while someone uses the page (`ACTIVE_PACE`, `:63`) and halves after a 429
  (`SLOW_FOR`, `:65`). The monthly search is one more request next to the 32
  catalogues.
- If the search fails, keep last month's `gems`; record it in
  `wiki_failures` like a catalogue (a day, a week, a month).

## Recommendation

1. Once a month, in the background lane, ask en.wikipedia `list=search` for
   `"cult following" OR "cult classic" OR "cult status" OR "cult hit" OR "cult favorite" OR "cult favourite" hastemplate:"Infobox video game"`
   with `srlimit=500`, `srprop=snippet`, `maxlag=5`; follow `continue`. Store
   titles and snippets in `gems`, replaced whole. About 362 titles, 1 request.
2. Candidates: `gems` joined to `catalog.enwiki` (and `items.enwiki`), not
   `kind` (homebrew and the rest), not tier V on any system (`ranks`), not in
   `not_interested`.
3. Warm a few ahead: fetch the article (if missing) and pictures; find the
   first `CULT_RE` sentence in lead and sections that passes the filter in
   section 1; store it in `gem_why`. A candidate with no article, no picture,
   or no sentence and only a citation snippet is skipped.
4. Draw a system, then a ready gem, at random. "Another" draws again from
   ready gems and queues one more warm-up.
5. Leave Wikidata and page length out.

## Open questions

- The overlap with Nate's catalogue and the canon cut need the database:
  one `SELECT` each, once `/tmp/ln-dev` exists again.
- Should the gems sentence also feed the `cult` stamp? Today the stamp looks
  only at the lead and loses to infamous, remake, port and import. Out of
  scope here.

## Sources

Wikimedia:

- API:Search: https://www.mediawiki.org/wiki/API:Search
- Help:CirrusSearch (`hastemplate:`, `insource:`, `incategory:`, phrases,
  OR): https://www.mediawiki.org/wiki/Help:CirrusSearch
- `action=paraminfo&modules=query+search` on en.wikipedia (limits read
  2026-12-12)
- API:Info (`prop=info`, `length`): https://www.mediawiki.org/wiki/API:Info
- Manual:Maxlag parameter: https://www.mediawiki.org/wiki/Manual:Maxlag_parameter
- Wikidata property P1552: https://www.wikidata.org/wiki/Property:P1552

Requests made for this note (2026-12-12, User-Agent
`LinerNotes/0.1.0 (liner-notes-dev)`, `maxlag=5`, one at a time, at least
2.5 s apart), 16 in all:

1. `action=paraminfo&modules=query+search`
2. one malformed `list=search` (a shell quoting slip; the API answered
   `badvalue`, nothing searched)
3. to 6. `list=search`, `srlimit=500`: `"cult following"`, `"cult classic"`,
   `"cult status"`, the three ORed, each with `hastemplate:"Infobox video game"`
7. `hastemplate:"Infobox video game"` alone, `sroffset=9995&srlimit=10`
8. `"cult following"` alone, `srlimit=1`
9. `insource:"cult following"` with the infobox filter
10. `cult following` unquoted with the infobox filter (607 hits)
11. the three phrases with both `Infobox video game` and `Infobox film`
12. the six other phrases ORed, with the infobox filter
13. all nine phrases ORed, with the infobox filter
14. and 15. the nine phrases with `incategory:` for SNES and ZX Spectrum games
16. the SNES catalogue (`wikidata.catalog_query(["Q183259"])`) on
    query.wikidata.org: **429**, "Aggressively rate-limiting to 1 req / min -
    this rule was created during active wdqs outage". The run stopped here.

Repository: `linernotes/ranking.py`, `linernotes/history.py`,
`linernotes/store.py`, `linernotes/systems.py`, `linernotes/wiki/client.py`,
`linernotes/wiki/wikidata.py`, `linernotes/wiki/wikipedia.py`,
`linernotes/app.py`, and [fetch-priority-and-pacing.md](fetch-priority-and-pacing.md)
for sitelink distributions.
