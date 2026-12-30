"""Which loose files are pieces of a game whose disk is here too, so the shelf shows the game.

A C64 disk holds many files: a loader, and the levels, sprites and music it loads by name. Someone
who copies them off one by one, and shares the lot with everything else, leaves fifty files that are
each a game as far as a library can see: ``1a.p00`` and ``2c.p00`` are Defender of the Crown,
``SPRITES/K`` is Space Taxi. No list of dumps has them, as the lists hold whole disks, and their names
say nothing. The disk does: its image holds the very same bytes. So every image's directory is read
once (cbmdisk.py), each file in it kept as the first eight bytes of its hash, and a loose file that is
on a disk here can be told to belong to it. It needs no list and no network, only the disk.

A file being on a disk doesn't make it a piece: people filled a game's disk with other games, and
collections are nothing but. A loose file is a piece (``settle``) when

- nothing says it is a game itself: TOSEC lists it as none, and the owner hasn't matched it by hand,
- and it can't be started: it loads anywhere but where BASIC starts a program, or the machine one by
  itself (``starts``). A file that can be started is one only among a SET of those that can't, on a
  game's disk: Space Taxi's loader goes with its levels, but Sigma 7, alone on Druid's disk, stays,
- and the disk is a game's (TOSEC's lists or its match say which), or holds a SET of such files. One
  or two on a disk of many programs may well be games started by a SYS.
- A file whose name matched another game needs the SET too: ``19.p00`` is no copy of 19, as 57 more
  of Defender of the Crown are here with it.

Of several games whose disks hold it, it goes to the one with the most pieces here. Its ``home`` is
that game's disk, whose page lists it; ``hide_copies`` (copies.py) keeps it off the shelves, and a
match its name alone gave it is dropped, unless it is the home's own. Nothing is moved or deleted. A
piece with no disk here stays on the shelf: nothing says what it is.

The same reading tells a disk that is another copy of a game, whatever it is called (``twins``): C64CD'96
Disk 0575 holds Space Taxi and nothing else.
"""

from __future__ import annotations

import time
from pathlib import Path

from . import cartridge, cbmdisk, match

VERSION = 2  # raised when what is read of a file changes, so each is read again
SYSTEMS = ("c64",)  # those whose files cbmdisk reads
SET = 3  # pieces on one disk that make a set
BASIC = {0x0401, 0x0800, 0x0801, 0x1001, 0x1201, 0x1C01}  # where Commodore BASICs load a program to RUN
AUTOSTART = range(0x73, 0x400)  # loaded over the machine's own vectors or keyboard queue, it starts itself
HASH = 8  # bytes of a sha1 kept for each file
RECORD = HASH + 3  # and of its size, for one in an image
TWIN = 0.9  # of a disk's bytes that are one game's, for the disk to be a copy of it
SHARE = 0.2  # of the time, at most, spent reading


def starts(load: int) -> bool:
    """Whether a file that loads there can be started with LOAD and RUN."""
    return load in BASIC or load in AUTOSTART


# -- reading the files -----------------------------------------------------------------------------

def _due(store, limit: int) -> list[dict]:
    """Library files whose insides are unread, or read when they were another size or date."""
    return store.all(
        f"""SELECT g.key, g.library, g.folder, g.path, g.size, g.mtime FROM games g
            LEFT JOIN image_files i ON i.key = g.key AND i.size IS g.size AND i.mtime IS g.mtime AND i.reading = ?
            WHERE g.hidden = 0 AND i.key IS NULL AND g.system IN ({",".join("?" * len(SYSTEMS))}) LIMIT ?""",
        (VERSION, *SYSTEMS, limit))


def due(store) -> bool:
    return bool(_due(store, 1))


def look(path: Path) -> tuple[str, int | None, bytes, bytes]:
    """(its Commodore name, load address, its hash, the hashes of the files in it) for a library
    file, or for a folder the hashes in all its images. Empty for what isn't such a file."""
    if path.is_dir():
        inside = b"".join(look(p)[3] for p in sorted(path.rglob("*")) if p.suffix.lower() in cbmdisk.IMAGES
                          and p.is_file() and not p.is_symlink())
        return "", None, b"", inside
    ext = path.suffix.lower()
    if ext != ".zip" and ext not in cbmdisk.IMAGES and not cbmdisk.LOOSE.search(path.name):
        return "", None, b"", b""
    data, name = cartridge.read(path) or (b"", "")
    one = cbmdisk.loose(data, name)
    ext = Path(name).suffix.lower()
    inside = cbmdisk.files(data, ext) if ext in cbmdisk.IMAGES and not one else []
    return (one.name if one else "", one.load if one else None, bytes.fromhex(one.sha1)[:HASH] if one else b"",
            b"".join(bytes.fromhex(f.sha1)[:HASH] + f.size.to_bytes(3, "big") for f in inside))


