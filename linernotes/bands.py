"""Discover's story bands: one subject at a time, each telling a piece of the history behind the
games, beside the spotlight and Hidden gems.

Each band is a function of the database and the day that returns up to CANDIDATES subjects, the
day's first, drawn by fame and stable for the day (``spotlight.draw`` seeded by the band and the
day), so "Another" needs nothing from the server. A subject names its games as ``(system, qid)``
pairs (system may be "" for a game no catalogue lists on your systems); the service turns them into
the cards Discover shows. A band with nothing to tell returns no subjects and is not shown.

Everything here reads the database only, never the network or the disk.
"""

from __future__ import annotations

import datetime
import json

from . import ranking, spotlight

CANDIDATES = 5  # subjects sent per band: the day's, and four for "Another"
CHAIN_REACH = 3  # games walked each way from the featured one along follows / followed by
POOL = 400  # the best-known candidates a band draws from


def _facts(raw: str | None) -> dict:
    try:
        return (json.loads(raw or "{}") or {}).get("facts", {}) or {}
    except ValueError:
        return {}


def _ids(facts: dict, prop: str) -> list[str]:
    return [v["id"] for v in facts.get(prop, []) if isinstance(v, dict) and v.get("id")]


def _seed(band: str, day: datetime.date) -> str:
    return f"{band}:{day.isoformat()}"


class _Names:
    """Labels, years and catalogue places of Wikidata items, read in batches as a band needs them."""

    def __init__(self, store):
        self.store = store
        self.items: dict[str, dict] = {}
        self.labels: dict[str, str] = {}
        self.places: dict[str, list[dict]] = {}

    def load(self, qids) -> None:
        want = [q for q in set(qids) if q and q not in self.places]
        for i in range(0, len(want), 400):
            chunk = want[i:i + 400]
            marks = ",".join("?" * len(chunk))
            for r in self.store.all(f"SELECT qid, label, facts FROM items WHERE qid IN ({marks})", chunk):
                self.items[r["qid"]] = r
            for r in self.store.all(f"SELECT qid, label FROM labels WHERE qid IN ({marks})", chunk):
                self.labels[r["qid"]] = r["label"]
            for q in chunk:
                self.places[q] = []
            for r in self.store.all(f"""SELECT system, qid, label, year, links FROM catalog
                                        WHERE qid IN ({marks}) AND COALESCE(kind, '') = ''
                                        ORDER BY year, system""", chunk):
                self.places[r["qid"]].append(r)

    def label(self, qid: str) -> str:
        it = self.items.get(qid)
        cat = self.places.get(qid) or []
        return (it and it["label"]) or self.labels.get(qid) or (cat[0]["label"] if cat else "") or qid

    def year(self, qid: str) -> int | None:
        years = [r["year"] for r in self.places.get(qid) or [] if r["year"]]
        return min(years) if years else None

    def facts(self, qid: str) -> dict:
        it = self.items.get(qid)
        return _facts(it["facts"]) if it else {}


def _owned(store) -> dict[str, list[str]]:
    """qid -> the systems you have it on."""
    out: dict[str, list[str]] = {}
    for r in store.all("""SELECT DISTINCT m.qid, g.system FROM matches m JOIN games g ON g.key = m.key
                          WHERE g.hidden = 0 AND m.qid IS NOT NULL ORDER BY g.system"""):
        out.setdefault(r["qid"], []).append(r["system"])
    return out


def _place(names: _Names, owned: dict[str, list[str]], qid: str, prefer: str = "") -> str:
    """The system to show a game on: `prefer` when it is there, else the first you have it on, else
    its earliest catalogue system, else "" (no catalogue of yours lists it)."""
    mine = owned.get(qid) or []
    cat = [r["system"] for r in names.places.get(qid) or []]
    for options in ([prefer] if prefer in mine or prefer in cat else [], mine, cat):
        if options:
            return options[0]
    return ""


# -- Lineage -----------------------------------------------------------------------------------

