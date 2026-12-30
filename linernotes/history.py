"""The history sync: library games -> Wikidata items -> Wikipedia articles.

Steps, each skipping work already done:

1. catalogue: one Wikidata query per system, read once;
2. match: local, no network; pinned choices are kept;
   then the games first released on this day and the next two, owned or not
   (``on_this_day``): their credits and articles, so Discover always has one
   ready;
3. facts: Wikidata statements for matched items, 50 per request, read once;
4. articles: each article fetched once.

Steps 1 to 3 are cheap (a few hundred requests for a large library) and run
for every system before any article is read. Articles cost one request each,
so they come in order of fame: the best-known games of every system first.

The sync only ever reads what has never been read: a new library's first
read, then the games added since. Nothing read is read again on its own
schedule. It is read again only when someone asks (``refresh``): one game,
a system, the library, or everything, and then only what changed: credits
are read again, 50 games per request, and an article is downloaded again
only when its revision moved (checked 50 per request). Opening a game's page
is the one exception: a game whose credits are 90 days old, or whose article
was last checked 30 days ago, is read again then (``refresh_item``).

A refresh remembers when it began (`since`), and everything read since
counts as done: one that stopped part way (stopped, a pause Wikimedia asked
for, the day's requests spent) carries on from there when asked again.

A page or catalogue that fails is not asked for again for a day, then a
week, then a month. When Wikimedia asks for a long pause or keeps failing,
the client raises ``Unavailable`` and the sync stops. When the day's share
of background requests is used up (``Spent``), the sync waits for the next
day and goes on.

Every request goes through one ``Polite`` client, so the whole sync is a
single, paced stream of requests however many games there are.

Systems picked to explore (follow.py) are read too, after the library:
their catalogues with the library's, then, once the library's own credits
and articles are read, every catalogue game of theirs, best known first
(``explore_order``): credits 50 at a time, then one article each. A server
with no library reads only these.
"""

from __future__ import annotations

import calendar
import datetime
import json
import threading
import time

from . import adult, corrections, follow, match, names, systems
from .wiki import wikidata, wikipedia
from .wiki.client import Spent, Stopped, Unavailable, WikiError  # noqa: F401 (WikiError for callers)
from .wiki.client import _day

FACTS_DAYS = 90  # a page opened reads its credits again after this long
ARTICLE_CHECK_DAYS = 30  # and checks its article for edits after this long
DAY = 86400
RETRY_DAYS = (1, 7, 30)  # after the first, second and later failures
HEADLINERS_PER_100 = 15  # the best-known part of each system, read before the rest
NEW_DAYS = 7  # games added this recently are read early too
OPENED_DAYS = 30  # and games whose page was opened this recently
TODAY_GAMES = 40  # games read ahead for each release day, best known first, owned or not
TODAY_AHEAD = 2  # days after today read ahead too, so a day's games are ready before it comes


def _check(stop: threading.Event | None):
    if stop is not None and stop.is_set():
        raise Stopped()


def failed_recently(store, kind: str, key: str, now: float | None = None) -> bool:
    row = store.one("SELECT retry_at FROM wiki_failures WHERE kind=? AND key=?", (kind, key))
    return bool(row) and row["retry_at"] > (now or time.time())


def record_failure(store, kind: str, key: str, error: Exception) -> None:
    row = store.one("SELECT tries FROM wiki_failures WHERE kind=? AND key=?", (kind, key))
    tries = (row["tries"] if row else 0) + 1
    days = RETRY_DAYS[min(tries, len(RETRY_DAYS)) - 1]
    store.run("INSERT OR REPLACE INTO wiki_failures(kind, key, tries, retry_at, error) VALUES(?,?,?,?,?)",
              (kind, key, tries, time.time() + days * DAY, str(error)[:300]))


def clear_failure(store, kind: str, key: str) -> None:
    store.run("DELETE FROM wiki_failures WHERE kind=? AND key=?", (kind, key))


def library_systems(store) -> list[str]:
    return [r["system"] for r in store.all("SELECT DISTINCT system FROM games ORDER BY system")]


def followed_systems(store) -> list[str]:
    """The systems the sync reads: the library's, then those picked to explore (follow.py)."""
    return list(dict.fromkeys(library_systems(store) + follow.picked(store)))


def first_systems(store) -> list[str]:
    """The systems the setting ``first_systems`` asks to have read first."""
    chosen = store.setting("first_systems", [])
    if not isinstance(chosen, list):
        return []
    return list(dict.fromkeys(s for s in chosen if isinstance(s, str)))


def system_order(store, system_ids: list[str]) -> list[str]:
    """The chosen systems first, in the order chosen; then the rest, most
    games first, since that is where most of the library's history is."""
    counts = {r["system"]: r["n"] for r in
              store.all("SELECT system, COUNT(*) AS n FROM games GROUP BY system")}
    first = [s for s in first_systems(store) if s in system_ids]
    rest = sorted((s for s in set(system_ids) if s not in first),
                  key=lambda s: (-counts.get(s, 0), s))
    return first + rest


# -- 1. catalogue -------------------------------------------------------------

def settle_catalogues(store) -> None:
    """Read every system's catalogue again, once, when it was read by an older
    ``wikidata.CATALOG_READING``. Marked to read again (reread), each keeps its age, so box art
    isn't listed again, and the next sync reads them one system at a time at the query
    service's pace (``refresh_catalog``)."""
    if int(store.setting("catalog_reading", 1) or 1) < wikidata.CATALOG_READING:
        store.run("UPDATE catalog_state SET reread = 1")
        store.set_setting("catalog_reading", wikidata.CATALOG_READING)


