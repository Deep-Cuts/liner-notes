"""How they did it: the techniques that shaped how games looked and moved, and your games that used
them, from Mode 7 and parallax scrolling to rotoscoping and pre-rendered 3D.

The techniques are a hand-kept list, each with the Wikipedia articles that name it and a few lines
on how it works. A game used one when its article links to one of those: "Mode 7" in F-Zero's.
``index`` reads the stored articles for those links in the background, a pass over the articles
read since its last, and keeps what it finds in ``article_tags``; the rest reads that table. A
link is a mention, not proof (an article can say a game did without Mode 7), so the page says
the article names it. Nothing here reads the network.
"""

from __future__ import annotations

import hashlib
import json
import re

from . import bands, follow, spotlight

TECHNIQUES: list[dict] = [
    {"id": "mode7", "name": "Mode 7", "year": 1990, "links": ["Mode 7"],
     "text": "The SNES could rotate and scale one flat background and change it line by line, so a map seen at a slant became a road or a landscape: the floor of F-Zero, Pilotwings and Super Mario Kart."},
    {"id": "parallax", "name": "Parallax scrolling", "year": 1982, "links": ["Parallax scrolling"],
     "text": "Layers behind scroll slower than the ones in front, as far hills seem to from a train window, to give a flat scene depth. Moon Patrol made it famous in 1982."},
    {"id": "raycasting", "name": "Ray casting", "year": 1992, "links": ["Ray casting", "Raycasting", "Ray casting (graphics)"],
     "text": "One ray for each column of the screen, sent out until it hits a wall, whose distance gives its height. It was fast enough for 1992's PCs to draw Wolfenstein 3D's corridors, if every floor was flat."},
    {"id": "pseudo3d", "name": "Pseudo-3D", "year": 1980, "links": ["Pseudo-3D", "2.5D"],
     "text": "Depth faked from flat pictures (scaled sprites, slanted roads, stacked layers) before machines could draw real 3D."},
    {"id": "isometric", "name": "Isometric graphics", "year": 1982,
     "links": ["Isometric video game graphics", "Isometric graphics in video games and pixel art", "Isometric projection"],
     "text": "The world seen from above at an angle with no vanishing point, so tiles fit together and depth costs nothing to draw. Zaxxon used it in 1982; Knight Lore made it a genre on home computers."},
    {"id": "fmv", "name": "Full-motion video", "year": 1983, "links": ["Full motion video", "Full-motion video"],
     "text": "Filmed or animated video played from a disc instead of drawn by the machine: laserdisc arcade games like Dragon's Lair (1983), then the CD-ROM games of the 1990s."},
    {"id": "prerendered", "name": "Pre-rendered 3D", "year": 1994, "links": ["Pre-rendered", "Pre-rendering", "Prerendering"],
     "text": "3D scenes rendered ahead of time on workstations and stored as pictures: the characters of Donkey Kong Country (1994), the backgrounds of Resident Evil and Final Fantasy VII."},
    {"id": "digitized", "name": "Digitized sprites", "year": 1992, "links": ["Digitization", "Digitized sprite", "Digitised sprite", "Digitized sprites"],
     "text": "Real actors filmed and turned into sprites frame by frame: the look of Mortal Kombat (1992)."},
    {"id": "rotoscoping", "name": "Rotoscoping", "year": 1989, "links": ["Rotoscoping"],
     "text": "Animation traced over film of real movement: Jordan Mechner filmed his brother running and jumping to animate Prince of Persia (1989)."},
    {"id": "mocap", "name": "Motion capture", "year": 1994, "links": ["Motion capture"],
     "text": "Markers on a performer's body recorded in 3D and put on a model, so characters move like people."},
    {"id": "texture", "name": "Texture mapping", "year": 1992, "links": ["Texture mapping"],
     "text": "Pictures wrapped over 3D shapes so a few polygons can look like brick, wood or skin; consoles took it up with the PlayStation and the Saturn."},
    {"id": "vector", "name": "Vector graphics", "year": 1979, "links": ["Vector graphics", "Vector monitor", "Vector display"],
     "text": "Lines drawn by the screen's beam itself rather than a grid of pixels: the sharp, glowing shapes of Asteroids (1979) and Battlezone (1980), and the Vectrex at home."},
    {"id": "procedural", "name": "Procedural generation", "year": 1980, "links": ["Procedural generation"],
     "text": "Worlds made by an algorithm rather than stored: Rogue's dungeons were new each game, and Elite's galaxies fit in a home computer because each planet was worked out from a number."},
    {"id": "scaling", "name": "Sprite scaling", "year": 1985, "links": ["Sprite scaling", "Super Scaler"],
     "text": "Sprites drawn larger as they come closer: Sega's Super Scaler arcade boards made Space Harrier (1985) and Out Run (1986) rush toward the player."},
    {"id": "celshading", "name": "Cel shading", "year": 2000, "links": ["Cel shading", "Cel-shaded animation"],
     "text": "3D drawn to look like a cartoon, with flat colours and dark outlines; Jet Set Radio (2000) brought it to games."},
    {"id": "voxel", "name": "Voxels", "year": 1992, "links": ["Voxel"],
     "text": "Worlds made of volume pixels rather than polygons: Comanche (1992) drew its hills as columns of them."},
    {"id": "dithering", "name": "Dithering", "year": 1980, "links": ["Dither", "Dithering"],
     "text": "Two colours in a pattern side by side to suggest a third, for machines that could show few colours at once."},
    {"id": "bankswitch", "name": "Bank switching", "year": 1983, "links": ["Bank switching", "Memory management controller"],
     "text": "Cartridges bigger than the console could see at once, with a chip that swaps which part it sees: NES games grew from 40 KB to over half a megabyte this way."},
    {"id": "speech", "name": "Speech synthesis", "year": 1980, "links": ["Speech synthesis"],
     "text": "Words spoken by a chip from a handful of sound parts: Berzerk's robots taunted players with it in 1980."},
    {"id": "fog", "name": "Distance fog", "year": 1996, "links": ["Distance fog"],
     "text": "The world fading into fog with distance, to hide where the machine stopped drawing it; the Nintendo 64 used it everywhere."},
    {"id": "wireframe", "name": "Wireframe 3D", "year": 1980, "links": ["Wire-frame model", "Wireframe model"],
     "text": "3D shapes drawn as edges only, which early computers could manage: the ships of Elite (1984)."},
    {"id": "raster", "name": "Raster effects", "year": 1982, "links": ["Raster interrupt", "Raster bar", "Raster effect"],
     "text": "The picture's settings changed while the beam is drawing it, so one screen shows more colours or layers than the chip allows at once."},
]
BY_ID = {t["id"]: t for t in TECHNIQUES}
_LINK = {link: t["id"] for t in TECHNIQUES for link in t["links"]}
_WIKI = re.compile(r'data-wiki=\\?"([^"\\]+)')  # in the stored JSON its quotes are escaped
MIN_GAMES = 3  # a technique tells a band or a search card with this many of your games
SHOWN = 9  # games a band shows, spread from the first to the last
CANDIDATES = 6
STATE = "techniques_index"


