"""Built with: the engines games were made on, from Sierra's AGI and LucasArts' SCUMM to RenderWare and
Unreal, and your games that used each.

The engines are a hand-kept list, each with a few lines on what it did, its Wikidata items and the
Wikipedia categories that list its games ("SCUMM games"). A game was built with one when its
Wikidata item names it as its engine (P408) or its article sits in one of those categories. Most
games of the 8- and 16-bit years ran on code their studio wrote for them alone, so an engine tells
a band only with MIN_GAMES of yours.

``read`` reads the categories in the background, every REFRESH, and keeps what it finds in
``article_tags`` as ``engine:{id}`` against the article's title, and how many games each category
lists in all, so a card can tell how many of them are yours. The rest reads the database only.
"""

from __future__ import annotations

import hashlib
import json
import re
import time

from . import bands, history, spotlight
from .wiki import client as wclient

ENGINES: list[dict] = [
    {"id": "zmachine", "name": "Z-machine", "maker": "Infocom", "year": 1979, "title": "Z-machine",
     "qids": ["Q135811"], "cats": [],
     "text": "Infocom's imaginary computer: each text adventure was written once for it, and a small interpreter for each real machine let Zork run on dozens of computers."},
    {"id": "agi", "name": "AGI", "maker": "Sierra On-Line", "year": 1984, "title": "Adventure Game Interpreter",
     "alias": ["Adventure Game Interpreter"], "qids": ["Q379944"], "cats": ["Adventure Game Interpreter games"],
     "text": "Sierra built it for King's Quest (1984) on IBM's PCjr: a typed parser and drawn scenes the hero could walk behind. Sierra's adventures ran on it until SCI took over at the end of the decade."},
    {"id": "filmation", "name": "Filmation", "maker": "Ultimate Play the Game", "year": 1984, "title": "Filmation (game engine)",
     "qids": ["Q5449045"], "cats": [],
     "text": "Ultimate's engine for Knight Lore (1984): rooms seen from an isometric angle, with objects to push, stack and climb. It started a wave of isometric adventures on home computers."},
    {"id": "macventure", "name": "MacVenture", "maker": "ICOM Simulations", "year": 1985, "title": "MacVenture",
     "qids": ["Q6722149"], "cats": [],
     "text": "ICOM Simulations' point-and-click engine for the Macintosh: Déjà Vu (1985), Uninvited and Shadowgate, later brought to the NES."},
    {"id": "scumm", "name": "SCUMM", "maker": "Lucasfilm Games", "year": 1987, "title": "SCUMM",
     "alias": ["Script Creation Utility for Maniac Mansion"], "qids": ["Q836102"], "cats": ["SCUMM games"],
     "text": "The Script Creation Utility for Maniac Mansion: Ron Gilbert and Aric Wilmunder's system let designers write scenes instead of code. It ran LucasArts' adventures from Maniac Mansion (1987) to The Curse of Monkey Island (1997)."},
    {"id": "freescape", "name": "Freescape", "maker": "Incentive Software", "year": 1987, "title": "Freescape",
     "qids": ["Q4038995"], "cats": ["Freescape games"],
     "text": "Incentive Software's engine for solid 3D worlds on 8-bit computers, explored at your own pace: Driller (1987), Dark Side and Castle Master."},
    {"id": "sci", "name": "SCI", "maker": "Sierra On-Line", "year": 1988, "title": "Sierra Creative Interpreter",
     "alias": ["Sierra Creative Interpreter", "Sierra's Creative Interpreter"], "qids": ["Q1066923"], "cats": [],
     "text": "Sierra's successor to AGI: sharper pictures, music for the new sound cards and, from 1990, the mouse. King's Quest IV (1988) was the first; Sierra used it into the late 1990s."},
    {"id": "goldbox", "name": "Gold Box", "maker": "SSI", "year": 1988, "title": "Gold Box",
     "qids": ["Q1534570", "Q114663346"], "cats": ["Gold Box"],
     "text": "SSI's engine for the official Advanced Dungeons & Dragons games, named for their gold boxes: Pool of Radiance (1988) and a run of games on the same rules."},
    {"id": "wolf3d", "name": "Wolfenstein 3D engine", "maker": "id Software", "year": 1992, "title": "Wolfenstein 3D engine",
     "qids": ["Q4020662"], "cats": ["Wolfenstein 3D engine games"],
     "text": "Ray casting through a grid of flat walls, all one height, fast enough for the PCs of 1992. It also ran Spear of Destiny, and others licensed it for Rise of the Triad and Super 3D Noah's Ark."},
    {"id": "virtualtheatre", "name": "Virtual Theatre", "maker": "Revolution Software", "year": 1992, "title": "Virtual Theatre",
     "qids": ["Q596572"], "cats": ["Virtual Theatre engine games"],
     "text": "Revolution Software's engine, in which the other characters went about their own business: Lure of the Temptress (1992) and Beneath a Steel Sky."},
    {"id": "rpgmaker", "name": "RPG Maker", "maker": "ASCII", "year": 1992, "title": "RPG Maker",
     "qids": ["Q260080"], "cats": ["RPG Maker games"],
     "text": "ASCII's kit for making role-playing games without code, sold in Japan from 1992; it gave many first-time designers their start."},
    {"id": "doom", "name": "Doom engine", "maker": "id Software", "year": 1993, "title": "Doom engine",
     "alias": ["id Tech 1"], "qids": ["Q909009"], "cats": ["Doom engine games"],
     "text": "John Carmack's engine for Doom (1993): rooms of any shape and floor height, sorted ahead of time by binary space partitioning so a 386 could draw them fast. id released its source in 1997."},
    {"id": "renderware", "name": "RenderWare", "maker": "Criterion Software", "year": 1993, "title": "RenderWare",
     "qids": ["Q1377750"], "cats": ["RenderWare games"],
     "text": "Criterion Software's middleware, which let one game's code run on the PlayStation 2, the Xbox and the GameCube alike. Grand Theft Auto III and Burnout were built on it; EA bought Criterion in 2004."},
    {"id": "build", "name": "Build", "maker": "Ken Silverman", "year": 1995, "title": "Build (game engine)",
     "alias": ["Build engine"], "qids": ["Q1003003"], "cats": ["Build (game engine) games"],
     "text": "Ken Silverman wrote it as a teenager: sloped floors, rooms above rooms and mirrors, all from a flat 2D map. Duke Nukem 3D, Shadow Warrior and Blood were built with it."},
    {"id": "flash", "name": "Flash", "maker": "Macromedia", "year": 1996, "title": "Adobe Flash",
     "alias": ["Adobe Flash", "Macromedia Flash"], "qids": ["Q165658"], "cats": ["Flash games"],
     "text": "Macromedia's animation tool for the web grew a scripting language, and a generation of browser games began in it, Alien Hominid among them."},
    {"id": "quake", "name": "Quake engine", "maker": "id Software", "year": 1996, "title": "Quake engine",
     "alias": ["id Tech 2", "id Tech 3", "Quake II engine"], "qids": ["Q181202", "Q13231453", "Q263952"],
     "cats": ["Quake engine games", "Quake II engine games", "Id Tech 3 games"],
     "text": "Whole worlds and models in 3D, with the light worked out ahead of time and baked into the walls: Quake (1996). Its successors, Quake II's engine and id Tech 3, were licensed to many other studios."},
    {"id": "gamebryo", "name": "Gamebryo", "maker": "Numerical Design", "year": 1997, "title": "Gamebryo",
     "alias": ["NetImmerse"], "qids": ["Q1196211"], "cats": ["Gamebryo games", "NetImmerse engine games"],
     "text": "Middleware first sold as NetImmerse; Morrowind, Oblivion and Fallout 3 were built on it."},
    {"id": "unreal", "name": "Unreal Engine", "maker": "Epic Games", "year": 1998, "title": "Unreal Engine",
     "qids": ["Q608276", "Q84583653", "Q134576714", "Q13156650", "Q13156651", "Q13156652", "Q94277753"],
     "cats": ["Unreal Engine games", "Unreal Engine 1 games", "Unreal Engine 2 games", "Unreal Engine 3 games",
              "Unreal Engine 4 games", "Unreal Engine 5 games"],
     "text": "Tim Sweeney's engine for Epic's Unreal (1998), licensed to other studios from the start. Each new version (2 in 2002, 3 in 2006) carried a large share of the industry's games."},
    {"id": "goldsrc", "name": "GoldSrc", "maker": "Valve", "year": 1998, "title": "GoldSrc",
     "qids": ["Q369990"], "cats": ["GoldSrc games"],
     "text": "Valve's engine for Half-Life (1998), grown from the Quake engine; Counter-Strike and Team Fortress Classic ran on it too."},
    {"id": "infinity", "name": "Infinity Engine", "maker": "BioWare", "year": 1998, "title": "Infinity Engine",
     "qids": ["Q602983"], "cats": ["Infinity Engine games"],
     "text": "BioWare's engine for Baldur's Gate (1998): painted backgrounds and real-time battles that could be paused. Planescape: Torment and Icewind Dale used it too."},
    {"id": "lithtech", "name": "LithTech", "maker": "Monolith Productions", "year": 1998, "title": "LithTech",
     "qids": ["Q213136"], "cats": ["LithTech games"],
     "text": "Monolith's engine, first for Shogo (1998); No One Lives Forever and Tron 2.0 used it."},
    {"id": "gamemaker", "name": "GameMaker", "maker": "Mark Overmars", "year": 1999, "title": "GameMaker",
     "alias": ["Game Maker"], "qids": ["Q243720"], "cats": ["GameMaker games"],
     "text": "Mark Overmars' tool for teaching programming (1999), with logic built by dragging blocks; Spelunky and Undertale began in it."},
    {"id": "source", "name": "Source", "maker": "Valve", "year": 2004, "title": "Source (game engine)",
     "alias": ["Source engine"], "qids": ["Q643572"], "cats": ["Source (game engine) games"],
     "text": "Valve's engine for Half-Life 2 (2004), with physics at its centre; Portal and Team Fortress 2 followed on it."},
    {"id": "cryengine", "name": "CryEngine", "maker": "Crytek", "year": 2004, "title": "CryEngine",
     "qids": ["Q870033"], "cats": ["CryEngine games"],
     "text": "Crytek's engine for Far Cry (2004), known for wide jungles and long sight lines; Crysis pushed PCs hard on it."},
    {"id": "unity", "name": "Unity", "maker": "Unity Technologies", "year": 2005, "title": "Unity (game engine)",
     "alias": ["Unity engine"], "qids": ["Q63966"], "cats": ["Unity (game engine) games"],
     "text": "Made for Mac game developers in 2005, then given away to anyone; it became the engine small studios reach for first."},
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


def _all(store) -> dict[str, dict[str, dict]]:
    """Every engine's games on your shelf: ``{id: {qid: {first, label}}}``."""
    rows = store.all("""SELECT m.qid, i.enwiki, i.facts, MIN(COALESCE(c.year, g.year)) AS first, MIN(i.label) AS label
                        FROM matches m JOIN games g ON g.key = m.key AND g.hidden = 0 JOIN items i ON i.qid = m.qid
                        LEFT JOIN catalog c ON c.qid = m.qid AND c.system = g.system
                        GROUP BY m.qid""")
    tagged: dict[str, set[str]] = {}
    for r in store.all("SELECT title, tag FROM article_tags WHERE tag LIKE 'engine:%'"):
        tagged.setdefault(r["title"], set()).add(r["tag"][7:])
    out: dict[str, dict[str, dict]] = {}
    for r in rows:
        ids = set(tagged.get(r["enwiki"] or "", ()))
        ids |= {_BY_QID[q] for q in bands._ids(bands._facts(r["facts"]), "P408") if q in _BY_QID}
        for eid in ids:
            if eid in BY_ID:
                out.setdefault(eid, {})[r["qid"]] = {"first": r["first"], "label": r["label"]}
    return out


def of_game(store, qid: str | None) -> list[dict]:
    """The engines game `qid` was built with, in the list's order: ``[{id, name}]``."""
    if not qid:
        return []
    item = store.one("SELECT enwiki, facts FROM items WHERE qid = ?", (qid,))
    if not item:
        return []
    ids = {_BY_QID[q] for q in bands._ids(bands._facts(item["facts"]), "P408") if q in _BY_QID}
    if item["enwiki"]:
        ids |= {r["tag"][7:] for r in store.all("SELECT tag FROM article_tags WHERE title = ? AND tag LIKE 'engine:%'", (item["enwiki"],))}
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
    owned = bands._owned(store)
    years = [g["first"] for g in gs if g["first"]]
    known = ((store.setting(STATE, {}) or {}).get("known") or {}).get(eid)
    return {"id": eid, "name": e["name"], "maker": e["maker"], "year": e["year"], "text": e["text"], "title": e["title"],
            "count": len(gs), "known": max(known, len(gs)) if known else None,
            "first": min(years) if years else None, "last": max(years) if years else None,
            "games": [(bands._place(names, owned, g["qid"]), g["qid"]) for g in picked],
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