def settle_articles(store) -> None:
    """Take out of the articles read before 2027 what isn't their prose (``wikipedia.mend``), once: an
    article is read again only when it is edited."""
    if store.setting("articles_mended"):
        return
    titles = [r["title"] for r in store.all("SELECT title FROM articles")]
    for i in range(0, len(titles), 200):  # not every article's text in memory at once
        rows = []
        for a in store.all(f"SELECT title, lead, sections FROM articles WHERE title IN "
                           f"({','.join('?' * len(titles[i:i + 200]))})", titles[i:i + 200]):
            lead, was = wikipedia.mend(a["lead"] or ""), json.loads(a["sections"] or "[]")
            sections = [{**s, "html": wikipedia.mend(s["html"])} for s in was]
            if lead != (a["lead"] or "") or sections != was:
                words = wikipedia.word_count(lead) + sum(wikipedia.word_count(s["html"]) for s in sections)
                rows.append((lead, json.dumps(sections, ensure_ascii=False), words, a["title"]))
        store.many("UPDATE articles SET lead=?, sections=?, words=? WHERE title=?", rows)
    store.set_setting("articles_mended", True)


def catalog_due(state: dict | None, since: float | None = None) -> bool:
    """Whether a system's catalogue wants reading: never read (or marked for a new column), or,
    for a refresh that began at `since`, last read before it."""
    if not state or not state["fetched_at"] or state["reread"]:
        return True
    return since is not None and state["fetched_at"] < since


def _save_catalog(store, system_id: str, items: list[dict], fetched_at: float) -> None:
    """Replace `system_id`'s catalogue rows inside a single write transaction, keeping dump flags
    and re-applying corrections."""
    with store._write_lock, store.connect() as db:
        # What the dumps say of each game stays until they are joined again (dumps.link); a game
        # new to the catalogue is NULL, as before, until then.
        dumped = dict(db.execute("SELECT qid, dumped FROM catalog WHERE system=? AND dumped IS NOT NULL",
                                 (system_id,)).fetchall())
        db.execute("DELETE FROM catalog WHERE system=?", (system_id,))
        db.executemany(
            "INSERT OR REPLACE INTO catalog(system, qid, label, aliases, year, enwiki, links, kind, released, "
            "others, places, dumped) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            [(system_id, it["qid"], it["names"][0], json.dumps(it["names"], ensure_ascii=False),
              it["year"], it["enwiki"], it.get("links", 0), it.get("kind", ""), it.get("released", ""),
              json.dumps(it.get("others", []), ensure_ascii=False), " ".join(it.get("places", [])),
              dumped.get(it["qid"]))
             for it in items])
        db.execute("INSERT OR REPLACE INTO catalog_state(system, fetched_at, count, reread) VALUES(?,?,?,0)",
                   (system_id, fetched_at, len(items)))
        # A catalogue read for a new column keeps its age: its names are joined again all the same.
        db.execute("UPDATE known_state SET linked_at = 0 WHERE system=?", (system_id,))
        db.execute("UPDATE dump_state SET linked_at = 0 WHERE system=?", (system_id,))
        # The rows came as Wikidata gives them: corrections go back over them before anyone sees them.
        corrections.apply(db, system_id)


def refresh_catalog(store, client, system_id: str, since: float | None = None) -> int | None:
    """Read the system's catalogue if it is due (``catalog_due``). A refresh (`since`) tries one
    that failed lately too: someone asked for it."""
    sysdef = systems.get(system_id)
    if not sysdef or not sysdef.platforms:
        return None
    state = store.one("SELECT * FROM catalog_state WHERE system=?", (system_id,))
    if not catalog_due(state, since):
        return state["count"]
    # Read only for a new column (reread): it keeps the catalogue's age, so what keys on it (box
    # art) isn't redone.
    only_reread = bool(state) and bool(state["fetched_at"]) and not (since is not None and state["fetched_at"] < since)
    if since is None and failed_recently(store, "catalog", system_id):
        return state["count"] if state else None
    try:
        items = wikidata.catalog(client, list(sysdef.platforms))
        if not items and state and state["count"]:
            raise WikiError("the query service listed no games")
    except (Unavailable, Stopped):
        raise
    except Exception as e:
        record_failure(store, "catalog", system_id, e)
        raise
    clear_failure(store, "catalog", system_id)
    fetched_at = state["fetched_at"] if only_reread else time.time()
    _save_catalog(store, system_id, items, fetched_at)
    return len(items)


def load_catalog(store, system_id: str) -> list[dict]:
    rows = store.all("SELECT qid, aliases, year, enwiki FROM catalog WHERE system=?", (system_id,))
    return [{"qid": r["qid"], "names": json.loads(r["aliases"]), "year": r["year"],
             "enwiki": r["enwiki"]} for r in rows]


def catalog_on_day(store, month: int, day: int, limit: int | None = None,
                   year: int | None = None) -> list[dict]:
    """The catalogue's games first released on `month`/`day` of any year,
    best known first: owned or not, across every system read so far.

    A game counts when Wikidata knows its first release to the day
    (``catalog.released``; see ``wikidata.release_day``): a date known only
    to the year or month never counts, and neither does a later port's.
    Homebrew, hacks, bootlegs, games that never came out and accessories
    (any ``catalog.kind``) are left out.

    The date is the game's, not a system's: it is the first release on any
    platform. Arcade Sonic the Hedgehog has the Mega Drive's date, so don't
    say it came out on the systems listed.

    One row per game, however many systems list it: ``{qid, label,
    released, year, enwiki, links, systems}``, where ``systems`` holds every
    system whose catalogue has it, sorted. Ranked by fame (``links``, how
    many Wikipedias write about it), then the oldest first, then by name.
    `limit` caps the rows; None returns them all. Reads the database only.

    29 February: asked for directly, it lists the games released on it.
    With `year` given and not a leap year, 28 February lists them too, so
    they still have a day that year. A day no year has (31 April) raises
    ValueError.
    """
    datetime.date(2000, month, day)  # 2000 has a 29 February
    days = [f"-{month:02d}-{day:02d}"]
    if (month, day) == (2, 28) and year is not None and not calendar.isleap(year):
        days.append("-02-29")
    rows = store.all(f"""
        SELECT qid, MIN(label) AS label, MIN(released) AS released, MIN(year) AS year,
               MAX(enwiki) AS enwiki, MAX(links) AS links,
               GROUP_CONCAT(system, ' ') AS systems
        FROM catalog c
        WHERE substr(c.released, 5) IN ({",".join("?" * len(days))}) AND COALESCE(c.kind, '') = ''
          AND c.dumped IS NOT 0{adult.catalog_sql(store, "c")}
        GROUP BY c.qid
        ORDER BY links DESC, released, label, c.qid
        LIMIT ?""", (*days, -1 if limit is None else max(0, limit)))
    for r in rows:
        r["systems"] = sorted(r["systems"].split(" "))
    return rows


