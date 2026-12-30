"""Rank crests (I to V) and wax stamps for games, worked out from what is stored.

A game is ranked against the other games on its own system, never against
every game at once: more Wikipedias write about a 2004 PlayStation 2 game than
about any ZX Spectrum game, and a Spectrum classic should still read as one.
The score is the game's place among its system's games by how many Wikipedias
write about it (Wikidata sitelinks), nudged by how long its English article is
and by the awards Wikidata lists. Tiers are cut from that order: about the top
5% are V (Canon), the next 14% IV, then 25% III, 36% II and the rest I.

A stamp says what kind of release a game is, at most one per game, checked in
this order: infamous (a famous flop), remake, port (from an earlier platform),
import (never released in North America) and cult. Most games get none.

Only what the history sync reads counts: the catalogue (sitelinks, years),
box art names, and the credits and articles of the games the library has (on
any system). Games you don't have are ranked and stamped from the catalogue and
box art alone, even when their page has been opened and its article read: a
read for one of them must never move another game's rank or stamp, and those
reads come one at a time, as pages are opened.

With no library, the history sync reads the systems you follow instead, every
catalogue game best known first (history.read_explored): the games read so far
(follow.games_sql) count as the library's would. A page opened there reads a
game the sync reads anyway, only sooner. A library's ranks never count them.

Nothing here talks to the network: Service.rerank() calls rerank() after
syncs, scans and pins, and the cards read the ranks table.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import re
from dataclasses import dataclass, field

from . import follow, systems

VERSION = 2  # bump when the rules change, so the next start ranks again

NAMES = {1: "Footnote", 2: "Solid", 3: "Notable", 4: "Essential", 5: "Canon"}
NUMERALS = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V"}
STAMPS = ("infamous", "remake", "port", "import", "cult")
STAMP_NAMES = {"infamous": "Infamous", "remake": "Remake", "port": "Port",
               "import": "Import", "cult": "Cult classic"}

# Where each tier starts, as a share of the system's games from the top: V, IV, III, II.
CUTS = (0.05, 0.19, 0.44, 0.80)
# The fewest Wikipedias a game needs for a tier, so a small or little-written-about
# system can't crown a game nobody writes about.
FLOOR = {5: 8, 4: 4, 3: 2}
SMALL = 20  # a catalogue smaller than this has no V
INFAMOUS_CAP = 2

DEPTH = 0.2  # how far article length moves the score, either way
AWARD = 0.02
AWARDS_MAX = 0.06

ARCADE = {"Q192851", "Q1054350", "Q3338058"}
COMPUTERS = {s.platforms[0] for s in systems.SYSTEMS if s.kind == "computer"} | {
    "Q47604", "Q1406", "Q14116", "Q388", "Q749976", "Q1758277", "Q183245"}

ASIA_PLACES = {"Q17", "Q148", "Q884", "Q865", "Q8646", "Q48", "Q423", "Q14773"}
AMERICA_PLACES = {"Q49", "Q30", "Q16", "Q13780930", "Q2"}  # NA, USA, Canada, worldwide, Earth
EUROPE_REGIONS = {"Europe", "Germany", "France", "Spain", "Italy", "UK", "Netherlands", "Sweden",
                  "Australia", "Scandinavia"}

# A famous flop, by its article's lead: each pattern with the reason the page gives.
INFAMOUS = (
    (re.compile(r"\bworst (?:video )?games? (?:of all time|ever made|ever released|ever)\b", re.I),
     "named among the worst games ever made"),
    (re.compile(r"\bworst game of all time\b", re.I), "named among the worst games ever made"),
    (re.compile(r"\bbiggest (?:[\w-]+ ){0,2}commercial failures?\b", re.I),
     "one of the biggest commercial failures in games"),
    (re.compile(r"\bcritical and commercial (?:failure|disaster|flop)\b", re.I),
     "a critical and commercial failure"),
    (re.compile(r"\b(?:contribut\w*|blamed|led) (?:[\w-]+ ){0,6}video game crash\b", re.I),
     "blamed for the video game crash of 1983"),
    (re.compile(r"\b(?:the game|it) (?:is|was|became) (?:notorious|infamous)\b", re.I),
     "notorious, by its article"),
)
_INFAMOUS_SAYS = ("worst", "commercial", "video game crash", "notorious", "infamous")  # one is in all of them
INFAMOUS_WORDS = 1000  # an article this long makes a flop famous enough, whatever its sitelinks
REMAKE_WORDS = re.compile(r"\b(?:remake|remade|remaster|reimagin|re-imagin|rebuilt|"
                          r"enhanced version|updated version|reboot)", re.I)
REMAKE_RE = re.compile(
    r"\b(?:is|was) an? (?:[\w-]+ ){0,4}(?:remake|remaster|reimagining|re-imagining|"
    r"remastered version|enhanced remake|reboot) of\b", re.I)
CULT_RE = re.compile(r"\bcult (?:classic|following|status|hit|favou?rite)\b", re.I)


@dataclass
class Game:
    """What is known about one game on one system."""
    qid: str
    links: int = 0
    words: int | None = None          # its English article's length, when read
    lead: str = ""                    # the article's lead, as text
    facts: dict = field(default_factory=dict)
    year: int | None = None           # its first release anywhere (catalogue)
    owned_year: int | None = None     # the year the library's copy gives
    japan: bool = False               # box art says every release was in Asia
    box: str = ""                     # the libretro box art name, for its regions
    override: str | None = None       # a stamp chosen by hand; '' means none
    based_on: tuple[str, int] | None = None  # an earlier game it is based on: (name, year)


@dataclass
class Result:
    rank: int
    score: float
    stamp: str | None
    rank_reason: str
    stamp_reason: str


def label(rank: int | None) -> str | None:
    return f"{NUMERALS[rank]} {NAMES[rank]}" if rank in NAMES else None


def text(lead_html: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", lead_html or "")).split())


def _percentiles(values: list[float]) -> list[float]:
    """Each value's place among all of them, 0 (lowest) to 1, ties sharing the middle."""
    n = len(values)
    if not n:
        return []
    order = sorted(range(n), key=lambda i: values[i])
    out = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        p = ((i + j) / 2 + 0.5) / n
        for k in range(i, j + 1):
            out[order[k]] = p
        i = j + 1
    return out


