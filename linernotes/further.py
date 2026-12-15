"""Go further: the sites that know a game, linked straight to its page there.

Wikidata keeps, for many games, their ids on other sites: Lemon 64 for a C64
game, Hall of Light for an Amiga one, ZXDB for the Spectrum, MobyGames for
nearly anything. A game's page links to each site in ``SITES`` that has an id
for it and suits its system, grouped by what a visit is good for and with a
line saying what the site is, so people find their way to these sites and
help them grow. Liner Notes never fetches any of them: these are links only.

The list is kept by hand, from the ids Wikidata holds most often for games on
older systems (counted on 2026-12-15). Left out: sites that are gone, shops,
sites whose former id scheme has a current one, and sites that hand out game
files (My Abandonware, Abandonia, Abandonware-France, Gamebase64 and the like):
Liner Notes points nobody at downloads.

Where a site has no id for the game, a search there stands in, for a few sites
worth it (``searches``). The Cutting Room Floor has no id in Wikidata, so its
search is always there.
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass

# The groups, in the order the page shows them.
GROUPS = (
    ("story", "Its story and reviews"),
    ("versions", "Credits, versions and scans"),
    ("running", "Keeping it running"),
    ("playing", "Guides, speedruns and achievements"),
)

ATARI = frozenset({"atari2600", "atari5200", "atari7800", "lynx", "jaguar", "atari800", "atarist"})
ARCADE = frozenset({"arcade", "neogeo"})


@dataclass(frozen=True)
class Site:
    label: str
    props: tuple[str, ...]  # Wikidata properties holding its id, the current scheme first
    url: str  # the game's page, with {} for the id (from the property's formatter URL, P1630)
    about: str  # one line on what a visit gives you
    group: str
    fits: frozenset[str] | None = None  # the systems it covers; None: every system


def _on(*systems: str) -> frozenset[str]:
    return frozenset(systems)


# Within a group, the sites made for one machine come before the general ones: on a C64 game,
# Lemon 64 before Giant Bomb.
SITES: tuple[Site, ...] = (
    # Its story and reviews
    Site("Lemon 64", ("P4816",), "https://www.lemon64.com/?game_id={}",
         "The C64 community's database, with reviews, comments and ratings.", "story", _on("c64")),
    Site("C64-Wiki", ("P11129",), "https://www.c64-wiki.de/wiki/{}",
         "A German wiki of the C64's games and the people who made them.", "story", _on("c64")),
    Site("Hall of Light", ("P4671",), "https://amiga.abime.net/{}",
         "The Amiga's games one by one: credits, box scans and magazine reviews.", "story", _on("amiga")),
    Site("Lemon Amiga", ("P4846",), "https://www.lemonamiga.com/games/details.php?id={}",
         "Lemon 64's Amiga sibling: reviews, comments and screenshots.", "story", _on("amiga")),
    Site("Atari Legend", ("P4858",), "https://www.atarilegend.com/games/games_detail.php?game_id={}",
         "The Atari ST community's site, with reviews, interviews and credits.", "story", _on("atarist")),
    Site("CPC Zone", ("P13299",), "https://www.cpcwiki.eu/zone/game/{}/default.htm",
         "The CPC Wiki's games database, with ratings and reviews.", "story", _on("amstradcpc")),
    Site("CPCRulez", ("P5780",), "https://cpcrulez.fr/GamesTest/{}.htm",
         "What the magazines of the day wrote about CPC games, in French.", "story", _on("amstradcpc")),
    Site("Killer List of Videogames", ("P2858",), "https://www.arcade-museum.com/game_detail.php?game_id={}",
         "The Museum of the Game's arcade list: cabinets, flyers and players' memories.", "story", ARCADE),
    Site("Gaming-History", ("P4806",), "https://www.arcade-history.com/?page=detail&id={}",
         "Arcade history machine by machine: versions, hardware and trivia.", "story", ARCADE),
    Site("Kultboy", ("P10850",), "https://www.kultboy.com/testbericht-uebersicht/{}/",
         "Reviews from German magazines of the 80s and 90s, with their scores.", "story"),
    Site("Giant Bomb", ("P14470",), "https://giantbomb.com/wiki/{}",
         "A community wiki of games, the people behind them and their ideas.", "story"),
    Site("VideoGameGeek", ("P7591",), "https://videogamegeek.com/videogame/{}",
         "Players' ratings, forums and collections, from the BoardGameGeek family.", "story"),
    # Credits, versions and scans
    Site("Spectrum Computing", ("P4705",), "https://spectrumcomputing.co.uk/entry/{}",
         "ZXDB, the Spectrum's archive: every release, inlay, review and credit.", "versions",
         _on("zxspectrum", "samcoupe")),
    Site("CPC-Power", ("P4847",), "https://www.cpc-power.com/index.php?page=detail&num={}",
         "The CPC's archive of releases, with box and manual scans.", "versions", _on("amstradcpc")),
    Site("Atarimania", ("P4859",), "https://www.atarimania.com/pgesoft.awp?version={}",
         "Atari games release by release, with box, manual and media scans.", "versions", ATARI),
    Site("NES Directory", ("P13331",), "https://nesdir.github.io/{}.html",
         "Every NES cartridge by region, with photos of its box and label.", "versions", _on("nes")),
    Site("Arcade Database", ("P2451",), "https://adb.arcadeitalia.net/dettaglio_mame.php?game_name={}&lang=en",
         "The MAME set in detail: hardware, controls, flyers and history.", "versions", ARCADE),
    Site("MobyGames", ("P11688", "P1933"), "https://www.mobygames.com/game/{}",
         "Credits for every release, with covers, screenshots and reviews.", "versions"),
    Site("IGDB", ("P5794",), "https://www.igdb.com/games/{}",
         "Twitch's game database: releases, companies and versions.", "versions"),
    Site("OGDB", ("P7564",), "https://ogdb.eu/index.php?section=title&titleid={}",
         "The Online Games-Datenbank: every release and edition, in German.", "versions"),
    # Keeping it running
    Site("WHDLoad", ("P12225",), "https://www.whdload.de/games/{}.html",
         "Installs it to an Amiga's hard drive, and lists the versions it supports.", "running", _on("amiga")),
    Site("OpenRetro", ("P7683",), "https://openretro.org/game/{}",
         "FS-UAE's game database: the settings each version runs best with.", "running", _on("amiga")),
    Site("Software Preservation Society", ("P7516",), "https://www.softpres.org/?id=:games&gameid={}",
         "Preserves the original disks bit for bit, copy protection and all.", "running",
         _on("amiga", "atarist")),
    Site("DOSBox Compatibility", ("P11572",), "https://www.dosbox.com/comp_list.php?showID={}",
         "Whether it runs in DOSBox, and what to set.", "running", _on("dos")),
    Site("PCGamingWiki", ("P6337",), "https://www.pcgamingwiki.com/wiki/{}",
         "Fixes and settings for playing it on a computer today.", "running", _on("dos", "macintosh")),
    Site("Lutris", ("P7597",), "https://lutris.net/games/{}/",
         "Installers for playing it on Linux.", "running", _on("dos")),
    # Guides, speedruns and achievements
    Site("GameFAQs", ("P4769",), "https://gamefaqs.gamespot.com/-/{}-",
         "Players' walkthroughs, maps and cheats.", "playing"),
    Site("speedrun.com", ("P6783",), "https://www.speedrun.com/{}",
         "Speedruns, records and the routes behind them.", "playing"),
    Site("RetroAchievements", ("P11393",), "https://retroachievements.org/game/{}",
         "Achievements set by players, for playing it under emulation.", "playing"),
    Site("HowLongToBeat", ("P2816",), "https://howlongtobeat.com/game/{}",
         "How long it takes to finish, from players' own times.", "playing"),
)

# Every property whose ids are kept from Wikidata (wikidata.facts_of).
PROPS = tuple(dict.fromkeys(p for s in SITES for p in s.props))

# Characters an id keeps as they are in a link: a wiki's "Games/Rick_Dangerous" or "FTL:_Faster_Than_Light".
_SAFE = "/:_-.~()!,'"


def fits(site: Site, system: str) -> bool:
    return site.fits is None or system in site.fits


def _id(prop: str, ids: dict, on: dict, platforms: tuple[str, ...]) -> str:
    """The game's id under `prop`: the one Wikidata gives for this system's platform when it gives
    one per platform (GameFAQs has a page per platform), else the first."""
    per = on.get(prop) or {}
    for p in platforms:
        if per.get(p):
            return per[p]
    return ids.get(prop) or ""


def links(data: dict | None, system: str, title: str, platforms: tuple[str, ...] = ()) -> dict:
    """What "Go further" shows for a game on `system`: ``{"groups": [{id, label, sites: [{label,
    url, about}]}], "searches": [{label, url}]}``. `data` is the item's stored facts (its
    ``identifiers`` and ``identifiers_on``), None when there is no item; `title` is searched for
    where a site has no id; `platforms` are the system's Wikidata platforms."""
    ids = (data or {}).get("identifiers") or {}
    on = (data or {}).get("identifiers_on") or {}
    found: dict[str, list[dict]] = {}
    have: set[str] = set()
    for site in SITES:
        if not fits(site, system):
            continue
        value = next((v for v in (_id(p, ids, on, platforms) for p in site.props) if v), "")
        value = str(value).strip()
        if not value:
            continue
        have.add(site.label)
        found.setdefault(site.group, []).append(
            {"label": site.label, "url": site.url.format(urllib.parse.quote(value, safe=_SAFE)),
             "about": site.about})
    groups = [{"id": g, "label": label, "sites": found[g]} for g, label in GROUPS if g in found]
    return {"groups": groups, "searches": searches(title, system, have)}


def searches(title: str, system: str, have: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """Searches on the sites worth one, where the game has no id there (`have`, by label)."""
    q = urllib.parse.quote(title or "")
    out = []
    if "MobyGames" not in have:
        out.append({"label": "MobyGames", "url": "https://www.mobygames.com/search/?q=" + q})
    if system == "zxspectrum" and "Spectrum Computing" not in have:
        out.append({"label": "Spectrum Computing", "url": "https://spectrumcomputing.co.uk/list?title=" + q})
        out.append({"label": "ZXInfo", "url": "https://zxinfo.dk/search/" + q})
    # Never fetched: it asks automated clients to stay away.
    out.append({"label": "The Cutting Room Floor", "url": "https://tcrf.net/index.php?search=" + q})
    return out
