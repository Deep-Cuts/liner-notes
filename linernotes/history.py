"""The history sync: library games -> Wikidata items -> Wikipedia articles.

Steps, each skipping work already done:

1. catalogue: one Wikidata query per system, refreshed after 30 days;
2. match: local, no network; pinned choices are kept;
3. facts: Wikidata statements for matched items, 50 per request, refreshed
   after 90 days;
4. articles: each new article fetched once; known ones re-checked after 30
   days, 50 per request, and fetched again only if they changed.

A page or catalogue that fails is not asked for again for a day, then a
week, then a month. When Wikimedia asks for a long pause or keeps failing,
the client raises ``Unavailable`` and the sync stops.

Every request goes through one ``Polite`` client, so the whole sync is a
single, paced stream of requests however many games there are.
"""

from __future__ import annotations

import json
import threading
import time

from . import match, systems
from .wiki import wikidata, wikipedia
from .wiki.client import Unavailable, WikiError  # noqa: F401 (WikiError for callers)

CATALOG_DAYS = 30
FACTS_DAYS = 90
ARTICLE_CHECK_DAYS = 30
DAY = 86400
RETRY_DAYS = (1, 7, 30)  # after the first, second and later failures


class Stopped(Exception):
    pass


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


# -- 1. catalogue -------------------------------------------------------------

def refresh_catalog(store, client, system_id: str, force: bool = False) -> int | None:
    sysdef = systems.get(system_id)
    if not sysdef or not sysdef.platforms:
        return None
    state = store.one("SELECT * FROM catalog_state WHERE system=?", (system_id,))
    if state and not force and time.time() - state["fetched_at"] < CATALOG_DAYS * DAY:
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
            "INSERT OR REPLACE INTO catalog(system, qid, label, aliases, year, enwiki, links, kind) "
            "VALUES(?,?,?,?,?,?,?,?)",
            [(system_id, it["qid"], it["names"][0], json.dumps(it["names"], ensure_ascii=False),
              it["year"], it["enwiki"], it.get("links", 0), it.get("kind", "")) for it in items])
        db.execute("INSERT OR REPLACE INTO catalog_state(system, fetched_at, count) VALUES(?,?,?)",
                   (system_id, time.time(), len(items)))
    return len(items)


def load_catalog(store, system_id: str) -> list[dict]:
    rows = store.all("SELECT qid, aliases, year, enwiki FROM catalog WHERE system=?", (system_id,))
    return [{"qid": r["qid"], "names": json.loads(r["aliases"]), "year": r["year"],
             "enwiki": r["enwiki"]} for r in rows]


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

def wanted_titles(store) -> list[str]:
    rows = store.all("""SELECT DISTINCT i.enwiki FROM matches m JOIN items i ON i.qid = m.qid
                        WHERE i.enwiki IS NOT NULL""")
    return [r["enwiki"] for r in rows]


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
    report: dict = {"systems": {}, "facts": 0, "articles": {}}
    for sid in system_ids or library_systems(store):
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
    refresh_facts(store, client, [m["qid"]])
    item = store.one("SELECT enwiki FROM items WHERE qid=?", (m["qid"],))
    if item and item["enwiki"]:
        refresh_articles(store, client, [item["enwiki"]])
