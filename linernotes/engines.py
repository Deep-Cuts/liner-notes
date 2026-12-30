"""Built with: the engines games were made on, from Sierra's AGI and LucasArts' SCUMM to RenderWare and
Unreal, and your games that used each.

The engines are a hand-kept list, each with a few lines on what it did, its Wikidata items and the
Wikipedia categories that list its games ("SCUMM games"). A game was built with one when its
Wikidata item names it as its engine (P408) or its article sits in one of those categories. Most
games of the 8- and 16-bit years ran on code their studio wrote for them alone, so an engine tells
a band only with MIN_GAMES of yours. A category or an item speaks of a game on every machine at once,
so a copy of yours counts only on a machine the engine ran on, from the year it was made: the Game
Boy Advance version of a RenderWare game was written anew.

``read`` reads the categories in the background, every REFRESH, and keeps what it finds in
``article_tags`` as ``engine:{id}`` against the article's title, and how many games each category
lists in all, so a card can tell how many of them are yours. The rest reads the database only.
"""

from __future__ import annotations

import hashlib
import json
import re
import time

from . import bands, follow, history, spotlight
from .wiki import client as wclient

ENGINES: list[dict] = [
    {"id": "zmachine", "systems": ["apple2", "atari800", "atarist", "amiga", "c64", "dos", "macintosh", "msx", "amstradcpc", "coco"], "name": "Z-machine", "maker": "Infocom", "year": 1979, "title": "Z-machine",
     "qids": ["Q135811"], "cats": [],
     "text": "Infocom's imaginary computer: each text adventure was written once for it, and a small interpreter for each real machine let Zork run on dozens of computers."},
    {"id": "agi", "systems": ["dos", "amiga", "atarist", "apple2", "macintosh"], "name": "AGI", "maker": "Sierra On-Line", "year": 1984, "title": "Adventure Game Interpreter",
     "alias": ["Adventure Game Interpreter"], "qids": ["Q379944"], "cats": ["Adventure Game Interpreter games"],
     "text": "Sierra built it for King's Quest (1984) on IBM's PCjr: a typed parser and drawn scenes the hero could walk behind. Sierra's adventures ran on it until SCI took over at the end of the decade."},
    {"id": "filmation", "systems": ["zxspectrum", "amstradcpc", "msx"], "name": "Filmation", "maker": "Ultimate Play the Game", "year": 1984, "title": "Filmation (game engine)",
     "qids": ["Q5449045"], "cats": [],
     "text": "Ultimate's engine for Knight Lore (1984): rooms seen from an isometric angle, with objects to push, stack and climb. It started a wave of isometric adventures on home computers."},
    {"id": "macventure", "systems": ["macintosh", "amiga", "atarist", "dos", "apple2"], "name": "MacVenture", "maker": "ICOM Simulations", "year": 1985, "title": "MacVenture",
     "qids": ["Q6722149"], "cats": [],
     "text": "ICOM Simulations' point-and-click engine for the Macintosh: Déjà Vu (1985), Uninvited and Shadowgate, later brought to the NES."},
    {"id": "scumm", "systems": ["c64", "apple2", "dos", "amiga", "atarist", "macintosh", "pcengine", "segacd"], "name": "SCUMM", "maker": "Lucasfilm Games", "year": 1987, "title": "SCUMM",
     "alias": ["Script Creation Utility for Maniac Mansion"], "qids": ["Q836102"], "cats": ["SCUMM games"],
     "text": "The Script Creation Utility for Maniac Mansion: Ron Gilbert and Aric Wilmunder's system let designers write scenes instead of code. It ran LucasArts' adventures from Maniac Mansion (1987) to The Curse of Monkey Island (1997)."},
    {"id": "freescape", "systems": ["zxspectrum", "amstradcpc", "c64", "amiga", "atarist", "dos"], "name": "Freescape", "maker": "Incentive Software", "year": 1987, "title": "Freescape",
     "qids": ["Q4038995"], "cats": ["Freescape games"],
     "text": "Incentive Software's engine for solid 3D worlds on 8-bit computers, explored at your own pace: Driller (1987), Dark Side and Castle Master."},
    {"id": "sci", "systems": ["dos", "amiga", "atarist", "macintosh"], "name": "SCI", "maker": "Sierra On-Line", "year": 1988, "title": "Sierra Creative Interpreter",
     "alias": ["Sierra Creative Interpreter", "Sierra's Creative Interpreter"], "qids": ["Q1066923"], "cats": [],
     "text": "Sierra's successor to AGI: sharper pictures, music for the new sound cards and, from 1990, the mouse. King's Quest IV (1988) was the first; Sierra used it into the late 1990s."},
    {"id": "goldbox", "systems": ["dos", "amiga", "c64", "apple2", "atarist", "macintosh"], "name": "Gold Box", "maker": "SSI", "year": 1988, "title": "Gold Box",
     "qids": ["Q1534570", "Q114663346"], "cats": ["Gold Box"],
     "text": "SSI's engine for the official Advanced Dungeons & Dragons games, named for their gold boxes: Pool of Radiance (1988) and a run of games on the same rules."},
    {"id": "wolf3d", "systems": ["dos", "macintosh", "snes", "jaguar"], "name": "Wolfenstein 3D engine", "maker": "id Software", "year": 1992, "title": "Wolfenstein 3D engine",
     "qids": ["Q4020662"], "cats": ["Wolfenstein 3D engine games"],
     "text": "Ray casting through a grid of flat walls, all one height, fast enough for the PCs of 1992. It also ran Spear of Destiny, and others licensed it for Rise of the Triad and Super 3D Noah's Ark."},
    {"id": "virtualtheatre", "systems": ["dos", "amiga", "atarist"], "name": "Virtual Theatre", "maker": "Revolution Software", "year": 1992, "title": "Virtual Theatre",
     "qids": ["Q596572"], "cats": ["Virtual Theatre engine games"],
     "text": "Revolution Software's engine, in which the other characters went about their own business: Lure of the Temptress (1992) and Beneath a Steel Sky."},
    {"id": "rpgmaker", "systems": ["snes", "psx", "ps2", "gba"], "name": "RPG Maker", "maker": "ASCII", "year": 1992, "title": "RPG Maker",
     "qids": ["Q260080"], "cats": ["RPG Maker games"],
     "text": "ASCII's kit for making role-playing games without code, sold in Japan from 1992; it gave many first-time designers their start."},
    {"id": "doom", "systems": ["dos", "macintosh", "jaguar", "sega32x", "psx", "saturn", "n64"], "name": "Doom engine", "maker": "id Software", "year": 1993, "title": "Doom engine",
     "alias": ["id Tech 1"], "qids": ["Q909009"], "cats": ["Doom engine games"],
     "text": "John Carmack's engine for Doom (1993): rooms of any shape and floor height, sorted ahead of time by binary space partitioning so a 386 could draw them fast. id released its source in 1997."},
    {"id": "renderware", "systems": ["ps2", "gamecube", "xbox", "psp", "dreamcast"], "name": "RenderWare", "maker": "Criterion Software", "year": 1993, "title": "RenderWare",
     "qids": ["Q1377750"], "cats": ["RenderWare games"],
     "text": "Criterion Software's middleware, which let one game's code run on the PlayStation 2, the Xbox and the GameCube alike. Grand Theft Auto III and Burnout were built on it; EA bought Criterion in 2004."},
    {"id": "build", "systems": ["dos"], "name": "Build", "maker": "Ken Silverman", "year": 1995, "title": "Build (game engine)",
     "alias": ["Build engine"], "qids": ["Q1003003"], "cats": ["Build (game engine) games"],
     "text": "Ken Silverman wrote it as a teenager: sloped floors, rooms above rooms and mirrors, all from a flat 2D map. Duke Nukem 3D, Shadow Warrior and Blood were built with it."},
    {"id": "quake", "systems": ["dos", "n64"], "name": "Quake engine", "maker": "id Software", "year": 1996, "title": "Quake engine",
     "alias": ["id Tech 2", "id Tech 3", "Quake II engine"], "qids": ["Q181202", "Q13231453", "Q263952"],
     "cats": ["Quake engine games", "Quake II engine games", "Id Tech 3 games"],
     "text": "Whole worlds and models in 3D, with the light worked out ahead of time and baked into the walls: Quake (1996). Its successors, Quake II's engine and id Tech 3, were licensed to many other studios."},
    {"id": "gamebryo", "systems": ["ps2", "gamecube", "xbox", "psp", "xbox360", "ps3", "wii"], "name": "Gamebryo", "maker": "Numerical Design", "year": 1997, "title": "Gamebryo",
     "alias": ["NetImmerse"], "qids": ["Q1196211"], "cats": ["Gamebryo games", "NetImmerse engine games"],
     "text": "Middleware first sold as NetImmerse; Morrowind, Oblivion and Fallout 3 were built on it."},
    {"id": "unreal", "systems": ["ps2", "gamecube", "xbox", "dreamcast", "psp"], "name": "Unreal Engine", "maker": "Epic Games", "year": 1998, "title": "Unreal Engine",
     "qids": ["Q608276", "Q84583653", "Q134576714", "Q13156650"],
     "cats": ["Unreal Engine games", "Unreal Engine 1 games", "Unreal Engine 2 games"],
     "text": "Tim Sweeney's engine for Epic's Unreal (1998), licensed to other studios from the start. Each new version (2 in 2002, 3 in 2006) carried a large share of the industry's games."},
    {"id": "goldsrc", "systems": ["ps2", "dreamcast"], "name": "GoldSrc", "maker": "Valve", "year": 1998, "title": "GoldSrc",
     "qids": ["Q369990"], "cats": ["GoldSrc games"],
     "text": "Valve's engine for Half-Life (1998), grown from the Quake engine; Counter-Strike and Team Fortress Classic ran on it too."},
    {"id": "lithtech", "systems": ["ps2"], "name": "LithTech", "maker": "Monolith Productions", "year": 1998, "title": "LithTech",
     "qids": ["Q213136"], "cats": ["LithTech games"],
     "text": "Monolith's engine, first for Shogo (1998); No One Lives Forever and Tron 2.0 used it."},
]
BY_ID = {e["id"]: e for e in ENGINES}
_BY_QID = {q: e["id"] for e in ENGINES for q in e["qids"]}
MIN_GAMES = 3  # an engine tells a band or a search card with this many of your games
SHOWN = 9
CANDIDATES = 6
REFRESH = 30 * 86400  # the categories are read again after this long
STATE = "engines_read"
API = "https://en.wikipedia.org/w/api.php"
PAGES = 20  # pages of 500 a category may take, at most


