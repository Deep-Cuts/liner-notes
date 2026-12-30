"""Studio lineage: the studios that made your games, where they came from and where they went.

``read`` reads the Wikidata items of the studios credited as developer (P178) on MIN_READ of your
games or more, in batches in the background, every REFRESH: when each was founded (P571) and closed
(P576), by whom (P112) and where (P740, else P17), who owned it and when (P749 and P127, with their
start and end qualifiers), what it grew out of (P1365) and what it became (P1366). It keeps them in
``studios`` and the names they point at in ``labels``. The rest reads the database only.

``told`` turns a studio into a card: its games on your shelf, a few lines of its lineage, the
studios it grew out of, became or belonged to, and where its people went: the people credited on
its games of yours (bands.PEOPLE) who later made games of yours at another studio.
"""

from __future__ import annotations

import json
import re
import time

from . import bands, follow, history, spotlight
from .wiki import client as wclient

MIN_READ = 2  # games of yours a studio needs for its item to be read
MIN_GAMES = 3  # games of yours a studio needs for a band or a search card
REFRESH = 90 * 86400
BATCH = 500  # studios a pass reads at most
SHOWN = 9
CANDIDATES = 6
OWNERS_SHOWN = 4
READER = 2  # what reduce keeps; items read by an older one are read again
MOVES_SHOWN = 4
MOVE_MIN = 2  # games of yours a person is credited on at a studio, for leaving it to count (one may be a stray credit)


# -- reading ----------------------------------------------------------------------------------

def _year(value: dict | None) -> int | None:
    t = ((value or {}).get("time") or "")
    m = re.match(r"\+?(\d{3,4})-", t)
    return int(m.group(1)) if m else None


def _quals(st: dict, prop: str) -> int | None:
    for q in (st.get("qualifiers") or {}).get(prop) or []:
        y = _year(q.get("datavalue", {}).get("value"))
        if y:
            return y
    return None


def _statements(claims: dict, prop: str) -> list[dict]:
    """A property's statements that are not deprecated, the preferred ones first."""
    sts = [st for st in claims.get(prop) or [] if st.get("rank") != "deprecated"]
    return sorted(sts, key=lambda st: st.get("rank") != "preferred")


def _ids(claims: dict, prop: str) -> list[str]:
    out = []
    for st in _statements(claims, prop):
        v = st.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict) and v.get("id") and v["id"] not in out:
            out.append(v["id"])
    return out


def reduce(qid: str, ent: dict) -> dict:
    """What a studio's Wikidata item tells of its lineage: ``{founded, closed, founders, place,
    owners: [{id, start, end}], grew_from, became}``, years as numbers."""
    claims = ent.get("claims") or {}
    founded = [y for st in _statements(claims, "P571") if (y := _year(st.get("mainsnak", {}).get("datavalue", {}).get("value")))]
    closed = [y for st in _statements(claims, "P576") if (y := _year(st.get("mainsnak", {}).get("datavalue", {}).get("value")))]
    owners, seen, founders = [], {qid}, set(_ids(claims, "P112"))
    for prop in ("P749", "P127"):
        for st in _statements(claims, prop):
            v = st.get("mainsnak", {}).get("datavalue", {}).get("value")
            if isinstance(v, dict) and v.get("id") and v["id"] not in seen and v["id"] not in founders:
                seen.add(v["id"])
                owners.append({"id": v["id"], "start": _quals(st, "P580"), "end": _quals(st, "P582")})
    place = (_ids(claims, "P740") or _ids(claims, "P17") or [None])[0]  # where it was formed, not where it is now
    return {"founded": min(founded) if founded else None, "closed": max(closed) if closed else None,
            "founders": _ids(claims, "P112")[:3], "place": place, "owners": owners[:6],
            "grew_from": [q for q in _ids(claims, "P1365") if q != qid][:3],
            "became": [q for q in _ids(claims, "P1366") if q != qid][:3], "reader": READER}