def _awards(g: Game) -> int:
    return len({v.get("id") for v in g.facts.get("P166", []) if v.get("id")})


def _day(date: str) -> dt.date | None:
    m = re.match(r"(-?\d{4})(?:-(\d\d))?(?:-(\d\d))?", date or "")
    if not m:
        return None
    y = int(m.group(1))
    mo = int(m.group(2) or 0) or 7
    d = int(m.group(3) or 0) or (1 if m.group(2) else 1)
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return dt.date(y, 7, 1) if 0 < y < 10000 else None


def _here(sysdef: systems.System | None) -> set[str]:
    here = set(sysdef.platforms) if sysdef else set()
    for fam in FAMILY:
        if here & fam:
            here |= fam
    return here


def _platform_name(qid: str, names: dict[str, str]) -> str:
    if qid in ARCADE:
        return "arcade"
    for s in systems.SYSTEMS:
        if s.platforms and s.platforms[0] == qid:
            return s.name
    if qid in ("Q170434", "Q47604"):
        return "MS-DOS"
    return names.get(qid) or "another platform"


# Names a Wikipedia lead uses for a platform ("for MS-DOS", "for arcades"), longest first.
_LEAD_NAMES = {
    "arcades": "Q192851", "arcade": "Q192851", "ms-dos": "Q170434", "dos": "Q170434",
    "pc dos": "Q170434", "microsoft windows": "Q1406", "windows": "Q1406",
    "sega genesis": "Q10676", "genesis": "Q10676", "mega drive": "Q10676",
    "sega mega drive": "Q10676", "super nes": "Q183259", "snes": "Q183259",
    "super famicom": "Q183259", "nes": "Q172742", "famicom": "Q172742",
    "family computer": "Q172742", "turbografx-16": "Q1057377", "pc engine": "Q1057377",
    "turbografx": "Q1057377", "mac": "Q75687", "macintosh": "Q75687", "classic mac os": "Q75687",
    "sega cd": "Q1047516", "mega-cd": "Q1047516", "mega cd": "Q1047516",
    "playstation": "Q10677", "playstation 2": "Q10680", "playstation 3": "Q10683",
    "playstation 4": "Q5014725", "playstation portable": "Q170325", "psp": "Q170325",
    "xbox": "Q132020", "xbox 360": "Q48263", "xbox one": "Q13361286", "wii": "Q8079",
    "wii u": "Q56942", "nintendo ds": "Q170323", "nintendo 3ds": "Q203597",
    "nintendo switch": "Q19610114", "commodore 64": "Q99775", "c64": "Q99775",
    "zx spectrum": "Q23882", "amstrad cpc": "Q478829", "amiga": "Q100047",
    "commodore amiga": "Q100047", "atari st": "Q627302", "msx": "Q853547", "apple ii": "Q3017175",
    "atari 8-bit computers": "Q249075", "atari 8-bit family": "Q249075", "bbc micro": "Q749976",
    "sharp x68000": "Q1758277", "x68000": "Q1758277", "fm towns": "Q1061210", "pc-98": "Q183245",
    "pc-8801": "Q1137016", "ios": "Q48493", "android": "Q94", "neo geo": "Q1054350",
    "neo geo aes": "Q1054350", "neo geo mvs": "Q3338058", "32x": "Q1063978", "sega 32x": "Q1063978",
    "sega saturn": "Q200912", "saturn": "Q200912", "dreamcast": "Q184198",
}
for _s in systems.SYSTEMS:
    if _s.platforms:
        _LEAD_NAMES.setdefault(_s.name.lower(), _s.platforms[0])