def _version() -> str:
    return hashlib.sha1(json.dumps(sorted(_LINK.items())).encode()).hexdigest()[:12]


def index(store) -> int:
    """Read the articles read since the last pass (all of them when the list changed) for links to
    a technique, into ``article_tags``. Returns how many articles were read."""
    state = store.setting(STATE, {}) or {}
    if state.get("version") != _version():
        store.run("DELETE FROM article_tags WHERE tag LIKE 'technique:%'")
        state = {"version": _version(), "at": 0}
    since, last, n = state.get("at") or 0, state.get("at") or 0, 0
    while True:
        rows = store.all("SELECT title, sections, fetched_at FROM articles WHERE fetched_at > ? ORDER BY fetched_at LIMIT 400", (last,))
        if not rows:
            break
        for r in rows:
            tags = {_LINK[w] for w in _WIKI.findall(r["sections"] or "") if w in _LINK}
            if since:
                store.run("DELETE FROM article_tags WHERE title = ? AND tag LIKE 'technique:%'", (r["title"],))
            for t in tags:
                store.run("INSERT OR IGNORE INTO article_tags(title, tag) VALUES(?, ?)", (r["title"], f"technique:{t}"))
            last = r["fetched_at"]
            n += 1
    store.set_setting(STATE, {"version": _version(), "at": last})
    return n