def _shelf(store) -> list[dict]:
    """Your games as ``{qid, year, facts}``, year the first release of yours, once each."""
    sql, args = follow.games_sql(store)
    rows = store.all(f"""SELECT o.qid, MIN(COALESCE(c.year, o.year)) AS first_year, MAX(i.facts) AS facts
                         FROM ({sql}) o JOIN items i ON i.qid = o.qid
                         LEFT JOIN catalog c ON c.qid = o.qid AND c.system = o.system
                         GROUP BY o.qid""", args)
    return [{"qid": r["qid"], "year": r["first_year"], "facts": bands._facts(r["facts"])} for r in rows]


def _made(shelf: list[dict]) -> dict[str, list[dict]]:
    """Each studio's games of yours, oldest first."""
    out: dict[str, list[dict]] = {}
    for g in shelf:
        for d in bands._ids(g["facts"], "P178"):
            out.setdefault(d, []).append(g)
    for gs in out.values():
        gs.sort(key=lambda g: (g["year"] is None, g["year"] or 0))
    return out


def due(store, now: float | None = None, shelf: list[dict] | None = None) -> list[str]:
    """The studios with MIN_READ games of yours whose items were never read, or not for REFRESH,
    most games first."""
    now = time.time() if now is None else now
    made = _made(shelf if shelf is not None else _shelf(store))
    read = {r["qid"]: r["fetched_at"] for r in store.all("SELECT qid, fetched_at FROM studios WHERE json_extract(facts, '$.reader') = ?",
                                                         (READER,))}
    want = [q for q, gs in made.items() if len(gs) >= MIN_READ and now - read.get(q, 0) > REFRESH
            and not history.failed_recently(store, "studio", q, now)]
    return sorted(want, key=lambda q: -len(made[q]))


def read(store, client, stop=None, progress=None, todo: list[str] | None = None) -> dict:
    """Read the studios that are due, BATCH at most (or every one of `todo`, a pressing's build),
    and the names their items point at. Returns ``{studios}``, how many were read."""
    from .wiki import wikidata
    todo = due(store)[:BATCH] if todo is None else todo
    done = 0
    for i in range(0, len(todo), 50):
        if stop is not None and stop.is_set():
            break
        batch = todo[i:i + 50]
        if progress:
            progress(f"Reading about the studios ({i + len(batch)} of {len(todo)})")
        try:
            ents = wikidata.entities(client, batch, props="labels|claims|sitelinks")
        except (wclient.Unavailable, wclient.Stopped):
            raise
        except Exception as e:  # this batch waits out the backoff; the rest go on
            for q in batch:
                history.record_failure(store, "studio", q, e)
            continue
        now, refs = time.time(), set()
        rows = []
        for q in batch:
            ent = ents.get(q) or {}
            facts = reduce(q, ent)
            refs |= {*facts["founders"], *([facts["place"]] if facts["place"] else []), *facts["grew_from"],
                     *facts["became"], *(o["id"] for o in facts["owners"])}
            rows.append((q, wikidata._label(ent) if ent else None,
                         ((ent.get("sitelinks") or {}).get("enwiki") or {}).get("title"), json.dumps(facts), now))
        have = {r["qid"] for r in store.all("SELECT qid FROM labels")}
        missing = sorted(refs - have)
        if missing:
            try:
                labels = wikidata.entities(client, missing, props="labels|sitelinks")
            except (wclient.Unavailable, wclient.Stopped):
                raise
            except Exception as e:
                for q in batch:  # read again whole once the backoff is over, names and all
                    history.record_failure(store, "studio", q, e)
                raise
            store.many("INSERT OR REPLACE INTO labels(qid, label, enwiki, fetched_at) VALUES(?,?,?,?)",
                       [(q, wikidata._label(e), ((e.get("sitelinks") or {}).get("enwiki") or {}).get("title"), now)
                        for q, e in labels.items()])
        store.many("INSERT OR REPLACE INTO studios(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,?,?)", rows)
        done += len(batch)
    return {"studios": done}


# -- telling ----------------------------------------------------------------------------------

_LEGAL = re.compile(r"(?:,?\s+(?:co\.?,?\s*)?(?:ltd|limited|inc|incorporated|corporation|corp|llc|plc|gmbh|s\.?a|k\.?k|co)\.?)+$", re.I)


def short(name: str | None) -> str:
    """A company's name as players say it: "Rare Ltd." is Rare, "Konami Co., Ltd." Konami."""
    return _LEGAL.sub("", (name or "").strip()).strip() or (name or "")


