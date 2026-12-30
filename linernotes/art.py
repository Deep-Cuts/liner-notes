"""Pictures for games in the library that have none: box, title screen, snap.

The library's own art always wins. A game gets a fetched box only when its
gamelist names no cover, and a title screen and a snap only when it has no
screenshots. Fetched pictures come from libretro-thumbnails on GitHub
(``Named_Boxarts``, ``Named_Titles``, ``Named_Snaps``, all under the same
names) and are kept in the data folder; gamelists.py copies them into the
library for games that have none.

A game's picture is looked for under, in order:

1. its ROM file's name, since libraries use No-Intro names as libretro does:
   ``Mega Man 2 (USA).nes`` is ``Mega Man 2 (USA).png``, in each of the
   system's repositories;
2. the name boxart.py picked for its Wikidata item from the system's list;
3. for a computer game, where a pressing's index lists the repository's names,
   the name filed under its title (``titled``): libretro files most
   computers' pictures under TOSEC's names, ``Joe the Whizz Kid
   (1985)(Fasoulas, Stavros).png`` for ``Joe the Whizz Kid.t64``.

Names go through libretro's own clean-up first: each of ``&*/:`<>?\\|"``
becomes ``_``.

When to fetch:

- on view (a card, the game page): always, at most two requests at once.
  A view waits at most two seconds for a free slot (or for another fetch of
  the same picture), and four in all, then shows the sleeve;
- in the background: first the games on this day (``today``), then title
  screens and snaps for games without screenshots, best known first
  (``history.reading_order``), one picture every two seconds (the requests
  within one, half a second apart). Box art is 0.25 to 0.5 MB a picture, so
  it waits for a view, except for the games on this day, which Discover
  shows at once.

Each picture is asked for once. A picture here is never fetched again, and
one libretro lacks is not asked for again until someone refreshes.

What a try found is remembered in the ``art`` table:

- a picture libretro doesn't have: until a refresh forgets it (``forget_misses``:
  Refresh on the game's page, its system, the library or everything), or
  the item's name changes (a new match, a new list);
- a failure that passes (no network, a timeout, a 5xx, a file cut short, a
  data folder that wouldn't take the picture): ten minutes;
- a failure that won't (over 8 MB, a damaged file, a refusal): a day, then a
  week, then a month.

A 429 from GitHub stops every fetch to that host until the gate opens again
(boxart.Gate); that is not remembered as anything.

Which kinds are fetched at all is the setting ``picture_kinds``, a list of
kind names (all three unless the owner says otherwise). A kind switched off
is never asked for, on view or in the background; the library's own
pictures show as ever, and pictures of that kind fetched earlier stay and
still show until they are forgotten.

A game you don't have (an item page, ``#/item/<system>/<qid>``) gets a title
screen and a snap the same way, under the name boxart.py picked for the item
(it has no ROM to name them after), kept in the same table under
``item_key`` and in the same folder. They come on view, and in the
background only for the games on this day; ``picture_kinds`` doesn't hold
them back: like Discover's covers, they are for games outside the library.
Its box is boxart.py's.

With no library, the games read for the systems you follow (follow.games_sql)
stand in for the library's in the background fill (``explored``): their title
screens and snaps, as items, best known first, at the same pace and of the
kinds ``picture_kinds`` switches on. Their boxes still wait for a view.
"""

from __future__ import annotations

import functools
import hashlib
import re
import threading
import time
import weakref
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from . import boxart, follow, history, names as dumpnames, systems

KINDS = {"box": "Named_Boxarts", "title": "Named_Titles", "snap": "Named_Snaps"}
BACKGROUND = ("title", "snap")  # what the background fill fetches; box waits for a view
ITEM_KINDS = ("title", "snap")  # what an item page fetches here; its box is boxart.py's
ITEM_PICTURES = ("box", "title", "snap")  # all a game you don't have shows: Discover's cover, then these
RETRY_DAYS = (1, 7, 30)  # after the first, second and later failures that won't pass
PACE = 2.0  # seconds between the background's pictures
FLOOR = 0.5  # and between the requests within one picture (other names, symlinks)
DAY = 86400
_UNSAFE = re.compile(r'[&*/:`<>?\\|"]')
FAILURES = 3  # the background stops after this many passing failures in a row (GitHub down, no network)


def kinds_on(store) -> list[str]:
    """The kinds of picture the owner wants fetched (the setting ``picture_kinds``), in KINDS order."""
    chosen = store.setting("picture_kinds")
    if not isinstance(chosen, list):
        return list(KINDS)
    return [k for k in KINDS if k in chosen]


