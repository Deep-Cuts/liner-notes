"""Wikidata: which games exist on a platform, and who made them.

Two kinds of request, both batched so a whole library costs few of them:

- ``catalog``: one SPARQL query per system lists every video game Wikidata
  files under that platform, with its names, first release year, the day
  of that first release when Wikidata knows it to the day, English
  Wikipedia article, how many Wikipedias write about it (to rank the games
  you don't have) and whether it is homebrew, a hack or never came out.
  Matching happens locally against this list.
- ``entities``: ``wbgetentities`` takes up to 50 ids per request and returns
  each game's statements (developer, designers, composers, series...); a
  second batch turns the ids those statements point at into names.

Labels: since 2024 many items keep their name as a multilingual ("mul")
label instead of an English one, so both are read.
"""

from __future__ import annotations

import calendar
import datetime
import re
import urllib.parse

from .. import further

SPARQL = "https://query.wikidata.org/sparql"
API = "https://www.wikidata.org/w/api.php"
VIDEO_GAME = "Q7889"
LANGS = ("en", "mul", "en-us", "en-gb", "en-ca")
SEP = "\u001f"

# Statements worth showing, in the order the page shows them.
FACTS = {
    "P178": "Developer",
    "P123": "Publisher",
    "P170": "Created by",
    "P287": "Designed by",
    "P57": "Director",
    "P162": "Producer",
    "P943": "Programmer",
    "P86": "Composer",
    "P408": "Engine",
    "P179": "Series",
    "P8345": "Franchise",
    "P144": "Based on",
    "P155": "Follows",
    "P156": "Followed by",
    "P941": "Inspired by",
    "P737": "Influenced by",
    "P136": "Genre",
    "P404": "Game mode",
    "P495": "Country of origin",
    "P400": "Platform",
    "P166": "Award received",
    "P577": "Release",
}
PLACE_OF_PUBLICATION = "P291"
# Items under a platform that are not a game you could buy for it: Discover
# leaves them out of what you don't have. Unlicensed games stay, since Tengen's
# Tetris is one. Series stay too, since Tetris's item is both a game and a series.
NOT_A_RELEASE = {
    "Q123002395": "homebrew", "Q598205": "homebrew", "Q64139617": "hack",
    "Q2910554": "bootleg", "Q61475894": "unreleased", "Q7927908": "accessory",
}
# The ids on other sites that are kept: those "Go further" links to (further.SITES).
IDENTIFIERS = frozenset(further.PROPS)
# Which ids a stored item was read for. An item read when the list was shorter is read again when
# its page is opened (history.facts_due), so a longer list costs one request per page opened, not
# a sync of every item. Raise it when IDENTIFIERS gains a property.
IDENTIFIERS_READ = 2
# Raised when what the catalogue reads changes, so every system's catalogue is read again once
# (history.settle_catalogues). 2: the games filed under a platform ranked normal (hidden_query).
CATALOG_READING = 2


def _ids(qids) -> str:
    return " ".join(f"wd:{q}" for q in qids if q.startswith("Q") and q[1:].isdigit())


def _games(values: str, items: str) -> str:
    """The pattern that picks the games: those filed under the platforms, or, given `items`, those."""
    if items:
        return f"VALUES ?item {{ {items} }}"
    return f"VALUES ?platform {{ {values} }}\n  ?item wdt:P400 ?platform ."


def hidden_query(platforms: list[str]) -> str:
    # The items filed under the platforms by a statement ranked normal that wdt:P400 doesn't read:
    # it reads the best rank only, so a platform marked preferred hides the others. The Bugs Bunny
    # Crazy Castle (Q3986143) prefers the Famicom Disk System, and no catalogue had it on the NES
    # or the Game Boy (2026-12-15). They are few (19 games in 56 places over rime's 32
    # catalogues), so catalog reads them apart, by id (catalog_query's `items`): reading every
    # platform statement and its rank in the catalogue query itself ran past the query service's
    # 60 s, even on the Game Boy, and the names query from 6 s to 70 s on PlayStation 2. This
    # takes a few seconds (every system's platforms at once: 4.5 s); a full read of PlayStation 2's
    # catalogue went from 2 queries to 5 and took 124 s with the rests between them.
    return f"""
SELECT DISTINCT ?item WHERE {{
  VALUES ?platform {{ {_ids(platforms)} }}
  ?hidden ps:P400 ?platform ; wikibase:rank wikibase:NormalRank .
  ?item p:P400 ?hidden .
  FILTER NOT EXISTS {{ ?item wdt:P400 ?platform }}
}}
"""