def _name(store, qid: str) -> str:
    r = store.one("SELECT label FROM studios WHERE qid = ?", (qid,)) or store.one("SELECT label FROM labels WHERE qid = ?", (qid,)) \
        or store.one("SELECT label FROM items WHERE qid = ?", (qid,))
    return short((r or {}).get("label"))


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _owners(store, f: dict) -> list[dict]:
    """Who owned the studio, by when they did, those with no date last; not what it grew out of or became."""
    kin = {*(f.get("grew_from") or []), *(f.get("became") or [])}
    owners = [o for o in f.get("owners") or [] if o["id"] not in kin and _name(store, o["id"])]
    return sorted(owners, key=lambda o: (o["start"] is None, o["start"] or 0))


_THE = {"United Kingdom", "United States", "United States of America", "Netherlands", "Czech Republic", "Philippines",
        "United Arab Emirates", "Soviet Union"}


def lines(store, f: dict) -> str:
    """A studio's lineage in a few sentences, from what its item says; "" when it says nothing."""
    out = []
    founders = [n for n in (_name(store, q) for q in f.get("founders") or []) if n]
    place = _name(store, f["place"]) if f.get("place") else ""
    if place in _THE:
        place = f"the {place}"
    if f.get("founded") or founders:
        s = "Founded" + (f" in {f['founded']}" if f.get("founded") else "") + (f" in {place}" if place else "") \
            + (f" by {_and(founders)}" if founders else "")
        out.append(s + ".")
    grew = [n for n in (_name(store, q) for q in f.get("grew_from") or []) if n]
    if grew:
        out.append(f"It grew out of {_and(grew)}.")
    owners = _owners(store, f)
    if owners:
        parts = []
        for o in owners[:OWNERS_SHOWN]:
            n = _name(store, o["id"])
            parts.append(f"{n} from {o['start']}" if o["start"] else n)
        out.append("Owned by " + ", then ".join(parts) + ".")
    became = [n for n in (_name(store, q) for q in f.get("became") or []) if n]
    if became:
        out.append(f"It became {_and(became)}" + (f" in {f['closed']}." if f.get("closed") else "."))
    elif f.get("closed"):
        out.append(f"It closed in {f['closed']}.")
    return " ".join(out)


def _family(store, qid: str, f: dict) -> set[str]:
    """The studio, what it grew out of and became, its owners, and the studios that it owns or that
    share an owner with it: moving among these is not leaving (Sega's Sonic Team is Sega)."""
    owners = {o["id"] for o in f.get("owners") or []}
    out = {qid, *(f.get("grew_from") or []), *(f.get("became") or []), *owners}
    for r in store.all("SELECT qid, facts FROM studios"):
        theirs = {o["id"] for o in json.loads(r["facts"] or "{}").get("owners") or []}
        if qid in theirs or owners & theirs:
            out.add(r["qid"])
    return out


def _moves(store, qid: str, mine: list[dict], shelf: list[dict], family: set[str]) -> list[dict]:
    """Where the studio's people went: each person credited on its games of yours who later made a
    game of yours at a studio outside its `family`, ``[{qid, name, to, to_name, year}]``, the most
    credited first."""
    here: dict[str, list[int]] = {}
    for g in mine:
        for prop, _ in bands.PEOPLE:
            for p in bands._ids(g["facts"], prop):
                here.setdefault(p, []).append(g["year"] or 0)
    if not here:
        return []
    later: dict[str, tuple[int, str]] = {}
    for g in shelf:
        devs = bands._ids(g["facts"], "P178")
        if not devs or family & set(devs) or not g["year"]:
            continue
        for prop, _ in bands.PEOPLE:
            for p in bands._ids(g["facts"], prop):
                if len(here.get(p, ())) >= MOVE_MIN and g["year"] > max(here[p]) and (p not in later or g["year"] < later[p][0]):
                    later[p] = (g["year"], devs[0])
    out = []
    for p in sorted(later, key=lambda p: (-len(here[p]), later[p][0])):
        name, to = _name(store, p), _name(store, later[p][1])
        if name and to:
            out.append({"qid": p, "name": name, "to": later[p][1], "to_name": to, "year": later[p][0]})
        if len(out) == MOVES_SHOWN:
            break
    return out


