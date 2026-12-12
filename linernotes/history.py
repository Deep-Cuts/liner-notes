"""The history sync: library games -> Wikidata items -> Wikipedia articles.

Steps, each skipping work already done:

1. catalogue: one Wikidata query per system, refreshed after 30 days;
2. match: local, no network; pinned choices are kept;
3. facts: Wikidata statements for matched items, 50 per request, refreshed
   after 90 days;
4. articles: each new article fetched once; known ones re-checked after 30
   days, 50 per request, and fetched again only if they changed.

Steps 1 to 3 are cheap (a few hundred requests for a large library) and run
for every system before any article is read. Articles cost one request each,
so they come in order of fame: the best-known games of every system first.

A page or catalogue that fails is not asked for again for a day, then a
week, then a month. When Wikimedia asks for a long pause or keeps failing,
the client raises ``Unavailable`` and the sync stops. When the day's share
of background requests is used up (``Spent``), the sync waits for the next
day and goes on.

Every request goes through one ``Polite`` client, so the whole sync is a
single, paced stream of requests however many games there are.
"""

from __future__ import annotations

import calendar
import datetime
import json
import threading
import time

from . import match, systems
from .wiki import wikidata, wikipedia
from .wiki.client import Spent, Stopped, Unavailable, WikiError  # noqa: F401 (WikiError for callers)

CATALOG_DAYS = 30
FACTS_DAYS = 90
ARTICLE_CHECK_DAYS = 30
DAY = 86400
RETRY_DAYS = (1, 7, 30)  # after the first, second and later failures
HEADLINERS_PER_100 = 15  # the best-known part of each system, read before the rest
NEW_DAYS = 7  # games added this recently are read early too
OPENED_DAYS = 30  # and games whose page was opened this recently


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

def refresh_catalog(store, client, system_id: str, force: bool = False) -> int | None:
    sysdef = systems.get(system_id)
    if not sysdef or not sysdef.platforms:
        return None
    state = store.one("SELECT * FROM catalog_state WHERE system=?", (system_id,))
    fresh = bool(state) and time.time() - state["fetched_at"] < CATALOG_DAYS * DAY
    if fresh and not force and not state["reread"]:
        return state["count"]
    if not force and failed_recently(store, "catalog", system_id):
        return state["count"] if state else None
    try:
        items = wikidata.catalog(client, list(sysdef.platforms))
    except (Unavailable, Stopped):
        raise
    except Exception as e:
        record_failure(store, "catalog", system_id, e)
        raise
    clear_failure(store, "catalog", system_id)
    with store._write_lock, store.connect() as db:
        db.execute("DELETE FROM catalog WHERE system=?", (system_id,))
        db.executemany(
            "INSERT OR REPLACE INTO catalog(system, qid, label, aliases, year, enwiki, links, kind, released) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            [(system_id, it["qid"], it["names"][0], json.dumps(it["names"], ensure_ascii=False),
              it["year"], it["enwiki"], it.get("links", 0), it.get("kind", ""), it.get("released", ""))
             for it in items])
        # A read only for a new column (reread) keeps the catalogue's age, so
        # what keys on it (box art) isn't redone and the monthly read stays due.
        fetched_at = state["fetched_at"] if fresh and not force else time.time()
        db.execute("INSERT OR REPLACE INTO catalog_state(system, fetched_at, count, reread) VALUES(?,?,?,0)",
                   (system_id, fetched_at, len(items)))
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
        FROM catalog
        WHERE substr(released, 5) IN ({",".join("?" * len(days))}) AND COALESCE(kind, '') = ''
        GROUP BY qid
        ORDER BY links DESC, released, label, qid
        LIMIT ?""", (*days, -1 if limit is None else max(0, limit)))
    for r in rows:
        r["systems"] = sorted(r["systems"].split(" "))
    return rows


# -- 2. match -----------------------------------------------------------------

def match_system(store, system_id: str, only_new: bool = False) -> dict:
    cat = load_catalog(store, system_id)
    games = store.all("SELECT key, name, path, year FROM games WHERE system=?", (system_id,))
    pinned = {r["key"] for r in store.all(
        "SELECT m.key FROM matches m JOIN games g ON g.key=m.key WHERE g.system=? AND m.method='pinned'",
        (system_id,))}
    if only_new:
        done = {r["key"] for r in store.all(
            "SELECT m.key FROM matches m JOIN games g ON g.key=m.key WHERE g.system=?", (system_id,))}
    else:
        done = set()
    if not cat:
        return {"matched": 0, "unmatched": 0}
    index = match.Index(cat)
    rows = []
    matched = unmatched = 0
    now = time.time()
    for g in games:
        if g["key"] in pinned or g["key"] in done:
            continue
        best, cands = index.match(g)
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
                  WHERE matches.method != 'pinned'""", rows)
    return {"matched": matched, "unmatched": unmatched}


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

