"""Numbered disks of one collection, so a shelf shows the collection once.

People who traded C64 games kept them on disks of their own: C64CD'96 Disk 0001 to 4689, Blast from the
Past - Volume 1 to 327. Each is a library file TOSEC names, and together they can be two cards in five.
The ``series`` table says which collection a disk is of, and, while ``hide_copies`` is on (copies.py), a
shelf shows one card for them all, which opens a list of its disks (``games(series=...)``).

A collection is FEWEST or more files TOSEC lists as collections or compilations, whose names differ in a
number after "Disk", "Volume" or "#" and nothing else (``of``). ``lead`` is the disk whose place on the
shelf the collection takes. A disk that holds one game only is that game's copy (copies.py): it stays
in the collection's list, but its shelf card is the game's, so its lead is ''. So is that of a disk
matched to a game because its file is named for it: it may be the only one here with that game.
"""

from __future__ import annotations

import re

KINDS = ("collections", "compilations")  # TOSEC's lists whose files are disks of many programs
FEWEST = 3  # numbers that make a collection
_NUMBERED = re.compile(r"^(.*?)[\s,:-]*(?:\bgames\s+)?(?:\b(?:disk|disc|volume|vol\.?|tape|part|no\.?)\s*#?|#)\s*0*(\d+)\s?[a-z]?$", re.I)
# SQL: leaves out a collection's disks but the one that stands for it.
HIDDEN = " AND g.key NOT IN (SELECT key FROM series WHERE lead NOT IN ('', key))"


def of(name: str) -> tuple[str, int] | None:
    """("Rik's Collection", 83) for "Rik's Collection - Games Disk 083"; None for one with no number."""
    m = _NUMBERED.match(name)
    return (m.group(1), int(m.group(2))) if m and m.group(1) else None


def refresh(store) -> int:
    """Work the collections out again from TOSEC's names and the copies. Returns how many disks their
    cards stand for."""
    found: dict[tuple[str, str], list[tuple]] = {}
    for r in store.all(
            f"""SELECT g.key, g.system, g.path, n.name, n.part, cp.grp, cp.rank, m.qid FROM games g
                JOIN cartridge c ON c.key = g.key AND c.size IS g.size AND c.mtime IS g.mtime
                JOIN file_names n ON n.system = g.system AND n.sha1 = c.sha1 AND n.kind IN ({",".join("?" * len(KINDS))})
                LEFT JOIN matches m ON m.key = g.key LEFT JOIN copies cp ON cp.key = g.key WHERE g.hidden = 0""", KINDS):
        if got := of(r["name"]):
            found.setdefault((r["system"], got[0]), []).append((got[1], r["part"], r["path"], r["key"], r["grp"], r["rank"], r["qid"]))
    rows = []
    for (system, name), disks in found.items():
        if len({d[0] for d in disks}) < FEWEST:
            continue
        here = {d[3] for d in disks}
        disks.sort(key=lambda d: d[:4])
        own = [d for d in disks if not d[6] and (d[4] is None or d[4] in here)]
        lead = next((d[3] for d in own if not d[5]), "")
        kept = {d[3] for d in own}
        rows += [(d[3], system, name, i, lead if d[3] in kept else "") for i, d in enumerate(disks)]
    had = {tuple(r.values()) for r in store.all("SELECT key, system, name, place, lead FROM series")}
    if had != set(rows):
        with store.connect() as db:
            db.execute("DELETE FROM series")
            db.executemany("INSERT INTO series(key, system, name, place, lead) VALUES(?,?,?,?,?)", rows)
    return hidden(store)


def hidden(store) -> int:
    """The cards that the collections' own stand for, beside the copies."""
    return store.one("SELECT COUNT(*) AS n FROM series s LEFT JOIN copies c ON c.key = s.key "
                     "WHERE s.lead NOT IN ('', s.key) AND COALESCE(c.rank, 0) = 0")["n"]


def disks(store, system: str, name: str) -> int:
    """How many disks a collection's list shows: a disk and its other side are one."""
    return store.one("SELECT COUNT(DISTINCT COALESCE(c.grp, s.key)) AS n FROM series s LEFT JOIN copies c ON c.key = s.key "
                     "WHERE s.system = ? AND s.name = ?", (system, name))["n"]


def of_game(store, key: str) -> dict | None:
    """The collection a file is a disk of: {name, disks}; None for any other."""
    r = store.one("SELECT system, name FROM series WHERE key = ?", (key,))
    return {"name": r["name"], "disks": disks(store, r["system"], r["name"])} if r else None
