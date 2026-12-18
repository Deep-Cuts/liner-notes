"""The library game by game, for Picture Disc: which files are one game, and which to try first.

Picture Disc (github.com/Deep-Cuts/picture-disc) plays a file to catch its title screen and a moment of
play. Going through an old computer's library file by file, most of the work is wasted: the 13,000 files
of one C64 collection are 4,500 games, and the rest are second sides that don't start by themselves,
further copies, loose pieces and tools. ``games`` writes down what the shelf knows (copies.py,
pieces.py, series.py, tosec.py), so a game is played from its best copy, with its other disks at hand,
and its next copy only when that one didn't show it all.

A line a file to play, in the order to try them: ``kind``, ``game``, ``sha1s``, ``name``.

- ``kind``: ``game``, or ``other`` for a file that may hold one (a collection's disk, a file nothing
  names, a cover tape), to be played after every game. Tools, demos, magazines and loose pieces are
  left out.
- ``game``: the same for every copy of a game.
- ``sha1s``: the file's own, then those of its later disks or sides in order, separated by commas.
"""

from __future__ import annotations

import re

from . import series

# TOSEC's lists whose files may hold a game, beside its games': a cover tape is often one or two.
MAY_HOLD = (*series.KINDS, "covertapes")
HEADER = "# Picture Disc games, format 1: kind, game, sha1s, name\n"


def games(store, system: str) -> list[tuple[str, str, str, str]]:
    """The system's lines, games first, each game's copies together in the order its shelf ranks them."""
    rows = store.all(
        """SELECT g.key, g.path, g.name, c.sha1, n.kind, n.listed, n.part, n.front, m.qid, cp.grp,
                  COALESCE(cp.rank, 0) AS rank, s.lead
           FROM games g JOIN cartridge c ON c.key = g.key AND c.size IS g.size AND c.mtime IS g.mtime
           LEFT JOIN file_names n ON n.system = g.system AND n.sha1 = c.sha1
           LEFT JOIN matches m ON m.key = g.key
           LEFT JOIN copies cp ON cp.key = g.key
           LEFT JOIN series s ON s.key = g.key
           WHERE g.system = ? AND g.hidden = 0 AND c.sha1 IS NOT NULL AND g.key NOT IN (SELECT key FROM pieces)
           ORDER BY g.sort_name, g.path""", (system,))
    folders: dict[str, list[str]] = {}
    for f in store.all("SELECT f.key, f.sha1 FROM folder_files f JOIN games g ON g.key = f.key "
                       "WHERE g.system = ? AND g.hidden = 0 ORDER BY f.key, f.place", (system,)):
        folders.setdefault(f["key"], []).append(f["sha1"])
    later: dict[str, dict[str, str]] = {}  # {a first disk's sha1: {"Disk 2": its sha1}}
    for r in rows:
        if r["front"]:
            later.setdefault(r["front"], {}).setdefault(r["part"], r["sha1"])
    known = {r["grp"] or r["key"] for r in rows if r["qid"] or r["listed"] and not r["kind"]}
    out, order = [], {}
    seen = set()
    for r in rows:
        game = r["grp"] or r["key"]
        order.setdefault(game, len(order))
        if r["front"] or r["kind"] and r["kind"] not in MAY_HOLD and game not in known:
            continue
        # A folder is a game its library names. A collection's disk is one game's only when its card is
        # (series.lead '').
        one = (game in known or r["key"] in folders and not r["kind"]) and not r["lead"] and not (r["part"] and not r["front"])
        for place, sha1 in enumerate(folders.get(r["key"]) or [r["sha1"]]):
            if sha1 in seen:
                continue
            seen.add(sha1)
            disks = [sha1, *(s for _, s in sorted(later.get(sha1, {}).items(), key=_part) if s != sha1)]
            out.append(((not one, order[game], r["rank"], place),
                        ("game" if one else "other", game, ",".join(disks), r["name"])))
    return [line for _, line in sorted(out, key=lambda x: x[0])]


def _part(item: tuple[str, str]) -> tuple:
    """'Disk 2, Side B' before 'Disk 10'."""
    return [(int(x), "") if x.isdigit() else (0, x) for x in re.findall(r"\d+|\D+", item[0])], item[1]


def text(store, system: str) -> str:
    return HEADER + "".join("\t".join(" ".join(cell.split()) for cell in line) + "\n" for line in games(store, system))