def catalog_query(platforms: list[str], items: list[str] | None = None) -> str:
    # ?dates lists the best-rank release statements, the ones wdt:P577 (and
    # so ?year) reads, as "YYYY-MM-DD/p", p being Wikidata's precision (9
    # year, 10 month, 11 day); release_day picks the day from them. The
    # subquery repeats the platforms so it reads only this system's games,
    # and gives one row per game. On arcade it took 13 s where the same
    # statements read inline took 34 s (2026-12-12; the old query took 6 to 12 s).
    # With `items`, those games instead of the platforms' (hidden_query).
    values = _ids(platforms)
    games = _games(values, _ids(items or []))
    langs = ", ".join(f'"{l}"' for l in LANGS)
    odd = " ".join(f"wd:{q}" for q in NOT_A_RELEASE)
    return f"""
SELECT ?item
  (GROUP_CONCAT(DISTINCT ?name; separator="{SEP}") AS ?names)
  (MIN(YEAR(?date)) AS ?year)
  (SAMPLE(?d) AS ?dates)
  (SAMPLE(?art) AS ?article)
  (SAMPLE(COALESCE(?en, ?mul)) AS ?label)
  (MAX(?links) AS ?sitelinks)
  (SAMPLE(?odd) AS ?kind)
WHERE {{
  {games}
  ?item wdt:P31/wdt:P279* wd:{VIDEO_GAME} .
  OPTIONAL {{ ?item rdfs:label|skos:altLabel ?name FILTER(LANG(?name) IN ({langs})) }}
  OPTIONAL {{ ?item wdt:P577 ?date }}
  OPTIONAL {{ ?art schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> }}
  OPTIONAL {{ ?item rdfs:label ?en FILTER(LANG(?en) = "en") }}
  OPTIONAL {{ ?item rdfs:label ?mul FILTER(LANG(?mul) = "mul") }}
  OPTIONAL {{ ?item wikibase:sitelinks ?links }}
  OPTIONAL {{
    SELECT ?item (GROUP_CONCAT(DISTINCT CONCAT(SUBSTR(STR(?t), 1, 10), "/", STR(?precision)); separator=" ") AS ?d) WHERE {{
      {games}
      ?item p:P577 ?st .
      ?st a wikibase:BestRank ; psv:P577 [ wikibase:timeValue ?t ; wikibase:timePrecision ?precision ] .
    }} GROUP BY ?item
  }}
  OPTIONAL {{ VALUES ?odd {{ {odd} }} ?item wdt:P31 ?odd }}
}}
GROUP BY ?item
"""


def names_query(platforms: list[str], items: list[str] | None = None) -> str:
    # What the catalogue query leaves out, read apart so neither runs long (both in one query
    # ran past the query service's 60 s on PlayStation 2, 2026-12-14; apart, 27 s and 6 s):
    # - ?others: the item's names in every other language, written in Latin letters (a
    #   Japanese game's romanized title is often only its French or Spanish label, "Rockman
    #   4"), its titles (P1476, native label, official name) and their romanizations (Hepburn,
    #   transliteration);
    # - ?places: where it was released (P577's place of publication), on this system or on none
    #   named, from the statements not deprecated.
    # libretro-database's names are joined to the games by them (names.link). With `items`, those
    # games' instead of the platforms' (hidden_query).
    values = _ids(platforms)
    games = _games(values, _ids(items or []))
    langs = ", ".join(f'"{l}"' for l in LANGS)
    return f"""
SELECT ?item (SAMPLE(?o) AS ?others) (SAMPLE(?p) AS ?places) WHERE {{
  {{
    SELECT ?item (GROUP_CONCAT(DISTINCT ?s; separator="{SEP}") AS ?o) WHERE {{
      {games}
      {{ VALUES ?lp {{ rdfs:label skos:altLabel }} ?item ?lp ?x FILTER(LANG(?x) NOT IN ({langs})) }}
      UNION {{ VALUES ?tp {{ wdt:P1476 wdt:P1705 wdt:P1448 wdt:P2125 }} ?item ?tp ?x }}
      UNION {{ VALUES ?sp {{ p:P1476 p:P1705 p:P1448 }} VALUES ?qp {{ pq:P2125 pq:P2440 }} ?item ?sp ?ts . ?ts ?qp ?x }}
      BIND(STR(?x) AS ?s)
      FILTER(REGEX(?s, "{LATIN}"))
    }} GROUP BY ?item
  }} UNION {{
    SELECT ?item (GROUP_CONCAT(DISTINCT STRAFTER(STR(?place), "entity/"); separator=" ") AS ?p) WHERE {{
      {games}
      ?item p:P577 ?rs .
      ?rs pq:P291 ?place ; wikibase:rank ?rank .
      FILTER(?rank IN (wikibase:NormalRank, wikibase:PreferredRank))
      OPTIONAL {{ ?rs pq:P400 ?on }}
      FILTER(!BOUND(?on) || ?on IN ({", ".join(values.split())}))
    }} GROUP BY ?item
  }}
}}
GROUP BY ?item
"""


