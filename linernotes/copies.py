"""Which library files are copies of one game, so a shelf shows it once.

A home computer collection holds the same game many times: seven cracks of 1985: The Day After, a
tape and a disk of it, the second side of its disk. Each is a library game of its own here, as each
is a file; the ``copies`` table says which go together and which one stands for them all, and the
setting ``hide_copies`` (on unless the owner turns it off) leaves the others off the shelves. Their
pages stay, and the game's page links to them.

Two files are copies when they are on one system, go by one title (match.key, less "(Side B)" and
the like), and nothing says they are two games:

- matched to one Wikidata game: unless their publishers differ, or their years do and no publisher
  agrees. A title alone matches many an Alien to the one Wikidata knows.
- with a file that isn't matched: only when the year or the publisher agrees, and neither differs.
- never when the lists that know files by hash call them different games: the dump lists' titles
  (dumps.identify), or TOSEC's (tosec.py). A scraper gives two games one name often enough.
- files TOSEC lists as something other than a game only when its name for them is the same but for its
  dump flags and which disk or side it is; with no year or maker in it ("Compilation"), only when each
  is another disk or side. The next disk of a collection is no copy of the last (series.py).
- a disk nothing says is a game, or lists as a collection's, when all it holds is one game's files
  (pieces.twins); never one whose other sides hold something else.
- a collection's disk that is matched to a game, as its file is named for it, with that game here
  whatever its title ("Elvira"): what TOSEC says of the collection says nothing of the game.

A title that differs keeps its own card whatever it is matched to: Robopon 2's Cross and Ring
versions are one Wikidata item and two games. A later disk or side goes with its first
(``file_names.front``) whatever it is called, and so do loose files that are one program byte for byte,
in whatever container (pieces.py reads them). A piece of a game (pieces.py) is no copy of it: it only
lends the cover it has.

The year and publisher are TOSEC's for a file it lists, else the gamelist's own; never a year
borrowed from the match (library.BORROWED_YEAR), which would agree with itself.

The one shown (``rank`` 0) is the first disk with the best box art: the library's own cover, then a
box libretro-thumbnails has, then a cover whose gamelist entry names another publisher than the
file's (a scraper's wrong match, most often), then none; before all that, one that can be started by itself
(pieces.starts). Then the one with screenshots, the cleanest
dump, the shortest path. ``box`` is the copy whose library cover the ones without show.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from . import dumps, match, pieces, series, tosec

PROGRAM_MIN = 1024  # bytes: a shorter program two files share may be a loader that many games have
VERSION = 4  # raised when the rules change, so a new version groups again at its start
PART = re.compile(r"\s*[(\[](?:disk|disc|side|tape|part|file)\b[^)\]]*[)\]]", re.I)
_FLAGS = re.compile(r"\[(?:a|b|cr|f|h|k|m|o|p|t|tr|u|v|!)\d*(?: [^\]]*)?\]|\.[A-Za-z0-9]{1,4}$")  # TOSEC's dump flags
_NUMBERED = re.compile(r"\[(\d+)\]$")  # 'Alien [1]', 'Alien [2]': a library's mark for two games of a name
_BAD_DUMP = re.compile(r"\[(?:b|o|u|v|h|m)\d*(?: [^\]]*)?\]")  # TOSEC: bad, overdump, underdump, virus, hack, modified
# Words that name no company.
_COMMON = set("software softwares soft games game ltd inc limited the of and co company corp corporation entertainment "
              "interactive productions publishing publications publisher international uk usa us gmbh sa srl plc "
              "studios studio computer computers computing systems group unknown".split())
# Who put other companies' games on a disk of their own, as TOSEC credits them: no sign of another game.
REPACKERS = ("whiz-zards",)

PIECES = " AND g.key NOT IN (SELECT key FROM pieces)"  # SQL: leaves out the loose pieces of games


def on(store) -> bool:
    """Whether the shelves show a game once: yes unless the owner said otherwise."""
    return store.setting("hide_copies", True) is not False


@lru_cache(maxsize=8192)  # a few thousand publishers name every game
def _words(publisher: str) -> frozenset[str]:
    if any(r in publisher.lower() for r in REPACKERS):
        return frozenset()
    return frozenset(w for w in re.findall(r"[a-z0-9]+", match.fold(publisher).lower()) if w not in _COMMON and len(w) > 1)


def _read(store, system: str) -> list[dict]:
    """The system's games with what tells copies apart: title, qid, year, who, number, part, dump."""
    out = []
    known = dumps.identify(store, system)
    twins = pieces.twins(store, system)
    groups = {r["id"]: r["grp"] or r["id"] for r in store.all("SELECT id, grp FROM titles WHERE system = ?", (system,))} \
        if known else {}
    for r in store.all(
            """SELECT g.key, g.name, g.path, g.released, g.publisher, g.cover, g.screenshots IN ('', '[]') AS bare,
                      m.qid, c.sha1, EXISTS (SELECT 1 FROM folder_files ff WHERE ff.key = g.key) AS whole, n.kind, n.name AS t_name, n.listed, n.year AS t_year,
                      CASE WHEN g.size > ? THEN im.sha END AS program, im.load, EXISTS (SELECT 1 FROM pieces p WHERE p.key = g.key) AS piece, n.publisher AS t_publisher, n.part, n.front,
                      bx.name AS box_name, ab.file AS box_file
               FROM games g
               LEFT JOIN matches m ON m.key = g.key
               LEFT JOIN cartridge c ON c.key = g.key AND c.size = g.size AND c.mtime = g.mtime
               LEFT JOIN file_names n ON n.system = g.system AND n.sha1 = c.sha1
               LEFT JOIN boxart bx ON bx.system = g.system AND bx.qid = m.qid
               LEFT JOIN art ab ON ab.key = g.key AND ab.kind = 'box'
               LEFT JOIN image_files im ON im.key = g.key AND length(im.sha) > 0
               WHERE g.system = ? AND g.hidden = 0""", (PROGRAM_MIN, system)):
        g = dict(r)
        g["filed"] = bool(g["kind"] and g["qid"])  # a collection's disk its file calls by a game's name
        if g["filed"]:
            g.update(dict.fromkeys(("kind", "listed", "t_name", "t_year", "t_publisher", "part")))
        g["title"] = match.key(PART.sub("", g["name"])) or g["name"].casefold()
        if g["kind"]:
            g["title"] = "listed: " + (_listed(g) or g["key"])
        g["twin"] = twins.get(g["key"])
        g["t_title"] = match.key(g["t_name"]) if g["t_name"] and not g["kind"] else None
        dump = known.get(g["key"])
        g["dump"] = groups.get(dump["title"]) if dump else None
        g["own_who"] = _words(g["publisher"] or "")
        told = g["listed"] is not None
        g["who"] = _words(g["t_publisher"] or "") if told and g["t_publisher"] else g["own_who"]
        repacked = told and any(r in (g["t_publisher"] or "").lower() for r in REPACKERS)
        year = (g["released"] or "")[:4]
        g["said"] = None if repacked else (g["t_year"] if told and g["t_year"] else int(year) if year.isdigit() else None)
        n = _NUMBERED.search(Path(g["path"]).stem if not g["path"].endswith("]") else g["path"])
        g["number"] = n.group(1) if n else None
        g["later"] = not g["whole"] and bool(g["part"] or not told and PART.search(g["name"]) and not _first(g["name"]))
        out.append(g)
    real = {g["qid"]: g["key"] for g in sorted(out, key=lambda g: g["path"], reverse=True) if g["qid"] and not g["filed"] and not g["piece"]}
    for g in out:
        if g["filed"]:
            g["twin"] = real.get(g["qid"])
    return out


