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
import re

from . import adult, follow, ranking, spotlight, systems
from .cartridge import _mbit as _rom_size  # a size in the header reader's words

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
                                        WHERE qid IN ({marks}) AND COALESCE(kind, '') = '' AND dumped IS NOT 0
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


def _owned(store, qids=None) -> dict[str, list[str]]:
    """qid -> the systems you have it on: with no library, the systems you follow that it was read
    for (follow.games_sql). `qids`: only these are asked about, for the few games of one card; the
    whole shelf is tens of thousands of rows."""
    out: dict[str, list[str]] = {}
    sql, args = follow.games_sql(store)
    ask = [None] if qids is None else [c for c in _chunks(list(dict.fromkeys(q for q in qids if q)))]
    for chunk in ask:
        only = "" if chunk is None else f" WHERE o.qid IN ({','.join('?' * len(chunk))})"
        for r in store.all(f"SELECT DISTINCT o.qid, o.system FROM ({sql}) o{only} ORDER BY o.system", [*args, *(chunk or [])]):
            out.setdefault(r["qid"], []).append(r["system"])
    return out


def _chunks(values: list, size: int = 400):
    for i in range(0, len(values), size):
        yield values[i:i + size]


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
    sql, args = follow.games_sql(store)
    hide = "" if adult.mode(store) == "show" else (
        " AND NOT EXISTS (SELECT 1 FROM adult a WHERE a.kind = 'qid' AND a.system = o.system AND a.id = o.qid)"
    )
    rows = store.all(f"""
        SELECT o.qid, MIN(o.system) AS system, MAX(COALESCE(c.links, 0)) AS links
        FROM ({sql}) o JOIN items i ON i.qid = o.qid
        LEFT JOIN catalog c ON c.qid = o.qid
        WHERE (i.facts LIKE '%"P155"%' OR i.facts LIKE '%"P156"%'){hide}
        GROUP BY o.qid ORDER BY links DESC LIMIT ?""", (*args, POOL))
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
        if adult.mode(store) != "show":
            flagged = adult.adult_qid_pairs(store, games)
            games = [p for p in games if p not in flagged]
            if len(games) < 3 or (system, r["qid"]) in flagged:
                continue
        out.append({"qid": r["qid"], "series": series, "focus": r["qid"], "games": games,
                    "position": next((i + 1 for i, p in enumerate(games) if p[1] == r["qid"]), 1), "count": len(games),
                    "owned": sum(1 for _s, q in games if q in owned)})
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
        pairs = [(_place(names, owned, q), q) for q in shown]
        if adult.mode(store) != "show":
            flagged = adult.adult_qid_pairs(store, pairs)
            pairs = [x for x in pairs if x not in flagged]
            if not pairs:
                continue
        years = [y for y in (names.year(q) for _s, q in pairs) if y]
        out.append({"qid": p["qid"], "name": names.label(p["qid"]), "role": role,
                    "games": pairs,
                    "owned": sum(1 for _s, q in pairs if q in owned), "total": len(pairs),
                    "first": min(years) if years else None, "last": max(years) if years else None})
    return out


# -- Launch day ---------------------------------------------------------------------------

# Each system's first day on sale anywhere, and where. Only machines whose day is well recorded; one
# known only to the month has no launch day here.
LAUNCHES = {
    "nes": ("1983-07-15", "Japan"), "sg1000": ("1983-07-15", "Japan"), "fds": ("1986-02-21", "Japan"),
    "snes": ("1990-11-21", "Japan"), "n64": ("1996-06-23", "Japan"), "gb": ("1989-04-21", "Japan"),
    "gbc": ("1998-10-21", "Japan"), "gba": ("2001-03-21", "Japan"), "virtualboy": ("1995-07-21", "Japan"),
    "gamecube": ("2001-09-14", "Japan"), "gameandwatch": ("1980-04-28", "Japan"),
    "megadrive": ("1988-10-29", "Japan"), "mastersystem": ("1985-10-20", "Japan"),
    "gamegear": ("1990-10-06", "Japan"), "sega32x": ("1994-11-21", "North America"),
    "segacd": ("1991-12-12", "Japan"), "saturn": ("1994-11-22", "Japan"), "dreamcast": ("1998-11-27", "Japan"),
    "psx": ("1994-12-03", "Japan"), "ps2": ("2000-03-04", "Japan"), "psp": ("2004-12-12", "Japan"),
    "pcengine": ("1987-10-30", "Japan"), "atari2600": ("1977-09-11", "North America"),
    "jaguar": ("1993-11-23", "North America"), "ngp": ("1998-10-28", "Japan"), "ngpc": ("1999-03-16", "Japan"),
    "wonderswan": ("1999-03-04", "Japan"), "wonderswancolor": ("2000-12-09", "Japan"),
    "zxspectrum": ("1982-04-23", "United Kingdom"), "apple2": ("1977-06-10", "North America"),
    "macintosh": ("1984-01-24", "North America"),
    "nds": ("2004-11-21", "North America"), "3ds": ("2011-02-26", "Japan"),
    "wii": ("2006-11-19", "North America"), "wiiu": ("2012-11-18", "North America"),
    "xbox": ("2001-11-15", "North America"), "xbox360": ("2005-11-22", "North America"),
    "ps3": ("2006-11-11", "Japan"), "vita": ("2011-12-17", "Japan"),
}
FIRST_YEAR = 8  # games from a system's first year on your shelf shown beside its launch games