def today_window(now: float | None = None) -> list[datetime.date]:
    """Today and the TODAY_AHEAD days after it. Today is the server's local date, as the Wikimedia
    gate counts its daily ceiling, so both turn over at the same midnight."""
    first = datetime.date.fromisoformat(_day(time.time() if now is None else now))
    return [first + datetime.timedelta(days=n) for n in range(TODAY_AHEAD + 1)]


def on_this_day(store, now: float | None = None, per_day: int = TODAY_GAMES) -> list[dict]:
    """The games to have ready for "on this day": for today and each day of ``today_window``, the
    `per_day` best known games first released on it (``catalog_on_day``, across every system),
    today's first. Each row as ``catalog_on_day``'s, with ``day``, the date it is for. A game counts
    once. Reads the database only.

    Only games Discover would show count (``shown``), so the places go to games the spotlight can
    use."""
    out, seen = [], set()
    for d in today_window(now):
        rows, _owned = shown(store, [r for r in catalog_on_day(store, d.month, d.day, year=d.year)
                                     if r["qid"] not in seen])
        for r in rows[:per_day]:
            seen.add(r["qid"])
            out.append({**r, "day": d.isoformat()})
    return out


def shown(store, rows: list[dict]) -> tuple[list[dict], set[str]]:
    """Of catalogue rows (``catalog_on_day``'s: ``qid`` and ``systems``), those Discover would show,
    in their order, and the qids of those the library has.

    A game in the library always counts. One you don't have counts only when not passed on
    (``not_interested``), and only on the systems suggestions are switched on for
    (``quiet_systems``), less those in no language you read (names.unreadable_sql) unless
    ``other_languages`` is on. A kept row's ``systems`` keep only those (the rows are changed in place). Reads the
    database only."""
    if not rows:
        return [], set()
    quiet = {s for s in (store.setting("quiet_systems", []) or []) if isinstance(s, str)}
    others_ok = bool(store.setting("other_languages", store.setting("show_japan", False)))
    owned: set[str] = set()
    passed: set[str] = set()
    japan: set[tuple[str, str]] = set()
    qids = [r["qid"] for r in rows]
    for i in range(0, len(qids), 500):
        batch = qids[i:i + 500]
        q = ",".join("?" * len(batch))
        owned |= {r["qid"] for r in store.all(
            f"""SELECT DISTINCT m.qid FROM matches m JOIN games g ON g.key = m.key
                WHERE g.hidden = 0 AND m.qid IN ({q})""", batch)}
        passed |= {r["qid"] for r in store.all(f"SELECT qid FROM not_interested WHERE qid IN ({q})", batch)}
    if not others_ok:  # by (system, qid), the table's key, so a big catalogue isn't read through
        pairs = [(s, r["qid"]) for r in rows for s in r["systems"]]
        for i in range(0, len(pairs), 400):
            batch = pairs[i:i + 400]
            cond, more = names.unreadable_sql(store, "p.system", "p.qid", "b.japan")
            japan |= {(r["system"], r["qid"]) for r in store.all(
                f"""WITH p(system, qid) AS (VALUES {",".join("(?,?)" for _ in batch)})
                    SELECT p.system, p.qid FROM p
                    LEFT JOIN boxart b ON b.system = p.system AND b.qid = p.qid WHERE {cond}""",
                [v for pair in batch for v in pair] + more)}
    out = []
    for r in rows:
        if r["qid"] not in owned:
            if r["qid"] in passed:
                continue
            r["systems"] = [s for s in r["systems"] if s not in quiet and (s, r["qid"]) not in japan]
            if not r["systems"]:
                continue
        out.append(r)
    return out, owned


def _tried_in_window(store, titles: list[str], now: float) -> set[str]:
    """Titles whose article failed within the window's length: the day before already asked for it
    as one of its next days' games, so the window asks once, whatever ``RETRY_DAYS`` would allow."""
    if not titles:
        return set()
    since = now - (TODAY_AHEAD + 1) * DAY
    out = set()
    for r in store.all(f"""SELECT key, tries, retry_at FROM wiki_failures WHERE kind = 'article'
                           AND key IN ({",".join("?" * len(titles))})""", titles):
        tried = r["retry_at"] - RETRY_DAYS[min(max(r["tries"], 1), len(RETRY_DAYS)) - 1] * DAY
        if tried > since:
            out.add(r["key"])
    return out


def _on_this_day_todo(store, now: float | None = None) -> tuple[list[str], list[str]]:
    """The set's items never read, and the titles of its articles known so far, in the set's
    order, less those that failed within the window. Reads the database only."""
    games = on_this_day(store, now)
    if not games:
        return [], []
    qids = [g["qid"] for g in games]
    q = ",".join("?" * len(qids))
    items = {r["qid"]: r for r in store.all(f"SELECT qid, enwiki FROM items WHERE qid IN ({q})", qids)}
    due = [g["qid"] for g in games if g["qid"] not in items]
    titles = list(dict.fromkeys(title for title in ((items[g["qid"]]["enwiki"] if g["qid"] in items
                                                     else g["enwiki"]) for g in games) if title))
    tried = _tried_in_window(store, titles, time.time())
    return due, [title for title in titles if title not in tried]