def _listed(g: dict) -> str:
    """TOSEC's name for a collection, a demo or a tool, less its dump flags and which disk or side it is;
    '' when that says too little to go by: no year, no maker and no disk or side."""
    marks = [m for m in tosec._PART.finditer(g["listed"]) if any(m.groups())]
    told = g["t_year"] or g["t_publisher"]
    if not told and not marks:
        return ""
    name = tosec._PART.sub(lambda m: "" if any(m.groups()) else m.group(0), _FLAGS.sub("", g["listed"]))
    many = "" if told else "".join(re.findall(r" of \w+", marks[0].group(0)))
    return " ".join(name.split()).casefold() + many


def _first(name: str) -> bool:
    """Whether a name's "(Disk 1, Side A)" is a game's first."""
    marks = re.findall(r"\b(?:disk|disc|side|tape|part|file)\s+(\w+)", " ".join(PART.findall(name)), re.I)
    return all(m.upper() in ("1", "A", "ONE", "I") for m in marks)


def same(a: dict, b: dict) -> bool:
    """Whether two files of one title on one system are copies of one game."""
    if a["qid"] and b["qid"] and a["qid"] != b["qid"]:
        return False
    if a["number"] and b["number"] and a["number"] != b["number"]:
        return False
    if a["kind"] or b["kind"]:
        return a["kind"] == b["kind"] and bool(a["t_year"] or a["t_publisher"] or a["part"] != b["part"])
    if any(a[k] and b[k] and a[k] != b[k] for k in ("t_title", "dump")):
        return False
    other_who = bool(a["who"] and b["who"] and not a["who"] & b["who"])
    one_who = bool(a["who"] & b["who"])
    years = a["said"] is not None and b["said"] is not None
    if other_who or years and abs(a["said"] - b["said"]) > 1 and not (one_who and a["qid"]):
        return False
    return bool(a["qid"] and a["qid"] == b["qid"]) or years or one_who


