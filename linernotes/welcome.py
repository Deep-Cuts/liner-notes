"""The first run: a few questions before Liner Notes reads anything from the web.

The page asks them at ``#/welcome``: who to name as the contact, which
systems to read first, which kinds of picture to fetch, and then says how
long the first reading will take. ``setup_done`` (a setting) says whether
that has been done. Until it has, every page offers to "Finish setting up",
and the schedule neither starts the history sync nor fills pictures in the
background; a page view, a pin or "Gather history now" still work.

``setup_done`` is decided once, the first time a version that knows it
starts (``settle``), when the service opens the database and before its
first library read. A new install's database is empty then, so anything in
it at all (a game from an earlier library read, a fetched picture, a device,
an event in the log, a setting someone saved) means an earlier version used
it: that install is marked done and never sees the questions.

Setup also ends (``finish``) without the last screen when a contact is saved
on Settings, or when a history sync runs to its end, from Settings or the
command line, so a new install never waits on questions nobody is looking at.
"""

from __future__ import annotations

import math

from . import art, copies, follow, history, systems
from .wiki import client as wclient

# A first sync, measured: about 5,700 requests for a library of 15,000 games (catalogues, credits 50
# at a time, then one request per article), which took 2 to 2.5 hours at one request a second.
REQUESTS_PER_GAME = 5700 / 15000
SLOW = 1.4  # the pauses after slow requests and retries: 5,700 requests at 1 s took about 2.2 h
# Exploring a system reads its whole catalogue: credits 50 at a time and an article for each game
# that has one, about half of them (counted on 2026-12-14 in the SNES, C64 and PlayStation lists).
REQUESTS_PER_CATALOGUE_GAME = 0.6
# Games with a year in each system's Wikidata catalogue, counted on one install on 2026-12-14: what a
# system picked to explore is guessed to hold before its catalogue has been read.
CATALOGUE_GAMES = {
    "nes": 1164, "snes": 1350, "n64": 399, "gb": 462, "gbc": 375, "gba": 847, "gamecube": 648,
    "megadrive": 977, "mastersystem": 242, "gamegear": 158, "sega32x": 34, "segacd": 147, "saturn": 482,
    "dreamcast": 406, "psx": 1920, "ps2": 2674, "psp": 1008, "pcengine": 320, "atari2600": 342,
    "atari5200": 58, "atari7800": 23, "lynx": 40, "jaguar": 43, "colecovision": 93, "ngpc": 36,
    "neogeo": 138, "arcade": 1737, "zxspectrum": 1469, "c64": 2362, "amiga": 1609, "apple2": 29,
    "dos": 2286,
    # Counted by a query of the same shape on 2026-12-15, when these systems joined.
    "nds": 1567, "3ds": 767, "wii": 1641, "wiiu": 851, "xbox": 989, "xbox360": 1936, "ps3": 2071,
    "vita": 907,
}
CATALOGUE_GUESS = 150  # for a system not counted there
# What a system the monthly pressing covers still asks of Wikimedia, as a share of a first-hand read:
# games matched outside its catalogue and articles newer than it. An estimate, from the pressing's
# design (docs/design/shared-data.md, section 6: about 300 requests where a first sync sent 5,700).
PRESSED_SHARE = 300 / 5700


def used_before(store) -> bool:
    """Whether this database was in use before: any row in any table, or any setting saved.
    Only true before the first library read of this start (see ``settle``)."""
    if store.one("SELECT 1 AS x FROM settings WHERE key != 'setup_done' LIMIT 1"):
        return True
    rows = store.all("SELECT name, sql FROM sqlite_master WHERE type = 'table' "
                     "AND name NOT LIKE 'sqlite_%' AND name != 'settings'")
    # A search index (a virtual table) keeps rows of its own in its shadow tables from the start.
    index = [r["name"] for r in rows if (r["sql"] or "").upper().startswith("CREATE VIRTUAL TABLE")]
    tables = [r["name"] for r in rows if not any(r["name"] == v or r["name"].startswith(v + "_") for v in index)]
    return any(store.one(f'SELECT 1 AS x FROM "{t}" LIMIT 1') for t in tables)


def settle(store) -> bool:
    """Decide ``setup_done`` the first time, and keep that answer: a new install that has since
    matched games or saved a contact during setup is still a new install until setup ends."""
    if store.setting("setup_done") is None:
        store.set_setting("setup_done", used_before(store))
    return done(store)