def check_kinds(value) -> list[str]:
    """A ``picture_kinds`` value as the page sends it, checked: a list of kind names, maybe empty."""
    if not isinstance(value, list) or not all(isinstance(k, str) and k in KINDS for k in value):
        raise ValueError(f"picture_kinds takes a list of: {', '.join(KINDS)}.")
    return [k for k in KINDS if k in value]


def libretro_name(text: str) -> str:
    """A name as libretro files it (RetroArch's gfx_thumbnail.c)."""
    return _UNSAFE.sub("_", text)


def lacks(game: dict, kind: str) -> bool:
    """True when the library has no picture of this kind for the game."""
    if kind == "box":
        return not game.get("cover")
    return game.get("screenshots") in (None, "", "[]")


def via_name(store, game: dict) -> str:
    """The picture name boxart.py picked for the game's Wikidata item, as "repo/name"."""
    qid = game.get("qid")
    if qid is None and "qid" not in game:
        m = store.one("SELECT qid FROM matches WHERE key=?", (game["key"],))
        qid = m["qid"] if m else None
    if not qid:
        return ""
    row = store.one("SELECT repo, name FROM boxart WHERE system=? AND qid=?", (game["system"], qid))
    return f"{row['repo']}/{row['name']}" if row else ""


def item_via(store, game: dict, kind: str) -> str:
    """The name a game you don't have (``item_game``) goes by for this kind, as "repo/name": boxart.py's
    for its item (``via_name``), else the TOSEC-named picture its item's title and year find on a
    computer (``titled``), else ''. A library game's is ``via_name``'s alone."""
    via = via_name(store, game)
    if via or not game["key"].startswith("item:"):
        return via
    return _titled_via(store, game, kind)


def _titled_via(store, game: dict, kind: str) -> str:
    found = titled(store, game, kind)
    return f"{found[0][0]}/{found[0][1]}" if found else ""


def names(game: dict, via: str) -> list[tuple[str, str]]:
    """(repo, file name) to try, in order: the ROM's own name in each repository, then the item's.
    A game you don't have has no ROM: only the item's."""
    out = []
    if game.get("path"):
        stem = PurePosixPath(game["path"]).stem
        out = [(repo, libretro_name(stem) + ".png") for repo in boxart.REPOS.get(game["system"], ())]
    if via:
        repo, name = via.split("/", 1)
        if (repo, name) not in out:
            out.append((repo, name))
    return out


# -- a computer game's pictures by its title -------------------------------------------------------
# libretro-thumbnails files most computers' pictures under TOSEC's names ("Joe the Whizz Kid
# (1985)(Fasoulas, Stavros)[cr Triad].png"): the title, the year and the publisher, then the dump's
# flags. A library's file is often named for the title alone ("Joe the Whizz Kid.t64"), so where a
# pressing's index lists the repository's names, a computer game's picture is also looked for by
# its title: the name whose title (before the first "(" or "[") is the game's, as names.name_key
# folds titles, the plain dump before its cracks and alternates.

_DATE_RE = re.compile(r"^(\d{4}|[12][0-9x]{3})(?:-[0-9x]{2}){0,2}$")
_GROUP_RE = re.compile(r"\(([^()]*)\)")
_FLAG_RE = re.compile(r"\[[^\]]*\]")
_PART_RE = re.compile(r"^(?:Disk|Side|Tape|Part|File) ", re.I)
_FIRST_RE = re.compile(r"\b(?:1 of \d+|Side A)\b", re.I)
_LATER_RE = re.compile(r"\b(?:Side [B-Z2-9]|(?:[2-9]|\d\d+) of \d+)\b", re.I)


def release(stem: str) -> tuple[str, tuple[int | None, str], tuple] | None:
    """A picture or ROM name (without its extension) as (title key, release, rank): the release is
    TOSEC's (year, publisher in lower case; year 0 for "19xx") or, for a name with no date, (None,
    its first group);
    the rank orders one release's dumps, the plainest first (fewest [flags], the first disk, fewest
    groups). None for a name that is no game as sold (names.parse_name: a demo, a hack)."""
    title = dumpnames.parse_name(stem)
    if not title:
        return None
    m = dumpnames.CUT_RE.search(stem)
    rest = stem[m.start():] if m else ""
    groups = _GROUP_RE.findall(rest)
    flags = len(_FLAG_RE.findall(rest))
    dated = bool(groups) and bool(_DATE_RE.match(groups[0].strip()))
    if dated:
        year = int(groups[0][:4]) if groups[0][:4].isdigit() else 0
        rel = (year, groups[1].strip().casefold() if len(groups) > 1 else "")
        region = 0
    else:
        rel = (None, groups[0].strip().casefold() if groups else "")
        region = min((boxart.PREFER.get(r.strip(), 3) for r in groups[0].split(",")), default=0) if groups else 0
    parts = [g for g in groups if _PART_RE.match(g.strip())]
    part = 0 if not parts else 1 if all(_FIRST_RE.search(g) and not _LATER_RE.search(g) for g in parts) else 2
    return dumpnames.name_key(title), rel, (flags, part, region, len(groups), len(stem))