# A name written in Latin letters (with accents, dashes, quotes and the multiplication sign of
# "3×3 Eyes"), as the query service's regular expressions read it.
LATIN = "^[ -~\\u00a0-\\u024f\\u1e00-\\u1eff\\u2010-\\u2027\\u00d7]+$"
LATIN_RE = re.compile("^[ -~\u00a0-\u024f\u1e00-\u1eff\u2010-\u2027\u00d7]+$")


def article_title(url: str | None) -> str | None:
    if not url:
        return None
    prefix = "https://en.wikipedia.org/wiki/"
    if not url.startswith(prefix):
        return None
    return urllib.parse.unquote(url[len(prefix):]).replace("_", " ")


DAY, MONTH = 11, 10  # Wikidata's time precisions


def release_day(dates: str | None, year: int | None) -> str:
    """The game's first release day as ``YYYY-MM-DD``, from the query's
    ?dates ("1990-05-22/11 1990-03-01/10 ..."), or '' when Wikidata doesn't
    know it to the day.

    - Only a date with day precision is a day: Wikidata stores a date known
      only to the year or month as 1 January or the 1st.
    - Some imports write a year-only date as 1 January or 31 December, and a
      month-only date as the month's last day, with day precision (MS-DOS
      has Loom on 1990-01-01, Rick Dangerous on 1989-12-31). 1 January is
      taken as a year, and a month's last day as that month. A real release
      on one of those days is lost (Doom II, 1994-09-30): better than
      celebrating Loom on New Year's Day.
    - The earliest day left must fall in the game's first release year
      (`year`): a later one is a port or a later region (Space Invaders,
      1978, has 17 April 1985).
    - A date known only to the month, earlier than that day's month, means
      the day is not the first release either.
    """
    if year is None:
        return ""
    days: list[datetime.date] = []
    months: list[tuple[int, int]] = []
    for token in (dates or "").split():
        value, _, precision = token.partition("/")
        try:
            date = datetime.date.fromisoformat(value)
            precision = int(precision)
        except ValueError:
            continue
        if precision == MONTH:
            months.append((date.year, date.month))
        elif precision >= DAY:
            if date.day == calendar.monthrange(date.year, date.month)[1]:
                months.append((date.year, date.month))
            elif (date.month, date.day) != (1, 1):
                days.append(date)
    if not days:
        return ""
    first = min(days)
    if first.year != year or any(m < (first.year, first.month) for m in months):
        return ""
    return first.isoformat()


