"""The years: what happened in each year of your shelf, for the Timeline's headlines and a year's page.

The reader (``read``) runs in the background: English Wikipedia's "1991 in video games" and its
neighbours, one article for each year with YEAR_MIN games on your shelf or more, kept with the other
articles. Their event lists ("February 14, DMA Design releases Lemmings ...", the date set off by a dash) give the dated
moments of a year; the links in each event tie it to the games and machines Liner Notes knows.
Everything else here reads the database only.
"""

from __future__ import annotations

import datetime
import html
import json
import re
import time
from html.parser import HTMLParser

from . import adult, bands, follow, history, machines, systems
from .wiki import client as wclient

YEAR_MIN = 20  # games first released in a year on your shelf, for its article to be read
REFRESH = 180 * 86400  # a year's article is read again after this long
FIRST = 1971  # the earliest year read
BEST = 9  # the year's best-known games on a year's page
CALENDAR = 7  # events on a year's calendar
STORY_EVENTS = 2  # events in a year's story on the Timeline
ARRIVES_SOLD = 10_000_000  # a machine sold this many or more makes its launch year's headline
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
_DATED = re.compile(r"^(%s)(?:\s+(\d{1,2}))?(?:\s*[-\u2013\u2014]\s*(?:%s\s+)?\d{1,2})?\s*(?:[-\u2013\u2014:]|,)\s*(.+)$"
                    % ("|".join(MONTHS), "|".join(MONTHS)), re.S)
_SKIP = re.compile(r"death|birth|see also|reference|note|further|external", re.I)


def title(year: int) -> str:
    return f"{year} in video games"


def shelf_years(store) -> list[int]:
    """The years with YEAR_MIN games or more on your shelf, oldest first. With no library, those of
    the systems you follow (follow.games_sql: their games read so far)."""
    last = datetime.date.today().year
    if not follow.has_library(store):
        sql, args = follow.games_sql(store)
        hide = "" if not adult.hiding(store) else (
            " AND NOT EXISTS (SELECT 1 FROM adult a WHERE a.kind = 'qid' AND a.system = o.system AND a.id = o.qid)"
        )
        return [r["year"] for r in store.all(f"""SELECT year FROM (SELECT DISTINCT o.qid, o.year FROM ({sql}) o WHERE 1 = 1{hide})
                                                WHERE year BETWEEN ? AND ? GROUP BY year HAVING COUNT(*) >= ?
                                                ORDER BY year""", (*args, FIRST, last, YEAR_MIN))]
    return [r["year"] for r in store.all(f"""SELECT g.year FROM games g WHERE g.hidden = 0 AND g.year BETWEEN ? AND ?
                                             {adult.game_sql(store, "g")}
                                             GROUP BY g.year HAVING COUNT(*) >= ? ORDER BY g.year""", (FIRST, last, YEAR_MIN))]


def due(store, now: float | None = None) -> list[int]:
    """The years whose article was never read, or not for REFRESH, and has not failed lately."""
    now = time.time() if now is None else now
    have = {r["title"]: r["fetched_at"] for r in store.all("SELECT title, fetched_at FROM articles WHERE title LIKE '% in video games'")}
    return [y for y in shelf_years(store) if now - have.get(title(y), 0) > REFRESH
            and not history.failed_recently(store, "article", title(y), now)]


def read(store, client, stop=None, progress=None) -> dict:
    """Read the year articles that are due. Returns ``{years}``, how many were read."""
    from .wiki import wikipedia
    done = 0
    for y in due(store):
        if stop is not None and stop.is_set():
            break
        if progress:
            progress(f"Reading about {y}")
        try:
            history.save_article(store, title(y), wikipedia.fetch(client, title(y)))
        except (wclient.Unavailable, wclient.Stopped):
            raise
        except Exception as e:  # this year waits out the backoff; the rest go on
            history.record_failure(store, "article", title(y), e)
            continue
        done += 1
    return {"years": done}


# -- a year's events ------------------------------------------------------------------------