_LEAD_RE = re.compile(r"(?<![\w-])(" + "|".join(
    re.escape(n) for n in sorted(_LEAD_NAMES, key=len, reverse=True)) + r")(?![\w-])", re.I)
# Platforms one system's games are often filed under: a Game Boy game "for the Game Boy Color".
FAMILY = ({"Q186437", "Q203992"}, {"Q939881", "Q1977455"}, {"Q1065792", "Q1048035"},
          {"Q172742", "Q135321"}, {"Q1054350", "Q3338058", "Q192851"}, {"Q170434", "Q47604"})


def lead_platforms(lead: str) -> set[str]:
    """The platforms a lead says the game was made for: in its first sentence after "for",
    or anywhere it says "originally released for"."""
    first = re.sub(r"\([^()]*\)", "", _first_sentences(lead, 1))  # "(released for the NES as ...)"
    found: set[str] = set()
    cut = re.search(r"\bfor (?:the )?", first)
    if cut:
        tail = re.split(r"\b(?:based on|in which|where|that|which|featuring)\b", first[cut.end():])[0]
        found |= {_LEAD_NAMES[m.lower()] for m in _LEAD_RE.findall(tail)}
    if "originally" not in lead.lower():
        return found
    for m in re.finditer(r"\boriginally (?:released|developed|published|made) (?:\w+ )?for (?:the )?([^.;]+)",
                         lead, re.I):
        found |= {_LEAD_NAMES[x.lower()] for x in _LEAD_RE.findall(m.group(1))}
    return found


def port_of(g: Game, sysdef: systems.System | None, names: dict[str, str]) -> str | None:
    """Why the game reads as a port to this system, or None.

    Wikidata dates a release on another platform a year or more before this one (any
    earlier date for an arcade or computer original); or the article's lead says it was
    made for other platforms only; or the game came out before the system did."""
    if not sysdef or sysdef.kind == "arcade":
        return None  # an arcade board is where games come from, not where they go
    here = _here(sysdef)
    dated_here: list[dt.date] = []
    other: list[tuple[dt.date, str]] = []
    for v in g.facts.get("P577", []):
        day, plat = _day(v.get("date", "")), v.get("platform")
        if not day or not plat:
            continue
        (dated_here.append(day) if plat in here else other.append((day, plat)))
    first_here = min(dated_here) if dated_here else (
        dt.date(g.owned_year, 12, 31) if g.owned_year else None)
    # Where the lead says it was made, with the year it came out there.
    origin = None
    made_for = lead_platforms(g.lead) - here
    if made_for and not (lead_platforms(g.lead) & here):
        when = sorted((d, p) for d, p in other if p in made_for)
        origin = (when[0][0].year, when[0][1]) if when else \
            (g.year, sorted(made_for)[0]) if g.year else None
    if other and first_here:
        day, plat = min(other)
        gap = (first_here - day).days
        if gap >= 365 or (gap >= 90 and (plat in ARCADE or plat in COMPUTERS)):
            if origin and origin[0] <= day.year:
                day, plat = dt.date(origin[0], 1, 1), origin[1]
            return f"earlier {day.year} {_platform_name(plat, names)} release"
    if origin and not (dated_here and min(dated_here).year <= origin[0]):
        return f"earlier {origin[0]} {_platform_name(origin[1], names)} release"
    if g.year and g.year <= sysdef.year - 1 and not dated_here:
        if other:
            day, plat = min(other)
            if day.year <= sysdef.year - 1:
                return f"earlier {day.year} {_platform_name(plat, names)} release"
        return f"first released in {g.year}, before the {sysdef.name} came out"
    return None