def _anniversary(launch: datetime.date, day: datetime.date) -> int:
    """Days from `day` to the launch's nearest anniversary: 0 on it, negative once it has passed."""
    best = None
    for year in (day.year - 1, day.year, day.year + 1):
        try:
            then = launch.replace(year=year)
        except ValueError:  # 29 February
            then = launch.replace(year=year, day=28)
        d = (then - day).days
        if best is None or abs(d) < abs(best):
            best = d
    return best


def launch_day(store, day: datetime.date) -> list[dict]:
    """The systems you have, nearest launch anniversary first: each with the games its catalogue
    says came out on its first day, and the first year's games on your shelf. Only systems whose
    catalogue names a launch game. Each subject: ``{system, date, place, years, days, games:
    [(system, qid)], launch, first_year}``, ``launch`` counting the launch games among ``games``."""
    mine = follow.followed(store)
    owned = _owned(store)
    order = []
    for sid in mine:
        if sid not in LAUNCHES:
            continue
        launch = datetime.date.fromisoformat(LAUNCHES[sid][0])
        order.append((abs(_anniversary(launch, day)), sid, launch))
    out = []
    for _, sid, launch in sorted(order):
        hide = adult.feature_catalog_sql(store, "c")
        first = store.all(f"""SELECT c.qid, c.links FROM catalog c WHERE c.system = ? AND c.released = ?
                              AND COALESCE(c.kind, '') = '' AND c.dumped IS NOT 0{hide} ORDER BY c.links DESC, c.qid""",
                          (sid, launch.isoformat()))
        if not first:
            continue
        end = launch.replace(year=launch.year + 1) if not (launch.month == 2 and launch.day == 29) else launch
        year = [r["qid"] for r in store.all(
            f"""SELECT c.qid FROM catalog c WHERE c.system = ? AND c.released > ? AND c.released < ?
                AND COALESCE(c.kind, '') = '' AND c.dumped IS NOT 0{hide} ORDER BY c.links DESC, c.qid""",
            (sid, launch.isoformat(), end.isoformat()))
            if sid in (owned.get(r["qid"]) or [])][:FIRST_YEAR]
        out.append({"system": sid, "date": launch.isoformat(), "place": LAUNCHES[sid][1],
                    "years": day.year - launch.year - (1 if (day.month, day.day) < (launch.month, launch.day) else 0),
                    "days": _anniversary(launch, day), "launch": len(first),
                    "games": [(sid, r["qid"]) for r in first] + [(sid, q) for q in year],
                    "owned": sum(1 for r in first if sid in (owned.get(r["qid"]) or []))})
        if len(out) >= CANDIDATES:
            break
    return out


# -- Around the world -------------------------------------------------------------------------

WORLD_GAP = 120  # days between a game's first and last region, for it to make the band
WORLD_LANES = 5  # regions (dates) shown per game


def _lanes(names: _Names, facts: dict, system: str) -> list[dict]:
    """A game's first day in each place, earliest first: ``[{date, place}]``, places reached on the
    same day sharing a lane. Releases on `system` when Wikidata names any there, else all of them;
    only dates known to the day, and only places Liner Notes has a name for."""
    rels = [v for v in facts.get("P577", []) if isinstance(v, dict) and len(v.get("date") or "") == 10 and v.get("places")]
    here = set(systems.get(system).platforms) if systems.get(system) else set()
    rels = [v for v in rels if v.get("platform") in here] or rels
    names.load(p for v in rels for p in v["places"])
    first: dict[str, str] = {}
    for v in sorted(rels, key=lambda v: v["date"]):
        for p in v["places"]:
            label = names.label(p)
            if label != p:
                first.setdefault(label, v["date"])
    days: dict[str, list[str]] = {}
    for place, date in sorted(first.items(), key=lambda x: (x[1], x[0])):
        days.setdefault(date, []).append(place)
    return [{"date": d, "place": ", ".join(ps)} for d, ps in days.items()]


