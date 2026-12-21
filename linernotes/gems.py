"""Hidden gems: cult classics the canon passed over, for a band on Discover.

The design and its numbers are in docs/research/hidden-gems.md. In short:

- **The set.** Once a month, one English Wikipedia search lists every video
  game article that speaks of a cult following (``QUERY``: the six phrases
  ``ranking.CULT_RE`` knows, and the video game infobox). That is about 360
  articles, so one request of up to 500 hits, snippets included. It goes
  through the Wikimedia gate as background work, after the catalogues have
  been read. A failed search keeps last month's set and waits a day, then a
  week, then a month, as a catalogue's does.
- **The games.** Each hit maps to catalogue games by exact title
  (``catalog.enwiki``), owned or not. Canon is left out: a game that is tier
  V (``ranks.rank = 5``) on any system is famous, not hidden. So are games
  marked Not interested, and homebrew, hacks and the rest (``catalog.kind``).
- **Ready.** A gem shows only once its article's lead and at least one
  picture (its cover or a screen) are stored, so the band never waits on the
  network and is simply left out while none are ready. ``warm`` keeps about
  READY_AHEAD gems ready that Discover hasn't shown yet: it reads a gem's
  credits and article once, as the history sync reads a game (never again
  here: a refresh reads them again), and has the service fetch its pictures
  the way an item page does. Each gem Discover shows makes room for one
  more, at most WARM_DAILY a day.
- **Why it counts.** The first sentence of the article (lead, then
  sections) that says the game itself has a cult following; else a whole
  such sentence from the search snippet; else no quote at all.
- **The draw.** A system first, then one of its ready gems, so a computer
  with eight gems isn't buried under a console with forty.

Reading a gem's article never moves a rank: ``ranking.rerank`` leaves out
what is read for games you don't have.
"""

from __future__ import annotations

import html
import json
import random
import re
import time
from pathlib import Path

from . import adult, art, boxart, frames, history, ranking, systems
from .wiki import wikipedia
from .wiki.client import Stopped, Unavailable, WikiError

PHRASES = ("cult following", "cult classic", "cult status", "cult hit", "cult favorite", "cult favourite")
QUERY = " OR ".join(f'"{p}"' for p in PHRASES) + ' hastemplate:"Infobox video game"'
SEARCH_DAYS = 30
LIMIT = 500  # hits a request for a client without bot rights
OFFSET_CAP = 10_000  # CirrusSearch stops at offset + limit = 10,000
READY_AHEAD = 3  # gems ready that Discover hasn't shown yet
WARM_DAILY = 20  # gems warmed a day at most, however often "Another" is pressed
DRAW = 12  # gems the band is handed at once; "Another" goes through them
STATE = "gems_read"  # setting: {"at": when the search last ran, "count": hits}
FAILURE = ("gems", "search")  # its wiki_failures row
WHY_MIN, WHY_MAX = 25, 360  # a "why" sentence shorter or longer than this is no pull quote
DAY = 86400

# Words in the clause before the phrase that make it a hope, a doubt or a denial, not a fact (case
# matters for "may": "In May 1996 ..."), and words anywhere that make it another game's following.
# The clause starts after the last comma, semicolon, "but", "although" or "though": "It did not sell
# well, but it has since gained a cult following" counts.
_HEDGED = re.compile(r"\b(?:[Nn]ot|[Nn]ever|could|may|might|destined to|hoping|hopes|hoped)\b|n't\b")
_WHOLE = re.compile(r"[.!?][\"'”’)]?$")
_CLAUSE = re.compile(r"[,;]|\b(?:[Bb]ut|[Aa]lthough|[Tt]hough)\b")
_ANOTHER = re.compile(r"\b(?:sequel to|follow-up to|predecessors?|prequel to)\b", re.I)
_TITLE_NEXT = re.compile(r"\s+[\"'“‘]?[A-Z0-9]")  # "the cult hit Kowloon's Gate"
_SENTENCE_END = re.compile(r"(?:(?<=[.!?])|(?<=[.!?][\"'”’)]))\s+(?=[\"'“‘(]?[A-Z0-9])")
_BLOCK = re.compile(r"</?(?:p|li|ul|ol|br|dd|dt|dl|blockquote|h\d)\b[^>]*>", re.I)
# A full stop that ends an abbreviation or an initial ("Treasure Inc.", "Vol. 2", "the U.S."), not a sentence.
_ABBREVIATION = re.compile(r"(?:\b(?:Inc|Co|Corp|Ltd|Vol|No|Jr|Sr|vs|St|Dr|Mr|Mrs|Ms)|\b[A-Z])\.[\"'”’)]?$")