def import_of(g: Game, sysdef: systems.System | None) -> str | None:
    """Why the game reads as never released in North America, or None."""
    if g.japan:
        return "released only in Japan"
    if g.box:
        from .boxart import parse
        p = parse(g.box + ".png")
        if p and p["regions"] and set(p["regions"]) <= EUROPE_REGIONS \
                and sysdef and sysdef.kind in ("console", "handheld"):
            return "released only in Europe"
        return None  # the box art names say it reached the West (or it is a home computer game,
        # where a European release is the usual kind)
    here = _here(sysdef)
    places = set()
    for v in g.facts.get("P577", []):
        if v.get("platform") in here:
            places |= set(v.get("places", []))
    if places and places <= ASIA_PLACES:
        return "released only in Japan" if places == {"Q17"} else "released only in Asia"
    return None


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")


def _infamous(lead: str) -> str | None:
    """The reason a lead gives for a famous flop, or None. A sentence about one version
    ("the DS version is considered one of the worst") doesn't damn the whole game."""
    low = lead.lower()
    if not any(w in low for w in _INFAMOUS_SAYS):  # as nearly every lead: no need to take it apart
        return None
    for sentence in _sentences(lead):
        if re.search(r"\b(?:version|versions|port|ports|counterparts?)\b", sentence, re.I):
            continue
        for rx, why in INFAMOUS:
            if rx.search(sentence):
                return why
    return None


def _sentences(lead: str) -> list[str]:
    return _SENTENCE_END.split(lead)


def _first_sentences(lead: str, n: int = 2) -> str:
    return " ".join(_SENTENCE_END.split(lead, maxsplit=n)[:n])


def _same_title(a: str, b: str) -> bool:
    def norm(x: str) -> str:
        return re.sub(r"[^0-9a-z]+", "", x.casefold())
    return norm(a) == norm(b)


def remake_of(g: Game, name: str = "") -> str | None:
    """Why the game reads as a remake, or None: it is based on an earlier game and its lead
    says remake or remaster, or its first sentence calls it one."""
    if g.based_on and REMAKE_WORDS.search(_first_sentences(g.lead, 2)):
        src, year = g.based_on
        return f"remake of {src} ({year})" if not _same_title(src, name) else \
            f"remake of the {year} original"
    if REMAKE_RE.search(_first_sentences(g.lead, 1)):
        return "its article calls it a remake"
    return None


def rank_system(games: list[Game], sysdef: systems.System | None,
                names: dict[str, str] | None = None,
                titles: dict[str, str] | None = None) -> dict[str, Result]:
    """Rank and stamp the games of one system.

    names: platform QID -> label, for reasons. titles: game QID -> its name."""
    names, titles = names or {}, titles or {}
    n = len(games)
    if not n:
        return {}
    pl = _percentiles([float(g.links or 0) for g in games])
    with_words = [i for i, g in enumerate(games) if g.words]
    pw_list = _percentiles([float(games[i].words) for i in with_words])
    pw = dict(zip(with_words, pw_list))
    scores = []
    for i, g in enumerate(games):
        s = pl[i]
        if i in pw:
            s += DEPTH * (pw[i] - 0.5)
        s += min(AWARDS_MAX, AWARD * _awards(g))
        scores.append(s if (g.links or g.words) else -1.0)
    order = sorted(range(n), key=lambda i: -scores[i])
    first_at: dict[float, int] = {}
    for pos, i in enumerate(order):
        first_at.setdefault(scores[i], pos)
    sname = sysdef.name if sysdef else "this system"
    out = {}
    for i, g in enumerate(games):
        share = first_at[scores[i]] / n
        tier = 5 if share < CUTS[0] else 4 if share < CUTS[1] else 3 if share < CUTS[2] \
            else 2 if share < CUTS[3] else 1
        if n < SMALL:
            tier = min(tier, 4)
        for t in (5, 4, 3):
            if tier >= t and (g.links or 0) < FLOOR[t] and not (t == 3 and g.words):
                tier = t - 1
        if not g.links and not g.words:
            tier = 1
        stamp, why = None, ""
        if g.override is not None:
            stamp = g.override or None
            why = "chosen by hand" if stamp else ""
        else:
            bad = _infamous(g.lead)
            if bad and (pl[i] >= 0.5 or (g.words or 0) >= INFAMOUS_WORDS):
                stamp, why = "infamous", bad
            elif (p := remake_of(g, titles.get(g.qid, ""))):
                stamp, why = "remake", p
            elif (p := port_of(g, sysdef, names)):
                stamp, why = "port", p
            elif g.based_on and _same_title(g.based_on[0], titles.get(g.qid, "")):
                stamp, why = "port", f"earlier {g.based_on[1]} release"
            elif (p := import_of(g, sysdef)):
                stamp, why = "import", p
            elif CULT_RE.search(g.lead) and tier < 5:
                stamp, why = "cult", "its article speaks of a cult following"
        if stamp == "infamous":
            tier = min(tier, INFAMOUS_CAP)
        top = max(1, round(share * 100 + 0.5)) if tier >= 3 else None
        basis = "Wikimedia coverage and article depth" if g.words else "Wikimedia coverage"
        reason = f"Ranked {NUMERALS[tier]} ({NAMES[tier]}) for {sname}: " + (
            f"top {top}% by {basis}" if top else f"by {basis}")
        if stamp == "infamous" and tier < 3 and share < CUTS[2]:
            reason += ", held down for its notoriety"
        out[g.qid] = Result(tier, round(scores[i], 4), stamp, reason, why)
    return out