def on_this_day_due(store, now: float | None = None) -> bool:
    """Whether the set has anything to read: credits never read, or an article never read (and
    not failed lately). Reads the database only."""
    due, titles = _on_this_day_todo(store, now)
    if due:
        return True
    if not titles:
        return False
    have = {r["title"] for r in store.all(
        f"SELECT title FROM articles WHERE title IN ({','.join('?' * len(titles))})", titles)}
    t = time.time()
    return any(title not in have and not failed_recently(store, "article", title, t)
               for title in titles)


def read_on_this_day(store, client, now: float | None = None, stop=None, progress=None) -> dict:
    """Read the credits (50 at a time) and then the articles of the games ``on_this_day`` picks.
    What was read is not asked for again, so a set already read costs no request.

    A game you don't have is read like an opened page: its credits and article are kept, and
    ranking.py doesn't count them, so this moves no rank."""
    due, _ = _on_this_day_todo(store, now)
    say = (lambda m: progress(f"On this day: {m}")) if progress else None
    facts = refresh_facts(store, client, due, stop=stop, progress=say) if due else 0
    _, titles = _on_this_day_todo(store, now)  # with the titles the credits just brought
    articles = refresh_articles(store, client, titles, stop=stop, progress=say) if titles else {}
    return {"facts": facts, "articles": articles}


# -- 2. match -----------------------------------------------------------------

def match_system(store, system_id: str, only_new: bool = False) -> dict:
    """Match the system's library games to its Wikidata catalogue, a pinned game never. A cartridge
    whose hashes are a verified dump's takes the Wikidata game the dump's joined (dumps.chosen;
    method "dump"); every other game, the item its names find (match.Index; "title", or "none").
    A file TOSEC's lists name (tosec.py) goes by that name, not its own; a piece of a game whose disk
    is here (pieces.py) is that game or none.
    `only_new` matches only the games never matched, and those whose dump says otherwise than their
    match (dumps.settled): a cartridge hashed or a dump joined since. Returns the counts."""
    from . import dumps, pieces, tosec
    games = store.all("SELECT key, name, path, year FROM games WHERE system=?", (system_id,))
    listed = tosec.of_system(store, system_id)
    now_ = {r["key"]: r for r in store.all(
        "SELECT m.key, m.qid, m.method FROM matches m JOIN games g ON g.key=m.key WHERE g.system=?",
        (system_id,))}
    known = dumps.identify(store, system_id)
    homes = pieces.homes(store, system_id)
    todo = []
    for g in games:
        m = now_.get(g["key"])
        if m and m["method"] == "pinned":
            continue
        if only_new and m and dumps.settled(known.get(g["key"]), m["qid"], m["method"]):
            continue
        todo.append(g)
    cat = load_catalog(store, system_id) if todo else []
    if not cat:
        return {"matched": 0, "unmatched": 0, "dumps": 0}
    index = match.Index(cat)
    rows = []
    matched = unmatched = by_dump = 0
    now = time.time()
    for g in todo:
        n = listed.get(g["key"])
        best, cands = tosec.match(index, g, n) if n else index.match(g)
        if best and g["key"] in homes and best["qid"] != homes[g["key"]]:
            best = None  # a piece of another game, which its name says nothing of
        qid = dumps.chosen(known.get(g["key"]), best["qid"] if best else None)
        if qid:
            matched += 1
            by_dump += 1
            rows.append((g["key"], qid, "dump", 1.0, json.dumps(cands[:5], ensure_ascii=False), now))
            continue
        if best:
            matched += 1
        else:
            unmatched += 1
        rows.append((g["key"], best["qid"] if best else None, "title" if best else "none",
                     best["score"] if best else (cands[0]["score"] if cands else 0),
                     json.dumps(cands[:5], ensure_ascii=False), now))
    store.many("""INSERT INTO matches(key, qid, method, score, candidates, matched_at)
                  VALUES(?,?,?,?,?,?)
                  ON CONFLICT(key) DO UPDATE SET qid=excluded.qid, method=excluded.method,
                      score=excluded.score, candidates=excluded.candidates,
                      matched_at=excluded.matched_at
                  WHERE matches.method != 'pinned' AND (matches.qid IS NOT excluded.qid
                      OR matches.method != excluded.method OR matches.score IS NOT excluded.score
                      OR matches.candidates IS NOT excluded.candidates)""", rows)
    return {"matched": matched, "unmatched": unmatched, "dumps": by_dump}


def pin(store, key: str, qid: str | None) -> None:
    if qid is not None and not (qid.startswith("Q") and qid[1:].isdigit()):
        raise ValueError("not a Wikidata item id")
    store.run("""INSERT INTO matches(key, qid, method, score, candidates, matched_at)
                 VALUES(?,?,'pinned',1,'[]',?)
                 ON CONFLICT(key) DO UPDATE SET qid=excluded.qid, method='pinned',
                     score=1, matched_at=excluded.matched_at""", (key, qid, time.time()))


def unpin(store, key: str) -> None:
    store.run("DELETE FROM matches WHERE key=? AND method='pinned'", (key,))


# -- 3. facts -----------------------------------------------------------------