def _spread(xs: list, n: int) -> list:
    if len(xs) <= n:
        return xs
    return [xs[round(i * (len(xs) - 1) / (n - 1))] for i in range(n)]


def told(store, qid: str, shelf: list[dict] | None = None) -> dict | None:
    """Studio `qid` as a card: ``{qid, name, title, founded, closed, count, text, links: [{role,
    name, count}], moves, first, last, games: [(system, qid)], years}``; None when its item was
    never read or it made fewer than MIN_GAMES of your games."""
    row = store.one("SELECT qid, label, enwiki, facts FROM studios WHERE qid = ?", (qid,))
    if not row or not row["label"]:
        return None
    shelf = shelf if shelf is not None else _shelf(store)
    made = _made(shelf)
    f = json.loads(row["facts"] or "{}")
    # A game out before the studio was founded was not its own (Wikidata credits Rare with Knight Lore).
    mine = [g for g in made.get(qid) or [] if not (f.get("founded") and g["year"] and g["year"] < f["founded"])]
    if len(mine) < MIN_GAMES:
        return None
    links, linked = [], set()
    for role, ids in (("Grew out of", f.get("grew_from") or []), ("Became", f.get("became") or []),
                      ("Owned by", [o["id"] for o in _owners(store, f)][:OWNERS_SHOWN])):
        for q in ids:
            n = _name(store, q)
            if n and q not in linked:
                linked.add(q)
                links.append({"role": role, "name": n, "count": len(made.get(q) or [])})
    names = bands._Names(store)
    picked = _spread(mine, SHOWN)
    names.load([g["qid"] for g in picked])
    owned = bands._owned(store, [g["qid"] for g in picked])
    years = [g["year"] for g in mine if g["year"]]
    return {"qid": qid, "name": short(row["label"]), "title": row["enwiki"], "founded": f.get("founded"), "closed": f.get("closed"),
            "count": len(mine), "text": lines(store, f), "links": links, "moves": _moves(store, qid, mine, shelf, _family(store, qid, f)),
            "first": min(years) if years else None, "last": max(years) if years else None,
            "games": [(bands._place(names, owned, g["qid"]), g["qid"]) for g in picked],
            "years": [g["year"] for g in picked]}


def band(store, day) -> list[dict]:
    """Discover's Studio lineage: a few studios with MIN_GAMES of your games whose items tell where
    they came from or went, drawn for the day, the more of yours likelier."""
    shelf = _shelf(store)
    made = _made(shelf)
    pool = []
    for r in store.all("SELECT qid, facts FROM studios WHERE label IS NOT NULL"):
        n = len(made.get(r["qid"]) or [])
        if n < MIN_GAMES:
            continue
        f = json.loads(r["facts"] or "{}")
        if f.get("closed") or f.get("became") or f.get("grew_from") or f.get("owners"):
            pool.append({"qid": r["qid"], "links": n})
    out = []
    for p in spotlight.draw(pool, bands._seed("studios", day))[:CANDIDATES]:
        it = told(store, p["qid"], shelf)
        if it and it["text"]:
            out.append(it)
    return out


def _words(text: str) -> list[str]:
    return [w for w in re.split(r"\W+", (text or "").casefold()) if w]


def find(store, q: str) -> str | None:
    """The studio a search names exactly (by its name, without "Ltd." and the like, or its
    article's title), the one with most of your games when several share the name, or None."""
    words = _words(q)
    if len("".join(words)) < 3:
        return None
    like = "%" + "%".join(words) + "%"
    rows = [r for r in store.all("SELECT qid, label, enwiki FROM studios WHERE label LIKE ? OR enwiki LIKE ?", (like, like))
            if words in (_words(short(r["label"])), _words(short(re.sub(r"\(.*?\)", "", r["enwiki"] or ""))))]
    if not rows:
        return None
    if len(rows) == 1:
        return rows[0]["qid"]
    made = _made(_shelf(store))
    return max(rows, key=lambda r: len(made.get(r["qid"]) or []))["qid"]