_titles: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # store -> {(repo, kind): (index state, table)}
_titles_lock = threading.Lock()


def by_title(store, repo: str, kind: str) -> dict[str, dict[tuple, list]]:
    """The index's names for a repository and kind by title: {title key: {release: [rank, name,
    dumps]}}, each release's plainest dump. Empty when the index doesn't hold the repository. Kept
    while the index is the same (``art_names_state``)."""
    state = store.one("SELECT read_at, count FROM art_names_state WHERE repo = ?", (repo,))
    if not state:
        return {}
    at, stamp = (repo, kind), (state["read_at"], state["count"])
    with _titles_lock:
        hit = _titles.get(store, {}).get(at)
    if hit and hit[0] == stamp:
        return hit[1]
    table: dict[str, dict[tuple, list]] = {}
    for r in store.all("SELECT name FROM art_names WHERE repo = ? AND kind = ?", (repo, kind)):
        got = release(r["name"][:-4]) if r["name"].endswith(".png") else None
        if not got:
            continue
        key, rel, rank = got
        best = table.setdefault(key, {}).setdefault(rel, [rank, r["name"], 0])
        best[2] += 1
        if rank < best[0] or (rank == best[0] and r["name"] < best[1]):
            best[0], best[1] = rank, r["name"]
    with _titles_lock:
        _titles.setdefault(store, {})[at] = (stamp, table)
    return table


def pick(releases: dict[tuple, list], year: int | None, own: tuple | None = None) -> str | None:
    """The picture name for a game among its title's releases (``by_title``).

    The release the game's own TOSEC name gives (`own`) when it is there. Else, with the game's
    year, the releases of that year (a year either side, for a dump dated by its re-release) and
    those with no date (No-Intro's, a bare title); with no year, the dated only when they agree on
    one, since two games of one title years apart are often two games. Of those, the plainest
    dump (fewest flags, the first disk, the preferred region), then the nearest year, then the
    release most dumps share; TOSEC's of an unknown year ("19xx") only when nothing else will do."""
    if own and own in releases:
        return releases[own][1]
    found = [(rel, v) for rel, v in releases.items() if not rel[0] or year is None or abs(rel[0] - year) <= 1]
    if year is None and len({rel[0] for rel, _ in found if rel[0]}) > 1:
        found = [(rel, v) for rel, v in found if rel[0] is None]
    if not found:
        return None

    def order(f):
        (dated, _), (rank, name, dumps) = f
        return dated == 0, rank[:3], abs(dated - year) if year and dated else 0, -dumps, name
    return min(found, key=order)[1][1]


def titled(store, game: dict, kind: str) -> list[tuple[str, str]]:
    """(repo, file name) of a computer game's picture of this kind by its title, one per repository
    the index holds: its ROM's title, then the gamelist's, then its Wikidata item's, the first that
    finds one. Nothing for other systems, or where no pressing's index holds the repository."""
    system = systems.get(game["system"])
    if system is None or system.kind != "computer":
        return []
    tables = [(repo, t) for repo in boxart.REPOS.get(game["system"], ()) if (t := by_title(store, repo, kind))]
    if not tables:
        return []
    own, year, titles = None, None, []
    if game.get("path"):
        got = release(PurePosixPath(game["path"]).stem)
        if got:
            titles.append(got[0])
            own = got[1] if got[1][0] is not None else None
            year = own[0] if own else None
            year = year or None  # "19xx" says nothing
    row = store.one("SELECT name, year FROM games WHERE key = ?", (game["key"],)) \
        if not game["key"].startswith("item:") else None
    if row:
        titles.append(dumpnames.name_key(row["name"]))
        year = year or row["year"]
    if game.get("qid"):
        item = store.one("SELECT label, year FROM catalog WHERE system = ? AND qid = ?", (game["system"], game["qid"]))
        if item:
            titles.append(dumpnames.name_key(item["label"]))
            year = year or item["year"]
    out = []
    for repo, table in tables:
        for key in dict.fromkeys(t for t in titles if t):
            name = pick(table[key], year, own) if key in table else None
            if name:
                out.append((repo, name))
                break
    return out