def catalog(client, platforms: list[str]) -> list[dict]:
    """Every video game Wikidata files under any of `platforms`."""
    if not platforms:
        return []

    def ask(query: str) -> list[dict]:
        # A 500 from the query service is usually a timeout: asking again at
        # once only adds load, so only 429 and 503 are retried.
        doc = client.json(SPARQL, {"format": "json", "query": query}, retry=frozenset({429, 503}))
        return doc.get("results", {}).get("bindings", [])

    def item(b: dict) -> str:
        return b["item"]["value"].rsplit("/", 1)[-1]

    bindings = ask(catalog_query(platforms))
    if not bindings:
        return []
    more = ask(names_query(platforms))
    # The games filed under these platforms by a statement wdt:P400 doesn't read, by id.
    listed = {item(b) for b in bindings}
    hidden = sorted({item(b) for b in ask(hidden_query(platforms))} - listed)
    if hidden:
        bindings = bindings + ask(catalog_query(platforms, hidden))
        more = more + ask(names_query(platforms, hidden))
    others: dict[str, list[str]] = {}
    places: dict[str, list[str]] = {}
    for b in more:
        qid = b["item"]["value"].rsplit("/", 1)[-1]
        if b.get("others", {}).get("value"):
            others[qid] = [n for n in b["others"]["value"].split(SEP) if n.strip() and LATIN_RE.match(n)]
        if b.get("places", {}).get("value"):
            places[qid] = [p for p in b["places"]["value"].split() if p.startswith("Q") and p[1:].isdigit()]
    out = []
    for b in bindings:
        qid = b["item"]["value"].rsplit("/", 1)[-1]
        # The item's own label first: the aliases come back in no order ("SMB1").
        label = b.get("label", {}).get("value", "")
        names = list(dict.fromkeys(n for n in [label, *b.get("names", {}).get("value", "").split(SEP)] if n))
        if not names:
            continue
        year = b.get("year", {}).get("value")
        year = int(year) if year and year.lstrip("-").isdigit() else None
        links = b.get("sitelinks", {}).get("value", "")
        kind = b.get("kind", {}).get("value", "").rsplit("/", 1)[-1]
        out.append({
            "qid": qid,
            "names": names,
            "year": year,
            "released": release_day(b.get("dates", {}).get("value"), year),
            "enwiki": article_title(b.get("article", {}).get("value")),
            "links": int(links) if links.isdigit() else 0,
            "kind": NOT_A_RELEASE.get(kind, ""),
            "others": [n for n in dict.fromkeys(others.get(qid, ())) if n not in names],
            "places": sorted(set(places.get(qid, ()))),
        })
    return out


# -- entities -----------------------------------------------------------------

def _batches(ids, n=50):
    ids = list(dict.fromkeys(ids))
    for i in range(0, len(ids), n):
        yield ids[i:i + n]


def _label(ent: dict) -> str | None:
    labels = ent.get("labels") or {}
    for lang in LANGS:
        if lang in labels:
            return labels[lang]["value"]
    return None


def entities(client, ids, props="labels|descriptions|claims|sitelinks") -> dict[str, dict]:
    out: dict[str, dict] = {}
    for batch in _batches([i for i in ids if i]):
        doc = client.json(API, {
            "action": "wbgetentities", "format": "json", "ids": "|".join(batch),
            "props": props, "languages": "|".join(LANGS), "sitefilter": "enwiki",
            "maxlag": "5", "formatversion": "2"})
        for qid, ent in (doc.get("entities") or {}).items():
            if "missing" in ent:
                continue
            out[qid] = ent
    return out


def edited(client, qids) -> dict[str, float]:
    """When each item was last edited, as unix time: ``wbgetentities`` with ``props=info``, 50 items a
    call, for a build that reads again only the items that moved (pressbuild.py). An item missing,
    deleted or redirected elsewhere is left out: its caller reads it again."""
    out: dict[str, float] = {}
    for batch in _batches([i for i in qids if i]):
        doc = client.json(API, {
            "action": "wbgetentities", "format": "json", "ids": "|".join(batch), "props": "info",
            "maxlag": "5", "formatversion": "2"})
        for qid, ent in (doc.get("entities") or {}).items():
            if "missing" in ent or ent.get("id", qid) != qid or qid not in batch:
                continue
            try:
                out[qid] = datetime.datetime.strptime(str(ent.get("modified")), "%Y-%m-%dT%H:%M:%SZ").replace(
                    tzinfo=datetime.timezone.utc).timestamp()
            except ValueError:
                continue
    return out


def _time(value: dict) -> str | None:
    t = (value or {}).get("time")
    if not t:
        return None
    precision = value.get("precision", 11)
    sign = "-" if t.startswith("-") else ""
    y, m, d = t.lstrip("+-").split("T")[0].split("-")
    if precision >= 11:
        return f"{sign}{y}-{m}-{d}"
    if precision == 10:
        return f"{sign}{y}-{m}"
    return f"{sign}{int(y)}"