def _gap(a: str, b: str) -> int:
    return (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days


def world(store, day: datetime.date) -> list[dict]:
    """How long a game you have took to reach each region: games whose first and last regions are
    WORLD_GAP days apart or more, drawn by fame. Each subject: ``{qid, system, games: [(system,
    qid)], lanes: [{date, place}], gap}``, ``gap`` the days from its first lane to its last."""
    sql, args = follow.games_sql(store)
    hide = "" if adult.mode(store) == "show" else (
        " AND NOT EXISTS (SELECT 1 FROM adult a WHERE a.kind = 'qid' AND a.system = o.system AND a.id = o.qid)"
    )
    rows = store.all(f"""
        SELECT o.qid, MIN(o.system) AS system, i.facts, MAX(COALESCE(c.links, 0)) AS links
        FROM ({sql}) o JOIN items i ON i.qid = o.qid
        LEFT JOIN catalog c ON c.qid = o.qid AND c.system = o.system
        WHERE i.facts LIKE '%"places"%'{hide}
        GROUP BY o.qid ORDER BY links DESC LIMIT ?""", (*args, POOL))
    names = _Names(store)
    out = []
    for r in spotlight.draw(rows, _seed("world", day)):
        lanes = _lanes(names, _facts(r["facts"]), r["system"])
        if len(lanes) < 2 or _gap(lanes[0]["date"], lanes[-1]["date"]) < WORLD_GAP:
            continue
        lanes = lanes[:WORLD_LANES - 1] + lanes[-1:] if len(lanes) > WORLD_LANES else lanes
        out.append({"qid": r["qid"], "system": r["system"], "games": [(r["system"], r["qid"])],
                    "lanes": lanes, "gap": _gap(lanes[0]["date"], lanes[-1]["date"])})
        if len(out) >= CANDIDATES:
            break
    return out


# -- Inside the cartridge -----------------------------------------------------------------------

GB_EXTRAS = (("timer", "Real-time clock"), ("rumble", "Rumble motor"), ("tilt sensor", "Tilt sensor"),
             ("camera", "Camera"))


def board(facts: list) -> dict:
    """What a cartridge header says is on the board, from cartridge.describe's facts: ``{title,
    chip, mapper, rom, save, battery, extras}``, any of them empty. ``chip`` is a coprocessor;
    ``extras`` other parts (a clock, a rumble motor, a sound chip)."""
    f = {k: v for k, v in (tuple(x) for x in facts or [] if len(x) == 2)}
    out = {"title": next((f[k] for k in ("Internal title", "Overseas title", "Cartridge name", "Title") if f.get(k)
                          and f[k] != "(blank)"), ""),
           "chip": f.get("Coprocessor", ""), "mapper": "", "rom": f.get("ROM") or f.get("ROM (declared)")
           or f.get("Program ROM", ""), "save": f.get("Save RAM", ""), "battery": False, "extras": []}
    if f.get("Board"):  # NES: "Mapper 4: MMC3"
        out["mapper"] = f["Board"].split(": ", 1)[-1]
    cart = f.get("Cartridge", "")  # Game Boy: "MBC3 + timer + RAM + battery"
    if cart:
        parts = [p.strip() for p in cart.split("+")]
        if parts[0] not in ("ROM", "ROM only"):
            out["mapper"] = parts[0]
        out["battery"] = "battery" in parts
        out["extras"] += [name for word, name in GB_EXTRAS if any(word in p.lower() for p in parts)]
    save = f.get("Save", "")
    if re.search(r"battery|backup ram", save, re.I) or save.startswith("SRAM"):
        out["battery"] = True
    elif save:  # GBA: "Flash 128 KiB (Nintendo library FLASH1M_V103)"
        out["save"] = out["save"] or save.split(" (")[0]
    if f.get("Sound chip"):
        out["extras"].append(f["Sound chip"])
    return out


# libretro-database's names for the enhancement chips, as the headers name them (cartridge.py).
CHIP_NAMES = {"Super FX": "Super FX (GSU)", "Super FX2": "Super FX 2 (GSU-2)", "OBC-1": "OBC1",
              "Sega SVP": "SVP (Sega Virtua Processor)"}


def cartridge(store, day: datetime.date) -> list[dict]:
    """A game of yours whose cartridge carries more than its program: a coprocessor, a battery for
    its saves, a save chip, a clock or a motor, as its header (the cartridge table) says. Drawn by
    fame, a coprocessor counting four times over. Each subject: ``{key, system, games: [(system,
    qid)], board, facts}``. With no library there are no headers to read: the games read for the
    systems you follow whose board libretro-database says carries a chip (``_listed_chips``)."""
    if not follow.has_library(store):
        return _listed_chips(store, day)
    rows = store.all(f"""
        SELECT g.key, g.system, m.qid, c.facts, MAX(COALESCE(k.links, 0)) AS links
        FROM cartridge c JOIN games g ON g.key = c.key JOIN matches m ON m.key = g.key
        LEFT JOIN catalog k ON k.qid = m.qid AND k.system = g.system
        WHERE g.hidden = 0 AND m.qid IS NOT NULL AND c.facts LIKE '%"facts": [[%'{adult.feature_game_sql(store, "g")}
        GROUP BY g.key""")
    pool = []
    for r in rows:
        try:
            facts = json.loads(r["facts"] or "{}").get("facts") or []
        except ValueError:
            continue
        b = board(facts)
        if not (b["chip"] or b["battery"] or b["save"] or b["extras"]):
            continue
        pool.append({**r, "qid": f'{r["qid"]}:{r["key"]}', "game": r["qid"], "board": b, "facts": facts,
                     "links": (r["links"] or 0) * (4 if b["chip"] else 1)})
    out, seen = [], set()
    for r in spotlight.draw(pool, _seed("cartridge", day)):
        if r["game"] in seen:
            continue
        seen.add(r["game"])
        out.append({"key": r["key"], "system": r["system"], "games": [(r["system"], r["game"])],
                    "board": r["board"], "facts": r["facts"]})
        if len(out) >= CANDIDATES:
            break
    return out


def _listed_chips(store, day: datetime.date) -> list[dict]:
    """Inside the cartridge with no library: the games read for the systems you follow
    (follow.games_sql) whose dumps libretro-database, or MAME's list of carts (boardchips.py), lists
    with an enhancement chip (names.py keeps it in ``known_names.chip``), drawn by fame. Each
    subject as ``cartridge``'s, with no key and no header facts, and ``source`` "libretro" so the
    page says where the board comes from."""
    sql, args = follow.games_sql(store)
    hide = "" if adult.mode(store) == "show" else (
        " AND NOT EXISTS (SELECT 1 FROM adult a WHERE a.kind = 'qid' AND a.system = o.system AND a.id = o.qid)"
    )
    rows = store.all(f"""
        SELECT o.system, o.qid, MAX(k.chip) AS chip, MAX(k.size) AS size, MAX(COALESCE(c.links, 0)) AS links
        FROM (SELECT DISTINCT system, qid FROM ({sql})) o
        JOIN known_names k ON k.system = o.system AND k.qid = o.qid AND k.chip != ''
        LEFT JOIN catalog c ON c.qid = o.qid AND c.system = o.system
        WHERE 1 = 1{hide}
        GROUP BY o.system, o.qid""", args)
    pool = [{**r, "qid": f'{r["qid"]}:{r["system"]}', "game": r["qid"]} for r in rows]
    out, seen = [], set()
    for r in spotlight.draw(pool, _seed("cartridge", day)):
        if r["game"] in seen:
            continue
        seen.add(r["game"])
        b = {"title": "", "chip": CHIP_NAMES.get(r["chip"], r["chip"]), "mapper": "",
             "rom": _rom_size(r["size"]) if r["size"] else "", "save": "", "battery": False, "extras": []}
        out.append({"key": None, "system": r["system"], "games": [(r["system"], r["game"])], "board": b,
                    "facts": [], "source": "libretro"})
        if len(out) >= CANDIDATES:
            break
    return out


# -- Famous flops -----------------------------------------------------------------------------

def flops(store, day: datetime.date) -> list[dict]:
    """A game with the Infamous stamp, yours or not, with the sentence of its stored article that
    says why (gems.flop_sentence); one whose article says it nowhere is passed over. Drawn by fame,
    a game you have counting twice. Each subject: ``{qid, system, games: [(system, qid)], quote,
    opening, why}``."""
    from . import gems
    rows = store.all(f"""
        SELECT r.system, r.qid, r.stamp_reason, COALESCE(c.links, 0) AS links, a.lead, a.sections
        FROM ranks r JOIN catalog c ON c.system = r.system AND c.qid = r.qid
        LEFT JOIN items i ON i.qid = r.qid
        JOIN articles a ON a.title = COALESCE(i.enwiki, c.enwiki)
        WHERE r.stamp = 'infamous' AND c.dumped IS NOT 0{adult.feature_catalog_sql(store, "c")}""")
    owned = _owned(store)
    best: dict[str, dict] = {}
    for r in rows:  # one row per game: the system you have it on, else its best-known
        mine = r["system"] in (owned.get(r["qid"]) or [])
        was = best.get(r["qid"])
        if not was or (mine, r["links"]) > (was["mine"], was["links"]):
            best[r["qid"]] = {**r, "mine": mine}
    pool = [{**r, "links": r["links"] * (2 if r["mine"] else 1)} for r in best.values()]
    out = []
    for r in spotlight.draw(pool, _seed("flops", day)):
        quote = gems.flop_sentence(r["lead"], r["sections"])
        if not quote:
            continue
        first = next((t for t in gems.sentences(gems._plain(r["lead"])) if t != quote), "")
        out.append({"qid": r["qid"], "system": r["system"], "games": [(r["system"], r["qid"])],
                    "quote": quote, "opening": first if len(first) <= 320 else "", "why": r["stamp_reason"]})
        if len(out) >= CANDIDATES:
            break
    return out


# -- Canon you're missing ----------------------------------------------------------------------

CANON_GAMES = 8  # canon games shown per system


CANON_FROM = "FROM catalog c LEFT JOIN ranks rk ON rk.system = c.system AND rk.qid = c.qid"


def canon(store, day: datetime.date, missing: tuple[str, str, list] = (CANON_FROM, "1 = 1", [])) -> list[dict]:
    """One system of yours at a time with its rank V (Canon) games you have on no system, best
    first: `missing` is the service's own test of a missing game (Service.MISSING_FROM and
    _missing_where, on ``catalog c`` and ``ranks rk``), so passed-on games and those in languages you don't read stay out. Systems are
    drawn by how much of their canon is missing. Each subject: ``{system, games: [(system, qid)],
    missing, canon}``: the canon games missing there and all of its canon."""
    source, where, args = missing
    mine = follow.followed(store)
    if not mine:
        return []
    marks = ",".join("?" * len(mine))
    rows = store.all(f"""SELECT c.system, c.qid {source}
                         WHERE rk.rank = 5 AND c.system IN ({marks}) AND {where}{adult.feature_catalog_sql(store, "c")}
                         ORDER BY rk.score DESC, c.links DESC, c.qid""", [*mine, *args])
    by: dict[str, list[str]] = {}
    for r in rows:
        by.setdefault(r["system"], []).append(r["qid"])
    whole = {r["system"]: r["n"] for r in store.all(  # a canon game no dump backs there is not its canon
        f"""SELECT r.system, COUNT(*) AS n FROM ranks r
            WHERE r.rank = 5 AND r.system IN ({marks}) AND NOT EXISTS (
                SELECT 1 FROM catalog c WHERE c.system = r.system AND c.qid = r.qid AND c.dumped = 0)
            {adult.feature_catalog_sql(store, "r")}
            GROUP BY r.system""", mine)}
    pool = [{"qid": sid, "links": len(qs)} for sid, qs in by.items()]
    return [{"system": p["qid"], "games": [(p["qid"], q) for q in by[p["qid"]][:CANON_GAMES]],
             "missing": len(by[p["qid"]]), "canon": whole.get(p["qid"], len(by[p["qid"]]))}
            for p in spotlight.draw(pool, _seed("canon", day))[:CANDIDATES]]


def studios(store, day: datetime.date) -> list[dict]:
    from . import studios as s  # it draws with this module's helpers
    return s.band(store, day)


def engines(store, day: datetime.date) -> list[dict]:
    from . import engines as e  # it draws with this module's helpers
    return e.band(store, day)


def techniques(store, day: datetime.date) -> list[dict]:
    from . import techniques as t  # it draws with this module's helpers
    return t.band(store, day)


BANDS = {"lineage": lineage, "people": people, "launch": launch_day, "world": world, "cartridge": cartridge,
         "flops": flops, "canon": canon, "techniques": techniques, "engines": engines,
         "studios": studios}