# -- the search -------------------------------------------------------------------------------

def parse(doc: dict) -> tuple[list[dict], int | None]:
    """A ``list=search`` answer: its hits as ``{title, snippet}``, and the offset to ask for next
    (None when this was the last page)."""
    q = (doc or {}).get("query") or {}
    hits = [{"title": h["title"], "snippet": h.get("snippet") or ""}
            for h in q.get("search") or [] if isinstance(h, dict) and h.get("title")]
    nxt = ((doc or {}).get("continue") or {}).get("sroffset")
    return hits, (int(nxt) if isinstance(nxt, (int, str)) and str(nxt).isdigit() else None)


def search(client) -> list[dict]:
    """Every hit for ``QUERY``: one request while there are 500 or fewer, following ``continue``
    past that, up to CirrusSearch's own cap."""
    hits: list[dict] = []
    offset = 0
    while True:
        params = {"action": "query", "format": "json", "formatversion": "2", "list": "search",
                  "srsearch": QUERY, "srnamespace": "0", "srlimit": str(LIMIT), "srprop": "snippet",
                  "srinfo": "totalhits", "maxlag": "5"}
        if offset:
            params["sroffset"] = str(offset)
        page, nxt = parse(client.json(wikipedia.API, params))
        hits += page
        if nxt is None or nxt <= offset or nxt + LIMIT > OFFSET_CAP:
            break
        offset = nxt
    return list({h["title"]: h for h in hits}.values())


def search_due(store, now: float | None = None) -> bool:
    """The monthly search is due: a month since the last, a catalogue to map it to, and no recent
    failure still waited out."""
    now = time.time() if now is None else now
    state = store.setting(STATE)
    at = state.get("at", 0) if isinstance(state, dict) else 0
    if isinstance(at, (int, float)) and now - at < SEARCH_DAYS * DAY:
        return False
    if not store.one("SELECT 1 AS x FROM catalog_state LIMIT 1"):
        return False
    return not history.failed_recently(store, *FAILURE, now)


def refresh(store, client, force: bool = False) -> int | None:
    """Search again when due (or `force`): replaces the set, keeping each gem's warm-up, its
    "why" and when it was shown. Returns the hits, or None when it wasn't due. A failure (or a
    search that finds nothing, which means something changed) keeps the old set and raises."""
    if not force and not search_due(store):
        return None
    try:
        hits = search(client)
        if not hits:
            raise WikiError("the cult classic search found nothing")
    except (Unavailable, Stopped):
        raise
    except Exception as e:
        history.record_failure(store, *FAILURE, e)
        raise
    history.clear_failure(store, *FAILURE)
    now = time.time()
    with store._write_lock, store.connect() as db:
        db.executemany("""INSERT INTO gems(title, snippet, fetched) VALUES(?,?,?)
                          ON CONFLICT(title) DO UPDATE SET snippet=excluded.snippet, fetched=excluded.fetched""",
                       [(h["title"], h["snippet"], now) for h in hits])
        db.execute("DELETE FROM gems WHERE fetched < ?", (now,))
    store.set_setting(STATE, {"at": now, "count": len(hits)})
    return len(hits)


# -- the sentence that says why -----------------------------------------------------------------

def clean_snippet(snippet: str) -> str:
    """A search snippet as plain text: no searchmatch spans or other tags, no wiki markup."""
    s = re.sub(r"<[^>]*>", "", snippet or "")
    s = html.unescape(s)
    s = re.sub(r"\[\[(?:[^\[\]|]*\|)?([^\[\]|]*)\]\]", r"\1", s)  # [[target|text]] -> text
    s = re.sub(r"\{\{[^{}]*\}\}", "", s)
    s = re.sub(r"'{2,}", "", s)  # bold and italics
    s = re.sub(r"[\[\]{}|]", "", s)  # what a cut left half open
    return " ".join(s.split())


def _plain(html_text: str) -> str:
    """Stored article HTML as plain text: each block (a paragraph, a list item) on a line of its
    own, so no sentence runs from one into the next; inline tags go."""
    s = _BLOCK.sub("\n", html_text or "")
    s = re.sub(r"<[^>]+>", "", s)
    lines = (" ".join(line.split()) for line in html.unescape(s).split("\n"))
    return "\n".join(line for line in lines if line)