def refresh_facts(store, client, qids: list[str] | None = None, stop=None, progress=None,
                  since: float | None = None) -> int:
    """Read Wikidata's statements for `qids`, 50 per request. With none given, every matched
    item never read. With `since` (a refresh), only those of `qids` last read before it."""
    now = time.time()
    if qids is None:
        rows = store.all("""SELECT DISTINCT m.qid FROM matches m
                            LEFT JOIN items i ON i.qid = m.qid
                            WHERE m.qid IS NOT NULL AND i.qid IS NULL""")
        qids = [r["qid"] for r in rows]
    if since is not None and qids:
        read = {r["qid"] for r in store.all("SELECT qid FROM items WHERE fetched_at >= ?", (since,))}
        qids = [q for q in qids if q not in read]
    done = 0
    for i in range(0, len(qids), 50):
        _check(stop)
        batch = qids[i:i + 50]
        if progress:
            progress(f"Credits and dates: {i + len(batch)} of {len(qids)}")
        known = {r["qid"] for r in store.all("SELECT qid FROM labels WHERE fetched_at > ?",
                                             (now - FACTS_DAYS * DAY,))}
        try:
            items, labels = wikidata.describe(client, batch, known)
        except WikiError as e:  # one bad batch must not keep every article away
            store.log("history", f"Credits for {len(batch)} games failed: {e}")
            continue
        store.many("""INSERT OR REPLACE INTO items(qid, label, description, enwiki, facts, fetched_at)
                      VALUES(?,?,?,?,?,?)""",
                   [(q, it["label"], it["description"], it["enwiki"],
                     json.dumps({"facts": it["facts"], "identifiers": it["identifiers"],
                                 "identifiers_on": it.get("identifiers_on") or {},
                                 "identifiers_read": wikidata.IDENTIFIERS_READ},
                                ensure_ascii=False), now) for q, it in items.items()])
        store.many("INSERT OR REPLACE INTO labels(qid, label, enwiki, fetched_at) VALUES(?,?,?,?)",
                   [(q, l["label"], l["enwiki"], now) for q, l in labels.items()])
        # Items that no longer exist: remember the attempt so they are not retried daily.
        for q in batch:
            if q not in items:
                store.run("""INSERT OR REPLACE INTO items(qid, label, description, enwiki, facts, fetched_at)
                             VALUES(?,NULL,NULL,NULL,'{}',?)""", (q, now))
        done += len(batch)
    return done


# -- 4. articles --------------------------------------------------------------