def _doubtful(g: dict) -> bool:
    """Whether a copy's cover came with another publisher's name than the file's: a scraper's wrong match."""
    return bool(g["who"] and g["own_who"] and not g["who"] & g["own_who"])


def _order(g: dict) -> tuple:
    """The best copy to show for them all comes first."""
    art = 0 if g["cover"] and not _doubtful(g) else 1 if g["box_file"] or g["box_name"] else 2 if g["cover"] else 3
    stuck = g["load"] is not None and not pieces.starts(g["load"])
    return (bool(g["twin"] or g["filed"]), g["later"], stuck, art, g["bare"], bool(_BAD_DUMP.search(g["listed"] or "")), g["part"] or "",
            g["path"].count("/"), len(g["path"]), g["path"])


def group(games: list[dict]) -> list[list[dict]]:
    """The system's games in groups of copies, each in order of which to show; those with no copy are
    left out."""
    by_title: dict[str, list[list[dict]]] = {}
    of: dict[str, list[dict]] = {}
    by_sha = {g["sha1"]: g["key"] for g in games if g["sha1"]}
    programs: dict[bytes, list[dict]] = {}
    # The ones that say the most about themselves start the groups, so a file that says nothing joins
    # one rather than drawing two games into its own.
    told = sorted(games, key=lambda g: (bool(g["front"]), g["qid"] is None, g["said"] is None, not g["who"], g["path"]))
    for g in told:
        got = of.get(by_sha.get(g["front"], "")) if g["front"] else None
        if got is None and g["program"]:
            got = programs.get(g["program"])
        titled = by_title.setdefault(g["title"], [])
        if got is None:
            got = next((c for c in titled if all(same(g, x) for x in c)), None)
        if got is None:
            got = []
            titled.append(got)
        got.append(g)
        if g["program"]:
            programs.setdefault(g["program"], got)
        of[g["key"]] = got
    for cs in by_title.values():  # a disk that holds one game, with all its sides, joins the game
        for c in cs:
            homes = [of.get(g["twin"] or "") for g in c]
            if homes[0] is not None and homes[0] is not c and all(h is homes[0] for h in homes):
                homes[0] += c
                for g in c:
                    of[g["key"]] = homes[0]
                c.clear()
    return [sorted(c, key=_order) for cs in by_title.values() for c in cs if len(c) > 1]


def refresh(store, system: str | None = None) -> int:
    """Work the copies out again, of one system or of all, from what is stored; under a second for
    30,000 games. Returns how many games are copies of one that is shown."""
    sids = [system] if system else [r["system"] for r in store.all("SELECT DISTINCT system FROM games")]
    n = 0
    for sid in sids:
        rows = []
        for every in group(_read(store, sid)):
            covers = sorted((g for g in every if g["cover"]), key=_doubtful)
            c = [g for g in every if not g["piece"]]
            if not c or len(c) == 1 and (c[0]["cover"] or not covers):
                continue
            # A cover of doubt stands in only where libretro has no box for the game either.
            box = covers[0]["key"] if covers and (not _doubtful(covers[0]) or not any(g["box_name"] for g in c)) else ""
            rows += [(g["key"], sid, c[0]["key"], i, box) for i, g in enumerate(c)]
            n += len(c) - 1
        had = {tuple(r.values()) for r in store.all("SELECT key, system, grp, rank, box FROM copies WHERE system = ?", (sid,))}
        if had != set(rows):
            with store.connect() as db:
                db.execute("DELETE FROM copies WHERE system = ?", (sid,))
                db.executemany("INSERT INTO copies(key, system, grp, rank, box) VALUES(?,?,?,?,?)", rows)
    if not system:
        store.run("DELETE FROM copies WHERE system NOT IN (SELECT DISTINCT system FROM games)")
        store.set_setting("copies_version", VERSION)
    return n


def shown_sql(store) -> str:
    """SQL after a WHERE on ``games g`` that keeps one of each game's copies, no pieces and one disk of each
    collection; '' when they all show."""
    return " AND g.key NOT IN (SELECT key FROM copies WHERE rank > 0)" + PIECES + series.HIDDEN if on(store) else ""