def sentences(text: str) -> list[str]:
    """`text` cut into sentences: at each line's end, and after a full stop, question or exclamation
    mark followed by a capital, unless the full stop ends an abbreviation or an initial."""
    out: list[str] = []
    for line in (text or "").split("\n"):
        pieces: list[str] = []
        for p in _SENTENCE_END.split(line):
            if pieces and _ABBREVIATION.search(pieces[-1]):
                pieces[-1] += " " + p
            else:
                pieces.append(p)
        out += [p.strip() for p in pieces if p.strip()]
    return out


def counts(sentence: str) -> bool:
    """The sentence says this game has a cult following: the phrase is there, not hoped for or
    denied, not followed by another title, and the sentence isn't about a predecessor or sequel."""
    if not WHY_MIN <= len(sentence) <= WHY_MAX or _ANOTHER.search(sentence):
        return False
    for m in ranking.CULT_RE.finditer(sentence):
        clause = _CLAUSE.split(sentence[:m.start()])[-1]
        if _HEDGED.search(clause) or _TITLE_NEXT.match(sentence, m.end()):
            continue
        return True
    return False


def article_sentence(lead: str, sections: list[dict] | str | None) -> str:
    """The first whole sentence of the article, lead before sections, that ``counts``; '' when none.
    A list item without a full stop is a fragment, not a sentence."""
    if isinstance(sections, str):
        try:
            sections = json.loads(sections or "[]")
        except ValueError:
            sections = []
    for part in [lead] + [s.get("html", "") for s in sections or [] if isinstance(s, dict)]:
        for s in sentences(_plain(part)):
            if _WHOLE.search(s) and counts(s):
                return s
    return ""


# A sentence that says how a game was received as a flop: the Infamous stamp's own patterns
# (ranking.INFAMOUS), and the plainer ways a Reception section puts it.
FLOP_RES = tuple(rx for rx, _ in ranking.INFAMOUS) + (
    re.compile(r"\b(?:one|some) of the worst (?:[\w-]+ ){0,3}(?:games?|titles?|releases?|ports?|films?)\b", re.I),
    re.compile(r"\b(?:critical|commercial) (?:failure|flop|disaster|bomb)\b", re.I),
    re.compile(r"\b(?:universally|widely|critically) (?:panned|derided|reviled|mocked)\b", re.I),
)
_A_VERSION = re.compile(r"\b(?:version|versions|port|ports|counterparts?|remake|remaster|sequel|film|movie)\b", re.I)


def flops(sentence: str) -> bool:
    """The sentence says this game was a famous flop: a flop phrase not hoped for or denied in its
    clause ("not one of the worst"), and the sentence isn't about another version, a sequel or
    another work ("the DS version is considered one of the worst")."""
    if not WHY_MIN <= len(sentence) <= WHY_MAX or _ANOTHER.search(sentence) or _A_VERSION.search(sentence):
        return False
    for rx in FLOP_RES:
        for m in rx.finditer(sentence):
            clause = _CLAUSE.split(sentence[:m.start()])[-1]
            if not _HEDGED.search(clause):
                return True
    return False


def flop_sentence(lead: str, sections: list[dict] | str | None) -> str:
    """The sentence of the article that says why its game is a famous flop, '' when none: the
    lead first, then sections whose title speaks of how it was received, then the rest."""
    if isinstance(sections, str):
        try:
            sections = json.loads(sections or "[]")
        except ValueError:
            sections = []
    parts = [s for s in sections or [] if isinstance(s, dict)]
    told = [s for s in parts if re.search(r"recep|legacy|sales|critic", s.get("title") or "", re.I)]
    for part in [lead] + [s.get("html", "") for s in told + [s for s in parts if s not in told]]:
        for s in sentences(_plain(part)):
            if _WHOLE.search(s) and flops(s):
                return s
    return ""


def snippet_sentence(snippet: str) -> str:
    """A whole sentence from the snippet that ``counts``, or ''. A snippet is cut on both sides, so
    its first piece never counts as whole, and its last only when it ends a sentence (not merely
    an abbreviation: "... and Nintendo Co." may go on)."""
    parts = sentences(clean_snippet(snippet))
    whole = parts[1:]
    if whole and (not _WHOLE.search(whole[-1]) or _ABBREVIATION.search(whole[-1])):
        whole = whole[:-1]
    return next((s for s in whole if counts(s)), "")


