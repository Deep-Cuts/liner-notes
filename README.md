<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Deep-Cuts/brand/main/lockups/liner-notes-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/Deep-Cuts/brand/main/lockups/liner-notes-light.svg">
    <img alt="Liner Notes" src="https://raw.githubusercontent.com/Deep-Cuts/brand/main/lockups/liner-notes-dark.svg" width="360">
  </picture>
</p>

<p align="center">
  <img src="docs/assets/hero.svg" width="100%" alt="Liner Notes in a browser window. Discover opens on Spacewar! from 1962: two ships circle the star on a round PDP-1 screen beside its credits and a button to read the liner notes. Below is the Long liner notes shelf with Spacewar!, Tennis for Two, Comet Garden, Lantern Moth and Orbit Relay. The cursor picks Tennis for Two. Its page opens with the ball bouncing over the net on its oscilloscope, links to Wikipedia, Wikidata and MobyGames, and the Wikipedia lead appearing line by line, signed with its revision number and CC BY-SA 4.0. Credits and facts from Wikidata land in the side panel: designed by William Higinbotham, built with Robert V. Dvorak, Brookhaven National Laboratory, first shown 18 October 1958. A search for comet opens Comet Garden, a made-up Game Boy homebrew, with three screenshots and its cartridge header: MBC1 with battery, 64 KiB, header checksum OK. Send to device opens a menu with Knulli handheld, online. A click on it fills a progress bar, the page says On Knulli handheld, the devices panel shows the folder it went to, and a toast says the handheld's games list was reloaded.">
</p>

<p align="center">
  <b>The history behind the games on your shelf.</b><br>
  Credits, release dates and the Wikipedia article for every game in your library,<br>
  read from Wikimedia one polite request at a time, and a button that puts a game on your handheld.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/status-early%20(0.1)-f2a65a" alt="Early, version 0.1">
  <img src="https://img.shields.io/badge/python-3.11%2B%2C%20no%20dependencies-7cc4c0" alt="Python 3.11 or later, no dependencies">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-b48ead" alt="MIT license"></a>
</p>

## Why

I ran RomM for one reason: to see gameplay screenshots next to my games. What
I actually do with a game library is read about the games. Who made this, what
else did they make, what was the studio like, why does the sequel play so
differently. Every library manager I tried treats that as metadata for a tile
grid. Liner Notes treats it as the point.

It reads your library the way your handheld does (EmulationStation
`gamelist.xml` and its images), matches each game to Wikidata, and keeps the
Wikipedia article and the credits in a local database. Where your library has
no pictures or description for a game, it writes them in, so your handheld
shows them too. 99% of the time you're browsing and reading. The other 1% you
press **Send to device** and the game is on your Knulli handheld.

## What it does

- **Game pages.** Box art, every screenshot your scraper saved (and a title
  screen and snap from libretro-thumbnails for games it saved none for), the
  Wikipedia article with its sections (prose only; no infobox, navboxes or
  reference lists), and the credits from Wikidata: developer, publisher, designers,
  directors, programmers, composers, engine, series, what it was based on,
  what came before and after, and release dates per region and platform.
  Links in the article that point to another game in your library open that
  game's page instead. Under it, **Where it fits** looks one step out from
  the game with what Liner Notes already knows: its place in its series, the
  people who made it and how many of your other games they worked on, the
  part its cartridge header names and the other carts of yours that carry
  it, and the year of its machine's life it came out in.
  Then **Behind the game**: the opening of the article's Development
  section with the works the game was inspired by or based on, its art
  when the article has a section on it, and its music (the composers, with
  how many of your games each scored, and the opening of the Music or
  Soundtrack section). Each opens the full section below, and the
  techniques the article names (Mode 7, rotoscoping, pre-rendered 3D)
  and the engine it was built with (SCUMM, the Doom engine, RenderWare)
  link to their own cards. **Around the world** sets its covers from
  Japan, North America and Europe side by side, with the title each region
  knew it by, when libretro-thumbnails has more than one; they come from
  the list of names Liner Notes already reads for box art, and each picture
  is fetched when the page shows it.
  At the foot, **Go further** leads to the sites that know the game,
  straight to its page there: Lemon 64 and C64-Wiki for a C64 game, Hall of
  Light, Lemon Amiga, WHDLoad and OpenRetro for an Amiga one, Spectrum
  Computing for the Spectrum, the Killer List of Videogames for the arcade,
  and MobyGames, GameFAQs, speedrun.com and RetroAchievements for nearly
  anything. They come grouped by what a visit gives you (its story and
  reviews; credits, versions and scans; keeping it running; guides,
  speedruns and achievements), each with a line on what the site is, and
  only the sites made for the game's own machine. Where a site has no page
  for the game, a search on it stands in (MobyGames, and Spectrum Computing
  and ZXInfo for the Spectrum), and The Cutting Room Floor's search is
  always there. Every panel says where its facts came from: Wikidata for
  the credits and releases, the gamelist for a game Wikidata doesn't know,
  and the pictures their own line.
- **Discover.** Shelves of covers in the manner of Seerr: what you added
  recently, your latest requests, what's on your handhelds, the games
  released on this day, a tile per system, and the games with the longest
  notes. Each cover carries its system and a corner badge (green on your
  server, teal on a handheld). Hover one for the year, developer and opening
  lines, and a button that sends it to your handheld.
- **How they did it.** A Discover band, one technique at a time from a
  list kept by hand (Mode 7, parallax scrolling, ray casting, isometric
  graphics, full-motion video, rotoscoping, pre-rendered 3D and more):
  how it works in a few lines, and your games whose articles name it, from
  the first to the last. Searching a technique's name opens its card. The
  articles already read are indexed for it in the background, so it costs
  no requests; an article naming a technique is a mention, not proof.
- **Built with.** A Discover band, one engine at a time from a list kept by
  hand (the Z-machine, AGI, SCUMM, SCI, Freescape, the Doom engine, Build,
  RenderWare, Unreal and more): who made it, what it did, your games built
  with it, and how many games Wikipedia lists for it in all. A game was
  built with an engine when its Wikidata item names it, or when its article
  sits in Wikipedia's category for that engine's games; the categories are
  read once a month in the background, about 25 requests. Since both speak
  of a game on every machine at once, your copy counts only on a machine
  the engine ran on (the GBA version of a RenderWare game was written
  anew). Most games of the
  8- and 16-bit years ran on code written for them alone, so an engine
  shows only with three of your games or more. Searching an engine's name
  opens its card.
- **Studio lineage.** A Discover band, one studio at a time: the games of
  yours it made and a few lines on where it came from and where it went
  (founded when, where and by whom, who owned it and from when, what it
  grew out of, what it became or when it closed), from the Wikidata items
  of the studios credited on two of your games or more. They are read in
  the background in batches of 50, again every three months. Searching a
  studio's exact name opens its card, with the studios it grew out of,
  became or belonged to as links, and where its people went: the people
  credited on its games of yours who later made games of yours at another
  studio.
- **On this day.** Under "Recently added", one game that came out on today's
  date, yours or not: the first lines of its article, a few credits, its cover
  and a screen. The better known a game, the likelier it comes up, and it stays
  the same all day; **Another** picks again. Only a game whose article and
  pictures are already here is picked, so on a day with none ready it shows
  one from the archive, and with nothing at all it isn't there. Below it,
  "Also released on" lists every game from that day, yours marked. On a
  wide screen the band opens out: a game with two screens or more becomes a
  gatefold (its story, a wall of its screens, and its makers and release
  dates per region down the side), and one with fewer becomes a booklet
  (its cover large and the article's opening in columns, more of them the
  wider the screen).
- **Hidden gems.** Further down Discover, one cult classic at a time, yours
  or not: its cover, a screen, two lines of story and the sentence in its
  Wikipedia article that says it has a cult following. **Another** draws
  again. Canon (rank V) is left out, since those games are hardly hidden. A
  few are read ahead in the background, so the band never waits, and it
  isn't there at all until one is ready.