def reading_order(store, now: float | None = None, articles: bool = True) -> list[dict]:
    """Every article the library wants, in the order to read them.

    Fame is how many Wikipedias write about a game (``catalog.links``),
    ranked within its own system: a global ranking would leave the ZX
    Spectrum, with few famous games but thousands of files, for last.
    Headliners come first: the best-known 15% of each system, games on a
    handheld, games added since the system was first read and games whose
    page was opened in the last 30 days (``opened``). Then everything else. Systems in ``first_systems`` go before all others.

    Within each band the systems keep pace by share of their own list, not
    by turns: when a handheld holds a whole small system, its obscure games
    still wait behind a big system's famous ones.

    A game counts once per Wikidata item and system, so a hundred arcade
    sets of one game weigh as one game. Each row is ``{title, qid, system,
    band, share}``; a title can appear for more than one system.

    With ``articles=False`` it ranks every matched game, with an article or
    not (title None), for work that isn't reading Wikipedia: pictures.
    """
    now = time.time() if now is None else now
    rows = store.all("""
        WITH owned AS (
            SELECT g.system, m.qid, MAX(g.added_at) AS added,
                   MAX(EXISTS(SELECT 1 FROM device_files d WHERE d.game_key = g.key)) AS on_device,
                   MAX(EXISTS(SELECT 1 FROM opened p WHERE p.key = g.key AND p.at > ?)) AS opened
            FROM matches m JOIN games g ON g.key = m.key
            WHERE m.qid IS NOT NULL
            GROUP BY g.system, m.qid),
        first_read AS (SELECT system, MIN(added_at) AS at FROM games GROUP BY system)
        SELECT o.system, o.qid, i.enwiki AS title, o.added, o.on_device, o.opened, f.at AS first_read,
               COALESCE(c.links, -1) AS links,
               ROW_NUMBER() OVER (PARTITION BY o.system
                                  ORDER BY COALESCE(c.links, -1) DESC, i.enwiki, o.qid) AS rn,
               COUNT(*) OVER (PARTITION BY o.system) AS n
        FROM owned o LEFT JOIN items i ON i.qid = o.qid
        JOIN first_read f ON f.system = o.system
        LEFT JOIN catalog c ON c.system = o.system AND c.qid = o.qid
        WHERE i.enwiki IS NOT NULL OR ? = 0""", (now - OPENED_DAYS * DAY, int(articles)))
    chosen = set(first_systems(store))
    place = {s: n for n, s in enumerate(system_order(store, list({r["system"] for r in rows})))}
    out = []
    for r in rows:
        famous = r["links"] > 0 and r["rn"] <= max(1, (r["n"] * HEADLINERS_PER_100 + 99) // 100)
        # The first read dates games by their files, so a library copied in
        # this week would be all "new". Only games that came later count.
        new = r["added"] > now - NEW_DAYS * DAY and r["added"] > r["first_read"] + DAY
        # Fame needs links > 0: before the sitelinks are read every game has
        # 0 and all would tie for the top.
        band = (0 if famous or r["on_device"] or new or r["opened"] else 1) \
            + (0 if r["system"] in chosen else 2)
        out.append({"title": r["title"], "qid": r["qid"], "system": r["system"], "band": band,
                    "share": (r["rn"] - 1) / r["n"], "rn": r["rn"]})
    out.sort(key=lambda r: (r["band"], r["share"], place[r["system"]], r["rn"]))
    return out


def wanted_titles(store, now: float | None = None) -> list[str]:
    """The titles of ``reading_order``, each at its earliest place."""
    return list(dict.fromkeys(r["title"] for r in reading_order(store, now)))


def save_article(store, requested: str, doc: dict) -> None:
    now = time.time()
    store.run("""INSERT OR REPLACE INTO articles(title, revid, lead, sections, words, fetched_at, checked_at)
                 VALUES(?,?,?,?,?,?,?)""",
              (requested, doc.get("revid"), doc["lead"],
               json.dumps(doc["sections"], ensure_ascii=False), doc["words"], now, now))


def refresh_articles(store, client, titles: list[str] | None = None, stop=None,
                     progress=None, since: float | None = None, check_after: float | None = None) -> dict:
    """Fetch the articles never read among `titles` (default: every one the library wants).

    Articles already here are checked for edits (50 per request) and fetched again only when
    their revision moved, and only when asked: with `since` (a refresh), those last checked
    before it; with `check_after` (a page opened), those last checked that many seconds ago.
    A refresh also tries again an article whose read failed lately: someone asked for it."""
    now = time.time()
    titles = titles if titles is not None else wanted_titles(store)
    have = {r["title"]: r for r in store.all("SELECT title, revid, checked_at FROM articles")}
    new = [t for t in titles if t not in have]
    if since is not None:
        stale = [t for t in titles if t in have and have[t]["checked_at"] < since]
    elif check_after is not None:
        stale = [t for t in titles if t in have and now - have[t]["checked_at"] > check_after]
    else:
        stale = []
    changed: list[str] = []
    for i in range(0, len(stale), 50):
        _check(stop)
        batch = stale[i:i + 50]
        if progress:
            progress(f"Checking articles for edits: {i + len(batch)} of {len(stale)}")
        try:
            revs = wikipedia.revisions(client, batch)
        except WikiError as e:
            store.log("history", f"Checking {len(batch)} articles for edits failed: {e}")
            continue
        for t in batch:
            rev = revs.get(t)
            if rev and rev != have[t]["revid"]:
                changed.append(t)
            else:
                store.run("UPDATE articles SET checked_at=? WHERE title=?", (now, t))
    todo = [t for t in new + changed if since is not None or not failed_recently(store, "article", t, now)]
    fetched = failed = 0
    for n, t in enumerate(todo, 1):
        _check(stop)
        if progress:
            progress(f"Reading Wikipedia: {n} of {len(todo)} ({t})")
        try:
            doc = wikipedia.fetch(client, t)
        except (Unavailable, Stopped):
            raise
        except Exception as e:  # one bad page must not stop the rest
            failed += 1
            record_failure(store, "article", t, e)
            store.log("history", f"Could not fetch '{t}': {e}")
            continue
        save_article(store, t, doc)
        clear_failure(store, "article", t)
        fetched += 1
    return {"new": len(new), "changed": len(changed), "fetched": fetched, "failed": failed}


# -- 5. the systems picked to explore -----------------------------------------------

def explore_order(store, system_ids: list[str] | None = None) -> list[dict]:
    """The catalogue games of the systems picked to explore (follow.picked; of those in
    `system_ids` when given), in the order to read them: the best-known 15% of each system first,
    then the rest, and within each the systems keep pace by share of their own list, as in
    ``reading_order``. Games the library has are left out: the library's reading has them. Only
    real releases (no ``catalog.kind``) that a dump backs on that system (``catalog.dumped`` not 0;
    NULL, a system whose dumps don't decide, counts). Each row is ``{qid, system, title, links, band, share}``,
    ``title`` the catalogue's English article (None for a game without one); a game listed on
    two followed systems comes once, at its earlier place."""
    picked = follow.picked(store)
    if system_ids is not None:
        picked = [s for s in picked if s in system_ids]
    if not picked:
        return []
    marks = ",".join("?" * len(picked))
    rows = store.all(f"""
        SELECT c.system, c.qid, NULLIF(c.enwiki, '') AS title, COALESCE(c.links, 0) AS links,
               ROW_NUMBER() OVER (PARTITION BY c.system ORDER BY COALESCE(c.links, 0) DESC, c.label, c.qid) AS rn,
               COUNT(*) OVER (PARTITION BY c.system) AS n
        FROM catalog c
        WHERE c.system IN ({marks}) AND COALESCE(c.kind, '') = '' AND c.dumped IS NOT 0
          AND c.qid NOT IN (SELECT m.qid FROM matches m JOIN games g ON g.key = m.key
                            WHERE m.qid IS NOT NULL)""", picked)
    place = {s: n for n, s in enumerate(picked)}
    out = []
    for r in rows:
        famous = r["links"] > 0 and r["rn"] <= max(1, (r["n"] * HEADLINERS_PER_100 + 99) // 100)
        out.append({"qid": r["qid"], "system": r["system"], "title": r["title"], "links": r["links"],
                    "band": 0 if famous else 1, "share": (r["rn"] - 1) / r["n"], "rn": r["rn"]})
    out.sort(key=lambda r: (r["band"], r["share"], place[r["system"]], r["rn"]))
    seen: set[str] = set()
    return [r for r in out if not (r["qid"] in seen or seen.add(r["qid"]))]


def explore_todo(store, system_ids: list[str] | None = None) -> tuple[list[str], list[str]]:
    """What the explore reading still has to do, in ``explore_order``: the items whose credits were
    never read, and the articles never read (by the credits' English title once read, else the
    catalogue's). Reads the database only."""
    order = explore_order(store, system_ids)
    if not order:
        return [], []
    items: dict[str, str | None] = {}
    qids = [r["qid"] for r in order]
    for i in range(0, len(qids), 500):
        batch = qids[i:i + 500]
        items.update({r["qid"]: r["enwiki"] for r in store.all(
            f"SELECT qid, enwiki FROM items WHERE qid IN ({','.join('?' * len(batch))})", batch)})
    due = [q for q in qids if q not in items]
    titles = list(dict.fromkeys(t for t in ((items[r["qid"]] if r["qid"] in items else r["title"])
                                            for r in order) if t))
    have = {r["title"] for r in store.all("SELECT title FROM articles")}
    return due, [t for t in titles if t not in have]


def read_explored(store, client, system_ids: list[str] | None = None, stop=None, progress=None) -> dict:
    """Read the games of the systems picked to explore (``explore_order``): their credits, 50 at a
    time, then their articles, one request each, best known first. What was read is never asked for
    again, so a sync that finds nothing new sends no request; an article that failed lately waits
    out its backoff (``refresh_articles``)."""
    due, _ = explore_todo(store, system_ids)
    say = (lambda m: progress(f"Exploring: {m}")) if progress else None
    facts = refresh_facts(store, client, due, stop=stop, progress=say) if due else 0
    _, titles = explore_todo(store, system_ids)  # with the titles the credits just brought
    articles = refresh_articles(store, client, titles, stop=stop, progress=say) if titles else {}
    return {"facts": facts, "articles": articles}


# -- all together -------------------------------------------------------------

def _patient(store, stop, work):
    """Run `work()`. With a `stop` event, a day's requests used up waits for the next day (or
    for `stop`) and runs it again: it skips what is already read."""
    while True:
        try:
            return work()
        except Spent as e:
            if stop is None:
                raise
            store.log("history", str(e))
            if stop.wait(max(1.0, e.until - time.time())):
                raise Stopped()


def sync(store, client, system_ids: list[str] | None = None, stop=None, progress=None,
         force_catalog: bool = False, then=None, first=None) -> dict:
    """Every step for `system_ids` (default: the whole library), reading only what was never
    read. `force_catalog` reads their catalogues again too (once: those read since it began
    are not read again after a wait). After a wait for the next day the sync starts again:
    the new day's games on this day first. `first()` is called once the catalogues are read,
    before those (the service reads Discover's spotlight there, after setup); `then()` each
    time those are read, before the rest (the service fetches their pictures). Both run in
    this thread, so neither reads a game while the sync reads it too."""
    since = time.time() if force_catalog else None
    return _patient(store, stop,
                    lambda: _sync(store, client, system_ids, stop, progress, since, then, first))


def mark(store) -> list:
    """What the matches, the ranks and the adult marks are worked out from, told cheaply: it moves when
    a game, a match or anything read moves, and once a day for whatever else does."""
    ages = {"games": "seen_at", "matches": "matched_at", "items": "fetched_at", "articles": "fetched_at",
            "labels": "fetched_at", "corrections": "at", "stamp_overrides": "at", "igdb": "tried_at"}
    states = {"catalog_state": "fetched_at", "boxart_state": "fetched_at",
              "known_state": "MAX(fetched_at, COALESCE(linked_at, 0))",
              "dump_state": "MAX(fetched_at, COALESCE(linked_at, 0))"}
    asked = [f"(SELECT COUNT(*) || ' ' || COALESCE(MAX({at}), 0) FROM {table})" for table, at in ages.items()]
    asked += [f"(SELECT COUNT(*) || ' ' || COALESCE(SUM({at}), 0) FROM {table})" for table, at in states.items()]
    asked += [f"(SELECT COUNT(*) FROM {table})" for table in ("cartridge", "folder_files", "file_names", "dumps")]
    row = store.one("SELECT " + ", ".join(f"{q} AS c{n}" for n, q in enumerate(asked)))
    return [time.strftime("%Y-%m-%d"), *row.values()]


def _catalogues(store, client, system_ids, stop, progress, since, report) -> None:
    """Catalogues and matches, system by system (``system_order``). Every game of a system is matched
    again once its catalogue, its corrections or its games moved, and once a day; else only those
    that want it."""
    whole = store.setting("matched_whole", {})
    for sid in system_order(store, system_ids):
        _check(stop)
        sysdef = systems.get(sid)
        if not sysdef or not sysdef.platforms:
            continue
        if progress:
            progress(f"Wikidata catalogue: {sysdef.name}")
        # One read again after an update keeps its age (refresh_catalog), whatever it brings.
        again = catalog_due(store.one("SELECT * FROM catalog_state WHERE system = ?", (sid,)), since)
        try:
            count = refresh_catalog(store, client, sid, since=since)
        except (Stopped, Unavailable):
            raise
        except Exception as e:
            store.log("history", f"Catalogue for {sysdef.name} failed: {e}")
            continue
        now = store.one("SELECT (SELECT fetched_at FROM catalog_state WHERE system = ?1) AS catalogue, "
                        "(SELECT COUNT(*) || ' ' || COALESCE(SUM(at), 0) FROM corrections WHERE system = ?1) AS corrected, "
                        "COUNT(*) AS games, MAX(seen_at) AS seen FROM games WHERE system = ?1", (sid,))
        now = [time.strftime("%Y-%m-%d"), *now.values()]
        res = match_system(store, sid, only_new=not again and whole.get(sid) == now)
        whole[sid] = now
        store.set_setting("matched_whole", whole)
        res["catalogue"] = count
        report["systems"][sid] = res


def _sync(store, client, system_ids, stop, progress, since, then=None, first=None) -> dict:
    report: dict = {"systems": {}, "on_this_day": {}, "facts": 0, "articles": {}}
    # Catalogues, matches and credits for every system first: they are cheap,
    # and the article order below needs the fame they bring.
    _catalogues(store, client, system_ids or followed_systems(store), stop, progress, since, report)
    if first is not None:
        try:
            first()
        except (Stopped, Unavailable):
            raise  # as any step's: the sync stops or waits here
        except Exception as e:  # its trouble must not stop the reading
            store.log("history", f"Could not read ahead before the games on this day: {type(e).__name__}: {e}")
    # The games released on these days come next, owned or not, ahead of the fame order.
    report["on_this_day"] = read_on_this_day(store, client, stop=stop, progress=progress)
    if then is not None:
        try:
            then()
        except Exception as e:  # the pictures' trouble must not stop the reading
            store.log("history", f"Could not start the pictures for the games on this day: "
                      f"{type(e).__name__}: {e}")
    report["facts"] = refresh_facts(store, client, stop=stop, progress=progress)
    report["articles"] = refresh_articles(store, client, stop=stop, progress=progress)
    # Then the systems picked to explore, for those of them this sync covers.
    report["explored"] = read_explored(store, client, system_ids, stop=stop, progress=progress)
    return report


# -- refreshing by hand ---------------------------------------------------------

SCOPES = ("system", "library", "all")


def scope_qids(store, scope: str, system: str | None = None) -> list[str]:
    """The Wikidata items a refresh reads again, best known first.

    - library: the items the library's games are matched to;
    - system: those of the system's games, and the games you don't have
      whose page was read (any item read that the system's catalogue lists);
    - all: every item read, the library's and the rest.
    """
    if scope == "library":
        rows = store.all("SELECT DISTINCT m.qid FROM matches m JOIN games g ON g.key = m.key "
                         "WHERE m.qid IS NOT NULL")
    elif scope == "system":
        rows = store.all("""SELECT m.qid FROM matches m JOIN games g ON g.key = m.key
                            WHERE m.qid IS NOT NULL AND g.system = ?
                            UNION SELECT i.qid FROM items i JOIN catalog c ON c.qid = i.qid
                            WHERE c.system = ?""", (system, system))
    elif scope == "all":
        rows = store.all("SELECT qid FROM matches WHERE qid IS NOT NULL UNION SELECT qid FROM items")
    else:
        raise ValueError(f"A refresh is one of: {', '.join(SCOPES)}.")
    qids = {r["qid"] for r in rows}
    order = [r["qid"] for r in reading_order(store, articles=False)
             if r["qid"] in qids and (scope != "system" or r["system"] == system)]
    return list(dict.fromkeys(order + sorted(qids)))


def scope_systems(store, scope: str, system: str | None = None) -> list[str]:
    """The systems whose catalogues a refresh reads again: none for the library alone."""
    return [system] if scope == "system" else followed_systems(store) if scope == "all" else []


def refresh(store, client, scope: str, since: float, system: str | None = None, stop=None,
            progress=None) -> dict:
    """Read again what `scope` covers (``scope_qids``, and ``scope_systems``' catalogues), all of
    it last read before `since`: credits, and articles whose revision moved."""
    if scope == "system" and not systems.get(system or ""):
        raise ValueError(f"No such system: {system}")

    def work():
        report: dict = {"systems": {}, "facts": 0, "articles": {}}
        # What it covered before the catalogues were read again, and what it covers after (new
        # matches): a game you don't have that a catalogue dropped is still read again.
        before = scope_qids(store, scope, system)
        _catalogues(store, client, scope_systems(store, scope, system), stop, progress, since, report)
        qids = list(dict.fromkeys(scope_qids(store, scope, system) + before))
        report["facts"] = refresh_facts(store, client, qids, stop, progress, since=since)
        titles = _titles(store, qids)
        report["articles"] = refresh_articles(store, client, titles, stop, progress, since=since)
        return report
    return _patient(store, stop, work)


def _titles(store, qids: list[str]) -> list[str]:
    """The English articles of `qids`, in their order."""
    have: dict[str, str] = {}
    for i in range(0, len(qids), 500):
        batch = qids[i:i + 500]
        for r in store.all(f"SELECT qid, enwiki FROM items WHERE enwiki IS NOT NULL AND qid IN "
                           f"({','.join('?' * len(batch))})", batch):
            have[r["qid"]] = r["enwiki"]
    return list(dict.fromkeys(have[q] for q in qids if q in have))


def refreshed(store, scope_qids_: list[str], since: float) -> int:
    """How many of the items have been read since `since`: credits, and their article (if any)
    checked, or its read failed. For a refresh's "N of M"."""
    done = 0
    for i in range(0, len(scope_qids_), 500):
        batch = scope_qids_[i:i + 500]
        done += store.one(f"""SELECT COUNT(*) AS n FROM items i
                              LEFT JOIN articles a ON a.title = i.enwiki
                              WHERE i.qid IN ({",".join("?" * len(batch))}) AND i.fetched_at >= ?
                              AND (i.enwiki IS NULL OR a.checked_at >= ? OR EXISTS(
                                  SELECT 1 FROM wiki_failures f WHERE f.kind = 'article'
                                  AND f.key = i.enwiki AND f.retry_at > ?))""",
                          (*batch, since, since, since))["n"]
    return done


def refresh_game(store, client, key: str) -> None:
    """After a pin: fetch the chosen item's facts and article right away."""
    m = store.one("SELECT qid FROM matches WHERE key=?", (key,))
    if not m or not m["qid"]:
        return
    refresh_item(store, client, m["qid"])


def facts_due(item: dict | None, now: float | None = None) -> bool:
    """Whether opening a page should read its item's credits again: never read, read FACTS_DAYS
    ago, or read before Liner Notes kept the ids it now links to (wikidata.IDENTIFIERS_READ). An
    item Wikidata no longer has (no label) waits out FACTS_DAYS."""
    now = time.time() if now is None else now
    if not item or (item.get("fetched_at") or 0) < now - FACTS_DAYS * DAY:
        return True
    if item.get("label") is None:
        return False
    try:
        data = json.loads(item.get("facts") or "{}")
    except ValueError:
        return True
    return (data.get("identifiers_read") or 0) < wikidata.IDENTIFIERS_READ


def refresh_item(store, client, qid: str, since: float | None = None) -> None:
    """A Wikidata item's facts and article, read now: for a pin, or a page someone opened
    (a game in the library, or one you don't have), when they are missing or old (facts_due,
    ARTICLE_CHECK_DAYS). With `since` (Refresh on its page), whatever was read before it. What
    is fresh by the time it runs (read by another job queued for the same item) is not asked
    for again."""
    row = store.one("SELECT fetched_at, label, facts FROM items WHERE qid=?", (qid,))
    if facts_due(row) if since is None else not row or (row["fetched_at"] or 0) < since:
        refresh_facts(store, client, [qid])
    item = store.one("SELECT enwiki FROM items WHERE qid=?", (qid,))
    if item and item["enwiki"]:
        refresh_articles(store, client, [item["enwiki"]], since=since,
                         check_after=ARTICLE_CHECK_DAYS * DAY if since is None else None)


def read_at(item: dict | None, article: dict | None) -> float | None:
    """When a game's history was last read: its credits, or its article's last check if that
    came earlier. None when nothing is read yet."""
    times = [t for t in ((item or {}).get("fetched_at"), (article or {}).get("checked_at")) if t]
    return min(times) if times else None
