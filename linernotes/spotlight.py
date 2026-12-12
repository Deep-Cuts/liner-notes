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

from . import art, boxart, history

CANDIDATES = 6  # games sent with the pick, so "Another" needs nothing from the server
ARCHIVE_LOOK = 400  # the best-known games with an article looked at for "from the archive"
ARCHIVE_POOL = 40  # and the ready ones among them drawn from


def day_games(store, day: datetime.date) -> list[dict]:
    """The catalogue's games first released on `day`'s month and day, best known first, as
    Discover would show them: ``catalog_on_day``'s rows, each with ``owned`` (bool)."""
    rows, owned = history.shown(store, history.catalog_on_day(store, day.month, day.day, year=day.year))
    for r in rows:
        r["owned"] = r["qid"] in owned
    return rows


def archive_games(store, limit: int = ARCHIVE_LOOK) -> list[dict]:
    """The best-known catalogue games whose article's lead is here, as Discover would show them:
    rows as ``day_games``'."""
    rows = store.all("""
        SELECT c.qid, MIN(c.label) AS label, MIN(c.released) AS released, MIN(c.year) AS year,
               MAX(c.enwiki) AS enwiki, MAX(c.links) AS links, GROUP_CONCAT(c.system, ' ') AS systems
        FROM catalog c JOIN items i ON i.qid = c.qid JOIN articles a ON a.title = i.enwiki
        WHERE COALESCE(c.kind, '') = '' AND COALESCE(a.lead, '') != ''
        GROUP BY c.qid ORDER BY links DESC, c.qid LIMIT ?""", (limit,))
    for r in rows:
        r["systems"] = sorted(r["systems"].split(" "))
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


def pictures(store, data: Path, config, game: dict) -> dict | None:
    """What the spotlight can show of `game` from the disk alone, or None when it has no picture
    here.

    A game you have: its first copy with the most to show, ``{key, system, cover, shots}``, where
    ``cover`` says /media has a cover for it (the library's, or a box fetched for it) and
    ``shots`` lists what to ask /media for, gameplay first: the library's screenshots from the
    second on, then the first (usually the title screen), or a fetched snap, then title screen.

    A game you don't have: its first system (``history.system_order``) with a picture here,
    ``{system, box, shots}``, ``box`` being the cover's libretro name when the cover is here, and
    ``shots`` the snap and title screen /media/item has."""
    if game.get("owned"):
        best = None
        for g in store.all("""SELECT g.key, g.system, g.library, g.cover, g.screenshots FROM matches m
                              JOIN games g ON g.key = m.key WHERE m.qid = ? AND g.hidden = 0
                              ORDER BY g.sort_name, g.key""", (game["qid"],)):
            lib = config.library(g["library"])
            here = _fetched(store, data, g["key"])
            cover = bool(g["cover"]) and lib is not None and (lib.path / g["cover"]).is_file()
            if not g["cover"]:
                cover = "box" in here
            shots = json.loads(g["screenshots"] or "[]")
            if shots:
                have = [str(i) for i, rel in enumerate(shots)
                        if rel and lib is not None and (lib.path / rel).is_file()]
            else:
                have = [k for k in ("snap", "title") if k in here]
            if have and have[0] == "0":
                have = have[1:] + have[:1]  # the first screenshot is usually the title screen
            found = {"key": g["key"], "system": g["system"], "cover": cover, "shots": have}
            if (bool(have), cover) > ((bool(best["shots"]), best["cover"]) if best else (False, False)):
                best = found
        return best
    for system in history.system_order(store, list(game["systems"])):
        if system not in boxart.REPOS:
            continue
        path = boxart.cover_path(store, data / "boxart", system, game["qid"])
        box = path is not None and path.is_file()
        here = _fetched(store, data, art.item_key(system, game["qid"]))
        shots = [k for k in ("snap", "title") if k in here]
        if box or shots:
            name = store.one("SELECT name FROM boxart WHERE system=? AND qid=?", (system, game["qid"]))
            return {"system": system, "box": name["name"] if box and name else "", "shots": shots}
    return None


def _fetched(store, data: Path, key: str) -> set[str]:
    """The kinds of fetched picture on disk for an ``art`` key."""
    return {r["kind"] for r in store.all("SELECT kind, file FROM art WHERE key=? AND file IS NOT NULL", (key,))
            if (data / "art" / r["file"]).is_file()}


def ready(store, data: Path, config, games: list[dict], want: int | None = None) -> list[dict]:
    """The games, in their order, that are ready: their article's lead is here and at least their
    cover or one screenshot is on disk. Each as its row with ``article`` ({title, revid, lead})
    and ``pictures`` (see ``pictures``). Stops at `want`. Reads the database and the disk only."""
    found = leads(store, games)
    out = []
    for g in games:
        if g["qid"] not in found:
            continue
        pics = pictures(store, data, config, g)
        if not pics or not (pics.get("cover") or pics.get("box") or pics["shots"]):
            continue
        out.append({**g, "article": found[g["qid"]], "pictures": pics})
        if want is not None and len(out) >= want:
            break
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


def choose(store, data: Path, config, day: datetime.date, n: int = CANDIDATES) -> dict | None:
    """The spotlight for `day`: ``{kind, day, games}``, ``kind`` being "today" or "archive" and
    ``games`` up to `n` ready games, the day's pick first, the rest for "Another". None when no
    game is ready. Reads the database and the disk; remembers the day's pick."""
    kind, games = "today", ready(store, data, config, day_games(store, day))
    if not games:
        kind, games = "archive", ready(store, data, config, archive_games(store), want=ARCHIVE_POOL)
    if not games:
        return None
    games = draw(games, f"{kind}:{day.isoformat()}")
    kept = store.setting("spotlight", {})
    kept = kept if isinstance(kept, dict) else {}
    first = next((g for g in games if g["qid"] == kept.get("qid")), None) \
        if (kept.get("day"), kept.get("kind")) == (day.isoformat(), kind) else None
    if first is not None:
        games = [first] + [g for g in games if g is not first]
    else:
        store.set_setting("spotlight", {"day": day.isoformat(), "kind": kind, "qid": games[0]["qid"]})
    return {"kind": kind, "day": day.isoformat(), "games": games[:n]}