def read(store, config, stop=None, progress=None) -> int:
    """Look into every file not yet read, resting between them; 12,000 take a few minutes. It only
    reads the library. Returns how many were read."""
    done = 0
    while rows := _due(store, 200):
        got = []
        for g in rows:
            if stop is not None and stop.is_set():
                break
            began = time.monotonic()
            lib = config.library(g["library"])
            try:
                seen = look(lib.path / g["folder"] / g["path"]) if lib else ("", None, b"", b"")
            except OSError:
                seen = ("", None, b"", b"")
            got.append((g["key"], g["size"], g["mtime"], VERSION, *seen))
            rest = (time.monotonic() - began) * (1 / SHARE - 1)
            if stop is not None:
                stop.wait(rest)
        store.many("INSERT OR REPLACE INTO image_files(key, size, mtime, reading, name, load, sha, inside) "
                   "VALUES(?,?,?,?,?,?,?,?)", got)
        done += len(got)
        if progress:
            progress(f"{done:,} disks and files looked into")
        if stop is not None and stop.is_set():
            break
    return done


# -- which are pieces ------------------------------------------------------------------------------

def _read(store, system: str) -> list[dict]:
    """The system's files that were looked into: {key, load, sha, inside, game, sure, qid, method}.
    ``game`` is what a file is known to be, None when nothing says; ``sure`` that it needs no disk to
    tell: TOSEC lists it as a game, or the owner matched it."""
    out = []
    for r in store.all(
            """SELECT g.key, g.path, i.load, i.sha, i.inside, m.qid, m.method, n.name AS listed, n.kind
               FROM games g JOIN image_files i ON i.key = g.key
               LEFT JOIN matches m ON m.key = g.key
               LEFT JOIN cartridge c ON c.key = g.key AND c.size IS g.size AND c.mtime IS g.mtime
               LEFT JOIN file_names n ON n.system = g.system AND n.sha1 = c.sha1
               WHERE g.system = ? AND g.hidden = 0""", (system,)):
        g = dict(r)
        listed = g["listed"] and not g["kind"]
        g["game"] = None if g["kind"] else g["qid"] or (f"t:{match.key(g['listed'])}" if listed else None)
        g["sure"] = bool(listed or g["method"] in ("pinned", "dump"))
        out.append(g)
    return out


def _inside(g: dict) -> dict[bytes, int]:
    """{hash: size} of the files in an image."""
    b = g["inside"] or b""
    return {b[i:i + HASH]: int.from_bytes(b[i + HASH:i + RECORD], "big") for i in range(0, len(b), RECORD)}


def settle(files: list[dict]) -> dict[str, str]:
    """{a piece's key: the key of the disk it is from}, by the rules above."""
    loose = {g["key"]: g for g in files if g["sha"] and not g["sure"]}
    wanted = {g["sha"] for g in loose.values()}
    on: dict[bytes, list[dict]] = {}
    for g in files:
        for sha in _inside(g).keys() & wanted:
            on.setdefault(sha, []).append(g)

    def whose(disk: dict) -> str:  # a disk nothing names is a game of its own
        return disk["game"] or disk["key"]

    games: dict[str, set[str]] = {}  # the pieces that can't be started, by the game whose disks hold them
    disks: dict[str, int] = {}  # and how many each disk holds
    for k, g in loose.items():
        if not starts(g["load"]):
            for d in on.get(g["sha"], ()):
                games.setdefault(whose(d), set()).add(k)
                disks[d["key"]] = disks.get(d["key"], 0) + 1
    out = {}
    for k, g in loose.items():
        best = min(on.get(g["sha"], ()), default=None, key=lambda d: (
            d["game"] is None, -len(games.get(whose(d), ())), whose(d), -disks.get(d["key"], 0), len(d["path"]), d["key"]))
        if not best:
            continue
        a_set = len(games.get(whose(best), ())) >= SET
        another = bool(g["qid"] and g["qid"] != best["qid"])
        if a_set and (not starts(g["load"]) or best["game"] and not another) \
                or best["game"] and not another and not starts(g["load"]):
            out[k] = best["key"]
    return out