def _version() -> str:
    return hashlib.sha1(json.dumps([(e["id"], e["cats"]) for e in ENGINES]).encode()).hexdigest()[:12]


def due(store, now: float | None = None) -> bool:
    """Whether the categories are to be read: never read, read before the list changed, or REFRESH ago."""
    state = store.setting(STATE, {}) or {}
    now = time.time() if now is None else now
    return state.get("version") != _version() or now - (state.get("at") or 0) > REFRESH


def _members(client, cat: str) -> list[str]:
    """The articles in Wikipedia's category `cat` (not its subcategories)."""
    out, cont = [], {}
    for _ in range(PAGES):
        d = client.json(API, {"action": "query", "list": "categorymembers", "cmtitle": f"Category:{cat}",
                              "cmtype": "page", "cmnamespace": "0", "cmlimit": "500", "format": "json",
                              "formatversion": "2", **cont})
        out += [m["title"] for m in (d.get("query") or {}).get("categorymembers", [])]
        if "continue" not in d:
            break
        cont = {"cmcontinue": d["continue"]["cmcontinue"]}
    return out


def read(store, client, stop=None, progress=None) -> dict:
    """Read each engine's categories into ``article_tags``. An engine whose read fails keeps what
    it had. Returns ``{engines}``, how many were read."""
    state = store.setting(STATE, {}) or {}
    known = dict(state.get("known") or {}) if state.get("version") == _version() else {}
    done = 0
    for e in ENGINES:
        if stop is not None and stop.is_set():
            return {"engines": done}
        if not e["cats"]:
            continue
        if progress:
            progress(f"Reading which games were built with {e['name']}")
        try:
            titles = sorted({t for c in e["cats"] for t in _members(client, c)})
        except (wclient.Unavailable, wclient.Stopped):
            raise
        except Exception as err:  # this engine keeps what it had; the rest go on
            history.record_failure(store, "engine", e["id"], err)
            continue
        tag = f"engine:{e['id']}"
        store.run("DELETE FROM article_tags WHERE tag = ?", (tag,))
        store.many("INSERT OR IGNORE INTO article_tags(title, tag) VALUES(?, ?)", [(t, tag) for t in titles])
        known[e["id"]] = len(titles)
        done += 1
    store.set_setting(STATE, {"version": _version(), "at": time.time(), "known": known})
    return {"engines": done}