def settled(row: dict | None, via: str, now: float | None = None) -> bool:
    """Nothing to fetch: the picture is here, or libretro lacks it (until a refresh forgets
    that), or a failure is still waiting its turn; and no new name has come up since."""
    if not row:
        return False
    if row["file"]:
        return True
    if row.get("error"):
        now = time.time() if now is None else now
        if now >= row["retry_at"]:
            return False
    return not via or via == row["via"]


def fetchable(game: dict, kind: str, row: dict | None, via: str, now: float | None = None,
              on: bool = True) -> bool:
    """Worth showing a slot for: the library has none, and either it was fetched already or it may be
    (the kind is switched on, libretro may have it, and it isn't a known miss)."""
    if not lacks(game, kind) or game["system"] not in boxart.REPOS:
        return False
    return bool(row and row["file"]) or (on and not settled(row, via, now))


def rows(store, key: str) -> dict[str, dict]:
    return {r["kind"]: r for r in store.all("SELECT * FROM art WHERE key=?", (key,))}


def files(store, key: str) -> list[str]:
    """The fetched pictures a game has, for its art tag."""
    return [r["file"] for r in store.all("SELECT file FROM art WHERE key=? AND file IS NOT NULL "
                                         "ORDER BY kind", (key,))]


def view(store, game: dict) -> dict:
    """What the game page should show: kinds to ask /media for, and those already here."""
    have = rows(store, game["key"])
    via = via_name(store, game)
    now = time.time()
    on = kinds_on(store)
    return {"fill": [k for k in KINDS if fetchable(game, k, have.get(k), via, now, k in on)],
            "fetched": [k for k in KINDS if have.get(k) and have[k]["file"] and lacks(game, k)]}


def item_key(system: str, qid: str) -> str:
    """The ``art`` key for a game you don't have. Never a game's key: those have a file after the
    system folder, so at least two slashes."""
    return f"item:{system}/{qid}"


def item_game(system: str, qid: str) -> dict:
    """A game you don't have, as ``get`` takes a game: no ROM, no pictures of its own."""
    return {"key": item_key(system, qid), "system": system, "path": "", "cover": "", "screenshots": "[]",
            "qid": qid}


def item_view(store, system: str, qid: str) -> dict:
    """What an item page should ask /media/item for: the title screen and snap that are here, or
    may be fetched (libretro has a name for the item or its title, and no recent try says it lacks
    them)."""
    game = item_game(system, qid)
    have = rows(store, game["key"])
    now = time.time()
    vias = {k: item_via(store, game, k) for k in ITEM_KINDS}
    return {"fill": [k for k in ITEM_KINDS if fetchable(game, k, have.get(k), vias[k], now, on=bool(vias[k]))]}


def item_get(store, root: Path, system: str, qid: str, kind: str, fetch=boxart.fetch_bytes, gate=None,
             timeout: float | None = None, deadline: float | None = None, pace: float = 0.0,
             floor: float = 0.0) -> tuple[Path | None, bool]:
    """A title screen or snap for a game you don't have, fetching it if need be: as ``get``, under
    the item's own picture name (or its title's, ``item_via``) only, whatever ``picture_kinds`` says."""
    if kind not in ITEM_KINDS:
        return None, False
    game = item_game(system, qid)
    if not item_via(store, game, kind):
        return None, False  # libretro has no name for it: nothing to ask, nothing to remember
    return get(store, root, game, kind, fetch, gate, pace, floor, timeout=timeout, deadline=deadline,
               switched=False)


def item_wanted(store, box_root: Path, system: str, qid: str, now: float | None = None) -> list[str]:
    """The pictures still to fetch for a game you don't have on this system, in ITEM_PICTURES order:
    its cover (boxart.py's, kept in `box_root`) and its title screen and snap, less what is here,
    what libretro has no name for and what a recent try is still remembered for. A computer game
    with no name for its item may still find a title screen and snap by its title (``item_via``),
    never a cover. Whatever ``picture_kinds`` says. Asks nothing of GitHub."""
    game = item_game(system, qid)
    via = via_name(store, game)
    have = rows(store, game["key"])
    now = time.time() if now is None else now
    out = [] if not via or boxart.cover_settled(store, box_root, system, qid) else ["box"]
    for k in ITEM_KINDS:
        v = via or item_via(store, game, k)
        if v and not settled(have.get(k), v, now):
            out.append(k)
    return out