def refresh_facts(store, client, qids: list[str] | None = None, stop=None, progress=None) -> int:
    now = time.time()
    if qids is None:
        rows = store.all("""SELECT DISTINCT m.qid FROM matches m
                            LEFT JOIN items i ON i.qid = m.qid
                            WHERE m.qid IS NOT NULL AND (i.qid IS NULL OR i.fetched_at < ?)""",
                         (now - FACTS_DAYS * DAY,))
        qids = [r["qid"] for r in rows]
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
                     json.dumps({"facts": it["facts"], "identifiers": it["identifiers"]},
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
                     progress=None) -> dict:
    now = time.time()
    titles = titles if titles is not None else wanted_titles(store)
    have = {r["title"]: r for r in store.all("SELECT title, revid, checked_at FROM articles")}
    new = [t for t in titles if t not in have]
    stale = [t for t in titles if t in have and now - have[t]["checked_at"] > ARTICLE_CHECK_DAYS * DAY]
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
    todo = [t for t in new + changed if not failed_recently(store, "article", t, now)]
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


# -- all together -------------------------------------------------------------

def sync(store, client, system_ids: list[str] | None = None, stop=None, progress=None,
         force_catalog: bool = False) -> dict:
    """Every step for `system_ids` (default: the whole library). With a
    `stop` event, a day's requests used up waits for the next day (or for
    `stop`) and starts again, skipping what is already read."""
    while True:
        try:
            return _sync(store, client, system_ids, stop, progress, force_catalog)
        except Spent as e:
            if stop is None:
                raise
            store.log("history", str(e))
            if stop.wait(max(1.0, e.until - time.time())):
                raise Stopped()
            force_catalog = False  # the catalogues read before the stop are fresh


def _sync(store, client, system_ids, stop, progress, force_catalog) -> dict:
    report: dict = {"systems": {}, "facts": 0, "articles": {}}
    # Catalogues, matches and credits for every system first: they are cheap,
    # and the article order below needs the fame they bring.
    for sid in system_order(store, system_ids or library_systems(store)):
        _check(stop)
        sysdef = systems.get(sid)
        if not sysdef or not sysdef.platforms:
            continue
        if progress:
            progress(f"Wikidata catalogue: {sysdef.name}")
        try:
            count = refresh_catalog(store, client, sid, force=force_catalog)
        except (Stopped, Unavailable):
            raise
        except Exception as e:
            store.log("history", f"Catalogue for {sysdef.name} failed: {e}")
            continue
        res = match_system(store, sid)
        res["catalogue"] = count
        report["systems"][sid] = res
    report["facts"] = refresh_facts(store, client, stop=stop, progress=progress)
    report["articles"] = refresh_articles(store, client, stop=stop, progress=progress)
    return report


def refresh_game(store, client, key: str) -> None:
    """After a pin: fetch the chosen item's facts and article right away."""
    m = store.one("SELECT qid FROM matches WHERE key=?", (key,))
    if not m or not m["qid"]:
        return
    refresh_item(store, client, m["qid"])


def refresh_item(store, client, qid: str) -> None:
    """A Wikidata item's facts and article, read now: for a pin, or a page someone opened
    (a game in the library, or one you don't have). What is fresh by the time it runs (read by
    another job queued for the same item) is not asked for again."""
    row = store.one("SELECT fetched_at FROM items WHERE qid=?", (qid,))
    if not row or (row["fetched_at"] or 0) < time.time() - FACTS_DAYS * DAY:
        refresh_facts(store, client, [qid])
    item = store.one("SELECT enwiki FROM items WHERE qid=?", (qid,))
    if item and item["enwiki"]:
        refresh_articles(store, client, [item["enwiki"]])