def facts_of(ent: dict) -> tuple[dict, set[str], dict]:
    """(facts, referenced ids, identifiers) from one entity's claims. An identifier is its
    preferred value, else its first, never a deprecated one."""
    facts: dict[str, list[dict]] = {}
    refs: set[str] = set()
    ids: dict[str, str] = {}
    claims = ent.get("claims") or {}
    for prop, statements in claims.items():
        if prop in IDENTIFIERS:
            for st in sorted(statements, key=lambda st: st.get("rank") != "preferred"):
                v = st.get("mainsnak", {}).get("datavalue", {}).get("value")
                if isinstance(v, str) and prop not in ids and st.get("rank") != "deprecated":
                    ids[prop] = v
            continue
        if prop not in FACTS:
            continue
        for st in statements:
            if st.get("rank") == "deprecated":
                continue
            snak = st.get("mainsnak", {})
            dv = snak.get("datavalue", {})
            entry: dict = {}
            if dv.get("type") == "wikibase-entityid":
                entry["id"] = dv["value"]["id"]
                refs.add(entry["id"])
            elif dv.get("type") == "time":
                entry["date"] = _time(dv["value"])
                places = (st.get("qualifiers") or {}).get(PLACE_OF_PUBLICATION) or []
                for q in places:
                    pv = q.get("datavalue", {}).get("value", {})
                    if isinstance(pv, dict) and pv.get("id"):
                        entry.setdefault("places", []).append(pv["id"])
                        refs.add(pv["id"])
                for q in (st.get("qualifiers") or {}).get("P400") or []:
                    pv = q.get("datavalue", {}).get("value", {})
                    if isinstance(pv, dict) and pv.get("id"):
                        entry["platform"] = pv["id"]
                        refs.add(pv["id"])
            elif dv.get("type") == "string":
                entry["text"] = dv["value"]
            else:
                continue
            if st.get("rank") == "preferred":
                entry["preferred"] = True
            facts.setdefault(prop, []).append(entry)
    return facts, refs, ids


def identifiers_on(ent: dict) -> dict[str, dict[str, str]]:
    """The identifiers given per platform (a P400 qualifier): {prop: {platform: id}}. GameFAQs
    has a page per platform, and the page of a game on one system should lead to that one."""
    out: dict[str, dict[str, str]] = {}
    for prop, statements in (ent.get("claims") or {}).items():
        if prop not in IDENTIFIERS:
            continue
        for st in statements:
            v = st.get("mainsnak", {}).get("datavalue", {}).get("value")
            if not isinstance(v, str) or st.get("rank") == "deprecated":
                continue
            for q in (st.get("qualifiers") or {}).get("P400") or []:
                pv = q.get("datavalue", {}).get("value", {})
                if isinstance(pv, dict) and pv.get("id"):
                    out.setdefault(prop, {}).setdefault(pv["id"], v)
    return out


def describe(client, qids: list[str], known: set[str] | frozenset = frozenset()
             ) -> tuple[dict[str, dict], dict[str, dict]]:
    """Facts for each game, and names for everything they point at.

    Returns (items, labels): items[qid] = {label, description, enwiki, facts,
    identifiers, identifiers_on}; labels[qid] = {label, enwiki}. Names already in `known`
    are not asked for again.
    """
    items: dict[str, dict] = {}
    refs: set[str] = set()
    for qid, ent in entities(client, qids).items():
        facts, r, ids = facts_of(ent)
        refs |= r
        site = (ent.get("sitelinks") or {}).get("enwiki") or {}
        desc = (ent.get("descriptions") or {})
        items[qid] = {
            "label": _label(ent),
            "description": next((desc[l]["value"] for l in LANGS if l in desc), None),
            "enwiki": site.get("title"),
            "facts": facts,
            "identifiers": ids,
            "identifiers_on": identifiers_on(ent),
        }
    labels: dict[str, dict] = {}
    for qid, ent in entities(client, sorted(refs - set(known)), props="labels|sitelinks").items():
        site = (ent.get("sitelinks") or {}).get("enwiki") or {}
        labels[qid] = {"label": _label(ent), "enwiki": site.get("title")}
    return items, labels


def search(client, text: str, limit: int = 10) -> list[dict]:
    """Free-text search for the picker: items whose names match `text`."""
    doc = client.json(API, {
        "action": "wbsearchentities", "format": "json", "search": text[:200],
        "language": "en", "uselang": "en", "type": "item", "limit": str(limit)})
    # No maxlag: a person is waiting for this one (Manual:Maxlag).
    return [{"qid": r["id"], "label": r.get("label") or r.get("display", {}).get("label", {}).get("value"),
             "description": r.get("description")} for r in doc.get("search", [])]