# -- the stored ranks --------------------------------------------------------------------

def _owned(store) -> list[dict]:
    return store.all(
        """SELECT g.system, m.qid, MIN(g.year) AS year FROM games g JOIN matches m ON m.key = g.key
           WHERE g.hidden = 0 AND m.qid IS NOT NULL GROUP BY g.system, m.qid""")


def rerank(store, only=None) -> dict:
    """Rank every catalogue and library game, system by system, into the ranks table. `only`: just
    the games of these systems, after a change that moves no other's."""
    only = None if only is None else {s for s in only if s}
    catalog = store.all("SELECT system, qid, links, year, enwiki, kind FROM catalog")
    owned = _owned(store)
    # The Wikidata items the library has, on any system: the history sync reads these and no others.
    # Credits and articles read for anything else (a page for a game you don't have) are left out,
    # so reading one never moves a rank or a stamp.
    read = {r["qid"] for r in store.all("SELECT DISTINCT m.qid FROM matches m JOIN games g ON g.key = m.key "
                                        "WHERE m.qid IS NOT NULL")}
    if not follow.has_library(store):  # the explored reading stands in for the library's
        sql, args = follow.games_sql(store, every=True)
        read |= {r["qid"] for r in store.all(f"SELECT DISTINCT qid FROM ({sql})", args)}
    if only is not None:  # their games' credits and articles are all that is read
        read &= {c["qid"] for c in catalog if c["system"] in only} | {o["qid"] for o in owned if o["system"] in only}
    items = {r["qid"]: r for r in _read_for(store, "SELECT qid, enwiki, facts FROM items", "qid", read, only)
             if r["qid"] in read}
    titled = {i["enwiki"] for i in items.values()} | {c["enwiki"] for c in catalog if c["qid"] in read}
    words = {r["title"]: r for r in _read_for(store, "SELECT title, words, lead FROM articles", "title", titled, only)}
    box = {(r["system"], r["qid"]): r for r in store.all("SELECT system, qid, name, japan FROM boxart")}
    overrides = {(r["system"], r["qid"]): r["stamp"]
                 for r in store.all("SELECT system, qid, stamp FROM stamp_overrides")}
    names = {r["qid"]: r["label"] for r in store.all("SELECT qid, label FROM labels") if r["label"]}
    links_any: dict[str, int] = {}
    year_any: dict[str, int] = {}
    for c in catalog:
        links_any[c["qid"]] = max(links_any.get(c["qid"], 0), c["links"] or 0)
        if c["year"]:
            year_any[c["qid"]] = min(year_any.get(c["qid"], 9999), c["year"])
    # "Based on" another video game that came out earlier: a remake, or a port filed apart.
    titles = {r["qid"]: r["label"] for r in store.all("SELECT qid, label FROM catalog GROUP BY qid")}
    based: dict[str, tuple[str, int]] = {}
    for qid, it in items.items():
        try:
            facts = json.loads(it["facts"] or "{}").get("facts", {})
        except ValueError:
            continue
        for v in facts.get("P144", []):
            src = v.get("id")
            if src and src != qid and src in year_any and qid in year_any \
                    and year_any[src] < year_any[qid]:
                based[qid] = (titles[src], year_any[src])
                break
    by_system: dict[str, dict[str, Game]] = {}
    owned_year = {(o["system"], o["qid"]): o["year"] for o in owned}
    for c in catalog:
        if c["kind"] or only is not None and c["system"] not in only:
            continue
        by_system.setdefault(c["system"], {})[c["qid"]] = Game(qid=c["qid"], links=c["links"] or 0,
                                                              year=c["year"])
    for o in owned:
        if only is not None and o["system"] not in only:
            continue
        games = by_system.setdefault(o["system"], {})
        if o["qid"] not in games:
            games[o["qid"]] = Game(qid=o["qid"], links=links_any.get(o["qid"], 0),
                                   year=year_any.get(o["qid"]))
    rows: dict[str, set[tuple]] = {}
    counts: dict[str, int] = {}
    listed: dict[str, dict[str, str]] = {}
    for c in catalog:
        listed.setdefault(c["system"], {})[c["qid"]] = c["enwiki"]
    for sid, games in by_system.items():
        cat_enwiki = listed.get(sid, {})
        rows[sid] = set()
        for qid, g in games.items():
            it = items.get(qid)
            if it:
                try:
                    g.facts = json.loads(it["facts"] or "{}").get("facts", {})
                except ValueError:
                    g.facts = {}
            title = ((it or {}).get("enwiki") or cat_enwiki.get(qid)) if qid in read else None
            a = words.get(title) if title else None
            if a:
                g.words = a["words"] or None
                g.lead = text(a["lead"])
            g.based_on = based.get(qid)
            b = box.get((sid, qid))
            if b:
                g.japan, g.box = bool(b["japan"]), b["name"] or ""
            g.owned_year = owned_year.get((sid, qid))
            g.override = overrides.get((sid, qid))
        result = rank_system(list(games.values()), systems.get(sid), names, titles)
        for qid, r in result.items():
            rows[sid].add((sid, qid, r.score, r.rank, r.stamp, r.rank_reason, r.stamp_reason))
            counts[r.stamp or ""] = counts.get(r.stamp or "", 0) + 1
    with store._write_lock, store.connect() as db:
        had: dict[str, set[tuple]] = {}
        for r in db.execute("SELECT system, qid, score, rank, stamp, rank_reason, stamp_reason FROM ranks"):
            had.setdefault(r[0], set()).add(tuple(r))
        for sid in (had.keys() | rows.keys() if only is None else only):  # those that moved are written
            now = rows.get(sid, set())
            gone, new = had.get(sid, set()) - now, now - had.get(sid, set())
            db.executemany("DELETE FROM ranks WHERE system = ? AND qid = ?", [r[:2] for r in gone])
            db.executemany("INSERT INTO ranks(system, qid, score, rank, stamp, rank_reason, stamp_reason) "
                           "VALUES(?,?,?,?,?,?,?)", list(new))
    if only is None:
        store.set_setting("rank_version", VERSION)
    return {"games": sum(map(len, rows.values())), "stamps": {k: v for k, v in counts.items() if k}}