- **Story bands.** Between the shelves, more bands in the manner of
  On this day, each telling one piece of history at a time from what
  Liner Notes has already read, stable for the day, with **Another**:
  - *Lineage*: where a game of yours sits in its series, the games before
    and after it along Wikidata's follows and followed by, yours marked and
    the rest one click from a request.
  - *The people behind*: a composer, director, designer, producer or
    programmer credited on three or more of your games, with every game
    Liner Notes knows them for, yours first.
  - *Launch day*: the games a system you own came out with on its first
    day, and the ones from its first year on your shelf, closest
    anniversary first.
  - *Around the world*: how long one of your games took to reach each
    region, as lanes on one calendar, from games whose first and last
    release are four months apart or more.
  - *Inside the cartridge*: one of your games' boards as its header
    describes it (a coprocessor, a battery for its saves, a save chip, a
    clock), drawn. Headers are read in the background a few hundred at a
    time, for the systems Liner Notes reads headers of.
  - *Famous flops*: a game with the Infamous stamp, with the sentence from
    its article that says why, the Reception section before the rest.
  - *Canon you're missing*: one of your systems at a time, with its rank V
    games that are on your server on no system, each with Request.
- **The machines.** The Systems page opens with the history of the hardware
  on your shelf, read in the background once a month from each system's
  Wikidata item and its Wikipedia article (with its infobox):
  - *The family tree*: every machine as a bar from launch to the end of
    production, a lane per maker, with its chip, sales and launch price.
  - *The engineers*: one designer at a time (Jay Miner, Gunpei Yokoi, Ken
    Kutaragi and others, a list kept by hand from their articles), with
    their machines in order and the part they drew for each.
  - *One chip, many machines*: a processor family (the 6502, the Z80, the
    68000, MIPS, SuperH) and every machine of yours that runs it.
  - *Rivals*: machines that fought for the same shelf at the same time,
    with what each sold and cost.

  Each system's page opens with its sleeve (who made and designed it, its
  chip, launch, price and sales) beside its life: the catalogue's games per
  year, yours in amber. Under it, *Under the hood* draws the board its
  infobox lists, and *What the carts carried* adds up the parts your
  cartridges' headers name (coprocessors, batteries, clocks, mappers).
  *How it sounded* draws the machine's sound chip, a lane for each kind of
  voice it had (pulse, triangle, noise, samples, FM) with its waveform, says
  why its music sounds the way it does, and names the composers credited on
  your games for it. The chips are a list kept by hand, from the SID and
  the 2A03 to the PlayStation's SPU; a game's music card names its chip.
  *What the screen could hold* draws its palette as a field of swatches,
  with its resolution, colours at once and sprites, and the trick or limit
  that gave its games their look: the Spectrum's attribute clash, the
  2600 racing the beam, NES flicker, Mode 7, the PlayStation's wobbling
  textures. Also kept by hand.