def twins(store, system: str) -> dict[str, str]:
    """{a disk nothing says is a game: the disk of the game it holds}: nine tenths of its bytes are in files
    on that game's disks, SET of which no other game has (an adventure's interpreter, a fast loader), or
    three times that many if its other releases are here under another title."""
    if system not in SYSTEMS:
        return {}
    files = _read(store, system)
    disks = {g["key"]: _inside(g) for g in files}
    on: dict[bytes, dict[str, list[str]]] = {}  # {a file: {game: its disks here that hold it}}
    paths = {g["key"]: g["path"] for g in files}
    for g in files:
        if g["game"]:
            for sha in [*disks[g["key"]], *([g["sha"]] if g["sha"] else [])]:
                on.setdefault(sha, {}).setdefault(g["game"], []).append(g["key"])
    out = {}
    for g in files:
        inside = disks[g["key"]]
        if g["game"] or g["sure"] or len(inside) < SET:
            continue
        held: dict[str, list[bytes]] = {}
        for sha in inside:
            for game in on.get(sha, ()):
                held.setdefault(game, []).append(sha)
        whole = sum(inside.values())
        best = min((game for game, shas in held.items() if sum(inside[s] for s in shas) >= TWIN * whole), default=None,
                   key=lambda game: (-sum(len(on[s]) == 1 for s in held[game]), -len(held[game]), game))
        if best is None or sum(len(on[s]) == 1 for s in held[best]) < SET and len(held[best]) <= 3 * SET:
            continue
        most: dict[str, int] = {}
        for s in held[best]:
            for k in on[s][best]:
                most[k] = most.get(k, 0) + 1
        out[g["key"]] = min(most, key=lambda k: (-most[k], len(paths[k]), k))
    return out


def refresh(store, system: str | None = None) -> int:
    """Work the pieces out again from what is stored, and drop the matches their names alone gave
    them, of one system or of all. Returns how many there are."""
    n = 0
    for sid in SYSTEMS if system is None else [s for s in SYSTEMS if s == system]:
        files = _read(store, sid)
        found = settle(files)
        n += len(found)
        had = {r["key"]: r["home"] for r in store.all("SELECT key, home FROM pieces WHERE system = ?", (sid,))}
        if had != found:
            with store.connect() as db:
                db.execute("DELETE FROM pieces WHERE system = ?", (sid,))
                db.executemany("INSERT INTO pieces(key, system, home) VALUES(?,?,?)",
                               [(k, sid, home) for k, home in found.items()])
                # One that is a piece no more is matched again by its name.
                db.executemany("DELETE FROM matches WHERE key = ? AND method = 'none'",
                               [(k,) for k in had.keys() - found.keys()])
        qid = {g["key"]: g["qid"] for g in files}
        store.many("UPDATE matches SET qid = NULL, method = 'none', score = 0 WHERE key = ? AND method = 'title'",
                   [(k,) for k, home in found.items() if qid[k] and qid[k] != qid[home]])
    store.run("DELETE FROM image_files WHERE key NOT IN (SELECT key FROM games)")
    return n


def homes(store, system: str) -> dict[str, str | None]:
    """{a piece's key: the Wikidata game its disk is matched to}: the only one it may be (history.match_system)."""
    return {r["key"]: r["qid"] for r in store.all(
        "SELECT p.key, m.qid FROM pieces p LEFT JOIN matches m ON m.key = p.home WHERE p.system = ?", (system,))}


# -- what the pages say ------------------------------------------------------------------------------

def of_game(store, key: str) -> list[dict]:
    """The loose files here that are pieces of a game, [{key, name}]: those of its disk, of its
    copies' disks, and of any other disk matched to the same game."""
    return store.all(
        """SELECT p.key, COALESCE(NULLIF(i.name, ''), g.name) AS name FROM pieces p
           JOIN games g ON g.key = p.key LEFT JOIN image_files i ON i.key = p.key
           WHERE p.key != ?1 AND (p.home = ?1
              OR p.home IN (SELECT b.key FROM copies a JOIN copies b ON b.grp = a.grp WHERE a.key = ?1)
              OR p.home IN (SELECT b.key FROM matches a JOIN matches b ON b.qid = a.qid WHERE a.key = ?1))
             AND p.system = (SELECT system FROM games WHERE key = ?1)
           ORDER BY name, p.key""", (key,))


def home(store, key: str) -> dict | None:
    """The game a piece is of, as its shelf shows it: {key, name}; None for a file that is no piece."""
    return store.one("""SELECT g.key, g.name FROM pieces p LEFT JOIN copies c ON c.key = p.home
                        JOIN games g ON g.key = COALESCE(c.grp, p.home) WHERE p.key = ?""", (key,))