def _read_for(store, sql: str, column: str, keys: set, only) -> list[dict]:
    """The whole table when every system is ranked, else the rows of `keys` alone."""
    if only is None:
        return store.all(sql)
    ask = [k for k in keys if k]
    return [r for i in range(0, len(ask), 500)
            for r in store.all(f"{sql} WHERE {column} IN ({','.join('?' * len(ask[i:i + 500]))})", ask[i:i + 500])]


def moved(store, system: str, qids) -> set[str]:
    """The systems whose ranks may move when what `system`'s games are, or what these items say, has
    changed: itself, each one that lists or holds one of them (an item is read once, for every
    system), and those of the games based on one."""
    out, qids = {system}, [q for q in dict.fromkeys(qids) if q]
    if qids:
        like = " OR ".join(["facts LIKE ?"] * len(qids))
        qids += [r["qid"] for r in store.all(f"SELECT qid FROM items WHERE facts LIKE '%\"P144\"%' AND ({like})",
                                             [f'%"{q}"%' for q in qids])]
    for i in range(0, len(qids), 400):
        part = qids[i:i + 400]
        marks = ",".join("?" * len(part))
        out |= {r["system"] for r in store.all(
            f"SELECT system FROM catalog WHERE qid IN ({marks}) UNION SELECT g.system FROM matches m "
            f"JOIN games g ON g.key = m.key WHERE m.qid IN ({marks})", part + part)}
    return out