def done(store) -> bool:
    return store.setting("setup_done", True) is not False


def finish(store) -> None:
    """Setup is over: the schedule may read from the web on its own."""
    if not done(store):
        store.set_setting("setup_done", True)
        store.log("history", "Setup is finished: history and pictures now come on their own.")


def library_systems(store) -> list[dict]:
    """The library's systems that Wikidata can be asked about, best known first.

    Fame is how many Wikipedias write about the system's games in this
    library, added up (``catalog.links``). Before any catalogue has been read
    every system has none, and the one with the most games comes first.
    """
    chosen = history.first_systems(store)
    rows = store.all(f"""SELECT g.system, COUNT(*) AS games, COALESCE(SUM(c.links), 0) AS fame
                        FROM games g LEFT JOIN matches m ON m.key = g.key
                        LEFT JOIN catalog c ON c.system = g.system AND c.qid = m.qid
                        WHERE g.hidden = 0{copies.shown_sql(store)} GROUP BY g.system""")
    out = []
    for r in rows:
        s = systems.get(r["system"])
        if not s or not s.platforms:
            continue
        out.append({"id": s.id, "name": s.name, "short": tile_name(s), "year": s.year, "era": era(s),
                    "games": r["games"], "fame": r["fame"], "first": s.id in chosen})
    out.sort(key=lambda s: (-s["fame"], -s["games"], s["name"]))
    return out


# The setup's timeline of systems: a column for each era, oldest first. Consoles fall into one by
# year; arcades, home computers and handhelds keep columns of their own.
ERAS = (("early", "Arcades and early days"), ("computers", "Home computers"), ("8bit", "The 8-bit years"),
        ("16bit", "The 16-bit years"), ("pocket", "In your pocket"), ("3d", "3D arrives"),
        ("hd", "Motion and HD"))
ERA_OF = {"sega32x": "16bit", "segacd": "16bit"}  # add-ons to a 16-bit console, whatever their year
TILE_NAMES = {"nes": "NES", "snes": "Super NES", "psx": "PlayStation", "psp": "PSP", "vita": "Vita"}


def era(s) -> str:
    """Which column of the setup's timeline a system sits in (``ERAS``)."""
    if s.id in ERA_OF:
        return ERA_OF[s.id]
    if s.kind == "arcade":
        return "early"
    if s.kind == "computer":
        return "computers"
    if s.kind == "handheld":
        return "pocket"
    return "early" if s.year < 1983 else "8bit" if s.year < 1987 else "16bit" if s.year < 1993 \
        else "3d" if s.year < 2005 else "hd"


def tile_name(s) -> str:
    """A name short enough for a tile: the first of "Mega Drive / Genesis", and the names players use."""
    return TILE_NAMES.get(s.id) or s.name.split(" / ")[0]


def readable_games(store) -> int:
    """Games in the library on a system Wikidata can be asked about."""
    return sum(r["games"] for r in store.all(
        "SELECT system, COUNT(*) AS games FROM games WHERE hidden = 0 GROUP BY system")
        if (s := systems.get(r["system"])) and s.platforms)


def history_requests(store, only: list[str] | None = None, pressed=()) -> int:
    """About how many requests to Wikimedia the library still needs before every game is read, or
    every game of the systems in `only`.

    A system whose catalogue hasn't been read counts at the measured rate per
    game, and at ``PRESSED_SHARE`` of it when the pressing covers it (`pressed`,
    before it is merged). For the rest: one request per article not yet read, and one per 50
    matched items whose credits haven't come.
    """
    if only is not None and not only:
        return 0
    catalogued = {r["system"] for r in store.all("SELECT system FROM catalog_state")}
    within = "" if only is None else f" AND g.system IN ({','.join('?' * len(only))})"
    args = () if only is None else tuple(only)
    n = 0
    for r in store.all("SELECT system, COUNT(*) AS games FROM games g WHERE hidden = 0" + within
                       + " GROUP BY system", args):
        s = systems.get(r["system"])
        if s and s.platforms and r["system"] not in catalogued:
            n += math.ceil(r["games"] * REQUESTS_PER_GAME * (PRESSED_SHARE if r["system"] in pressed else 1))
    n += store.one("""SELECT COUNT(DISTINCT c.enwiki) AS n FROM games g
                      JOIN matches m ON m.key = g.key
                      JOIN catalog c ON c.system = g.system AND c.qid = m.qid
                      WHERE g.hidden = 0 AND COALESCE(c.enwiki, '') != ''
                        AND c.enwiki NOT IN (SELECT title FROM articles)""" + within, args)["n"]
    credits = store.one("""SELECT COUNT(DISTINCT m.qid) AS n FROM matches m
                           LEFT JOIN items i ON i.qid = m.qid
                           WHERE m.qid IS NOT NULL AND i.qid IS NULL"""
                        + ("" if only is None else " AND m.key IN (SELECT g.key FROM games g WHERE g.hidden = 0"
                           + within + ")"), args)["n"]
    return n + math.ceil(credits / 50)