- **Missing from your shelf.** The games Wikidata lists for your systems that
  aren't on your server on any system, best known first (how many Wikipedias
  write about each), with box art from
  [libretro-thumbnails](https://github.com/libretro-thumbnails). Homebrew,
  hacks, bootlegs and games that never came out are left out, and so are
  games that never came out in the language you play in (English unless
  Settings say otherwise), going by the region and language tags of their
  known dumps: a Japanese cartridge tagged "(En)"
  counts, and so does a fan translation into it unless Settings say not. On
  consoles, handhelds and the arcade, a game counts only when a verified dump
  of it on that system is known; the rest wait under **No known dump** (see
  [Which games came out where](#which-games-came-out-where)). **Not interested**
  hides a game for good. The cover's **Request** button adds it to your requests, and its
  corner shows how the request is going.
- **Pages for games you don't have.** A cover on Missing from your shelf
  opens the game's own page, laid out like one in your library: its box, a
  title screen and a snap from libretro-thumbnails, the Wikipedia article,
  the credits and releases from Wikidata, and **Request**, which then says
  how the request is going. Opening it reads its
  history right away, as a library game's page does; the history sync
  itself reads only your library and the systems you follow (see
  [Exploring without a library](#exploring-without-a-library)). A game you
  have on that system opens its own page instead.
- **Search beyond your shelf.** A search lists your games first, then under
  **Not on your shelf** every other game it knows by that name on your
  systems: Wikidata's catalogues, every name a game was sold under in the
  verified dump lists of the consoles, handhelds and arcade (so "Panel de
  Pon" finds Tetris Attack), and on computers the names in
  [libretro-database](https://github.com/libretro/libretro-database), about
  14,000 games for DOS alone. Words can come in any order, and a typo still
  finds the game. A game Wikidata knows opens its page, and so does one only
  the dump lists know; one only libretro
  knows shows its year, maker and genre, a link to look for it on Wikidata,
  **Add it to Wikidata** and **Request**. Games in a language you don't play in come last, marked
  "Japanese only" or "Japanese only: English fan translation". Only names and facts are kept, never
  pictures or text. A search that names someone credited on your games
  (Koji Kondo, Hideo Kojima) or one of the hardware engineers opens with
  their card: who they are, from the lead of their Wikipedia article, and
  their games on your shelf along a line from the first to the last.
- **Rank crests and wax stamps.** A matched game carries a crest from I
  (Footnote) to V (Canon) in its cover's bottom right corner. The rank is
  its place among the other games on the same system, by how many Wikipedias
  write about it, nudged by the length of its English article and its
  awards, so a Spectrum classic can be Canon next to PlayStation 2 hits.
  About one game in twenty is V. A few games also carry a stamp in the
  bottom left: **Infamous** (a famous flop, held to II at most), **Remake**,
  **Port** (out first on an earlier platform), **Import** (never released in
  North America) or **Cult classic**. Most games have no stamp. The game page
  says why it got its crest and stamp, and a stamp can be changed there by
  hand. It is all worked out from what Liner Notes has already read, so a
  game gets more accurate stamps once its article has been read. Games you
  don't have are ranked from Wikidata's lists and libretro's names alone,
  even once their page has been read, so reading one never moves another
  game's crest or stamp.
- **Timeline.** Your library by year, from the 1950s on. Each year with its
  own row carries a headline and a few lines of what happened, from English
  Wikipedia's "1991 in video games" and the like (read in the background,
  again every six months), and the machines of yours on sale that year, the
  ones launched that year lit. A year's page opens with its review: the
  headline and story, a calendar of the year's events with their games,
  the machines on sale, and the year's best-known games on your systems.
- **Cartridge headers.** For NES, Game Boy, GBA, SNES, Mega Drive, Master
  System, N64, Lynx and Atari 7800 dumps: the header's own title, mapper or
  memory controller, save type, coprocessors, checksums, and the No-Intro name
  when you give it DAT files.
- **Devices.** Register a Knulli handheld, and Liner Notes sends games to it
  over SSH with its art, adds them to the device's `gamelist.xml` without
  touching your existing entries (after one backup), and asks EmulationStation
  to reload. It scans what's on each device, so a game page tells you which
  handheld has it. If the handheld is asleep, the send waits and goes through
  when it's back.
- **Requests.** A list of the games you want: ask for one by name or from
  any cover of a game you don't have. A request waits until the game turns
  up in your library, however it gets there; the next library read marks it
  done (by its Wikidata match, or by name), and sends it on to a handheld if
  you asked.
- **Discord.** Optional: a webhook message when a game is requested or
  arrives, and when a send finishes or fails.
- **Writing into your library.** A game whose gamelist has no pictures or no
  description gets them: the box and screenshots, the lead of its Wikipedia
  article, and its developer, publisher, genre and release day from Wikidata.
  Nothing already there is replaced. See
  [Writing into your library](#writing-into-your-library).
- **IGDB.** Optional: with a free Twitch developer app, box art and several
  screenshots from [IGDB](https://www.igdb.com) for the games your scraper and
  libretro-thumbnails have none for.

Matching uses names, years and the system. When something is wrong,
**Something wrong?** at the foot of a game's page, or of the page for a game
you don't have, asks what:

- **It's a different game** shows the candidates from Wikidata and you pin
  the right one; pins are never overwritten. When your copy is a verified
  dump, the pin also says which game that dump is, as a correction of yours,
  so Missing and search agree and you can share it; **Let Liner Notes
  decide** takes both back.
- **It never came out on this system**, **it's a hack, a bootleg, a
  prototype or homebrew**, **its name is wrong** or **it came out here in
  another year** correct the game on your install at once, and every
  catalogue read applies them again. A game that never came out on a system
  leaves Missing, Discover and search there; a corrected name or year has a
  faint dotted underline that says what Wikidata has. **How do you know?**
  is optional, filled from your copy's header and hashes when you have the
  game (never its file name). The foot of the page lists your corrections,
  each with **Undo**, and the Settings page's events log keeps each one.
- **A credit is wrong** links to the game on Wikidata, where credits live.
- **A dump of it is wrong or missing** links to No-Intro or Redump, whichever
  lists the system's dumps, with your copy's header and hashes to copy.
- **A picture is wrong** shows the frames Picture Disc caught of the game side
  by side. Press any that's wrong and say why, or turn down a whole kind with
  **None of these**: Liner Notes stops showing them on your install, and the
  next frame, or libretro's picture, takes its place. **Share** at the foot
  of the page opens Picture Disc's wrong-frame form filled in, for you to
  send from your own GitHub account.

A game only the dump lists know has the same link at the foot of its page,
with what a dump can have wrong:

- **It's the same game as another** searches the system's games by name.
  Pick a Wikidata game and the dumps join it (the PlayStation 2's
  Operation Resurrection is Return to Castle Wolfenstein); pick another game
  of the lists and the two become one.
- **One of its dumps is another game** takes that dump out of its clone group
  as a game of its own, which joins Wikidata by its own name.
- **Its kind, name or year** as for a Wikidata game.

These join the system's games to Wikidata again in the background, so the
page turns into the item's page once its dumps join one, and a cartridge in
your library that is one of those dumps follows. Every dump build and join
applies them again.

Saving shares nothing. **Share** beside a correction of yours shows exactly
what would be sent, then opens a draft in your own browser, under your own
account, for you to check and send: a QuickStatements batch when Wikidata
has it wrong (taking away the platform, adding the hack or homebrew class,
setting the English label, adding the year on this system, adding the
platform to an item a dump is but Wikidata doesn't file here, with a link
from How do you know? as its reference), or a prefilled GitHub issue for
Liner Notes' shared list when no source can say it, as for how dumps join
items. Liner Notes posts nothing itself.

The shared list is `corrections/<system>.tsv` in this repository: what no
source will take, such as the Game Boy games Wikidata rightly files under the
Game Boy that the Game Boy Color's catalogue reads in, and dumps that joined
the wrong item or none (the Game Gear's Spider-Man is Spider-Man vs. The
Kingpin, not Return of the Sinister Six). It comes with the app,
and each install reads GitHub's copy once a month for lines added since. Your
own corrections win over it, and **Set aside** at the foot of a game's page
turns one of its corrections off on your install (**Bring it back** undoes
that). `make check` checks the list's form; a CI job checks that every item
and dump it names exists (`scripts/check_corrections.py --online`).

A system with corrections says so in one line under its games ("360
corrections on the Game Boy Color: 1 yours, 359 shared"). **See them** lists
each one with its game, what it says, whose it is and its state, with
**Undo**, **Share**, **Set aside** or **Bring it back**; those whose game a
verified dump joins all the same come first, to check. Under each cover in
**No known dump**, **Not on the Super NES** says the game never came out
there in one click, and turns into **Undo**. With IGDB set up (below), a dot
and "IGDB lists it here" mark the games there that IGDB lists on that system
too: a hint that one may be in the dump lists under another name. It is only
shown, never kept, and nothing from IGDB goes into a correction.

Your corrections are the part of the database worth keeping when you delete
it to rebuild. After each change Liner Notes writes them, set-asides
included, to `corrections.tsv` in the data folder, and a start with an empty
database reads them back from it. Settings' **Corrections** panel exports
the same file (`liner-notes-corrections.tsv`, the shared list's format, a
set-aside written as `aside:not_on` and so on) and imports one, first saying
how many are new, already here or for a system not read yet. Of two for the
same game and kind, the newer one stays.

A game Wikidata has no item for can get one from you. **Not there? Add it**
on its page (or the + on a search card) drafts the item from what Liner
Notes knows: its name, video game, the system's platform, the year, and the
developer and publisher when their Wikidata items are already known by name.
Facts from libretro-database cite the file they were read from and the day.
It opens in [QuickStatements](https://quickstatements.toolforge.org), where
you check it and run it under your own Wikidata account; Liner Notes never
edits Wikidata. The next catalogue read finds the new item and the game
matches as usual.

## Being a good guest on Wikimedia

The history comes from [Wikidata](https://www.wikidata.org) and
[English Wikipedia](https://en.wikipedia.org), which are run by a nonprofit on
donations. Liner Notes follows the
[Robot policy](https://wikitech.wikimedia.org/wiki/Robot_policy),
[API etiquette](https://www.mediawiki.org/wiki/API:Etiquette) and the
[User-Agent policy](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy):

- **It won't run without a contact.** Every request carries a User-Agent
  naming Liner Notes and the contact you set (an email address, a web
  address or a wiki `User:` page; several may be joined with `;`), so
  Wikimedia can reach you instead of blocking you. Set it on the Settings page
  or with `LINER_NOTES_CONTACT`.
- **One request at a time**, at most one a second by default (never faster
  than two a second), and five seconds after any Action API request that took
  over a second. After a Wikidata query service request, the next
  background request waits five seconds or as long as the query took,
  whichever is longer: the query service gives each client 60 seconds of
  work a minute. Every request in the
  process goes through one gate, and only one Liner Notes may run per data
  folder, so a sync, a search and a settings change can't add up to two
  streams. Wikimedia allows 200 a minute to identified clients; Liner Notes
  uses under a third of that. Responses come gzipped.
- **Slower while you use it.** While you're using the page (anything you
  did in the last two minutes; the page's own polling doesn't count), the
  sync slows to one request every three seconds, so what you open is read
  quickly.
- **A person waiting goes first.** Opening a game whose credits or article
  are missing or stale reads that one game now (a game you don't have
  too), and a pin or a search does the same. These requests go ahead of the sync's next one and need only the
  half-second floor, but they still take their turn at the same gate: never
  two at once, and a Retry-After or a closed gate stops them too. A page
  read that comes back empty isn't asked again for 15 minutes.
- **It backs off, and knows when to stop.** A 429 or 503 waits for
  `Retry-After` or an exponential delay. A Retry-After over ten minutes, a
  403, or three requests in a row that fail after every retry stop the sync
  and keep Liner Notes quiet until the wait is over (an hour after failures,
  six after a 403). Everyone waits at least five seconds after a 429 or 503;
  the sync waits out the whole back-off, then runs at half pace for an hour.
  The page says why the sync is waiting and when it goes on ("Wikimedia
  asked for a pause, back at 14:20"). Background Wikidata calls send
  `maxlag=5` and wait when the servers are behind; reads a person is waiting
  for leave it out, as the
  [maxlag manual](https://www.mediawiki.org/wiki/Manual:Maxlag_parameter)
  allows. A query service timeout is not retried on the spot, and a query
  gets the service's full 60 seconds to answer: hanging up sooner would
  only make it ask again for work the service goes on doing.
- **At most 10,000 background requests a day.** A first sync of a large
  library fits in one day; a sync that somehow runs away can't do more. When
  the day's requests are used up, the sync says so and goes on at midnight
  in the server's time zone (a container's is UTC unless you set `TZ`). The
  count and the half-pace hour are kept in the database, so a restart
  resets neither. Reads a person is waiting for aren't counted, and
  neither the daily limit nor the slower paces hold them back.
- **It asks for a system at a time, in bulk.** One SPARQL query lists every
  game on a platform, with its first release year and, when Wikidata knows
  it to the day, the day it came out; a second lists their names in other
  languages and where they were released (one query ran past the 60 s
  limit on PlayStation 2; two take about 25 s and 6 s); a third finds the
  games Wikidata files under the platform below a platform it prefers (The
  Bugs Bunny Crazy Castle prefers the Famicom Disk System, and is an NES
  and Game Boy game too), and two small queries read those few by id;
  credits come 50 items per call;
  article freshness is checked 50 titles per call. Hidden gems cost one
  Wikipedia search a month, plus about three requests for each gem read
  ahead (its credits, the names they mention and its article), at most 20
  gems a day; a gem already read costs none. The Timeline costs one
  request per year on your shelf every six months. When an update stores
  something new from those queries, each system's catalogue is read once more
  at the next sync, three to five queries per system at the usual pace.
- **It reads once.** Each catalogue, game's credits and article is read
  once, and new games once as they arrive. Nothing is read again on a
  schedule: a second sync of an unchanged library sends no requests, however
  long ago the first one was. A page or catalogue that failed is left alone
  for a day, then a week, then a month.
- **It reads again only when you ask.** **Refresh** reads again what it
  covers: one game (on its page), a system, your library or everything
  (on the Settings page, each with the day it last ran to its end). Credits
  are read again 50 games per call; articles are checked for edits 50
  titles per call and downloaded again only when their revision moved. A
  system covers its catalogue, its games and the pages you opened for its
  games you don't have; everything covers every system and the library. A
  refresh that stops part way (Stop for now, a pause Wikimedia asked for,
  the day's requests spent) carries on from there when you press it again.
  The one thing read again unasked is a page you open, when its credits are
  90 days old or its article was last checked 30 days ago: one game, at
  most three requests.
- **It takes the monthly pressing when there is one.** Once a month Liner
  Notes looks on GitHub for the newest
  [pressing](docs/design/shared-data.md): the catalogues, credits, articles
  and dump lists read once for everyone. It downloads only the files for
  your systems that changed, checks each against the hash its index gives,
  and merges it under the same newer-wins rule as its own reads, so a game
  it has from the pressing is not asked of Wikimedia again. Your pins and
  corrections stay yours. No pressing has been published yet; until one is
  (or with `LINER_NOTES_PRESSINGS=off`), everything above is how it reads.

A first sync of a large library (around 15,000 games) takes about 2 to 2.5
hours at the default pace, or about twice that if you use the page the whole
time. That's on purpose. The catalogues come first, one query per system.
Then the games that came out on this day and the next two, whether you have
them or not: the 40 best known for each day, their credits and articles,
then their box, title screen and snap, so Discover always has one ready.
When setup finishes, the best known of today's games is read first (right
after the catalogues), so the spotlight is there from the first day.
Then the rest, best known first: credits for every system in the first ten
to fifteen minutes, then articles in order of how many Wikipedias write about
each game, ranked within its own system. The systems keep pace with each
other, so a big arcade or NES folder can't hold up the rest.

Every day after, at the first check after midnight (server time, the same
midnight as the daily limit), Liner Notes does the same for the day that just
came into view: about 45 requests to Wikimedia and 120 to GitHub, at the
usual pace and inside the usual limits. A game already read isn't asked for
again. It runs even with reading after each library read switched off, since
Discover needs it; **Stop for now** holds it like the rest. The games picked
are the ones Discover could show you: games on systems you've switched off
for suggestions, games you passed on and Japan-only games (unless you asked
for those) don't take a place, though a game you have always does. An article
that fails to load is tried once per window, not once a day.

[The Cutting Room Floor](https://tcrf.net) gets a link on every game page and
is never fetched: it asks automated clients to stay away.

## Which games came out where

Wikidata files some games under systems they never came out on (Plants vs.
Zombies on the PSP), and Missing from your shelf would offer them all the
same. So on consoles, handhelds and the arcade, Liner Notes decides which
games came out on a system from the verified dump lists: a game is on them
because someone dumped the real cartridge or disc. Wikidata still tells the
history, joined to each game by the names it had in every region
([the design](docs/design/dump-backed-catalogue.md)).

What it downloads, all from GitHub, through the same gate and User-Agent as
the pictures:

- **No-Intro's and Redump's lists** of each console and handheld you have or
  follow, from libretro-database's `metadat/` folder: No-Intro's for
  cartridges and the PSP's downloads, Redump's for discs. Every system Liner
  Notes knows comes to about 25 MB (13.3 MB No-Intro, 11.4 MB Redump), less
  than a third of the same systems' `rdb` files; a server with a handful of
  systems fetches a few megabytes.
- **The system's Retool clone list**, which says which dumps across regions
  are one game (the Master System's Ashura, Secret Command and Rambo), which are demos and
  utilities, and which games a compilation carries.
- **MAME's machine list**, for the Arcade and the Neo Geo: the one read for
  what games need (about 20 MB zipped), so nothing more.

How often: once a system's Wikidata catalogue has been read, then once a
month, or when you refresh it. The monthly pass first lists the two folders
(two requests to GitHub's API, kept a day for every system) and downloads a
system's lists again only when GitHub says they changed; MAME's only when it
has published a release. A list GitHub refuses is asked for again after a
day, then a week, then a month, and its trouble never holds up the names.
Liner Notes never asks DAT-o-MATIC or redump.org.

What it keeps: only rows in the database, about 30 MB with every console and
handheld (a dump is about 330 bytes); the lists themselves are read and
dropped, and the clone lists kept in `clonelists/` in the data folder. Reading
a system's lists takes 0.15 s (PC Engine) to about a second (PS2), and
joining its games to Wikidata half a second at most.

What it changes:

- **No known dump.** A game Wikidata files under a console, with no verified
  dump known there, waits in its own group under Missing from your shelf.
  Most came out on another system or never came out; a few go by another
  name in the lists, or only came out on a compilation the lists don't break
  down (Sonic the Hedgehog on the PS2). They are left out of suggestions,
  Discover, the best-known games and explore's reading (so exploring sends
  fewer requests to Wikimedia), and can't be requested; a request already
  made stays.
- **Games only the dump lists know** (Japan-only releases, homebrew sold on
  cartridge) get a quiet page of their own at `#/item/<system>/d-<sha1>`:
  year, regions, makers and genre, Request and Not interested. The page of
  a system you follow but have no games for shows a dozen under **Known from
  the dump lists**, which opens all of them. Search finds them too. Demo,
  kiosk, magazine and cheat discs, which the lists keep beside the games
  sold, are left out of both and back no game in Missing.
- **Game pages** tell what the lists say: the year it came out on that
  system (Battlezone on the PSP reads 2006, first out 1980), **Around the
  world** with the names and disc serials each region knew it by, and the
  compilations that carry it.
- **Your cartridges are known by their hashes.** A background job at the
  lowest CPU priority, resting between files, hashes the cartridges of every
  system whose lists are read; a file that is a verified dump is matched to
  its game before its file name is guessed at. A pin still wins. Owning a
  game counts by game, so a Japanese copy owns the American release.

Computers (the C64, Amiga, DOS and the rest) are left as they were: their
lists are partial, so a missing dump says little there.

## Exploring without a library

Liner Notes doesn't need any games. Setup's first screen asks how you'd like
to start: **From my library**, or **Just explore**. A server with no games
starts on Just explore, and its next screen, **What to explore**, lays every
system Wikidata lists games for on a timeline of eras, from the arcades to
the Wii U and PlayStation 3, with quick picks for the 16-bit years, everything
Nintendo, the home computers and the arcade. Tick the ones you care about;
then the contact (exploring can't skip it, since everything it shows is read
from Wikimedia) and how long the reading will take.

The systems you follow are read the way a library is, at the same polite pace
and through the same daily limit: each system's catalogue from Wikidata
first, then the credits of its games, 50 to a request, then their Wikipedia
articles one at a time, the best-known 15% of every system before the rest,
and the systems keeping pace with each other. Nothing is read twice. The
setup's estimate comes from each catalogue's size (about 1,350 games for the
Super NES, 2,700 for the PlayStation 2, and about one request for every two
games), so following everything takes days, and a few systems an evening.

Everything that means "your systems" then works from the ones you follow:
Discover (the spotlight, the games released on this day, the story bands,
**The best-known games** in place of Missing from your shelf, hidden gems),
the Systems page and each system's page, the Timeline and the year pages.
Bands that count your games count the best-known games of the systems you
follow instead ("nine of the best-known games used Mode 7"), and so do the
Systems page's engineers, chips and rivals. Rank crests and stamps count
those games' credits and articles as they would a library's. **Inside the
cartridge** has no headers to read, so it tells the enhancement chips
libretro-database lists for Super NES and Mega Drive games (Super FX, Cx4,
S-DD1, Sega's SVP) and the Super NES chips MAME's list of carts adds (the DSP
of Super Mario Kart, the SA-1 of Super Mario RPG), and a system's page adds them up under **What the carts
carried**, its life curve lighting the games read so far. Title screens and snaps come from libretro-thumbnails in
the background as each game is read, best known first, one every two
seconds, of the kinds switched on under Pictures; covers come when a page
first shows a game. Request, Send,
Requests, Devices and Storage stay hidden until there's a library for a game
to turn up in or to send from.

Follow more at any time from Settings (**The systems you follow**, which
also changes the setup's choice) or with **Follow** on a system's page. A
library user can follow systems they don't own the same way: the library is
read first, then the followed systems' games. Adding a library later keeps
everything read so far, and its games join the systems you follow.

## Running it

Python 3.11 or later, standard library only. `ssh` and `ssh-keygen` for
devices.

```sh
git clone https://github.com/Deep-Cuts/liner-notes
cd liner-notes
LINER_NOTES_LIBRARY=/path/to/roms LINER_NOTES_CONTACT=you@example.org python3 -m linernotes
```

Open <http://localhost:8460>. The first scan starts on its own, and every
page offers to **Finish setting up**: six short screens that say what Liner Notes
reads and from where (four when you [just explore](#exploring-without-a-library)). They show what the library holds, ask for the contact
Wikimedia wants (left out when `LINER_NOTES_CONTACT` is set), which systems to
read first, which pictures to fetch (the box, the title screen, a screen
from the game) and, optionally, IGDB's keys (left out when the server sets
them), then say how long the first reading will take at the
configured pace (and over how many days, past the 10,000 background requests
a day) and why it is slow on purpose. Every screen can be skipped or
gone back from, and the answers can be changed later from Settings. **Start
reading** begins the history sync. Until setup is finished Liner Notes reads
the library but starts no history sync and fetches no pictures in the
background.

Once a [monthly pressing](docs/design/shared-data.md) is published, setup
reads its index (about 15 KB, nothing else) and the last screen leads with
it: "About 24 MB from the January 2027 pressing for your 12 systems, ready in
a minute or two", then what Liner Notes still asks of Wikimedia, which is only
what the pressing lacks (hundreds of requests, minutes rather than hours). The
pressing needs no contact: it is merged as soon as setup ends, or when you
choose **Leave for now**, and the jobs line says how far it has got
("Merging this month's pressing: NES, 3 of 12"). While none is published, or
GitHub can't be reached, the screens say so and show the estimate for
reading everything first hand, as above; a pressing that comes later merges
over that work without reading anything twice. Saving a contact on Settings, or a history sync that runs to its
end (**Gather history now**, or `python3 -m linernotes sync`), finishes setup
too.

An install that was in use before this existed (anything at all in its
database: games, fetched pictures, devices, a saved setting) is marked as set
up when it upgrades and never sees these screens.

The library is a folder of system folders, the layout Knulli, Batocera and
RetroPie use:

```
roms/
  gb/
    gamelist.xml
    Comet Garden (World).gb
    images/Comet Garden (World)-image.png
  pdp1/
    Spacewar! (1962).zip
```

Games without a `gamelist.xml` entry are still listed, named from their file.
Liner Notes writes into a library only what it lacks (see
[Writing into your library](#writing-into-your-library)); a library it can't
write to is only read.

From the command line:

```sh
python3 -m linernotes scan          # read the library and exit
python3 -m linernotes sync gb nes   # gather history for some systems and exit
python3 -m linernotes key           # print the SSH key to put on devices
python3 -m linernotes games c64     # which files are one game, for Picture Disc's `batch --by-game`
```

There's a `Dockerfile` and an example [deploy/compose.yaml](deploy/compose.yaml).
The library mount is optional: without one the container starts all the same,
says once in the activity log that `/library` isn't a folder, and setup offers
to explore.

The container's clock is UTC unless you set `TZ` (say `TZ=America/Chicago`,
as in the compose example), and the day's limit of Wikimedia requests starts
again at the server's midnight.

The container runs as uid 1000. If another user owns your library (TrueNAS apps use 568),
build with `--build-arg UID=568` so ssh has a user to run as and filed games get the
right owner.

The image also carries two unpacking programs Liner Notes itself never runs,
`innoextract` and `7zip`, for plugins that use them (about 20 MB of its
219 MB). Build with `--build-arg EXTRAS=` to leave them out; a plugin that
needs one says so on Settings.

### Settings

| Variable | Default | |
|---|---|---|
| `LINER_NOTES_LIBRARY` | `./library` | library folder; several with `:` |
| `LINER_NOTES_DATA` | `./data` | database, SSH key and fetched pictures |
| `LINER_NOTES_CONTACT` | | your email or URL for the Wikimedia User-Agent |
| `LINER_NOTES_HOST` | `127.0.0.1` | address to listen on |
| `LINER_NOTES_PORT` | `8460` | |
| `LINER_NOTES_PASSWORD` | | ask for this password (HTTP Basic, any user name) |
| `LINER_NOTES_DATS` | | folder of No-Intro DAT files. With [TOSEC](https://www.tosecdev.org/downloads)'s DAT pack in it too (the `.zip` as downloaded), files from the C64, Amiga, ZX Spectrum and other home computers are named and matched by what they hold, whatever they are called |
| `LINER_NOTES_HOSTNAMES` | | names you reach the page by, comma separated, besides an IP address or `localhost` (a `.local` name, or a reverse proxy's) |
| `LINER_NOTES_OPEN` | | `1` to listen beyond this computer without a password |
| `LINER_NOTES_IGDB_ID` | | a Twitch developer app's client id, for pictures from IGDB (or give it during setup or on Settings) |
| `LINER_NOTES_IGDB_SECRET` | | and its client secret |
| `LINER_NOTES_PRESSINGS` | GitHub | where the monthly pressing comes from: `off` to read every source yourself, a mirror's URL, or a folder holding a pressing downloaded by hand |

Or put them in `data/config.json`, where the environment still wins:

```json
{
  "libraries": [{"name": "handhelds", "path": "/srv/roms"}, "/srv/more-roms"],
  "contact": "you@example.org",
  "host": "0.0.0.0",
  "port": 8460,
  "password": "change me",
  "dats": "/srv/dats"
}
```

The page's Settings hold the rest: rescan schedule, Discover's suggestions and
the Discord webhook, and a **Reading and pictures** panel. That panel counts
the games with credits and with a Wikipedia article, the pictures fetched
so far with the room they take, and the day's background requests to
Wikimedia against the daily limit. It holds the contact, request pace,
automatic history, the systems to read first and which pictures to fetch
(the box, the title screen, a screen from the game), with **Run setup
again** to go through the first screens once more. **Refresh** lists
everything, your library and each system with the day it was last
refreshed. **Stop for now** pauses
the history sync, a refresh, the daily read of the games on this day and the
picture fill until you resume or Liner Notes next starts (a stopped refresh
waits for you to press it again); pages you open still read their history and show their pictures.
Resuming never starts what setup still holds back.
**Forget fetched pictures** deletes them, after asking, to give the room
back.

To back Liner Notes up, stop it and copy the data folder: a copy made while it
writes can be damaged. A snapshot of the disk (ZFS, Btrfs) is safe at any time.
Stop it before putting a copy back too: while it runs, the database in use is
the old one, and what it writes next would go over your copy.

Liner Notes has no user accounts, and whoever can open the page can send
games to and delete games from your handhelds. So it refuses to listen
beyond this computer (`LINER_NOTES_HOST` other than `127.0.0.1`) without
`LINER_NOTES_PASSWORD` (at least 10 characters), unless you set
`LINER_NOTES_OPEN=1`, and the same goes for `LINER_NOTES_HOSTNAMES`, since a
name usually means a reverse proxy that others can reach. It answers only to
an IP address, `localhost` or a name in `LINER_NOTES_HOSTNAMES`, password or
not, which stops a web page from reaching it by pointing its own domain at
your computer. Ten wrong passwords in a minute lock that address out for a
minute. Behind a reverse proxy every visitor shares the proxy's address, so
one guesser locks everyone out for that minute: let the proxy limit login
attempts itself. The password travels in the clear over plain HTTP, so put a TLS
reverse proxy in front if it crosses a network you don't trust.

## Writing into your library

A handheld shows what a game's `gamelist.xml` entry says, and so does a game
Liner Notes sends to one or writes to a card. So where an entry is missing or
has gaps, Liner Notes fills them in the library itself:

- **The description**: the lead of the game's Wikipedia article as plain
  paragraphs (about 2,400 characters at most), with a line naming the article
  and its licence, CC BY-SA 4.0. Where Wikipedia has none, IGDB's summary.
- **Developer, publisher and genre** from Wikidata, else IGDB.
- **The release date**, only when Wikidata (else IGDB) knows the day: a
  front end shows a year alone as 1 January.
- **Pictures**: for a game with no box, IGDB's, else the one fetched from
  libretro-thumbnails; for a game with no screenshots, libretro's snap (a
  capture at the console's own size), then IGDB's screenshots, up to three in
  all, then libretro's title screen if there is room. They go in the system's
  `images/` folder as `<game>-boxart`, `<game>-screenshot`,
  `<game>-screenshot2` and so on, the names front ends look for.
- **Picture Disc frames**, only once you turn on **Write Picture Disc frames
  too** (off unless you do; it shows when the data folder has frames): for a
  game with no screenshots, its gameplay frame in place of libretro's snap
  and its title screen in place of libretro's.

A field is written only when it is empty, and a picture only under a name no
file has, so nothing your scraper or you put there is ever replaced. Liner Notes
remembers the text it wrote and which game it wrote it for, so when a game's
match changes (a wrong match fixed, by a pin or by a better matcher), that text
gives way to what the right game has, or goes when it has nothing, as long as
it still reads exactly as written: an edit of yours keeps it. Of the text
written before Liner Notes kept that record, only descriptions are known as
its own (word for word the credited article's lead, or IGDB's summary); older
credits, genres and dates stay. Where they are word for word what Wikidata (or
IGDB) has for a game this one was once matched to by mistake, at least two of
them and none saying otherwise, Settings lists the game under Library and its
page says so: **Take them out** and they give way to what the game's own match
has, or **They're right** and they stay, never asked about again. It remembers each picture it writes too:
where it came from and what its bytes were. A frame you later mark wrong
under **Something wrong?**, or one Picture Disc takes down, comes back out of
the library (the file and the tags naming it) as long as the file is still
the one written, and the game's next frame or libretro's picture takes its
place; a file you changed since stays. When the Wikidata game an IGDB match
came through is no longer the game's (a wrong match fixed), the game is
matched on IGDB again, and the box and screenshots written for the old IGDB
game come out the same way, IGDB's text with them. Each
gamelist is written whole to a temporary file and renamed into place, keeping
its permissions; one that isn't valid XML is left alone. A game is written once
for what is known of it, and looked at again only when something new arrives
(its article is read, IGDB finds it, a picture is fetched). The schedule looks
every ten minutes; **Stop for now** holds it with the rest.

It needs a library Liner Notes can write to (a read-only mount is only read)
and the **Write pictures and history into the library** setting under
Library, which is on unless you turn it off.

### Pictures from IGDB (optional)

libretro-thumbnails has a title screen and a snap for most games, and nothing
for many. [IGDB](https://www.igdb.com), the game database Twitch runs, has the
box and several screenshots for most commercial games, old ones included. It
needs a free Twitch developer account:

1. At [dev.twitch.tv/console](https://dev.twitch.tv/console/apps), register an
   application: any name, OAuth redirect `http://localhost`, category
   Application Integration.
2. Copy its Client ID, make a new Client Secret, and give both to Liner Notes:
   in setup, on Settings under IGDB, or as `LINER_NOTES_IGDB_ID` and
   `LINER_NOTES_IGDB_SECRET`. Liner Notes checks them with Twitch before it
   keeps them, and the page never shows the secret again.

A game is found on IGDB by the IGDB id its Wikidata item gives, up to 100 in
a request, else by its name among every IGDB game on the system's platforms
(read 500 a request, once a month per platform, and kept in the data folder
as `igdb/`). A name matches only when every word of it is in IGDB's name or one
of its other names, none swapped for another (Yellow for Blue), and the sequel
numbers agree. A game it can't find is looked for again after a month, or
once its Wikidata item is read again. IGDB allows four requests a second;
Liner Notes sends at most three, and fetches pictures one every quarter
second, each once. Screenshots come as they were uploaded, since IGDB's own
sizes crop them to 16:9 and smooth the pixels; one over 6 MB, or not a PNG or
JPEG, comes at IGDB's 1080p size instead. The same platform lists mark the
games of a system's **No known dump** group that IGDB lists there, a platform
read the first time its group is shown. IGDB is free for personal,
non-commercial use.

## Requests

Requests are a list of the games you want, and need nothing set up.
**Request** on a game you don't have, or the form on the **Requests** page,
puts it on the list, and it stays there until the game is in your library or
you remove it. Liner Notes looks for each requested game after every library
read and about once a minute: a library game on the same system matched to
the same Wikidata item, or with the same name, settles the request, and a
game asked for with a device goes on to it. How the game reaches your library
is up to you; Liner Notes never fetches one.

## Plugins

A plugin is a Python package in the data folder's `plugins/` folder
(`<data>/plugins/<name>/`), loaded when Liner Notes starts. With no
`plugins/` folder nothing is loaded. Since the data folder is the volume an
install already keeps, adding one is copying its folder there and
restarting; no image change. Settings lists what loaded, and what didn't and
why: a broken plugin is logged and skipped, and never stops the app. A
plugin that runs a program this server lacks says which one there.

A plugin is code that runs with the app's rights, so install only what you
trust. **The project lists and ships no plugin that obtains games**, links to
none, and never fetches, updates or suggests a plugin; what you install is
your choice and your responsibility. The interface a plugin gets (routes,
request states, Settings, schedule work, its own page script) is in
[the design](docs/design/plugins.md).

## Knulli devices

1. On the handheld: **System settings > Services**, turn on **SSH**, and note
   its address from **Network settings**.
2. In Liner Notes: **Devices**, fill in **Add a Knulli device** with that address.
3. Copy the key the page shows onto the device (Knulli's root password is
   `linux` until you change it):

   ```sh
   ssh root@HANDHELD 'mkdir -p /userdata/system/.ssh && cat >> /userdata/system/.ssh/authorized_keys' < data/ssh/id_ed25519.pub
   ```

4. **Check** the device. Liner Notes trusts the host key it sees the first
   time, so do this on your own network, and from then on refuses to talk to
   the device if the key changes. Your own `~/.ssh/config` is ignored.

Some cards can't use a key. When `/userdata` is exFAT (the SHARE partition
some Knulli images make, so Windows can read the card), every file on it
reads as writable by anyone, and Knulli's ssh server (dropbear) ignores keys
kept there. **Check** then says the key was refused. Edit the device and give
its root password instead. Liner Notes keeps it in its database, beside its
own key, and hands it to ssh through a helper so it never shows on a command
line. The page never gets it back.

All the commands of a send (and a check or a scan right after it) share one
SSH connection, held open for five minutes. Routers with intrusion prevention
(UniFi, pfSense and OPNsense run the same Emerging Threats rules) block a
computer that opens about five SSH connections in two minutes, which a send
used to do on its own. The Docker image runs under `tini` so those
connections are cleaned up once they close. Without Docker, any normal service
manager does this already.

Games go to `/userdata/roms/<system>` with the same folder names Knulli uses
(`mame` for arcade, `amiga500` for Amiga, and so on). A device can override a
system's folder. A DOS game sent again keeps the files it has there, saves
included: remove it first for a fresh copy.

**Read its games** also reads a second card. Knulli mounts it under `/media`
(an SD card with no label shows up as `/media/NO_LABEL`) and lists the games
in the `roms` folder at its top beside its own, so Liner Notes reads every
`/media/<card>/roms/<system>` too, skipping any that is the ROM folder itself
(Knulli can also bind the second card's `roms` onto `/userdata/roms`, which
leaves the first card's games in `/media/SHARE/roms`). A game on another card
can be removed from it like any other. Sends still go to the ROM folder.

**Check** shows how full each card in the device is, one bar a card: every
writable card under `/media`, once each, the one holding the ROM folder first
(the read-only boot partition is left out). A card Liner Notes filled goes by
its name and colour from Storage, with a link to its page. A bar turns amber at
90% and red at 98%.

### What suits a device

Each game page has a **What it needs** panel: what the game needs to be
played, whatever you play it on. A light gun, a keyboard, a number keypad, two
screens, a touchscreen, a paddle or trackball, two sticks, a microphone. Each
is either *needed* (Duck Hunt can't be played without its Zapper) or *works
with it* (Lemmings supports the SNES mouse and plays fine on a pad). The facts
come from:

- **the system**: ColecoVision, Atari 5200, Jaguar and Intellivision games
  start out needing their keypad, computer games a keyboard, Nintendo 64 games
  a stick and the C buttons, DS games both screens and the touchscreen;
- **MAME's machine list**, for arcade and Neo Geo games: the controls of every
  machine and whether its monitor was turned on its side. Checked once a month
  (one request to GitHub's API) and downloaded (about 20 MB) only when MAME
  has published a release since;
- **English Wikipedia's categories**: "NES Zapper-required games" and
  "-compatible games", the same for the Super Scope and the SNES mouse, and
  broader ones for light gun games, twin-stick shooters and microphone games.
  Light gun games in general only count as *works with it*, since a category
  covers every port of a game and Lethal Enforcers plays on a Mega Drive pad.
  About twenty requests a month;
- **you**: **Change** on the panel sets or clears any of them for that game.

A device's **Model** says what it has. Pick a known handheld (the Anbernic
H700 family: RG40XXV, RG40XXH, RG CubeXX, RG35XX H, Plus and SP), or say by
hand how many sticks and screens it has and whether it has a touchscreen,
keyboard, mouse, analog triggers, microphone or motion sensing. A known model
also says which systems its chip can't run (Saturn, GameCube, PS2 and
everything newer but the DS) and which
it runs only in part (Nintendo 64, Dreamcast, PSP). The send menu then marks
each device for each game: nothing when it plays fine, *awkward* when
something is stood in for (the stick as a mouse, buttons as a keypad, an
on-screen keyboard), and *won't play* when it can't be (a light gun, a second
screen). A device with no model gets no marks.

**What suits it** on a device lists, system by system, the games that play
fine or awkwardly on it, their size, and how many are left out and why.

### Storage and filling a card

Sending a hundred gigabytes over a handheld's Wi-Fi takes most of a day. A
handheld with two card slots (the RG40XXV and most of the H700 family) can keep
Knulli on the first card and the games on the second, and the second card can
be filled in a computer. Its top folder is what Knulli calls `/userdata`.

The **Storage** page shows the library as the home copy and every card you've
named as an SD card in a crate: its name, size, what it's for and how full it
was when last seen. A card is independent of any handheld; the one it is
*filled for* only decides what belongs on it (everything that suits that
handheld, nothing that won't play there). Cards are never searched for.

**Fill a card** works in Chrome and Edge on a desktop. Put the card in your
computer's reader and pick its top folder. Liner Notes knows a card by a small
label file it writes there, `.liner-notes-card` (it asks first), reads what is
on the card, and copies straight from the library only what is missing or
changed: each game with its box art and screenshot, each folder's
`gamelist.xml`, and the library's BIOS folder as `bios/`. Games on the card
that are no longer in the library are left alone, and so is what the handheld
wrote: favourites and play counts stay in its `gamelist.xml`, and a DOS game
already there keeps its files, saves included (delete its folder to copy it
afresh). Chrome remembers the card, so the next fill is one click to allow.

Two of your folders can go to one folder on the handheld (`mame`,
`mame-libretro` and `fba` all become `mame`). Where they hold a file of the
same name, a card gets the one from the folder with the handheld's name, and a
send that would replace another library game says so instead. Set another
folder for a library folder on the Devices page to have both.

On Linux, Chrome refuses any folder under `/run`, and udisks mounts cards at
`/run/media/<you>/` by default. Have it mount them under `/media` instead with
a udev rule, `/etc/udev/rules.d/60-udisks2-media.rules`, then create `/media`
and plug the card in again:

```
ENV{ID_FS_USAGE}=="filesystem|other|crypto", ENV{UDISKS_FILESYSTEM_SHARED}="1"
```

Firefox and Safari can't write to a folder. For them, and for a first fill of
a hundred gigabytes, `linernotes card` writes the same files as a tar (whole,
each `gamelist.xml` too, so a later fill is better done from a browser):

```sh
# see what would go on it
docker exec liner-notes python3 -m linernotes card 1 --plan
# write it to the card mounted at /run/media/you/CARD
docker exec liner-notes python3 -m linernotes card 1 | tar -x -C /run/media/you/CARD
```

`--skip n64,psx` leaves systems out. Then pick the second card under
Knulli's storage settings.

SteamOS devices are on the roadmap.

## Licences and credit

The code is MIT. What Liner Notes downloads is not its own: Wikipedia text is
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), and every
article on a game page is signed with its title, revision and licence, linking
to the revision it came from. Wikidata is [CC0](https://creativecommons.org/publicdomain/zero/1.0/).

The [monthly pressing](docs/design/shared-data.md), once one is published,
carries what these sources gave, read once for everyone: Wikidata's
catalogue and credits (CC0), Wikipedia's articles (CC BY-SA 4.0),
libretro-database's names and its copy of the dump lists (CC BY-SA 4.0),
No-Intro's lists ([their terms](https://datomatic.no-intro.org/terms.html)),
Redump's (public domain, by [Redump's statement](https://redump.info/about)),
Retool's clone lists (BSD 3-Clause), facts from MAME's machine list, and the
names of libretro-thumbnails' pictures, never the pictures. A pressing's
files are licensed as a whole under CC BY-SA 4.0, since they carry
Wikipedia's text and libretro-database's names; each release's `CREDITS.md`
and `LICENCE.md` list the freer terms of its parts and which version of each
was read. Liner Notes' code, which builds and reads them, stays MIT. IGDB is
never in a pressing. Settings' **Where this comes from** names every source
with its licence and a link, and, with a pressing in use, its month, its
credits and the page for asking that something be taken down. An article
that came in a pressing is still signed with its title, revision and
licence, and adds "from the January 2027 pressing".

Several copies of one game on a system (another release, a tape and a disk,
the disk's second side) are one card on the shelf, the copy with the best
cover, and its page links to the others. **Hide duplicates** on Settings, on by
default, shows them all when turned off; a copy with no cover then shows the
one its twin has.

Collections of disks, as people who traded games kept them, are tidied the same
way. The sides and disks of one set are one card. A collection's numbered disks
(`C64CD'96 Disk 0001` to `4689`) are one card too, which opens the list of them;
a search for what a disk holds still finds the disk. And a disk with nothing on
it but a game you have on another disk is that game's copy, whatever it is
called. Telling a collection's disks needs TOSEC's lists in the DAT folder.

An old Commodore 64 collection often has files somebody copied off a disk one
by one: `1a.p00`, `Taximoda.p00`. Each is a level, a picture or some music of a
game, and few start by themselves. Liner Notes reads the directory of every disk
and tape image (`.d64`, `.d71`, `.d81`, `.t64`), and a loose `.prg`, `.p00` or
`.t64` whose bytes are on a game's disk here goes with that game, listed on its
page, instead of having a card. A whole game that happens to be on another's
disk keeps its own. Nothing is moved or deleted, and **Hide duplicates** shows
these too when turned off. A piece whose disk you don't have stays on the shelf.

Box art and screenshots are first of all whatever your scraper saved; they
stay in your library and are never replaced. Where the library has none, Liner
Notes fills the gap from IGDB (when it is set up) and from
[libretro-thumbnails](https://github.com/libretro-thumbnails) on GitHub: a
box for a game with no cover, a title screen and a snap for a game with no
screenshots, and for games you don't have, a cover and, on their pages, a
title screen and a snap. It looks for each under the ROM file's name first
(libraries and libretro both use No-Intro names), then under the name it
found for the game's Wikidata item; a game you don't have has no ROM, so
only the second. Fetched pictures are
kept in the data folder (`data/art` and `data/boxart`), and a copy goes into
the library for a game that has none while
[writing into the library](#writing-into-your-library) is on; the library's
own pictures always win. **Forget fetched
pictures** on the Settings page deletes both folders' pictures and never
touches the library's; what libretro doesn't have is still remembered, so
GitHub isn't asked for those again, and the rest come back as pages show them
and as the background fills them in.

Frames from [Picture Disc](https://github.com/Deep-Cuts/picture-disc) come
after the library's own pictures and before fetched ones. Picture Disc runs
games headless and keeps their title screens and gameplay, keyed by the sha1 of
the file it ran. These are real screenshots, captured automatically from the
games. Software suggests which ones to show, and a person checks every picture
before it's published. Liner Notes reads them from `frames/` in the data
folder, laid out as an extracted frames release: `index.tsv` (Picture Disc's
index, format 1) and
`<system>/<sha1>/<take>.png`. A game whose file has the same sha1 shows its
title screen and gameplay frames after the library's own screenshots, rank 1
first, and libretro-thumbnails is not asked for a slot a frame fills; a card
with no box shows the title screen. The files of the systems the index covers
are hashed once in the background, at the lowest priority (a game page hashes
its own small file at once), and the index is read again when it changes.
Games you don't have show frames too: their pages, dump-only pages, cards,
hidden gems and the spotlight find a game's takes through its dumps in the
dump lists (its best dump with any), or through the title the pressing filed
them under. The monthly
pressing fills the folder; takes put there by hand stay, and a hand-made
folder's `zx` takes are read as the ZX Spectrum's.

Liner Notes is polite to GitHub too. Every request names Liner Notes, its
version and this page in its User-Agent. The kinds of picture chosen during
setup are for games in your library: a kind switched off is never asked for,
the library's own pictures still show, and so do any of that kind fetched
before. Pictures for games you don't have (Discover's covers, and the title
screen and snap on their pages) are fetched either way, when a page shows
them or when the game came out on this day. A picture is fetched when a page
first shows it, at most two at a time; a page waits a couple of seconds for
a turn and four in all, then shows the game's sleeve instead. In the
background the games on this day and the next two come first, box art and
all, since Discover shows them at once. Then title screens and snaps for the
library, best-known games first. Either way it's one picture every two
seconds. Other box art (a quarter to half a megabyte each) waits for a
view. Each picture is fetched once and never again, and each
system's list of names is read once. A picture libretro doesn't have is not
asked for again until you refresh its game, its system or everything (which
reads the list of names again too, and keeps the pictures already here); one that failed
because GitHub couldn't be reached, for ten minutes; one that is damaged or
too large, for a day, then a week, then a month. A 429 from GitHub stops
every fetch to that host for as long as it asks, at least a minute and
longer if it happens again, and the stop holds across a restart (never
longer than it first was, even when the clock is wrong). A picture is only
kept once all of it has arrived. If the data folder won't take a picture (a
full disk, no permission), the event log says so once, and Liner Notes asks
again in ten minutes rather than on every view.

The monthly pressing costs GitHub one request a month for its index, on a
day each install picks between the 3rd and the 6th, then one download for
each changed file of your systems, one at a time through the same gate as
the pictures. While none is published that one request comes back empty and
nothing else is sent. Trouble is said once in the event log and waited out:
ten minutes, doubling up to a day, while GitHub can't be reached; a day, a
week, then a month for a file that doesn't match its hash. Meanwhile Liner
Notes reads the sources itself as before.

Pictures from libretro-thumbnails (volunteers, MobyGames, Fandom) and
[IGDB](https://www.igdb.com). Game art belongs to its publishers. Frames
are credited where they show: captured by
[Picture Disc](https://github.com/Deep-Cuts/picture-disc) from a verified dump
(or from this same file, for one no dump list names yet, or from a dump of it,
on the page of a game you don't have); the game and its screens belong to
their publisher.

Liner Notes reads from a few sources, but many more people keep games'
history, so a game page also sends you to them. **Go further** links
straight to the game's page on about thirty sites, picked by hand from the
ids Wikidata holds for games ([`linernotes/further.py`](linernotes/further.py)):
community databases such as Lemon 64, Hall of Light, ZXDB and CPC-Power,
magazine archives, preservation projects and speedrun and achievement sites.
These are links only; no site is ever fetched. Shops, sites that are gone
and sites that hand out game files (My Abandonware, Abandonia,
Abandonware-France, Gamebase64 and the like) are left out. Each id is
Wikidata's, so a missing or wrong one is fixed there, for everyone. A game
whose credits were read before a site joined the list reads them again the
next time its page is opened: one request, not a new pass over the library.

The years, makers and genres for games you don't have, and the names of
computer games, come from
[libretro-database](https://github.com/libretro/libretro-database),
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), credited
under every search that shows them. Liner Notes reads one file per system in
your library (`rdb/<system>.rdb`, from a few kilobytes to 15 MB for the ZX
Spectrum) once its Wikidata catalogue has been read, through the same gate as
the pictures, and again a month later or when you refresh. A file GitHub
refuses is asked for again after a day, then a week, then a month. The dumps
of one game become one name per system; prototypes, demos, hacks and pirate
copies are left out. A name joins the Wikidata game it is a name of: by its
label, its aliases, or its names in other languages ("Rockman 4", "Sangokushi
II"), however its long vowels are written ("Kōbōki", "Koubouki"), without a
"Rev 1", or by its main title when only one game can have it ("Dragon Quest
V - Tenkuu no Hanayome") and, in English, the game gives that title no other
subtitle ("Quest - Brian's Journey" is not Quest: Fantasy Challenge); of two
games, the one released where the dumps were sold, then the one from the same
year. A game takes all its names, so its Japanese release counts toward the
languages it came out in. A game no dump is joined to goes by where Wikidata
says it was released.

The same pass reads each followed console's and handheld's verified dump
lists from libretro-database's `metadat/` folder (see
[Which games came out where](#which-games-came-out-where)): every dump's
name, size, hashes and serial, grouped into games by the system's Retool
clone list, with years and makers from its `rdb`. On those systems, and on
the arcade, search finds the names of these games instead of the `rdb`'s,
which also carries hacks, pirate carts and bad dumps. The lists are
[No-Intro's](https://no-intro.org), free to use and publish for any lawful
purpose with no attribution required
([their terms](https://datomatic.no-intro.org/terms.html)), and
[Redump's](https://redump.info), which [Redump states](https://redump.info/about)
is public domain. An install reads them itself or takes them from the
monthly pressing, and shares nothing it read; a game page names the list its
dumps come from.

What arcade machines need, and which arcade and Neo Geo games there are,
come from MAME's own machine list (`-listxml`, in every
[MAME release](https://github.com/mamedev/mame/releases), GPL-2.0 or
later), and what console games need partly from English Wikipedia's
categories. Only the controls, screens, names, years and makers are kept, in
the database. The enhancement chips of Super NES games libretro-database
doesn't list come from MAME's list of Super NES carts (`hash/snes.xml`,
CC0), kept as a small table in `linernotes/boardchips.py`.

A set merge and the dump lists read the system's clone list from
[Retool's clone lists](https://github.com/unexpectedpanda/retool-clonelists-metadata)
(BSD 3-Clause), which group a game's titles across regions. It is kept in
the data folder (`clonelists/`) and read again after a month; a merge waits
when the list can't be read and none is kept.

This repository holds no ROMs and no game art. Tests use headers built in code,
one Wikipedia article (Tennis for Two, with attribution in
[tests/fixtures](tests/fixtures/README.md)) and Wikidata results for the
PDP-1's games. The hero shows Spacewar! and Tennis for Two; Comet Garden,
Lantern Moth and Orbit Relay are made up.

## Roadmap

- **SteamOS devices.**
- **Corrections.** A Wikidata game can be corrected on your own install
  now (**Something wrong?**), each fix shared where the mistake was made
  (**Share**), dumps joined to the wrong item or none are set right from
  their pages or a system's, and the shared list carries what no source
  takes; a pin on a verified dump corrects that dump too
  ([the design](docs/design/corrections.md)). Corrections are also what
  make the [monthly pressing](docs/design/shared-data.md) safe to share: a
  mistake in it is set right on each install by the same correction that
  sets right a first-hand read, so a shared dataset no longer hands
  Wikidata's mistakes to every install.
- More cartridge formats (PC Engine, WonderSwan, Neo Geo Pocket).

## Development

```sh
make test    # unit tests, no network
make check   # tests, byte-compile, and a syntax check of the page script
make hero    # regenerate docs/assets/hero.svg
```

The tests never use the network and wait for a test's background jobs
before its temporary folder goes (`tests/offline.py`), so they pass the same
on a slow CI runner. Turn on the pre-push hook once per clone with
`git config core.hooksPath .githooks`: it runs `make check` and the hero
check on Python 3.11, the oldest supported, and needs
[uv](https://docs.astral.sh/uv/) or a `python3.11`.

## License

[MIT](LICENSE)