def games(store, tid: str) -> list[dict]:
    """Your games whose article names technique `tid`, oldest first: ``[{qid, first, label}]``,
    first the year it first came out."""
    sql, args = follow.games_sql(store)
    return store.all(f"""SELECT o.qid, MIN(COALESCE(c.year, o.year)) AS first, MIN(i.label) AS label
                         FROM article_tags t JOIN items i ON i.enwiki = t.title JOIN ({sql}) o ON o.qid = i.qid
                         LEFT JOIN catalog c ON c.qid = o.qid AND c.system = o.system
                         WHERE t.tag = ? GROUP BY o.qid ORDER BY first IS NULL, first, label""",
                     (*args, f"technique:{tid}"))


def of_article(store, title: str | None) -> list[dict]:
    """The techniques an article names, in the list's order: ``[{id, name}]``."""
    if not title:
        return []
    have = {r["tag"].split(":", 1)[1] for r in store.all("SELECT tag FROM article_tags WHERE title = ? AND tag LIKE 'technique:%'", (title,))}
    return [{"id": t["id"], "name": t["name"]} for t in TECHNIQUES if t["id"] in have]


def _spread(xs: list, n: int) -> list:
    """n of xs from the first to the last, evenly."""
    if len(xs) <= n:
        return xs
    return [xs[round(i * (len(xs) - 1) / (n - 1))] for i in range(n)]


def told(store, tid: str) -> dict | None:
    """Technique `tid` with your games that used it: ``{id, name, year, text, count, first, last,
    games: [(system, qid)]}``, SHOWN of them from the first to the last; None under MIN_GAMES."""
    t = BY_ID.get(tid)
    gs = games(store, tid) if t else []
    if len(gs) < MIN_GAMES:
        return None
    names = bands._Names(store)
    picked = _spread(gs, SHOWN)
    names.load([g["qid"] for g in picked])
    owned = bands._owned(store, [g["qid"] for g in picked])
    years = [g["first"] for g in gs if g["first"]]
    return {"id": tid, "name": t["name"], "year": t["year"], "text": t["text"], "count": len(gs),
            "first": min(years) if years else None, "last": max(years) if years else None,
            "games": [(bands._place(names, owned, g["qid"]), g["qid"]) for g in picked],
            "years": [g["first"] for g in picked]}


def band(store, day) -> list[dict]:
    """Discover's How they did it: a few techniques with MIN_GAMES of your games or more, drawn for
    the day, the better used likelier."""
    pool = []
    sql, args = follow.games_sql(store)
    for t in TECHNIQUES:
        n = store.one(f"""SELECT COUNT(DISTINCT o.qid) AS n FROM article_tags t JOIN items i ON i.enwiki = t.title
                          JOIN ({sql}) o ON o.qid = i.qid
                          WHERE t.tag = ?""", (*args, f"technique:{t['id']}"))["n"]
        if n >= MIN_GAMES:
            pool.append({"qid": t["id"], "links": n})
    out = []
    for p in spotlight.draw(pool, bands._seed("techniques", day))[:CANDIDATES]:
        it = told(store, p["qid"])
        if it:
            out.append(it)
    return out


def find(q: str) -> str | None:
    """The technique a search names, by its name or one of its articles' titles, or None."""
    words = " ".join(re.findall(r"[a-z0-9]+", (q or "").lower()))
    if len(words) < 4:
        return None
    for t in TECHNIQUES:
        for name in [t["name"], *t["links"]]:
            if " ".join(re.findall(r"[a-z0-9]+", name.lower())) == words:
                return t["id"]
    return None