def item_fetches(store, root: Path, box_root: Path, system: str, qid: str, fetch=boxart.fetch_bytes,
                 gate=None, pace: float = 0.0, floor: float = 0.0,
                 kinds=None) -> list[tuple[str, Callable[[], tuple[Path | None, bool]]]]:
    """The fetches for one game you don't have on this system, the cover first: [(kind, call)], where
    each call fetches that picture now and returns (its path or None, whether it was downloaded just
    now). The cover is boxart.py's (``boxart.image``, kept in `box_root`, where Discover finds it);
    the title screen and snap are ``item_get``'s (in `root`, where its page finds them). They raise as
    those do: ``boxart.NotNow`` and ``boxart.Unwritable`` mean stop, anything else is that picture's.

    `kinds` defaults to ``item_wanted``. `pace` spaces pictures and `floor` the requests within one,
    for the background; a page waiting passes neither. Run them in order, catching per call, so one
    picture's failure doesn't cost the others (``fill_today`` does)."""
    def cover() -> tuple[Path | None, bool]:
        path = boxart.cover_path(store, box_root, system, qid)
        here = path is not None and path.is_file()
        got = boxart.image(store, box_root, system, qid, fetch, gate, pace=pace, floor=floor)
        return got, got is not None and not here

    kinds = item_wanted(store, box_root, system, qid) if kinds is None else kinds
    return [(k, cover if k == "box" else functools.partial(item_get, store, root, system, qid, k, fetch, gate,
                                                            pace=pace, floor=floor))
            for k in ITEM_PICTURES if k in kinds]


def _file(kind: str, system: str, repo: str, name: str) -> str:
    # Named by what it is, so games that share a picture (clone sets, two copies) share the file.
    digest = hashlib.sha1(f"{repo}/{KINDS[kind]}/{name}".encode()).hexdigest()[:20]
    return f"{system}/{kind}/{digest}.png"


class Damaged(ValueError):
    """A PNG without its end: cut short upstream, or not a picture after all."""


def image(store, root: Path, game: dict, kind: str, fetch=boxart.fetch_bytes, gate=None,
          pace: float = 0.0, floor: float = 0.0, timeout: float | None = None,
          deadline: float | None = None) -> Path | None:
    """The fetched picture of this kind for a library game, fetching it if need be (see ``get``)."""
    return get(store, root, game, kind, fetch, gate, pace, floor, timeout, deadline)[0]


def _known(store, root: Path, game: dict, kind: str) -> tuple[dict | None, str, Path | None, bool]:
    """(row, via, the picture if it is here, whether a recent try still stands)."""
    row = store.one("SELECT * FROM art WHERE key=? AND kind=?", (game["key"], kind))
    if row and row["file"] and (root / row["file"]).is_file():
        return row, "", root / row["file"], True
    via = item_via(store, game, kind)
    return row, via, None, bool(row and not row["file"] and settled(row, via))


def get(store, root: Path, game: dict, kind: str, fetch=boxart.fetch_bytes, gate=None,
        pace: float = 0.0, floor: float = 0.0, timeout: float | None = None,
        deadline: float | None = None, switched: bool = True) -> tuple[Path | None, bool]:
    """The fetched picture of this kind for a library game, and whether it was downloaded just now.

    None when the library has its own, libretro has none, a try is still
    remembered, or the kind is switched off (``picture_kinds``). A failure is remembered, then raised. Raises
    ``boxart.NotNow`` (a 429 pause, no slot or lock free within `timeout`,
    past `deadline` on the gate's clock), which is not remembered, and
    ``boxart.Unwritable``. `pace` spaces pictures (the wait comes before any
    lock is taken, so a view never waits behind it), `floor` the requests
    within one. `switched` False fetches whatever ``picture_kinds`` says (item pages).
    """
    if kind not in KINDS or not lacks(game, kind) or game["system"] not in boxart.REPOS:
        return None, False
    root = Path(root)
    gate = gate or boxart.GATE
    key = game["key"]
    row, via, here, done = _known(store, root, game, kind)
    if done:
        return here, False
    if switched and kind not in kinds_on(store):
        return None, False  # never asked for; one fetched before it was switched off still shows
    gate.pace(pace)
    with boxart.lock(f"art:{key}:{kind}", gate.left(timeout, deadline)):
        row, via, here, done = _known(store, root, game, kind)  # another view may have just fetched it
        if done:
            return here, False
        now = time.time()
        todo = names(game, via)
        todo += [n for n in titled(store, game, kind) if n not in todo]
        if row and not row["file"] and not row["error"]:
            # A miss under the old names: only the item's new name is worth a request.
            todo = todo[len(names(game, "")):]
        refused = None
        for repo, name in todo:
            rel = _file(kind, game["system"], repo, name)
            path = root / rel
            downloaded = False
            with boxart.lock(rel, gate.left(timeout, deadline)):  # games that share the file share the request
                if not path.is_file():
                    file = boxart.file_for(store, repo, kind, name)
                    if file is None:
                        continue  # a pressing's index says libretro has no picture of this name: not asked for
                    try:
                        data = boxart.follow(repo, f"{KINDS[kind]}/{file}", fetch, gate, pace, floor, timeout,
                                             deadline)
                    except boxart.NotNow:
                        raise
                    except Exception as e:
                        if boxart.transient(e):
                            _failed(store, key, kind, via, e, row, soon=True)
                            raise
                        refused = e  # this name won't do; another may
                        continue
                    finally:
                        pace = 0.0  # the picture has begun; the rest of its requests only keep the floor
                    if data and data.startswith(b"\x89PNG") and not boxart.is_png(data):
                        refused = Damaged(f"{name} is cut short or damaged")
                        continue
                    if not boxart.is_png(data):
                        continue
                    try:
                        boxart.save(path, data)
                    except boxart.Unwritable as e:
                        _failed(store, key, kind, via, e, row, soon=True)  # not every view downloads it again
                        raise
                    downloaded = True
            _remember(store, key, kind, rel, via)
            return path, downloaded
        if refused is not None:
            _failed(store, key, kind, via, refused, row, soon=False)
            raise refused
        _remember(store, key, kind, None, via)
    return None, False


