"""Discover's spotlight: one game's story, told from what is already here.

The pool is the catalogue's games first released on today's month and day, owned or not
(``history.catalog_on_day``, so 29 February's games have 28 February in other years), as
Discover would show them (``history.shown``). A game in it is ready when the database holds
its article's lead and the disk holds at least its cover or a screenshot: the library's own,
or one fetched from libretro-thumbnails. Only ready games are picked, so the spotlight never
waits on the network: the history sync, the daily read of the games on this day and setup's
warm-up (``Service.warm_spotlight``) bring them.

The pick is drawn by fame, stable for the day: each game draws a number from a stream seeded
by the day and its Wikidata item, weighted by how many Wikipedias write about it
(``catalog.links``, plus one). The first is the day's pick, remembered (the setting
``spotlight``), so a game that becomes ready later in the day doesn't take its place. The
next few come along too, so "Another" shows one at once.

When none of today's games is ready, the pick comes from the archive: the best-known games
whose article is here, drawn the same way. When none of those is ready either, there is no
spotlight at all.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import math
from pathlib import Path

from . import adult, art, boxart, frames, history

CANDIDATES = 6  # games sent with the pick, so "Another" needs nothing from the server
ARCHIVE_LOOK = 400  # the best-known games with an article drawn from for "from the archive"
LOOK = 48  # games whose pictures are looked for first, in the drawn order (then twice as many)


def day_games(store, day: datetime.date) -> list[dict]:
    """The catalogue's games first released on `day`'s month and day, best known first, as
    Discover would show them: ``catalog_on_day``'s rows, each with ``owned`` (bool)."""
    rows, owned = history.shown(store, history.catalog_on_day(store, day.month, day.day, year=day.year))
    if adult.mode(store) != "show":
        flagged = adult.adult_qid_pairs(store, [(s, r["qid"]) for r in rows for s in r["systems"]])
        rows = [r for r in rows if not any((s, r["qid"]) in flagged for s in r["systems"])]
    for r in rows:
        r["owned"] = r["qid"] in owned
    return rows


def archive_games(store, limit: int = ARCHIVE_LOOK) -> list[dict]:
    """The `limit` best-known catalogue games whose article's lead is here, as Discover would show
    them: rows as ``day_games``'. A game's rows share its links, so read in the order of
    ``catalog_links`` they mostly come together, and the read stops a little past the last one
    wanted."""
    found: dict[str, dict] = {}
    for r in store.all(f"""
            SELECT c.qid, c.label, c.released, c.year, c.enwiki, c.links, c.system
            FROM catalog c JOIN items i ON i.qid = c.qid JOIN articles a ON a.title = i.enwiki
            WHERE COALESCE(c.kind, '') = '' AND c.dumped IS NOT 0 AND COALESCE(a.lead, '') != ''
            {adult.feature_catalog_sql(store, "c")}
            ORDER BY c.links DESC, c.qid DESC LIMIT ?""", (limit * 8,)):
        g = found.get(r["qid"])
        if g is None:
            if len(found) >= limit:
                continue  # one past the last wanted: only the systems of those found still count
            g = found[r["qid"]] = {"qid": r["qid"], "label": r["label"], "released": r["released"],
                                   "year": r["year"], "enwiki": r["enwiki"], "links": r["links"], "systems": []}
        g["label"] = min(g["label"], r["label"])
        g["released"] = min(g["released"] or "", r["released"] or "")
        g["year"] = min((y for y in (g["year"], r["year"]) if y is not None), default=None)
        g["enwiki"] = max(g["enwiki"] or "", r["enwiki"] or "") or None
        g["systems"].append(r["system"])
    rows = list(found.values())
    for r in rows:
        r["systems"] = sorted(r["systems"])
    rows, owned = history.shown(store, rows)
    for r in rows:
        r["owned"] = r["qid"] in owned
    return rows


def leads(store, games: list[dict]) -> dict[str, dict]:
    """qid -> {title, lead} for the games whose article's lead is here. The article is the one the
    item names once its credits are read, else the catalogue's."""
    qids = [g["qid"] for g in games]
    out: dict[str, dict] = {}
    for i in range(0, len(qids), 500):
        batch = qids[i:i + 500]
        items = {r["qid"]: r["enwiki"] for r in store.all(
            f"SELECT qid, enwiki FROM items WHERE qid IN ({','.join('?' * len(batch))})", batch)}
        titles = {g["qid"]: items[g["qid"]] if g["qid"] in items else g.get("enwiki")
                  for g in games[i:i + 500]}
        wanted = [t for t in set(titles.values()) if t]
        if not wanted:
            continue
        found = {r["title"]: r for r in store.all(
            f"SELECT title, revid, lead FROM articles WHERE title IN ({','.join('?' * len(wanted))}) "
            "AND COALESCE(lead, '') != ''", wanted)}
        for qid, title in titles.items():
            if title in found:
                out[qid] = found[title]
    return out


