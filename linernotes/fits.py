"""Where a game fits, and who a person is: the history one step out from a game's page and from a
search for someone's name.

``fit`` places a game of yours: the series it belongs to (Wikidata's follows and followed by), the
people credited on it and how many of your games they made, the part its cartridge carries and the
other carts of yours with it, and the machine it ran on with the game marked on that machine's life.
``person`` finds the composer, director, designer, producer, programmer or hardware engineer a
search names, with their games on your shelf in order. Both read the database only; a person's
article is read when first asked for (``article_title``).
"""

from __future__ import annotations

import json
import re

from . import adult, bands, machines, match, systems

PEOPLE_SHOWN = 4  # people on a game's tile
NAME_MIN = 4  # characters in a search before it can name a person
ROLE_ORDER = ("Director", "Producer", "Designer", "Composer", "Programmer")


def _owned_count_sql(store, n: int) -> str:
    likes = " OR ".join("i.facts LIKE ?" for _ in range(n))
    return f"""SELECT m.qid, MIN(g.year) AS year, MAX(COALESCE(c.links, 0)) AS links, MIN(g.name) AS name,
                      MAX(i.facts) AS facts
               FROM items i JOIN matches m ON m.qid = i.qid JOIN games g ON g.key = m.key
               LEFT JOIN catalog c ON c.qid = m.qid AND c.system = g.system
               WHERE g.hidden = 0 AND ({likes}){adult.game_sql(store, "g")} GROUP BY m.qid"""


def credited(store, pid: str) -> list[dict]:
    """The games on your shelf whose stored credits name `pid` in one of bands.PEOPLE's roles:
    ``[{qid, year, links, name, roles}]``, oldest first."""
    rows = store.all(_owned_count_sql(store, 1), (f'%"{pid}"%',))
    out = []
    for r in rows:
        facts = bands._facts(r.pop("facts"))
        roles = [role for prop, role in bands.PEOPLE if pid in bands._ids(facts, prop)]
        if roles:
            out.append({**r, "roles": roles})
    return sorted(out, key=lambda r: (r["year"] or 9999, r["name"]))


def _label(store, qid: str) -> str:
    r = store.one("SELECT label FROM labels WHERE qid = ?", (qid,)) or store.one("SELECT label FROM items WHERE qid = ?", (qid,))
    return (r or {}).get("label") or ""


def fit(store, key: str) -> dict:
    """Where the game `key` fits: ``{series, people, chip, machine}``, each left out when there is
    nothing to say. series: ``{name, pairs: [(system, qid)], at, owned}``; people: ``[{qid, name,
    role, games, first: {name, year}}]``; chip: ``{kind, name, count, examples}``; machine: the
    machine's summary with ``life`` and ``year``, the game's."""
    g = store.one("SELECT g.*, m.qid FROM games g LEFT JOIN matches m ON m.key = g.key WHERE g.key = ?", (key,))
    if not g:
        return {}
    out: dict = {}
    qid = g["qid"]
    if qid:
        names = bands._Names(store)
        names.load([qid])
        chain = bands._chain(names, qid)
        if len(chain) >= 2:
            owned = bands._owned(store, chain)
            sids = bands._ids(names.facts(qid), "P179")
            names.load(sids)
            series = next((names.label(s) for s in sids), "")
            out["series"] = {"name": series, "pairs": [(bands._place(names, owned, q, g["system"]), q) for q in chain],
                             "at": chain.index(qid), "owned": sum(1 for q in chain if q in owned)}
        facts = names.facts(qid)
        people: list[dict] = []
        for role in ROLE_ORDER:
            prop = next(p for p, r in bands.PEOPLE if r == role)
            for pid in bands._ids(facts, prop):
                if any(p["qid"] == pid for p in people):
                    continue
                games = credited(store, pid)
                others = [x for x in games if x["qid"] != qid]
                people.append({"qid": pid, "name": _label(store, pid), "role": role, "games": len(games),
                               "first": {"name": others[0]["name"], "year": others[0]["year"]} if others else None,
                               "best": max(others, key=lambda x: x["links"])["name"] if others else None})
        people = [p for p in people if p["name"]]
        people.sort(key=lambda p: -p["games"])
        if people:
            out["people"] = people[:PEOPLE_SHOWN]
    chip = _chip(store, g)
    if chip:
        out["chip"] = chip
    if systems.get(g["system"]) and systems.get(g["system"]).kind != "arcade":
        m = machines.summary(store, g["system"])
        out["machine"] = {**m, "life": machines.life(store, g["system"], m["end"]), "year": g["year"]}
    return out


