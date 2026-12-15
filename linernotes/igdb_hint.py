"""A hint while reviewing the "No known dump" group: whether IGDB lists a game of that name on its
system. Only on an install with IGDB set up (igdb.py), and only shown, never kept.

The "No known dump" group on a system's Missing page holds the games Wikidata files there that no
verified dump backs, the list to sort into **Not on the ...** and the rest (corrections.md, phase
7). IGDB keeps its own list of each platform's games, so a game it lists there too most likely
came out there under another name or on a compilation, and one it doesn't is worth a closer look.
IGDB's terms forbid passing its data on: nothing here goes into a correction, its evidence or the
shared list, and the answer is worked out again after a restart. A correction still needs facts
confirmed elsewhere.

What counts as the system on IGDB: its own platform and the regional twins ``igdb.PLATFORMS``
lists beside it (the Famicom for the NES, the MVS for the Neo Geo), never another system's own
platform (the Game Boy Color for the Game Boy), since a game filed on the wrong one of two
siblings is what the review is for.

Which game is the one: a Wikidata label or alias that is an IGDB name on those platforms, letter
for letter once both are normalized (``igdb.canon``), else the label by IGDB's name rules
(``igdb.best``). The platform lists are igdb.py's own, kept in the data folder and read again
monthly; a list not read yet is read when its system's group is first shown. A label held against
a list costs about 50 ms on the NAS, so each answer is kept until the list changes, and the page
asks for a few dozen games at a time.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from pathlib import Path

from . import igdb

MAX_GAMES = 60  # games one request may ask about
AGAIN = 3600  # seconds before a platform list IGDB couldn't give is asked for again
KEEP = 50_000  # answers kept in memory before they are all worked out afresh

_lock = threading.Lock()  # one list read and one set of names worked out at a time
_lists: dict[tuple, tuple] = {}  # (data folder, platforms) -> (stamp, prepared, {canon: name}, {id: name})
_seen: dict[tuple, str] = {}  # (system, qid, label, stamp) -> IGDB's name, or '' when it lists none
_failed: dict[int, float] = {}  # platform -> when IGDB last couldn't give its list


# Where that rule is wrong: IGDB's Famicom (99) is the NES's twin, and only a sibling of the disk system.
OWN = {"fds": (51,)}


def platforms(system: str) -> tuple[int, ...]:
    """The IGDB platforms that are this system: its own, and those it lists that are no other
    system's own (OWN where that is wrong). () for a system IGDB has no platform for."""
    if system in OWN:
        return OWN[system]
    listed = igdb.PLATFORMS.get(system) or ()
    others = {p[0] for s, p in igdb.PLATFORMS.items() if s != system and p}
    return tuple(p for i, p in enumerate(listed) if i == 0 or p not in others)


def _path(data: Path, platform: int) -> Path:
    return Path(data) / "igdb" / f"platform-{platform}.json"


def _fresh(path: Path) -> float | None:
    """The list file's mtime, or None when it is missing or older than igdb.LIST_DAYS."""
    try:
        m = path.stat().st_mtime
    except OSError:
        return None
    return m if m > time.time() - igdb.LIST_DAYS * 86400 else None


def _list(client, data: Path, plats: tuple[int, ...]) -> tuple:
    """The system's platform lists as (stamp, prepared, by canon name, names by id): read from IGDB
    when missing or a month old (igdb.Client.platform_list keeps them), else from the data folder,
    and kept in memory until a file changes. A month-old list serves while IGDB can't give a new
    one, and a list IGDB couldn't give is not asked for again for an hour."""
    for p in plats:
        path = _path(data, p)
        if _fresh(path) is not None or _failed.get(p, 0) > time.time() - AGAIN and path.exists():
            continue
        if _failed.get(p, 0) > time.time() - AGAIN:
            raise OSError(f"IGDB couldn't give platform {p}'s games a moment ago")
        try:
            client.platform_list(data, p)
        except Exception:
            _failed[p] = time.time()
            if not path.exists():
                raise
    stamp = tuple(_path(data, p).stat().st_mtime for p in plats)
    kept = _lists.get((str(data), plats))
    if kept and kept[0] == stamp:
        return kept
    games: list[dict] = []
    for p in plats:
        games += json.loads(_path(data, p).read_text())["games"]
    exact: dict[str, str] = {}
    first: dict[int, str] = {}
    for g in games:
        names = [n for n in g.get("names") or [] if n]
        if not names:
            continue
        first.setdefault(g["id"], names[0])
        for n in names:
            c = igdb.canon(igdb.norm(n))
            if len(c) > 1:
                exact.setdefault(c, names[0])
    _lists[(str(data), plats)] = kept = (stamp, igdb.prepare(games), exact, first)
    return kept


def _aliases(text: str | None) -> list[str]:
    try:
        got = json.loads(text or "[]")
    except ValueError:
        return []
    return [a for a in got if isinstance(a, str)] if isinstance(got, list) else []


def known(store, client, data: Path, games: list[str]) -> dict[str, str]:
    """For each ``system:qid`` in `games` (the first MAX_GAMES), the name IGDB lists it by on that
    system, for those it lists. Lists IGDB can't give now (a failure that passes, keys refused)
    leave their system's games out: the hint is only ever a hint."""
    want: dict[str, list[str]] = {}
    for pair in games[:MAX_GAMES]:
        system, _, qid = pair.partition(":")
        if platforms(system) and qid[:1] == "Q" and qid[1:].isdigit():
            want.setdefault(system, []).append(qid)
    out: dict[str, str] = {}
    with _lock:
        for system, qids in sorted(want.items()):
            plats = platforms(system)
            try:
                stamp, prepared, exact, first = _list(client, data, plats)
            except (igdb.Refused, OSError, ValueError, KeyError, http.client.HTTPException):
                continue  # the network, IGDB, the keys or a list file cut short: no hint this time
            rows = store.all(f"SELECT qid, label, aliases FROM catalog WHERE system = ? "
                             f"AND qid IN ({','.join('?' * len(qids))})", [system, *qids])
            for r in rows:
                label = r["label"] or ""
                key = (system, r["qid"], label, stamp)
                if key not in _seen:
                    if len(_seen) >= KEEP:
                        _seen.clear()
                    _seen[key] = _name(label, _aliases(r["aliases"]), plats, prepared, exact, first)
                if _seen[key]:
                    out[f"{system}:{r['qid']}"] = _seen[key]
    return out


def _name(label: str, aliases: list[str], plats: tuple[int, ...], prepared, exact: dict, first: dict) -> str:
    for n in [label, *aliases]:
        hit = exact.get(igdb.canon(igdb.norm(igdb.title_of(n))))
        if hit:
            return hit
    gid, _score = igdb.best(igdb.title_of(label), prepared, plats)
    return first.get(gid, "") if gid else ""