def _remember(store, key: str, kind: str, rel: str | None, via: str) -> None:
    """A picture found (rel), or none under any name tried: not asked again until a refresh."""
    store.run("INSERT OR REPLACE INTO art(key, kind, file, via, tried_at, retry_at, tries, error) "
              "VALUES(?,?,?,?,?,0,0,'')", (key, kind, rel, via, time.time()))


def forget_misses(store, keys: list[str] | None = None, system: str | None = None,
                  items: bool = True, before: float | None = None) -> int:
    """A refresh: forget what libretro lacked, and failures still waiting, so they are asked for
    again (on view, or by the background fill). Pictures here stay: they never change. Either
    `keys`, or every library game (of `system`, if given) and, with `items`, the games you
    don't have (of `system`). Only tries made before `before` (when the refresh began), so a
    refresh carried on does not forget what it already asked. Returns how many it forgot."""
    clause, args = "file IS NULL", []
    if before is not None:
        clause += " AND tried_at < ?"
        args.append(before)
    if keys is not None:
        n = 0
        for i in range(0, len(keys), 500):
            batch = keys[i:i + 500]
            n += store.run(f"DELETE FROM art WHERE {clause} AND key IN ({','.join('?' * len(batch))})",
                           [*args, *batch])
        return n
    if not system and items:  # everything: every game's, and rows of games since gone
        return store.run(f"DELETE FROM art WHERE {clause}", args)
    own = "key IN (SELECT key FROM games" + (" WHERE system = ?)" if system else ")")
    scope = [own] + (["key LIKE ? ESCAPE '\\'"] if items else [])
    scope_args = ([system] if system else []) + \
        ([item_key(system, "%").replace("_", "\\_") if system else "item:%"] if items else [])
    return store.run(f"DELETE FROM art WHERE {clause} AND ({' OR '.join(scope)})", [*args, *scope_args])


def _failed(store, key: str, kind: str, via: str, e: Exception, row: dict | None, soon: bool) -> None:
    now = time.time()
    tries = (row["tries"] if row and row["error"] else 0) + (0 if soon else 1)
    wait = boxart.RETRY_SOON if soon else RETRY_DAYS[min(tries, len(RETRY_DAYS)) - 1] * DAY
    store.run("INSERT OR REPLACE INTO art(key, kind, file, via, tried_at, retry_at, tries, error) "
              "VALUES(?,?,NULL,?,?,?,?,?)", (key, kind, via, now, now + wait, tries, str(e)[:300] or type(e).__name__))


def background(store, kinds=None) -> list[str]:
    """The kinds the background fetches: title screens and snaps (or `kinds`), less those switched off."""
    on = kinds_on(store)
    return [k for k in (BACKGROUND if kinds is None else kinds) if k in on]