def why(store, gem: dict, article: dict | None) -> str:
    """Why `gem` counts, in a sentence: from its article, else its snippet, else ''. Kept in
    ``gems.why`` for the article revision it came from, so a draw seldom scans an article."""
    rev = article.get("revid") if article else None
    if gem.get("why") is not None and gem.get("why_rev") == rev:
        return gem["why"]
    found = (article_sentence(article["lead"], article["sections"]) if article else "") \
        or snippet_sentence(gem.get("snippet", ""))
    store.run("UPDATE gems SET why=?, why_rev=? WHERE title=?", (found, rev, gem["title"]))
    gem["why"], gem["why_rev"] = found, rev
    return found


def story(lead: str, leave_out: str = "", n: int = 2) -> str:
    """The lead's first `n` sentences, without the one quoted as the why."""
    return " ".join([s for s in sentences(_plain(lead)) if s != leave_out][:n])


# -- candidates, readiness and the draw ----------------------------------------------------------

def candidates(store) -> list[dict]:
    """Every catalogue game a gem maps to, one row per system: ``{system, qid, label, year, title,
    snippet, why, why_rev, warmed, shown, key, box}``. `key` is the library's copy on that system,
    when it has one; `box` libretro's cover name. Canon, Not interested and anything but a plain
    release are left out, and so are games you don't have on systems switched off for suggestions.
    A game not ranked yet on that system (its catalogue was read since the last ``rerank``, as
    during a first sync) is left out too, so canon can't slip in before it is known."""
    rows = store.all(f"""
        SELECT c.system, c.qid, c.label, c.year, gm.title, gm.snippet, gm.why, gm.why_rev, gm.warmed,
               gm.shown, b.name AS box
        FROM gems gm JOIN catalog c ON c.enwiki = gm.title
        LEFT JOIN boxart b ON b.system = c.system AND b.qid = c.qid
        WHERE COALESCE(c.kind, '') = '' AND c.dumped IS NOT 0
          AND EXISTS (SELECT 1 FROM ranks r WHERE r.system = c.system AND r.qid = c.qid)
          AND c.qid NOT IN (SELECT qid FROM ranks WHERE rank = 5)
          AND c.qid NOT IN (SELECT qid FROM not_interested)
          {adult.feature_catalog_sql(store, "c")}
        ORDER BY c.system, c.qid""")
    if not rows:
        return []
    qids = sorted({r["qid"] for r in rows})
    owned: dict[tuple[str, str], str] = {}
    for i in range(0, len(qids), 400):
        chunk = qids[i:i + 400]
        for o in store.all(f"""SELECT g.system, m.qid, MIN(g.key) AS key FROM matches m JOIN games g ON g.key = m.key
                               WHERE g.hidden = 0 AND m.qid IN ({','.join('?' * len(chunk))})
                               GROUP BY g.system, m.qid""", chunk):
            owned[(o["system"], o["qid"])] = o["key"]
    quiet = {s for s in (store.setting("quiet_systems", []) or []) if isinstance(s, str)}
    out = []
    for r in rows:
        r["key"] = owned.get((r["system"], r["qid"]))
        if r["key"] or r["system"] not in quiet:
            out.append(r)
    return out


def pictures(store, data: Path, row: dict) -> dict:
    """The pictures a gem has on disk now: ``{cover, shot}``, each None or where it comes from.

    For your own copy, its own first: `cover` "library" (the scraper's) or "own-box" (fetched for
    it by art.py), `shot` "library" (its first screenshot), "disc" (Picture Disc's takes for its file,
    frames.py), "own-snap" or "own-title". For a game you don't have, `shot` "item-disc": Picture
    Disc's takes for the game, through its dumps (frames.of_item), as its item page shows them. Then,
    for any gem, those fetched as an item page fetches them: `cover` "box" (Discover's), `shot`
    "snap" or "title"."""
    data = Path(data)

    def fetched(key: str) -> dict[str, str]:
        return {r["kind"]: r["file"] for r in store.all(
            "SELECT kind, file FROM art WHERE key=? AND file IS NOT NULL", (key,))
            if (data / "art" / r["file"]).is_file()}
    cover = shot = None
    if row.get("key"):
        g = store.one("SELECT cover, screenshots FROM games WHERE key=?", (row["key"],))
        mine = fetched(row["key"])
        if g and g["cover"]:
            cover = "library"
        elif "box" in mine:
            cover = "own-box"
        if g and not art.lacks(g, "snap"):
            shot = "library"
        elif frames.of_game(store, data / "frames", row["key"]):
            shot = "disc"
        else:
            shot = next((f"own-{k}" for k in ("snap", "title") if k in mine), None)
    if cover is None:
        box = boxart.cover_path(store, data / "boxart", row["system"], row["qid"])
        if box is not None and box.is_file():
            cover = "box"
    if shot is None and not row.get("key") and frames.of_item(store, data / "frames", row["system"], row["qid"]):
        shot = "item-disc"
    if shot is None:
        item = fetched(art.item_key(row["system"], row["qid"]))
        shot = next((k for k in ("snap", "title") if k in item), None)
    return {"cover": cover, "shot": shot}