def explore_requests(store, only: list[str] | None = None, pressed=()) -> int:
    """About how many requests to Wikimedia the systems picked to explore (follow.picked, or those
    of `only`) still need: their catalogues and, for each game, its credits (50 to a request) and its
    article. A catalogue not read yet counts by its guessed size (``CATALOGUE_GAMES``)."""
    ids = [s for s in follow.picked(store) if only is None or s in only]
    if not ids:
        return 0
    catalogued = {r["system"] for r in store.all("SELECT system FROM catalog_state")}
    n = sum(math.ceil((1 + CATALOGUE_GAMES.get(s, CATALOGUE_GUESS) * REQUESTS_PER_CATALOGUE_GAME)
                      * (PRESSED_SHARE if s in pressed else 1))
            for s in ids if s not in catalogued)
    read = [s for s in ids if s in catalogued]
    if read:
        due, titles = history.explore_todo(store, read)
        n += math.ceil(len(due) / 50) + len(titles)
    return n


def estimate(store, interval: float, ceiling: int = wclient.DAILY_CEILING, pressed=()) -> dict:
    """How long the first reading takes at this pace, and the background's pictures at theirs: numbers,
    and the words the page shows.

    `interval` is the idle pace (the setting): a first sync mostly runs while
    nobody is using the page, so the 3 s it slows to meanwhile is left out.
    Past `ceiling` background requests a day the rest wait for the next, so
    ``days`` says over how many days the reading spreads: the more of the
    days its length takes and the days the ceiling allows (1 when it fits);
    ``ceiling_days`` is the second, so the page can say why. `pressed` are the systems this month's
    pressing covers: their reading counts only what the pressing lacks."""
    pressed = set(pressed)
    explore = explore_requests(store, pressed=pressed)
    requests = history_requests(store, pressed=pressed) + explore
    seconds = requests * max(float(interval), 0.0) * SLOW
    ceiling_days = max(1, math.ceil(requests / ceiling)) if ceiling > 0 else 1
    days = max(ceiling_days, math.ceil(seconds / 86400))
    kinds = art.background(store)
    pictures = len(art.order(store, kinds)) * len(kinds) if kinds else 0
    picture_seconds = pictures * art.PACE
    # The systems read first, on their own: what the reader gets before the rest begins.
    chosen = [s for s in history.first_systems(store)
              if (sy := systems.get(s)) and sy.platforms]
    first = history_requests(store, chosen, pressed)
    first_seconds = first * max(float(interval), 0.0) * SLOW
    return {"requests": requests, "seconds": round(seconds), "says": rough(seconds),
            "first": {"systems": chosen, "requests": first, "says": rough(first_seconds)},
            "days": days, "ceiling_days": ceiling_days, "ceiling": ceiling,
            "readable": readable_games(store),
            "explore": {"systems": follow.picked(store), "requests": explore,
                        "says": rough(explore * max(float(interval), 0.0) * SLOW)},
            "pictures": pictures, "picture_kinds": kinds, "picture_seconds": round(picture_seconds),
            "pictures_say": rough(picture_seconds)}


def rough(seconds: float) -> str:
    """A length of time as a person would say it, never more exact than it can be. Numbers are
    digits, as everywhere else on the page."""
    if seconds <= 0:
        return "no time"
    if seconds < 120:
        return "a minute or two"
    minutes = max(5, 5 * round(seconds / 300))
    if minutes < 60:
        return f"about {minutes} minutes"
    hours = round(seconds / 3600)
    if hours <= 1:
        return "about an hour"
    if hours < 36:
        return f"about {hours} hours"
    return f"about {max(2, round(seconds / 86400))} days"