def order(store, kinds=None) -> list[dict]:
    """Library games that still want a title screen or snap, best known first; with no library,
    the games read for the systems you follow (``explored``).

    Only kinds switched on count (``background``): with none, nothing does.
    The ranking is the history sync's (``history.reading_order``): fame
    within each system, the headliners of every system before the rest.
    Games it doesn't rank (no match yet) come after, system by system.
    """
    kinds = background(store, kinds)
    if not kinds:
        return []
    games = store.all("""SELECT g.key, g.system, g.path, g.cover, g.screenshots, g.sort_name, m.qid
                         FROM games g LEFT JOIN matches m ON m.key = g.key
                         WHERE g.hidden = 0 AND g.screenshots IN ('', '[]')""")
    games = [g for g in games if g["system"] in boxart.REPOS]
    if not games:
        return [] if follow.has_library(store) else explored(store, kinds)
    have: dict[tuple[str, str], dict] = {(r["key"], r["kind"]): r for r in store.all(
        "SELECT key, kind, file, via, retry_at, error FROM art")}
    vias = {(r["system"], r["qid"]): f"{r['repo']}/{r['name']}" for r in store.all(
        "SELECT system, qid, repo, name FROM boxart")}
    now = time.time()
    todo = []
    for g in games:
        g["via"] = vias.get((g["system"], g["qid"]), "") if g["qid"] else ""
        if any(not settled(have.get((g["key"], k)), g["via"], now) for k in kinds):
            todo.append(g)
    rank: dict[tuple[str, str], int] = {}
    for n, r in enumerate(history.reading_order(store, now, articles=False)):
        rank.setdefault((r["system"], r["qid"]), n)
    place = {s: n for n, s in enumerate(history.system_order(store, list({g["system"] for g in todo})))}
    todo.sort(key=lambda g: (rank.get((g["system"], g["qid"]), len(rank)), place[g["system"]], g["sort_name"]))
    return todo


def explored(store, kinds) -> list[dict]:
    """``order`` with no library: the games read so far for the systems you follow
    (follow.games_sql) that still want a picture of `kinds` libretro has a name for, as items
    (``item_game``) on the system the explore reading puts them first on, best known first
    (``history.explore_order``). A computer game with no name for its item goes by the TOSEC-named
    picture its title finds (``item_via``). Only title screens and snaps: a box waits for a view."""
    kinds = [k for k in kinds if k in ITEM_KINDS]
    if not kinds:
        return []
    sql, args = follow.games_sql(store, every=True)
    read = {(r["system"], r["qid"]) for r in store.all(f"SELECT DISTINCT system, qid FROM ({sql})", args)}
    ids = sorted({s for s, _ in read if s in boxart.REPOS})
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    vias = {(r["system"], r["qid"]): f"{r['repo']}/{r['name']}" for r in store.all(
        f"SELECT system, qid, repo, name FROM boxart WHERE system IN ({marks})", ids)}
    have: dict[tuple[str, str], dict] = {(r["key"], r["kind"]): r for r in store.all(
        "SELECT key, kind, file, via, retry_at, error FROM art WHERE key LIKE 'item:%'")}
    now = time.time()
    todo = []
    computers = {s for s in ids if systems.get(s).kind == "computer"}
    for r in history.explore_order(store, ids):
        pair = (r["system"], r["qid"])
        if pair not in read:
            continue
        g = item_game(*pair)
        via = vias.get(pair, "")
        each = {k: via or (_titled_via(store, g, k) if pair[0] in computers else "") for k in kinds}
        if not any(each.values()):
            continue
        g["via"] = via or next(v for v in each.values() if v)
        if any(v and not settled(have.get((g["key"], k)), v, now) for k, v in each.items()):
            todo.append(g)
    return todo


def fill(store, root: Path, fetch=boxart.fetch_bytes, gate=None, stop=None, progress=None,
         pace: float = PACE, kinds=None) -> dict:
    """Fetch title screens and snaps for games without screenshots, one picture every `pace` s.

    Only the kinds switched on in ``picture_kinds`` (``background``).

    Stops at once when GitHub answers 429 (the gate stays closed for a
    while) or the data folder won't take a picture (``report["error"]``
    says why), and after FAILURES passing failures in a row (the gate logs
    the first). A failure that won't pass is logged and remembered, and the
    fill goes on. "fetched" counts pictures downloaded, not those already here."""
    kinds = background(store, kinds)
    todo = [(g["key"], [(kind, functools.partial(get, store, root, g, kind, fetch, gate, pace, FLOOR))
                        for kind in kinds if kind in ITEM_KINDS or not g["key"].startswith("item:")])
            for g in order(store, kinds)]
    return _fill(store, todo, stop, progress, "Pictures")