def _ran(e: dict, system: str, year: int | None) -> bool:
    """Whether engine `e` could have run a game's copy on `system` from `year`: a category or an
    item speaks of a game on every machine at once, and a port to a machine the engine never ran on
    (the Game Boy Advance version of a RenderWare game) was written anew."""
    return system in e["systems"] and (year is None or year >= e["year"])


def _engines_of(tagged: set[str], facts: dict) -> set[str]:
    ids = set(tagged) | {_BY_QID[q] for q in bands._ids(facts, "P408") if q in _BY_QID}
    return {i for i in ids if i in BY_ID}


def _all(store) -> dict[str, dict[str, dict]]:
    """Every engine's games on your shelf: ``{id: {qid: {first, label, system}}}``, first the year
    the first copy of yours the engine ran came out, system that copy's machine."""
    sql, args = follow.games_sql(store)
    rows = store.all(f"""SELECT o.qid, o.system, i.enwiki, i.facts, MIN(COALESCE(c.year, o.year)) AS first_year, MIN(i.label) AS label
                         FROM ({sql}) o JOIN items i ON i.qid = o.qid
                         LEFT JOIN catalog c ON c.qid = o.qid AND c.system = o.system
                         GROUP BY o.qid, o.system ORDER BY first_year IS NULL, first_year""", args)
    tagged: dict[str, set[str]] = {}
    for r in store.all("SELECT title, tag FROM article_tags WHERE tag LIKE 'engine:%'"):
        tagged.setdefault(r["title"], set()).add(r["tag"][7:])
    out: dict[str, dict[str, dict]] = {}
    for r in rows:
        for eid in _engines_of(tagged.get(r["enwiki"] or "", set()), bands._facts(r["facts"])):
            if _ran(BY_ID[eid], r["system"], r["first_year"]):
                out.setdefault(eid, {}).setdefault(r["qid"], {"first": r["first_year"], "label": r["label"], "system": r["system"]})
    return out