def _chip(store, g: dict) -> dict | None:
    """The part the game's cartridge header names (a coprocessor, else a part on the board, else a
    battery, else its mapper), with how many of your carts on the system carry it."""
    row = store.one("SELECT facts FROM cartridge WHERE key = ?", (g["key"],))
    try:
        facts = json.loads((row or {}).get("facts") or "{}").get("facts") or []
    except ValueError:
        return None
    if not facts:
        return None
    b = bands.board(facts)
    want = [("chip", b["chip"].split(" (")[0])] if b["chip"] else []
    want += [("extra", x) for x in b["extras"]]
    want += [("battery", "Battery-backed save")] if b["battery"] else []
    want += [("mapper", b["mapper"])] if b["mapper"] else []
    if not want:
        return None
    parts = {(p["kind"], p["name"]): p for p in machines.carts(store, g["system"])["parts"]}
    for kind, name in want:
        p = parts.get((kind, name))
        if p:
            return {"kind": kind, "name": name, "count": p["count"], "system": g["system"],
                    "examples": [x for x in p["examples"] if x != g["name"]][:3]}
    return None


# -- a person -----------------------------------------------------------------------------------

def _words(text: str) -> list[str]:
    return [w for w in re.split(r"\W+", match.fold(text or "").casefold()) if w]


def person(store, q: str) -> dict | None:
    """The person a search names, when it names one: a hardware engineer of the hand-kept list, or
    someone credited on your games whose name holds every word of the search, exactly that name
    when several do. ``{kind: "engineer"|"credit", qid, name, role, title, lead, games: [(system,
    qid)], years (each game's, first release), count, first, last}`` (an engineer's ``machines``
    instead of games and years), or None."""
    words = _words(q)
    if len("".join(words)) < NAME_MIN:
        return None
    for e in machines.ENGINEERS:
        if words == _words(e["name"]) or (len(words) >= 2 and all(w in _words(e["name"]) for w in words)):
            counts = machines._shelf_counts(store)
            return {"kind": "engineer", "qid": e["qid"], "name": e["name"], "role": e["role"], "title": e["title"],
                    "lead": machines._lead(store, e["title"]),
                    "machines": [{"system": s, "name": systems.display(s), "short": systems.short(s), "year": y,
                                  "maker": systems.get(s).maker if systems.get(s) else "", "part": part, "what": what,
                                  "games": counts.get(s, 0), "mine": s in counts} for s, y, part, what in e["machines"]]}
    rows = store.all("SELECT qid, label, enwiki FROM labels WHERE label IS NOT NULL"
                     + " AND searchable(label) LIKE ? ESCAPE '\\'" * len(words), [f"%{match.literal(w)}%" for w in words])
    rows = [r for r in rows if all(w in _words(r["label"]) for w in words)]
    exact = [r for r in rows if _words(r["label"]) == words]
    found = []
    for r in exact or rows:
        games = credited(store, r["qid"])
        if games:
            found.append((r, games))
    if not found or (len(found) > 1 and not exact):
        return None
    r, games = max(found, key=lambda x: len(x[1]))
    roles = [role for x in games for role in x["roles"]]
    role = max(dict.fromkeys(roles), key=roles.count)
    owned = bands._owned(store, [x["qid"] for x in games])
    names = bands._Names(store)
    names.load(x["qid"] for x in games)
    years = [x["year"] for x in games if x["year"]]
    return {"kind": "credit", "qid": r["qid"], "name": r["label"], "role": role, "title": r["enwiki"],
            "lead": machines._lead(store, r["enwiki"]) if r["enwiki"] else "",
            "games": [(bands._place(names, owned, x["qid"]), x["qid"]) for x in games], "years": [x["year"] for x in games],
            "count": len(games),
            "first": min(years) if years else None, "last": max(years) if years else None}