def pictures(store, data: Path, config, games: list[dict], place: dict[str, int] | None = None) -> dict[str, dict]:
    """What the spotlight can show of each of `games` from the disk alone: qid -> pictures, for
    those with at least one here. A few queries for the lot, then a look at the disk.

    A game you have: its first copy with the most to show, ``{key, system, cover, shots}``, where
    ``cover`` says /media has a cover for it (the library's, or a box fetched for it) and
    ``shots`` lists what to ask /media for, gameplay first: the library's screenshots from the
    second on, then the first (usually the title screen), or Picture Disc's takes ("pd-<take>",
    gameplay first), or a fetched snap, then title screen.

    A game you don't have: its first system (`place`, ``history.system_order``'s, read here when
    not given) with a picture here, ``{system, box, shots}``, ``box`` being the cover's libretro
    name when the cover is here, and ``shots`` what /media/item has: Picture Disc's takes for the
    game ("pd-<take>", gameplay first, frames.of_item), then the fetched snap and title screen
    of a kind no take fills."""
    if not games:
        return {}
    mine = [g["qid"] for g in games if g.get("owned")]
    rest = [g for g in games if not g.get("owned")]
    copies: dict[str, list[dict]] = {}
    for batch in _batches(mine):
        for r in store.all(f"""SELECT m.qid, g.key, g.system, g.library, g.cover, g.screenshots FROM matches m
                               JOIN games g ON g.key = m.key WHERE g.hidden = 0 AND m.qid IN ({_marks(batch)})
                               ORDER BY g.sort_name, g.key""", batch):
            copies.setdefault(r["qid"], []).append(r)
    names: dict[tuple[str, str], str] = {}
    for batch in _batches([(s, g["qid"]) for g in rest for s in g["systems"] if s in boxart.REPOS], 400):
        names.update({(r["system"], r["qid"]): r["name"] for r in store.all(
            f"SELECT system, qid, name FROM boxart WHERE (system, qid) IN (VALUES {_pairs(batch)})",
            [v for pair in batch for v in pair])})
    if rest and place is None:
        place = places(store)
    here = _fetched(store, data, [c["key"] for cs in copies.values() for c in cs]
                    + [art.item_key(s, g["qid"]) for g in rest for s in g["systems"] if s in boxart.REPOS])
    shot = frames.systems(data / "frames") if rest else frozenset()
    out: dict[str, dict] = {}
    for qid in mine:
        best = None
        for g in copies.get(qid, []):
            lib = config.library(g["library"])
            kinds = here.get(g["key"], set())
            cover = bool(g["cover"]) and lib is not None and (lib.path / g["cover"]).is_file()
            if not g["cover"]:
                cover = "box" in kinds
            shots = json.loads(g["screenshots"] or "[]")
            if shots:
                have = [str(i) for i, rel in enumerate(shots)
                        if rel and lib is not None and (lib.path / rel).is_file()]
            else:  # Picture Disc's takes for its file come before those fetched
                have = frames.shots(frames.of_game(store, data / "frames", g["key"])) \
                    or [k for k in ("snap", "title") if k in kinds]
            if have and have[0] == "0":
                have = have[1:] + have[:1]  # the first screenshot is usually the title screen
            found = {"key": g["key"], "system": g["system"], "cover": cover, "shots": have}
            if (bool(have), cover) > ((bool(best["shots"]), best["cover"]) if best else (False, False)):
                best = found
        if best:
            out[qid] = best
    for game in rest:
        for system in sorted(game["systems"], key=lambda s: (place.get(s, len(place)), s)):
            takes = frames.of_item(store, data / "frames", system, game["qid"]) if system in shot else []
            if system not in boxart.REPOS and not takes:
                continue
            name = names.get((system, game["qid"]))
            path = boxart.cover_at(data / "boxart", system, game["qid"], name) if name else None
            box = path is not None and path.is_file()
            kinds = here.get(art.item_key(system, game["qid"]), set())
            shots = frames.shots(takes) + [k for k in ("snap", "title") if k in kinds
                                           and k not in {t["kind"] for t in takes}]
            if box or shots:
                out[game["qid"]] = {"system": system, "box": name if box else "", "shots": shots}
                break
    return out