def _articles(store, rows: list[dict]) -> dict[str, dict]:
    """The stored article for each row's item: under the item's own English title once its credits
    are read, else under the gem's."""
    qids = sorted({r["qid"] for r in rows})
    enwiki: dict[str, str] = {}
    for i in range(0, len(qids), 400):
        chunk = qids[i:i + 400]
        for it in store.all(f"SELECT qid, enwiki FROM items WHERE enwiki IS NOT NULL AND qid IN "
                            f"({','.join('?' * len(chunk))})", chunk):
            enwiki[it["qid"]] = it["enwiki"]
    titles = sorted({t for r in rows for t in (enwiki.get(r["qid"]), r["title"]) if t})
    arts: dict[str, dict] = {}
    for i in range(0, len(titles), 400):
        chunk = titles[i:i + 400]
        for a in store.all(f"SELECT title, revid, lead, sections FROM articles WHERE title IN "
                           f"({','.join('?' * len(chunk))})", chunk):
            arts[a["title"]] = a
    out = {}
    for r in rows:
        a = arts.get(enwiki.get(r["qid"], "")) or arts.get(r["title"])
        if a:
            out[r["qid"]] = a
    return out


def ready(store, data: Path, rows: list[dict] | None = None) -> list[dict]:
    """The gems the band may show: an article with a lead, and a cover or a screen on disk. Each
    row of ``candidates`` gains `article` and `pictures`."""
    rows = candidates(store) if rows is None else rows
    arts = _articles(store, rows)
    out = []
    for r in rows:
        a = arts.get(r["qid"])
        if not a or not _plain(a["lead"]):
            continue
        pics = pictures(store, data, r)
        if pics["cover"] or pics["shot"]:
            out.append({**r, "article": a, "pictures": pics})
    return out


def draw(rows: list[dict], n: int = DRAW, rng=random) -> list[dict]:
    """Up to `n` of `rows`, each game once: a system first, then one of its rows, at random. Gems
    Discover hasn't shown yet come before those it has."""
    out: list[dict] = []
    taken: set[str] = set()
    for pool in ([r for r in rows if not r.get("shown")], [r for r in rows if r.get("shown")]):
        by: dict[str, list[dict]] = {}
        for r in pool:
            by.setdefault(r["system"], []).append(r)
        while by and len(out) < n:
            system = rng.choice(sorted(by))
            left = by[system]
            r = left.pop(rng.randrange(len(left)))
            if not left:
                del by[system]
            if r["qid"] not in taken:
                taken.add(r["qid"])
                out.append(r)
    return out


def shown(store, title: str, now: float | None = None) -> None:
    """Discover showed this gem: it no longer counts toward the ones kept ready ahead."""
    store.run("UPDATE gems SET shown=? WHERE title=?", (time.time() if now is None else now, title))


# -- warming ahead ---------------------------------------------------------------------------------

def wanted(store, data: Path, r: dict, now: float | None = None) -> list[str]:
    """The pictures still to fetch for a gem: your copy's (``picture_kinds`` holds) or, for a game
    you don't have, ``art.item_wanted``'s. What is here, or remembered as missing or failing lately,
    is left out. Asks nothing of GitHub."""
    now = time.time() if now is None else now
    if not r.get("key"):
        return art.item_wanted(store, Path(data) / "boxart", r["system"], r["qid"], now)
    game = store.one("""SELECT g.key, g.system, g.path, g.cover, g.screenshots, m.qid FROM games g
                        LEFT JOIN matches m ON m.key = g.key WHERE g.key=?""", (r["key"],))
    if not game:
        return []
    via, have, on = art.via_name(store, game), art.rows(store, game["key"]), art.kinds_on(store)
    return [k for k in ("box", "snap", "title")
            if k in on and art.lacks(game, k) and not art.settled(have.get(k), via, now)]