def of_game(store, key: str) -> list[dict]:
    """The engines the game `key` was built with on its machine, in the list's order: ``[{id, name}]``."""
    g = store.one("""SELECT g.system, COALESCE(c.year, g.year) AS first_year, i.enwiki, i.facts FROM games g
                     JOIN matches m ON m.key = g.key JOIN items i ON i.qid = m.qid
                     LEFT JOIN catalog c ON c.qid = m.qid AND c.system = g.system WHERE g.key = ?""", (key,))
    if not g:
        return []
    tags = {r["tag"][7:] for r in store.all("SELECT tag FROM article_tags WHERE title = ? AND tag LIKE 'engine:%'",
                                            (g["enwiki"] or "",))}
    ids = {i for i in _engines_of(tags, bands._facts(g["facts"])) if _ran(BY_ID[i], g["system"], g["first_year"])}
    return [{"id": e["id"], "name": e["name"]} for e in ENGINES if e["id"] in ids]


def _spread(xs: list, n: int) -> list:
    if len(xs) <= n:
        return xs
    return [xs[round(i * (len(xs) - 1) / (n - 1))] for i in range(n)]


def told(store, eid: str, every: dict | None = None) -> dict | None:
    """Engine `eid` with your games built with it: ``{id, name, maker, year, text, title, count,
    known, first, last, games: [(system, qid)], years}``, SHOWN of them from the first to the last,
    known how many games Wikipedia's categories list for it in all (None when unread); None under
    MIN_GAMES."""
    e = BY_ID.get(eid)
    if not e:
        return None
    mine = (every if every is not None else _all(store)).get(eid) or {}
    if len(mine) < MIN_GAMES:
        return None
    gs = sorted(({"qid": q, **v} for q, v in mine.items()), key=lambda g: (g["first"] is None, g["first"] or 0, g["label"] or ""))
    names = bands._Names(store)
    picked = _spread(gs, SHOWN)
    names.load([g["qid"] for g in picked])
    owned = bands._owned(store, [g["qid"] for g in picked])
    years = [g["first"] for g in gs if g["first"]]
    known = ((store.setting(STATE, {}) or {}).get("known") or {}).get(eid)
    return {"id": eid, "name": e["name"], "maker": e["maker"], "year": e["year"], "text": e["text"], "title": e["title"],
            "count": len(gs), "known": max(known, len(gs)) if known else None,
            "first": min(years) if years else None, "last": max(years) if years else None,
            "games": [(bands._place(names, owned, g["qid"], g["system"]), g["qid"]) for g in picked],
            "years": [g["first"] for g in picked]}


def band(store, day) -> list[dict]:
    """Discover's Built with: a few engines with MIN_GAMES of your games or more, drawn for the
    day, the more used likelier."""
    every = _all(store)
    pool = [{"qid": eid, "links": len(gs)} for eid, gs in every.items() if len(gs) >= MIN_GAMES]
    out = []
    for p in spotlight.draw(pool, bands._seed("engines", day))[:CANDIDATES]:
        it = told(store, p["qid"], every)
        if it:
            out.append(it)
    return out


def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (s or "").lower()))


def find(q: str) -> str | None:
    """The engine a search names, by its name, its article's title or another name it goes by,
    with or without "engine" after it, or None."""
    words = _norm(q)
    if len(words) < 3:
        return None
    for e in ENGINES:
        for name in [e["name"], e["title"], *e.get("alias", [])]:
            n = _norm(name)
            if words in (n, f"{n} engine", f"{n} game engine") or _norm(re.sub(r"\(.*?\)", "", name)) == words:
                return e["id"]
    return None