class _Items(HTMLParser):
    """Each list item's own text (not its nested list's), the article titles it links to and
    whether it names a work in italics, as Wikipedia sets a game's title."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[dict] = []
        self.items: list[dict] = []

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            self.stack.append({"text": [], "links": [], "titled": False})
        elif tag == "a" and self.stack:
            wiki = dict(attrs).get("data-wiki")
            if wiki:
                self.stack[-1]["links"].append(wiki)
        elif tag == "i" and self.stack:
            self.stack[-1]["titled"] = True

    def handle_endtag(self, tag):
        if tag == "li" and self.stack:
            it = self.stack.pop()
            self.items.append({"text": " ".join("".join(it["text"]).split()), "links": it["links"], "titled": it["titled"]})

    def handle_data(self, data):
        if self.stack:
            self.stack[-1]["text"].append(data)


_parsed: dict[tuple, list[dict]] = {}


def events(store, year: int) -> list[dict]:
    """The dated events of a year's article, in date order: ``[{month, day, text, links}]``, month
    1 to 12, day or None, links the article titles the event names."""
    a = store.one("SELECT title, sections, fetched_at FROM articles WHERE title = ?", (title(year),))
    if not a:
        return []
    mark = (a["title"], a["fetched_at"])
    if mark in _parsed:
        return _parsed[mark]
    try:
        sections = json.loads(a["sections"] or "[]")
    except ValueError:
        sections = []
    out = []
    for s in sections:
        if _SKIP.search(s.get("title") or ""):
            continue
        p = _Items()
        p.feed(s.get("html") or "")
        for it in p.items:
            m = _DATED.match(html.unescape(it["text"]))
            if m and len(m.group(3)) > 12:
                out.append({"month": MONTHS.index(m.group(1)) + 1, "day": int(m.group(2)) if m.group(2) else None,
                            "text": m.group(3).strip(), "links": it["links"], "titled": it["titled"]})
    out.sort(key=lambda e: (e["month"], e["day"] or 0))
    if len(_parsed) > 200:
        _parsed.clear()
    _parsed[mark] = out
    return out


# -- what the events and the catalogue say about a year ----------------------------------------

def _shelf_systems(store) -> list[str]:
    """The systems you follow (follow.py)."""
    return follow.followed(store)


def _owned(store) -> set[str]:
    return {r["qid"] for r in store.all(f"""SELECT DISTINCT m.qid FROM matches m JOIN games g ON g.key = m.key
                                            WHERE g.hidden = 0 AND m.qid IS NOT NULL{adult.game_sql(store, "g")}""")}


def _here(store) -> dict[tuple[str, str], bool]:
    """(system, qid) for every matched game on your shelf, to whether a copy there has a cover."""
    return {(r["system"], r["qid"]): bool(r["cover"])
            for r in store.all(f"""SELECT g.system, m.qid, MAX(COALESCE(g.cover, '') != '') AS cover
                                   FROM matches m JOIN games g ON g.key = m.key
                                   WHERE g.hidden = 0 AND m.qid IS NOT NULL{adult.game_sql(store, "g")}
                                   GROUP BY g.system, m.qid""")}


def _backed(r: dict, here: dict[tuple[str, str], bool]) -> bool:
    """Whether a catalogue row may be told of: a dump backs the game on that system (catalog.dumped
    not 0), or it is your copy there."""
    return r["dumped"] != 0 or (r["system"], r["qid"]) in here


def best(store, year: int, n: int = BEST, owned: set[str] | None = None,
         here: dict[tuple[str, str], bool] | None = None) -> list[tuple[str, str]]:
    """The year's best-known games on your systems, by how many Wikipedias write about them, each
    once, on a system you have it on when you do: ``[(system, qid)]``. `here` is ``_here``, passed
    in when one caller asks for many years."""
    here = _here(store) if here is None else here
    shelf = _shelf_systems(store)
    if not shelf:
        return []
    marks = ",".join("?" * len(shelf))
    rows = store.all(f"""SELECT c.system, c.qid, c.links, c.dumped FROM catalog c
                         WHERE c.year = ? AND COALESCE(c.kind, '') = '' AND c.system IN ({marks})
                         {adult.catalog_sql(store, "c")}
                         ORDER BY c.links DESC LIMIT ?""", (year, *shelf, n * 6))
    rows = [r for r in rows if _backed(r, here)]
    rows.sort(key=lambda r: (-(r["links"] or 0), (r["system"], r["qid"]) not in here))
    arcade = {s for s in shelf if systems.get(s) and systems.get(s).kind == "arcade"}
    out: dict[str, tuple] = {}  # qid -> (system, qid, yours there); best known first
    for r in rows:
        q, mine = r["qid"], (r["system"], r["qid"]) in here
        if q in out:
            if mine and (not out[q][2] or out[q][0] in arcade):
                out[q] = (r["system"], q, True)  # the same game on a system you have it on, a home one over an arcade board
        elif len(out) < n:
            out[q] = (r["system"], q, mine)
    return [(s, q) for s, q, _ in out.values()]


def _labels(store, pairs) -> dict[str, str]:
    qids = [q for _, q in pairs]
    if not qids:
        return {}
    marks = ",".join("?" * len(qids))
    return {r["qid"]: r["label"] for r in store.all(f"SELECT qid, label FROM catalog WHERE qid IN ({marks})", qids)}


def _machines_by_title(store) -> dict[str, str]:
    """Article title -> system, for the machines on your shelf."""
    out = {r["enwiki"]: r["system"] for r in store.all("SELECT system, enwiki FROM machines WHERE enwiki IS NOT NULL")}
    return out


def _games_by_title(store, titles: list[str], here: dict[tuple[str, str], bool]) -> dict[str, dict]:
    """Article title -> the best-known catalogue game on your systems with that article: your copy
    with a cover first, then any copy of yours, then the system it came out on first."""
    titles = list(set(titles))
    shelf = _shelf_systems(store)
    if not titles or not shelf:
        return {}
    out: dict[str, dict] = {}
    for i in range(0, len(titles), 300):
        chunk = titles[i:i + 300]
        rows = store.all(f"""SELECT c.enwiki, c.system, c.qid, c.links, c.year, c.dumped FROM catalog c
                             WHERE c.enwiki IN ({",".join("?" * len(chunk))}) AND +c.system IN ({",".join("?" * len(shelf))})
                             AND COALESCE(c.kind, '') = ''{adult.catalog_sql(store, "c")} ORDER BY c.links DESC""", (*chunk, *shelf))
        rows = [r for r in rows if _backed(r, here)]
        rows.sort(key=lambda r: (-(r["links"] or 0), not here.get((r["system"], r["qid"])),
                                 (r["system"], r["qid"]) not in here, r["year"] or 9999, r["system"]))
        for r in rows:
            out.setdefault(r["enwiki"], r)
    return out


def _told(store, year: int, owned: set[str], sold: dict[str, float] | None = None,
          here: dict[tuple[str, str], bool] | None = None) -> list[dict]:
    """The year's events that name a game on your systems or one of your machines, scored by how
    well known that game is (your copy counts extra), a machine's by how well it sold (`sold`, by
    system): each event with ``score``,
    ``game`` (system, qid) or None, and ``machine`` (a system id) or None."""
    evs = events(store, year)
    if not evs:
        return []
    sold = sold or {}
    games = _games_by_title(store, [t for e in evs for t in e["links"]], _here(store) if here is None else here)
    mach = _machines_by_title(store)
    out = []
    for e in evs:
        g = next((games[t] for t in e["links"] if t in games), None)
        # An event about a game names its platform too ("for the Sega Genesis"): it is a machine's
        # event only when it names no game, not even one in italics the catalogue doesn't know.
        m = None if g or e.get("titled") else next((mach[t] for t in e["links"] if t in mach), None)
        if g:
            score = (g["links"] or 0) + (30 if g["qid"] in owned else 0)
        elif m:
            score = 50 + (sold.get(m) or 0) / 1e6
        else:
            continue
        out.append({**e, "score": score, "game": (g["system"], g["qid"]) if g else None, "machine": m})
    return out


def _story(told: list[dict]) -> list[dict]:
    """The events a year's story tells: the best-scored, with at most one about a machine, so the
    games of the year come first."""
    machine = max((e for e in told if e["machine"]), key=lambda e: e["score"], default=None)
    return _pick([e for e in told if not e["machine"] or e is machine], STORY_EVENTS)


def _pick(told: list[dict], n: int) -> list[dict]:
    """The n best-scored events, one a month where it can be, back in date order."""
    chosen: list[dict] = []
    months: set[int] = set()
    for strict in (True, False):
        for e in sorted(told, key=lambda e: -e["score"]):
            if len(chosen) >= n:
                break
            if e in chosen or (strict and e["month"] in months):
                continue
            chosen.append(e)
            months.add(e["month"])
    return sorted(chosen, key=lambda e: (e["month"], e["day"] or 0))


def when(e: dict) -> str:
    return f"{MONTHS[e['month'] - 1]} {e['day']}" if e["day"] else MONTHS[e["month"] - 1]


def _sentence(e: dict) -> str:
    """An event as one sentence of a story: its date and the first sentence of what happened."""
    from . import gems
    text = (gems.sentences(e["text"]) or [e["text"]])[0].rstrip()
    return f"{when(e)}: {text}" + ("" if text.endswith((".", "!", "?", '"')) else ".")


def launched(store, year: int, summaries: dict[str, dict]) -> list[str]:
    """The machines on your shelf that launched in `year`, best-selling first."""
    return sorted((s for s, m in summaries.items() if m["start"] == year),
                  key=lambda s: -(summaries[s]["sold"] or 0))


def headline(store, year: int, summaries: dict[str, dict], top: list[tuple[str, str]]) -> str:
    """A year's headline: "The Game Boy arrives" when a machine of yours that sold ARRIVES_SOLD or
    more launched that year, else its three best-known games."""
    new = [s for s in launched(store, year, summaries) if (summaries[s]["sold"] or 0) >= ARRIVES_SOLD]
    if new:
        names = [summaries[s]["name"] for s in new[:2]]
        return f"The {names[0]} arrives" if len(names) == 1 else f"The {names[0]} and the {names[1]} arrive"
    labels = _labels(store, top[:3])
    names = list(dict.fromkeys(labels.get(q, "") for _, q in top[:3] if labels.get(q)))
    if not names:
        return ""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _launch_story(year: int, summaries: dict[str, dict], new: list[str]) -> str:
    parts = []
    for s in new[:2]:
        day = bands.LAUNCHES.get(s)
        if day and day[0].startswith(str(year)):
            d = datetime.date.fromisoformat(day[0])
            parts.append(f"The {summaries[s]['name']} launched in {day[1]} on {MONTHS[d.month - 1]} {d.day}.")
        else:
            parts.append(f"The {summaries[s]['name']} launched.")
    return " ".join(parts)


def _summaries(store) -> dict[str, dict]:
    ms = machines._machines(store)
    return {s: machines.summary(store, s, ms.get(s)) for s in machines.shelf_systems(store)
            if systems.get(s).kind != "arcade"}


def stories(store) -> dict[int, dict]:
    """The Timeline's headline and two-line story for each year with YEAR_MIN games on your shelf:
    ``{year: {headline, story}}``."""
    owned = _owned(store)
    summaries = _summaries(store)
    sold = {s: m["sold"] for s, m in summaries.items()}
    out = {}
    here = _here(store)
    for y in shelf_years(store):
        top = best(store, y, 3, owned, here)
        head = headline(store, y, summaries, top)
        picked = _story(_told(store, y, owned, sold, here))
        story = " ".join(_sentence(e) for e in picked) or _launch_story(y, summaries, launched(store, y, summaries))
        if head or story:
            out[y] = {"headline": head, "story": story}
    return out


def alive(store) -> list[dict]:
    """Your machines with the years they were made, for the Timeline's ribbon: ``[{system, short,
    maker, start, end}]``, oldest first."""
    return [{k: m[k] for k in ("system", "short", "name", "maker", "start", "end")}
            for m in sorted(_summaries(store).values(), key=lambda m: (m["start"], m["system"]))]


def review(store, year: int) -> dict:
    """A year's page: its headline and story, the calendar of its events (each with its game as
    (system, qid) or its machine), the machines launched, retired and on sale, its best-known
    games as (system, qid), and the opening of its article."""
    from . import gems
    owned = _owned(store)
    summaries = _summaries(store)
    here = _here(store)
    top = best(store, year, BEST, owned, here)
    told = _told(store, year, owned, {s: m["sold"] for s, m in summaries.items()}, here)
    picked = _story(told)
    new = launched(store, year, summaries)
    a = store.one("SELECT title, lead FROM articles WHERE title = ?", (title(year),))
    lead = " ".join(gems.sentences(gems._plain((a or {}).get("lead") or ""))[:2])
    return {"year": year, "headline": headline(store, year, summaries, top),
            "story": " ".join(_sentence(e) for e in picked) or _launch_story(year, summaries, new),
            "lead": lead, "article": a["title"] if a else None,
            "calendar": [{"month": e["month"], "day": e["day"], "when": when(e), "text": e["text"],
                          "game": e["game"], "machine": e["machine"]} for e in _pick(told, CALENDAR)],
            "launched": new, "retired": sorted(s for s, m in summaries.items() if m["end"] == year and m["start"] != year),
            "alive": [s for s, m in sorted(summaries.items(), key=lambda x: (x[1]["start"], x[0]))
                      if m["start"] <= year <= m["end"]],
            "best": top}