def _title(store, r: dict) -> tuple[bool, str]:
    """Whether the gem's credits were read, and the title its article is read under: the item's
    own English title once they are, else the gem's."""
    item = store.one("SELECT enwiki FROM items WHERE qid=?", (r["qid"],))
    return item is not None, (item["enwiki"] if item and item["enwiki"] else r["title"])


def _todo(store, data: Path, r: dict, now: float) -> bool:
    """Whether warming this gem would do anything: credits never read, an article never read (and
    not failed lately), or, with a lead, a picture still to fetch. What was read is never asked for
    again here. Reads the database only."""
    read, title = _title(store, r)
    if not read:
        return True
    a = _articles(store, [r]).get(r["qid"])
    if not a:
        return not history.failed_recently(store, "article", title, now)
    return bool(_plain(a["lead"])) and bool(wanted(store, data, r, now))


def to_warm(store, data: Path, now: float | None = None, rows: list[dict] | None = None,
            ready_rows: list[dict] | None = None) -> list[dict]:
    """The gems to warm now, to keep READY_AHEAD ready that haven't been shown, within WARM_DAILY
    a day. Only gems with somewhere to get a picture from (your copy, or a libretro name) and still
    something to read or fetch (``_todo``); drawn a system first, like the band."""
    now = time.time() if now is None else now
    rows = candidates(store) if rows is None else rows
    ready_rows = ready(store, data, rows) if ready_rows is None else ready_rows
    need = READY_AHEAD - len({r["title"] for r in ready_rows if not r.get("shown")})
    if need <= 0:
        return []
    today = store.one("SELECT COUNT(*) AS n FROM gems WHERE warmed >= ?", (now - DAY,))["n"]
    need = min(need, WARM_DAILY - today)
    if need <= 0:
        return []
    done = {r["title"] for r in ready_rows}
    pool = [r for r in rows if r["title"] not in done and (r["key"] or r["box"])]
    picked, titles = [], set()
    for r in draw(pool, len(pool)):
        if r["title"] not in titles and _todo(store, data, r, now):
            titles.add(r["title"])
            picked.append(r)
        if len(picked) >= need:
            break
    return picked


def due(store, data: Path, ready_rows: list[dict] | None = None) -> bool:
    """Anything for ``warm`` to do: the monthly search, or a gem to warm."""
    return search_due(store) or bool(to_warm(store, data, ready_rows=ready_rows))


def warm(store, client, fetch_pictures, data: Path, stop=None, progress=None) -> dict:
    """Warm the gems ``to_warm`` picks: read each one's credits and article when they were never
    read (``client`` is a background one), then, when the article has a lead and no picture is here
    yet, call ``fetch_pictures(system, qid, key)``, `key` being your copy's on that system or None.
    What was read before is not checked for edits: that waits for a refresh. Raises
    what stops the round (a stop, Wikimedia unavailable, the day's requests spent, GitHub's pause);
    the gem it was on is tried again next round."""
    todo = to_warm(store, data)
    report = {"warmed": 0, "ready": 0}
    for n, r in enumerate(todo, 1):
        if stop is not None and stop.is_set():
            raise Stopped()
        if progress:
            progress(f"Hidden gems: {n} of {len(todo)} ({r['label']}, {systems.display(r['system'])})")
        read, _ = _title(store, r)
        if not read:
            history.refresh_facts(store, client, [r["qid"]], stop=stop)
        _, title = _title(store, r)
        if not _articles(store, [r]).get(r["qid"]):
            history.refresh_articles(store, client, [title], stop=stop)  # only one never read
        a = _articles(store, [r]).get(r["qid"])
        if a and _plain(a["lead"]):
            pics = pictures(store, data, r)
            if not (pics["cover"] or pics["shot"]):
                fetch_pictures(r["system"], r["qid"], r["key"])
        store.run("UPDATE gems SET warmed=? WHERE title=?", (time.time(), r["title"]))
        report["warmed"] += 1
        if ready(store, data, [r]):
            report["ready"] += 1
    return report