def _fetched(store, data: Path, keys: list[str]) -> dict[str, set[str]]:
    """``art`` key -> the kinds of fetched picture on disk for it."""
    out: dict[str, set[str]] = {}
    for batch in _batches(keys):
        for r in store.all(f"SELECT key, kind, file FROM art WHERE key IN ({_marks(batch)}) AND file IS NOT NULL",
                           batch):
            if (data / "art" / r["file"]).is_file():
                out.setdefault(r["key"], set()).add(r["kind"])
    return out


def _batches(values: list, size: int = 500):
    for i in range(0, len(values), size):
        yield values[i:i + size]


def _marks(batch: list) -> str:
    return ",".join("?" * len(batch))


def _pairs(batch: list) -> str:
    return ",".join("(?,?)" for _ in batch)


def places(store) -> dict[str, int]:
    """Each libretro system's place in ``history.system_order``: one query, for the lot."""
    return {s: n for n, s in enumerate(history.system_order(store, sorted(boxart.REPOS)))}


def ready(store, data: Path, config, games: list[dict], want: int | None = None,
          place: dict[str, int] | None = None) -> list[dict]:
    """The games, in their order, that are ready: their article's lead is here and at least their
    cover or one screenshot is on disk. Each as its row with ``article`` ({title, revid, lead})
    and ``pictures`` (see ``pictures``). Stops at `want`, looking at the disk a few games at a
    time, twice as many each time, so a long list where few are ready costs a few queries per
    step rather than per game.
    Reads the database and the disk only."""
    found = leads(store, games)
    todo = [g for g in games if g["qid"] in found]
    if place is None and any(not g.get("owned") for g in todo):
        place = places(store)
    out: list[dict] = []
    at, step = 0, max(want or 0, LOOK)
    while at < len(todo):
        part = todo[at:at + step]
        at, step = at + step, step * 2  # few are ready, as a rule, once the first look finds none
        pics = pictures(store, data, config, part, place)
        for g in part:
            p = pics.get(g["qid"])
            if p and (p.get("cover") or p.get("box") or p["shots"]):
                out.append({**g, "article": found[g["qid"]], "pictures": p})
                if want is not None and len(out) >= want:
                    return out
    return out


def draw(games: list[dict], seed: str) -> list[dict]:
    """The games in a fame-weighted order, the same for the same seed: weighted sampling without
    replacement (Efraimidis and Spirakis), each game drawing u in (0, 1) from the seed and its qid
    and keeping u ** (1 / weight), the weight being its links plus one. A game that joins or
    leaves doesn't change the order of the rest."""
    def key(g: dict) -> float:
        h = int(hashlib.sha256(f"{seed}:{g['qid']}".encode()).hexdigest()[:15], 16)
        u = (h + 1) / (16 ** 15 + 1)
        return math.log(u) / ((g.get("links") or 0) + 1)
    return sorted(games, key=lambda g: (-key(g), g["qid"]))


def choose(store, data: Path, config, day: datetime.date, n: int = CANDIDATES,
           pool: list[dict] | None = None) -> dict | None:
    """The spotlight for `day`: ``{kind, day, games}``, ``kind`` being "today" or "archive" and
    ``games`` up to `n` ready games, the day's pick first, the rest for "Another". None when no
    game is ready. `pool` is ``day_games(store, day)`` when the caller has it already.

    The whole pool is drawn first, then looked at in the drawn order until `n` are ready, so the
    cost follows the ready games found, not the pool's size. The day's remembered pick, while
    still ready, comes first, unless it has no screenshot and another candidate has one. Reads the database and the disk; remembers the day's pick."""
    kept = store.setting("spotlight", {})
    kept = kept if isinstance(kept, dict) else {}
    place = places(store)
    for kind in ("today", "archive"):
        games = (pool if pool is not None else day_games(store, day)) if kind == "today" else archive_games(store)
        games = draw(games, f"{kind}:{day.isoformat()}")
        first = []
        if (kept.get("day"), kept.get("kind")) == (day.isoformat(), kind):
            first = ready(store, data, config, [g for g in games if g["qid"] == kept.get("qid")], 1, place)
        rest = ready(store, data, config, [g for g in games if not first or g["qid"] != first[0]["qid"]],
                     n - len(first), place)
        out = first + rest
        if out:
            # The screen sells a game more than its box: a game with a screenshot leads while one
            # is among the candidates, so a cover-only pick gives way once (and is remembered).
            if not out[0]["pictures"]["shots"]:
                shot = next((g for g in out if g["pictures"]["shots"]), None)
                if shot is not None:
                    out = [shot] + [g for g in out if g is not shot]
            if not first or out[0] is not first[0]:
                store.set_setting("spotlight", {"day": day.isoformat(), "kind": kind, "qid": out[0]["qid"]})
            return {"kind": kind, "day": day.isoformat(), "games": out}
    return None