def today(store, box_root: Path, games: list[dict] | None = None) -> list[dict]:
    """The games on this day (``history.on_this_day``, or `games`) with pictures still to fetch, in
    that order: ``{qid, game, kinds}``.

    A game in the library (on any system) is that game: the box, title screen and snap it lacks,
    of the kinds ``picture_kinds`` switches on, box included. A game you don't have is an item
    (``item_game``) on the first of its systems that libretro has a name for, in
    ``history.system_order``, else on the first computer whose TOSEC names its title finds
    (``item_via``): its ``item_wanted``. What is here, or remembered as missing or
    failing lately, is left out. Asks nothing of GitHub."""
    games = history.on_this_day(store) if games is None else games
    if not games:
        return []
    qids = [g["qid"] for g in games]
    q = ",".join("?" * len(qids))
    owned: dict[str, dict] = {}
    for r in store.all(f"""SELECT g.key, g.system, g.path, g.cover, g.screenshots, m.qid
                           FROM matches m JOIN games g ON g.key = m.key
                           WHERE g.hidden = 0 AND m.qid IN ({q}) ORDER BY g.sort_name, g.key""", qids):
        if r["system"] in boxart.REPOS:
            owned.setdefault(r["qid"], r)
    named: dict[str, list[str]] = {}
    for r in store.all(f"SELECT system, qid FROM boxart WHERE qid IN ({q})", qids):
        named.setdefault(r["qid"], []).append(r["system"])
    on = kinds_on(store)
    now = time.time()
    out = []
    for g in games:
        if g["qid"] in owned:
            game = owned[g["qid"]]
            via = via_name(store, game)
            have = rows(store, game["key"])
            kinds = [k for k in KINDS if k in on and lacks(game, k) and not settled(have.get(k), via, now)]
            if kinds:
                out.append({"qid": g["qid"], "game": game, "kinds": kinds})
            continue
        listed = history.system_order(store, [s for s in named.get(g["qid"], []) if s in g["systems"]])
        if not listed:  # no name for its item: a computer's may still find pictures by its title
            listed = [s for s in history.system_order(store, [s for s in g["systems"] if s in boxart.REPOS
                                                              and systems.get(s).kind == "computer"])
                      if any(item_via(store, item_game(s, g["qid"]), k) for k in ITEM_KINDS)][:1]
        if not listed:
            continue  # libretro has no name for it on any system it may show on: nothing to ask
        kinds = item_wanted(store, box_root, listed[0], g["qid"], now)
        if kinds:
            out.append({"qid": g["qid"], "game": item_game(listed[0], g["qid"]), "kinds": kinds})
    return out


def fill_today(store, root: Path, box_root: Path, fetch=boxart.fetch_bytes, gate=None, stop=None,
               progress=None, pace: float = PACE, games: list[dict] | None = None) -> dict:
    """Fetch the pictures ``today`` lists, one picture every `pace` s; stops and counts as ``fill``
    does. A game you don't have goes through ``item_fetches``, as its page would."""
    todo = []
    for t in today(store, box_root, games):
        g = t["game"]
        if g["key"].startswith("item:"):
            steps = item_fetches(store, root, box_root, g["system"], t["qid"], fetch, gate, pace, FLOOR, t["kinds"])
        else:
            steps = [(k, functools.partial(get, store, root, g, k, fetch, gate, pace, FLOOR)) for k in t["kinds"]]
        todo.append((g["key"], steps))
    return _fill(store, todo, stop, progress, "Pictures for on this day")


def _fill(store, todo: list[tuple[str, list]], stop, progress, say: str) -> dict:
    """Each game's fetches in turn: `todo` holds (the game's key, [(kind, a call that fetches it and
    returns (path, downloaded just now))])."""
    report = {"games": len(todo), "fetched": 0, "missing": 0, "failed": 0, "stopped": "", "error": ""}
    failures = 0
    for n, (key, steps) in enumerate(todo, 1):
        if stop is not None and stop.is_set():
            report["stopped"] = "stopped"
            break
        if progress:
            progress(f"{say}: {n} of {len(todo)}")
        for kind, call in steps:
            try:
                got, new = call()
            except boxart.NotNow:
                report["stopped"] = "rate limited"
                return report
            except boxart.Unwritable as e:
                report.update(stopped="cannot save", error=str(e))
                return report
            except Exception as e:
                report["failed"] += 1
                if not boxart.transient(e):  # one bad picture must not stop the rest
                    store.log("pictures", f"Could not fetch a {kind} picture for {key}: {e}")
                    continue
                failures += 1
                if failures >= FAILURES:  # a dead network does
                    report["stopped"] = "failing"
                    return report
                continue
            failures = 0
            if new:
                report["fetched"] += 1
            elif not got:
                report["missing"] += 1
    return report


def card_box(r: dict, on: bool = True) -> bool:
    """Whether a card should ask for a fetched box. The row carries art_file, art_retry, art_error,
    art_via and art_now_via (see Service.CARD_SQL); `on` is whether box art is switched on."""
    row = None
    if r.get("art_retry") is not None:
        row = {"file": r.get("art_file"), "retry_at": r["art_retry"], "error": r.get("art_error") or "",
               "via": r.get("art_via") or ""}
    return fetchable({"system": r["system"], "cover": r.get("cover")}, "box", row, r.get("art_now_via") or "",
                     on=on)