def lineage(store, day: datetime.date) -> list[dict]:
    """Where a game you have sits in its series: the games before and after it along Wikidata's
    follows (P155) and followed by (P156), up to CHAIN_REACH each way. Only chains of three games
    or more count. Each subject: ``{qid, title, series, games: [(system, qid)], focus, owned}``."""
    rows = store.all("""
        SELECT m.qid, MIN(g.system) AS system, MAX(COALESCE(c.links, 0)) AS links
        FROM matches m JOIN games g ON g.key = m.key JOIN items i ON i.qid = m.qid
        LEFT JOIN catalog c ON c.qid = m.qid
        WHERE g.hidden = 0 AND (i.facts LIKE '%"P155"%' OR i.facts LIKE '%"P156"%')
        GROUP BY m.qid ORDER BY links DESC LIMIT ?""", (POOL,))
    if not rows:
        return []
    owned = _owned(store)
    names = _Names(store)
    names.load(r["qid"] for r in rows)
    out: list[dict] = []
    seen_chains: set[tuple[str, ...]] = set()
    for r in spotlight.draw(rows, _seed("lineage", day)):
        chain = _chain(names, r["qid"])
        if len(chain) < 3 or tuple(chain) in seen_chains:
            continue
        seen_chains.add(tuple(chain))
        system = r["system"]
        sids = _ids(names.facts(r["qid"]), "P179")
        names.load(sids)
        series = next((names.label(s) for s in sids
                       if not ranking._same_title(names.label(s), names.label(r["qid"]))), "")
        games = [(_place(names, owned, q, system), q) for q in chain]
        out.append({"qid": r["qid"], "series": series, "focus": r["qid"], "games": games,
                    "position": chain.index(r["qid"]) + 1, "count": len(chain),
                    "owned": sum(1 for q in chain if q in owned)})
        if len(out) >= CANDIDATES:
            break
    return out


def _chain(names: _Names, qid: str) -> list[str]:
    """The game and its neighbours along follows / followed by, oldest first, no game twice."""
    before: list[str] = []
    after: list[str] = []
    seen = {qid}
    for prop, line in (("P155", before), ("P156", after)):
        at = qid
        for _ in range(CHAIN_REACH):
            names.load([at])
            nxt = next((q for q in _ids(names.facts(at), prop) if q not in seen), None)
            if not nxt:
                break
            seen.add(nxt)
            line.append(nxt)
            names.load([nxt])
            at = nxt
    return before[::-1] + [qid] + after


# -- The people behind ---------------------------------------------------------------------

PEOPLE = (("P86", "Composer"), ("P57", "Director"), ("P287", "Designer"), ("P162", "Producer"), ("P943", "Programmer"))
PERSON_MIN = 3  # games of theirs you have, for a person to get the band
PERSON_GAMES = 8  # games shown per person


def people(store, day: datetime.date) -> list[dict]:
    """One person at a time with the games Liner Notes knows them for: a composer, director,
    designer, producer or programmer credited on PERSON_MIN games you have or more. Their games
    are those whose stored credits name them, yours first, then by year. Each subject:
    ``{qid, name, role, games: [(system, qid)], owned, total, first, last}``."""
    owned = _owned(store)
    likes = " OR ".join("facts LIKE ?" for _ in PEOPLE)
    credited: dict[str, dict[str, set[str]]] = {}  # person -> game -> roles
    for r in store.all(f"SELECT qid, facts FROM items WHERE {likes}", [f'%"{p}"%' for p, _ in PEOPLE]):
        facts = _facts(r["facts"])
        for prop, role in PEOPLE:
            for pid in _ids(facts, prop):
                credited.setdefault(pid, {}).setdefault(r["qid"], set()).add(role)
    pool = []
    for pid, games in credited.items():
        mine = [q for q in games if q in owned]
        if len(mine) >= PERSON_MIN:
            pool.append({"qid": pid, "links": len(mine) * 10 + len(games), "games": games})
    if not pool:
        return []
    names = _Names(store)
    out = []
    for p in spotlight.draw(pool, _seed("people", day))[:CANDIDATES]:
        games = p["games"]
        names.load([p["qid"], *games])
        roles = [role for rs in games.values() for role in rs]
        role = max(dict.fromkeys(roles), key=roles.count)  # the role they hold most, the first such
        order = sorted(games, key=lambda q: (q not in owned, names.year(q) or 9999, names.label(q)))
        shown = order[:PERSON_GAMES]
        years = [y for y in (names.year(q) for q in games) if y]
        out.append({"qid": p["qid"], "name": names.label(p["qid"]), "role": role,
                    "games": [(_place(names, owned, q), q) for q in shown],
                    "owned": sum(1 for q in games if q in owned), "total": len(games),
                    "first": min(years) if years else None, "last": max(years) if years else None})
    return out


BANDS = {"lineage": lineage, "people": people}
