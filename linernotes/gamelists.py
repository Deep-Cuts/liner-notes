"""Writing into the library: pictures and history for games whose gamelist.xml has none.

The library is laid out the way a handheld reads it, and a game sent to a device
(or written to a card) takes its name, description, credits and pictures from its
gamelist entry. So Liner Notes fills the gaps in the library itself:

- **History.** An empty description gets the lead of the game's Wikipedia
  article as plain text, with a line crediting it (CC BY-SA 4.0). An empty
  developer, publisher or genre gets Wikidata's, and an empty release date gets
  the first day Wikidata knows on the system's platforms (only a date known to
  the day: a front end would show a year alone as 1 January, and so would
  Discover's "On this day"). Where Wikidata has nothing, IGDB's summary, credits,
  genres and first release (again only when known to the day) stand in, when
  IGDB is set up (igdb.py). Release dates written from IGDB before it was asked
  how well it knows them are taken out again (``drop_rough_days``).
- **Pictures.** A game with no box gets IGDB's, else the one fetched from
  libretro-thumbnails; a game with no screenshots gets libretro's snap first (a
  capture at the console's own size), then IGDB's screenshots up to three in all,
  then libretro's title screen if there is room. They go in the system folder's
  ``images/`` as ``<game>-boxart`` and ``<game>-screenshot``, ``-screenshot2``
  and so on, the names front ends and Liner Notes look for, never over a file
  that is there.
- **Picture Disc frames**, only while the setting ``write_frames`` is on (it is
  off unless the owner turns it on): for a game with no screenshots, its rank 1
  gameplay take (frames.py) in libretro's snap's place and its rank 1 title
  take in libretro's title screen's. A take you said is wrong is never written.

Nothing the library has is replaced: a field is written only when it is empty,
and a picture tag only when it is missing or names a file that isn't there. The
one exception is text Liner Notes wrote itself for a match that has since changed
(a wrong match fixed, by the matcher or by a pin): while the gamelist still says
exactly what was written, it is replaced with what the game's match gives now, or
taken out when that gives nothing. Text changed since is the owner's and stays. The
gamelist is written whole to a temporary file and renamed into place (keeping
its permissions), so a reader never sees half of one; one that can't be read as
XML is left alone. ``LOCK`` keeps this and anything else that edits a gamelist (a plugin) from
writing one at the same time.

Each game is written once for what is known of it. The ``written`` table keeps
what that was (``sig``: when its Wikidata item was read, its article's revision,
its IGDB match, the pictures fetched for it); a game is looked at again only
when one of those changes, so a game nobody knows anything about costs nothing.
It also keeps what was written (``wrote``: each text field's words and the
Wikidata item or IGDB game they came from), the provenance a changed match is
checked against. Writes from before ``wrote`` was kept left no record: of those
only descriptions are known to be Liner Notes' own, when they are word for word
the credited article's lead or the IGDB summary (``adopt``); credits, genres and
dates written then can't be told from a scraper's and are left alone. Those that
are word for word what an earlier, wrong match gives are listed for the owner to
take out or keep (``find_old_credits``).

``written.pictures`` keeps each picture written since it was kept, by its name in
the system folder: where it came from (IGDB's game, libretro's kind, or Picture
Disc's take of a dump) and the sha1 of its bytes. Liner Notes writes a picture
only under a name no file had, so a file still holding those bytes is its own.
A written frame you later say is wrong (a picture correction), or that the
frames folder no longer lists (taken down), is taken back out: the file, while it
is still those bytes, and the gamelist tags naming it; the game's next take, else
libretro's picture, takes its place. So is a picture written from IGDB once the
game's IGDB match has been made again for another game or none (a match through
a Wikidata item the game no longer has, igdb.stale_matches), while the library
still shows it as the game's; the new match's, else libretro's, takes its place.
A file changed since is the owner's and stays.
Only libraries Liner Notes may write to, and only while the setting
``write_library`` is on (it is unless the owner turns it off).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import corrections, frames, gems, igdb, library, systems

LOCK = threading.Lock()
SHOTS = 3  # screenshots a game gets at most
LEAD_MAX = 2400  # characters of the article's lead written into a description
CHUNK = 100  # games written into a gamelist at a time
COVER_TAGS = ("thumbnail", "boxart", "cover")  # Knulli and Batocera read thumbnail; ES-DE cover
CREDIT = "From the Wikipedia article “{title}”, CC BY-SA 4.0."
IGDB_CREDIT = "From IGDB."
PICTURE_TAGS = ("image", "screenshot", "titleshot", *COVER_TAGS)  # the tags that may name a picture
LOST = "?"  # the item an old description was written for, known only not to be the game's now
# The gamelist's text tags Liner Notes writes, and the games column each is read into.
TEXT_TAGS = {"desc": "description", "developer": "developer", "publisher": "publisher",
             "genre": "genre", "releasedate": "released"}


def on(store) -> bool:
    return store.setting("write_library", True) is not False


def frames_on(store) -> bool:
    """Whether Picture Disc frames are written too: only when the owner turned it on."""
    return store.setting("write_frames", False) is True


def writable(path: Path) -> bool:
    return Path(path).is_dir() and os.access(path, os.W_OK)


# -- what to write --------------------------------------------------------------------------

TODO_SQL = """SELECT g.key, g.library, g.folder, g.system, g.path, g.name, g.description, g.developer,
                     g.publisher, g.released, g.genre, g.cover, g.screenshots,
                     m.qid, i.fetched_at AS item_at, i.enwiki, a.revid,
                     ig.game AS igdb_game, ig.tried_at AS igdb_at, w.sig, w.wrote, w.pictures,
                     m.key AS matched, c.sha1 AS file_sha1
              FROM games g LEFT JOIN matches m ON m.key = g.key
              LEFT JOIN items i ON i.qid = m.qid
              LEFT JOIN articles a ON a.title = i.enwiki AND a.lead != ''
              LEFT JOIN igdb ig ON ig.key = g.key
              LEFT JOIN written w ON w.key = g.key
              LEFT JOIN cartridge c ON c.key = g.key AND c.size = g.size AND c.mtime = g.mtime
              WHERE g.hidden = 0 AND (g.description = '' OR g.developer = '' OR g.publisher = ''
                    OR g.released = '' OR g.genre = '' OR g.cover = '' OR g.screenshots IN ('', '[]')
                    OR w.wrote != '{}' OR w.pictures LIKE '%"take"%' OR w.pictures LIKE '%"igdb"%')"""


def _gone_paths(g: dict) -> set[str]:
    """The game's pictures, as the games table names them, that are being taken out (``gone``)."""
    return {f"{g['folder']}/{rel}" for rel in g.get("gone") or ()}


def lacks_cover(g: dict) -> bool:
    return not g["cover"] or g["cover"] in _gone_paths(g)


def lacks_shots(g: dict) -> bool:
    if g["screenshots"] in ("", "[]", None):
        return True
    if not g.get("gone"):
        return False
    try:
        shots = json.loads(g["screenshots"])
    except ValueError:
        return False
    return not set(shots) - _gone_paths(g)


def lacks_pictures(g: dict) -> bool:
    return lacks_cover(g) or lacks_shots(g)


def fetched(store) -> dict[str, dict[str, str]]:
    """The pictures fetched from libretro-thumbnails for library games: {key: {kind: file}}."""
    out: dict[str, dict[str, str]] = {}
    for r in store.all("SELECT key, kind, file FROM art WHERE file IS NOT NULL AND key NOT LIKE 'item:%'"):
        out.setdefault(r["key"], {})[r["kind"]] = r["file"]
    return out


def sig(g: dict, art: dict[str, str], igdb_on: bool) -> str:
    """What a write of this game has to go on. The same again: nothing new to write. The takes it
    may be given (``takes``) count only when there are some, so a game with none keeps the sig it had."""
    pictures = None
    if lacks_pictures(g):
        pictures = [sorted(art.items()), (g["igdb_game"] if g["igdb_at"] else "?") if igdb_on else "-"]
        if g.get("takes"):
            pictures.append([t["take"] for t in g["takes"]])
    return json.dumps([g["item_at"], g["revid"], pictures])


def pictures_of(g: dict) -> dict:
    """The pictures Liner Notes wrote for a game: {name in the system folder: {"from", "hash", ...}}."""
    try:
        out = json.loads(g.get("pictures") or "{}")
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def gone(g: dict, folder: Path | None, wrong: dict) -> list[str]:
    """The pictures written for a game that are to come out again: IGDB's, once the game's IGDB match
    has been made again and found another game or none (a match through a wrong Wikidata item,
    igdb.stale_matches); and a frame your picture corrections say is wrong (`wrong`, as
    corrections.pictures gives it), or one the frames folder's index no longer lists (taken down).
    An empty or missing index takes nothing down: no frames folder at all is not a takedown."""
    out = []
    idx = None
    for rel, src in sorted(pictures_of(g).items()):
        if not isinstance(src, dict):
            continue
        if src.get("from") == "igdb":
            if g.get("igdb_at") and src.get("igdb") is not None and g.get("igdb_game") != src["igdb"]:
                out.append(rel)
            continue
        if src.get("from") != "frame" or folder is None:
            continue
        marks = wrong.get((src.get("system"), src.get("sha1"))) or {}
        if src.get("take") in marks or src.get("kind") in marks:
            out.append(rel)
            continue
        if idx is None:
            idx = frames.index(folder)
        if idx and not any(t["take"] == src.get("take") for t in idx.get((src.get("listed"), src.get("sha1")), ())):
            out.append(rel)
    return out


def held(store, key: str, screenshots: list[str], folder: str) -> set[str]:
    """The takes whose copy Liner Notes wrote into a game's library entry and the library still shows
    (among `screenshots`): a page shows the copy, not the take again."""
    r = store.one("SELECT pictures FROM written WHERE key = ?", (key,))
    if not r or '"take"' not in (r["pictures"] or ""):
        return set()
    shown = set(screenshots)
    return {src["take"] for rel, src in pictures_of(dict(r)).items()
            if isinstance(src, dict) and src.get("from") == "frame" and f"{folder}/{rel}" in shown}


def wrote(g: dict) -> dict:
    """What Liner Notes wrote into a game's gamelist entry: {tag: {"text", and "qid" or "igdb"}}."""
    try:
        out = json.loads(g.get("wrote") or "{}")
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def stale(g: dict) -> set[str]:
    """The text tags Liner Notes wrote for a match the game no longer has: from a Wikidata item (or
    its article) that isn't the game's now, or from an IGDB game it has been matched away from. A
    game not matched yet, or matched to an item not read yet, waits: nothing is known yet to put in
    the text's place, and a match being made again must not empty a gamelist in between."""
    out = set()
    for tag, src in wrote(g).items():
        if "igdb" in src:
            moved = bool(g.get("igdb_at")) and g.get("igdb_game") != src["igdb"]
        else:
            moved = bool(g.get("matched")) and g.get("qid") != src.get("qid") \
                and not (g.get("qid") and not g.get("item_at"))
        if moved:
            out.add(tag)
    return out


def todo(store, igdb_on: bool, libraries: set[str] | None = None, folder: Path | None = None,
         with_frames: bool = False) -> list[dict]:
    """Library games with a gap that something new may fill, with text written for a match they no
    longer have, or with a frame written that is to come out again (``gone``), each with its
    ``sig``. `folder` is Picture Disc's frames folder; `with_frames` gives a game lacking
    screenshots its takes to write (``takes``)."""
    art = fetched(store)
    wrong = corrections.pictures(store) if folder is not None else {}
    covered = frames.systems(folder) if folder is not None and with_frames else frozenset()
    out = []
    for g in store.all(TODO_SQL):
        if libraries is not None and g["library"] not in libraries:
            continue
        g["art"] = art.get(g["key"], {})
        g["gone"] = gone(g, folder, wrong) if '"take"' in (g["pictures"] or "") and folder is not None \
            or '"igdb"' in (g["pictures"] or "") else []
        g["takes"] = frames.takes(folder, g["system"], g["file_sha1"], wrong) \
            if g["system"] in covered and g["file_sha1"] and (g["gone"] or lacks_shots(g)) else []
        g["new_sig"] = sig(g, g["art"], igdb_on)
        if g["new_sig"] != g["sig"] or stale(g) or g["gone"]:
            out.append(g)
    return out


def adopt(store) -> int:
    """Once, for the writes made before ``written.wrote`` was kept: the descriptions that are Liner
    Notes' own word for word, the lead of the article their credit names as Liner Notes writes it,
    or the summary of the game's IGDB match with IGDB's credit. A credited article that isn't the
    game's article now was written for an earlier match, and is marked ``LOST``. Anything else (a
    description edited since, any credit, genre or date) can't be told from a scraper's and is never
    touched. Returns how many were adopted."""
    if store.setting("written_adopted"):
        return 0
    rows = store.all("""SELECT g.key, g.description, m.qid, i.enwiki, ig.game AS igdb_game, ig.data AS igdb_data,
                               w.sig, w.wrote, w.pictures, w.at
                        FROM games g LEFT JOIN matches m ON m.key = g.key
                        LEFT JOIN items i ON i.qid = m.qid
                        LEFT JOIN igdb ig ON ig.key = g.key
                        LEFT JOIN written w ON w.key = g.key
                        WHERE g.description LIKE '%CC BY-SA 4.0.' OR g.description LIKE ?""",
                     ("%" + IGDB_CREDIT,))
    prefix, suffix = CREDIT.split("{title}")
    keep = []
    for r in rows:
        had = wrote(r)
        if "desc" in had:
            continue
        text = r["description"]
        src = None
        last = text.rsplit("\n\n", 1)[-1]
        if last.startswith(prefix) and last.endswith(suffix):
            title = last[len(prefix):-len(suffix)]
            if text == article_text(store, title):
                src = {"qid": r["qid"] if r["enwiki"] == title else LOST}
        elif last == IGDB_CREDIT and r["igdb_game"] is not None:
            try:
                summary = igdb.facts(json.loads(r["igdb_data"] or "{}"))["summary"]
            except ValueError:
                summary = ""
            if summary and text == f"{summary}\n\n{IGDB_CREDIT}":
                src = {"igdb": r["igdb_game"]}
        if src is None:
            continue
        had["desc"] = {"text": text, **src}
        keep.append((r["key"], r["sig"] if r["sig"] is not None else "", json.dumps(had, ensure_ascii=False),
                     r["pictures"] or "{}", r["at"] if r["at"] is not None else time.time()))
    store.many("INSERT OR REPLACE INTO written(key, sig, wrote, pictures, at) VALUES(?,?,?,?,?)", keep)
    store.set_setting("written_adopted", True)
    return len(keep)


# -- credits from an earlier wrong match -----------------------------------------------------

CREDIT_TAGS = ("developer", "publisher", "genre", "releasedate")
OLD_AT_LEAST = 2  # credits an earlier match must give word for word before a game is listed
OLD_SQL = """SELECT g.key, g.system, g.developer, g.publisher, g.genre, g.released, m.qid, m.candidates,
                    i.fetched_at AS item_at, w.wrote
             FROM games g JOIN written w ON w.key = g.key JOIN matches m ON m.key = g.key
             LEFT JOIN items i ON i.qid = m.qid
             WHERE g.hidden = 0 AND m.candidates NOT IN ('', '[]')
                   AND (g.developer != '' OR g.publisher != '' OR g.genre != '' OR g.released != '')"""


def _as_written(g: dict) -> dict[str, str]:
    """A game's credits as the gamelist holds them: {tag: text}, its release date as Liner Notes writes
    one (a date in another form, or a year alone, was never Liner Notes')."""
    out = {tag: g[TEXT_TAGS[tag]] for tag in CREDIT_TAGS[:3] if g.get(TEXT_TAGS[tag])}
    if es_date(g.get("released") or ""):
        out["releasedate"] = es_date(g["released"])
    return out


def _unrecorded(g: dict) -> dict[str, str]:
    """Credits in a game's gamelist with no record of who wrote them: Liner Notes' from before it kept
    one (``written.wrote``), or a scraper's."""
    had = wrote(g)
    return {tag: text for tag, text in _as_written(g).items() if tag not in had}


def _given(credits: dict, theirs: dict, now: dict) -> dict:
    """Of a game's unrecorded `credits`, those an earlier match's (`theirs`, {tag: text}) gives word
    for word and the game's match now doesn't: what Liner Notes would have written for that match.
    Nothing unless OLD_AT_LEAST of them agree and none that match gives says otherwise (a scraper's
    credits for a sequel by the same studio rarely agree on the genre and the day too)."""
    out = {}
    for tag, text in credits.items():
        if not theirs.get(tag):
            continue
        if theirs[tag] != text:
            return {}
        if now.get(tag) != text:
            out[tag] = text
    return out if len(out) >= OLD_AT_LEAST else {}


def _gamelist_form(fields: dict) -> dict:
    """wikidata_fields or igdb.facts as the gamelist holds them: {tag: text}."""
    out = {tag: fields[TEXT_TAGS[tag]] for tag in CREDIT_TAGS[:3] if fields.get(TEXT_TAGS[tag])}
    if es_date(fields.get("released") or ""):
        out["releasedate"] = es_date(fields["released"])
    return out


def _old_state(store) -> dict:
    state = store.setting("old_credits")
    return state if isinstance(state, dict) and isinstance(state.get("games"), dict) else {"games": {}}


def find_old_credits(store) -> int:
    """The games whose gamelist may still hold credits Liner Notes wrote for an earlier, wrong match,
    before it kept a record of what it wrote: their developer, publisher, genre or release day, with
    no record, are word for word what one of the game's near names on Wikidata (the matcher's
    candidates, among them any item it was matched to by mistake) gives, and its item now doesn't.
    That can't prove whose they are (a scraper may have written the same), so nothing is changed:
    the games are listed for the owner (``old_credits``), who takes them out or keeps them
    (``settle_old_credits``). Looked for again once a match moves or a new item is read (not when one
    is read again: that is every week). Returns how many are listed."""
    state = _old_state(store)
    seen = [store.one("SELECT MAX(matched_at) AS t FROM matches")["t"] or 0,
            store.one("SELECT COUNT(*) AS n FROM items")["n"]]
    if state.get("seen") == seen:
        return 0
    rows = []
    for r in store.all(OLD_SQL):
        if r["qid"] and not r["item_at"]:
            continue  # its item isn't read yet: what it gives is not known
        credits = _unrecorded(r)
        if len(credits) < OLD_AT_LEAST:
            continue
        try:
            others = [c["qid"] for c in json.loads(r["candidates"]) if c.get("qid") and c["qid"] != r["qid"]]
        except (ValueError, TypeError, KeyError):
            continue
        if others:
            rows.append((r, credits, others))
    want = sorted({q for _r, _c, others in rows for q in others} | {r["qid"] for r, _c, _o in rows if r["qid"]})
    raws: dict[str, dict] = {}
    for i in range(0, len(want), 500):
        batch = want[i:i + 500]
        for it in store.all(f"""SELECT qid, label, json_extract(facts, '$.facts') AS f FROM items
                                WHERE qid IN ({','.join('?' * len(batch))})""", batch):
            try:
                raw = json.loads(it["f"] or "{}")
            except ValueError:
                continue
            if isinstance(raw, dict):
                raws[it["qid"]] = {"label": it["label"] or it["qid"],
                                   "raw": {p: raw[p] for p in FIELD_PROPS if isinstance(raw.get(p), list)}}
    labels = _labels(store, [v["raw"] for v in raws.values()])
    kept = store.setting("old_credits_kept") or {}
    games = {k: v for k, v in state["games"].items() if "igdb" in v}  # an old IGDB match can't be found again
    for r, credits, others in rows:
        now = _gamelist_form(_fields(raws[r["qid"]]["raw"], labels, r["system"])) if r["qid"] in raws else {}
        best = {}
        for q in others:
            if q not in raws or kept.get(r["key"]) == q:
                continue
            given = _given(credits, _gamelist_form(_fields(raws[q]["raw"], labels, r["system"])), now)
            if len(given) > len(best.get("tags", ())):
                best = {"qid": q, "label": raws[q]["label"], "tags": given}
        if best:
            games[r["key"]] = best
    store.set_setting("old_credits", {"seen": seen, "games": games})
    return len(games)


def note_old_igdb(store, rows: list[dict]) -> int:
    """Before IGDB matches made through a Wikidata item the game no longer has are made again
    (igdb.stale_matches), list the games whose unrecorded credits are word for word that IGDB game's,
    as ``find_old_credits`` lists those of an earlier Wikidata item: once the match is made again,
    nothing is left to tell. Returns how many were listed."""
    state = _old_state(store)
    kept = store.setting("old_credits_kept") or {}
    listed = 0
    for r in rows:
        if r["key"] in state["games"] or kept.get(r["key"]) == f"igdb:{r['game']}":
            continue
        try:
            old = igdb.facts(json.loads(r["data"] or "{}"))
        except ValueError:
            continue
        g = store.one("""SELECT g.key, g.system, g.developer, g.publisher, g.genre, g.released, m.qid, w.wrote
                         FROM games g JOIN written w ON w.key = g.key LEFT JOIN matches m ON m.key = g.key
                         WHERE g.key = ?""", (r["key"],))
        if not g:
            continue
        given = _given(_unrecorded(g), _gamelist_form(old), _gamelist_form(wikidata_fields(store, g)))
        if given:
            state["games"][r["key"]] = {"igdb": r["game"], "label": r["igdb_name"] or f"IGDB game {r['game']}",
                                        "tags": given}
            listed += 1
    if listed:
        store.set_setting("old_credits", state)
    return listed


def old_credits(store, key: str | None = None) -> list[dict]:
    """The games listed by ``find_old_credits`` and ``note_old_igdb`` that still hold what was found
    (the owner may have changed it since): [{key, name, system, label: the earlier match's name,
    tags: {tag: text}}], or only `key`'s."""
    listed = _old_state(store)["games"]
    if key is not None:
        listed = {key: listed[key]} if key in listed else {}
    if not listed:
        return []
    out = []
    keys = sorted(listed)
    for i in range(0, len(keys), 500):
        batch = keys[i:i + 500]
        for g in store.all(f"""SELECT g.key, g.name, g.system, g.developer, g.publisher, g.genre, g.released,
                                      w.wrote, ig.game AS igdb_game
                               FROM games g JOIN written w ON w.key = g.key LEFT JOIN igdb ig ON ig.key = g.key
                               WHERE g.hidden = 0 AND g.key IN ({','.join('?' * len(batch))})""", batch):
            src = listed[g["key"]]
            if "igdb" in src and g["igdb_game"] == src["igdb"]:
                continue  # matched to that IGDB game again: by its name, so it is the game's
            now = _unrecorded(g)
            tags = {t: text for t, text in (src.get("tags") or {}).items() if now.get(t) == text}
            if tags:
                out.append({"key": g["key"], "name": g["name"], "system": g["system"],
                            "system_name": systems.display(g["system"]), "label": src.get("label") or "",
                            "from": "igdb" if "igdb" in src else "wikidata", "tags": tags})
    out.sort(key=lambda g: (g["system_name"].lower(), g["name"].lower()))
    return out


def settle_old_credits(store, keys: list[str], take: bool) -> int:
    """The owner's word on listed games (``old_credits``): `take`, their credits are Liner Notes' from
    the earlier match, recorded as written for it so the next write replaces them with what the
    game's match gives now, or takes them out (``stale``), while the gamelist still says them; else
    they are the game's own and stay, never listed again for that match. Returns how many."""
    state = _old_state(store)
    shown = {g["key"]: g for g in old_credits(store) if g["key"] in set(keys)}
    kept = store.setting("old_credits_kept") or {}
    rows = []
    for key, g in shown.items():
        src = state["games"].pop(key)
        if take:
            had = wrote(store.one("SELECT wrote FROM written WHERE key = ?", (key,)) or {})
            origin = {"igdb": src["igdb"]} if "igdb" in src else {"qid": src["qid"]}
            for tag, text in g["tags"].items():
                had[tag] = {"text": text, **origin}
            rows.append((json.dumps(had, ensure_ascii=False), key))
        else:
            kept[key] = f"igdb:{src['igdb']}" if "igdb" in src else src["qid"]
    store.many("UPDATE written SET wrote = ? WHERE key = ?", rows)
    store.set_setting("old_credits", state)
    store.set_setting("old_credits_kept", kept)
    return len(shown)


def to_match(store, games: list[dict], redo: list[dict] = ()) -> list[dict]:
    """Of `games`, those lacking pictures that IGDB should be asked about now, and the games whose
    match came through a Wikidata item they no longer have (`redo`, igdb.stale_matches), with their
    item's facts."""
    now = time.time()
    want = [g for g in games if lacks_pictures(g) and igdb.due(
        {"game": g["igdb_game"], "tried_at": g["igdb_at"]} if g["igdb_at"] else None, g["item_at"], now)]
    asked = {g["key"] for g in want}
    want += [r for r in redo if r["key"] not in asked]
    if not want:
        return []
    facts = {}
    qids = sorted({g["qid"] for g in want if g["qid"]})
    for i in range(0, len(qids), 500):
        batch = qids[i:i + 500]
        for r in store.all(f"SELECT qid, facts FROM items WHERE qid IN ({','.join('?' * len(batch))})", batch):
            facts[r["qid"]] = r["facts"]
    return [{**g, "facts": facts.get(g["qid"])} for g in want]


# -- history --------------------------------------------------------------------------------

def article_text(store, title: str | None) -> str:
    """An article's lead as a gamelist description: plain paragraphs, cut at a paragraph near
    LEAD_MAX characters, and the credit Wikipedia's licence asks for."""
    if not title:
        return ""
    row = store.one("SELECT lead FROM articles WHERE title = ?", (title,))
    text = gems._plain(row["lead"]) if row else ""
    if not text:
        return ""
    kept: list[str] = []
    for para in text.split("\n"):
        if kept and sum(len(p) + 2 for p in kept) + len(para) > LEAD_MAX:
            break
        kept.append(para)
    body = "\n\n".join(kept)
    if len(body) > LEAD_MAX:
        body = body[:LEAD_MAX].rsplit(" ", 1)[0] + "…"
    return f"{body}\n\n{CREDIT.format(title=title)}"


def wikidata_fields(store, g: dict) -> dict:
    """Developer, publisher, genre and a release day from the game's Wikidata item, as the gamelist
    writes them; only those Wikidata has."""
    if not g.get("qid"):
        return {}
    row = store.one("SELECT facts FROM items WHERE qid = ?", (g["qid"],))
    try:
        raw = (json.loads(row["facts"] or "{}") if row else {}).get("facts", {})
    except ValueError:
        return {}
    return _fields(raw, _labels(store, [raw]), g["system"])


FIELD_PROPS = ("P178", "P123", "P136", "P577")  # developer, publisher, genre, publication date


def _labels(store, raws: list[dict]) -> dict[str, str]:
    """The labels of the companies and genres `raws` (items' facts) name."""
    ids = sorted({v["id"] for raw in raws for p in FIELD_PROPS[:3] for v in raw.get(p, []) if "id" in v})
    out = {}
    for i in range(0, len(ids), 500):
        batch = ids[i:i + 500]
        out.update({r["qid"]: r["label"] for r in store.all(
            f"SELECT qid, label FROM labels WHERE qid IN ({','.join('?' * len(batch))})", batch) if r["label"]})
    return out


def _fields(raw: dict, labels: dict[str, str], system: str) -> dict:
    """wikidata_fields, for an item's facts and the labels they name."""
    def named(prop: str) -> str:
        return ", ".join(dict.fromkeys(labels[v["id"]] for v in raw.get(prop, []) if v.get("id") in labels))
    out = {"developer": named("P178"), "publisher": named("P123")}
    genre = named("P136")
    out["genre"] = genre[:1].upper() + genre[1:]
    sysdef = systems.get(system)
    here = set(sysdef.platforms) if sysdef else set()
    days = [v["date"] for v in raw.get("P577", []) if len(v.get("date") or "") == 10]
    on_system = [v["date"] for v in raw.get("P577", []) if len(v.get("date") or "") == 10 and v.get("platform") in here]
    out["released"] = min(on_system or days or [""])
    return {k: v for k, v in out.items() if v}


def es_date(day: str) -> str:
    """'1992-09-01' as EmulationStation writes it; '' for anything not known to the day."""
    return f"{day[:4]}{day[5:7]}{day[8:10]}T000000" if len(day) == 10 and day[4] == day[7] == "-" else ""


# -- pictures -------------------------------------------------------------------------------

@dataclass
class Fill:
    """What one game's gamelist entry gets: fields (tag -> text) and pictures (paths in the system
    folder, written already)."""
    path: str  # the game, relative to its system folder
    name: str
    fields: dict = field(default_factory=dict)
    cover: str = ""
    shots: list = field(default_factory=list)
    sources: dict = field(default_factory=dict)  # tag -> {"qid": ...} or {"igdb": ...}, what each field came from
    replace: dict = field(default_factory=dict)  # tag -> the text Liner Notes wrote there for an old match
    # What apply did: the text tags it wrote ({tag: text}), and those no longer Liner Notes' own
    # (taken out, or changed in the gamelist since they were written).
    put: dict = field(default_factory=dict)
    let_go: set = field(default_factory=set)
    pictures: dict = field(default_factory=dict)  # name -> where it came from, for each picture written
    unput: dict = field(default_factory=dict)  # name -> the sha1 it was written with: pictures to take out
    rest: list = field(default_factory=list)  # the screenshots the game keeps, for the tags a frame leaves

    def empty(self) -> bool:
        return not (self.fields or self.cover or self.shots or self.replace or self.unput)


def _free(images: Path, stem: str, what: str, ext: str) -> Path:
    """A name in images/ that no picture has, whatever its type: <stem>-<what><ext>, then with 2, 3...
    after <what>, so the pictures of a game number on from those it has."""
    n = 1
    while True:
        base = f"{stem}-{what}{n if n > 1 else ''}"
        if not any((images / (base + e)).exists() for e in library.IMAGE_EXT | {ext}):
            return images / (base + ext)
        n += 1


def _digest(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def _ours(p: Path, digest: str) -> bool:
    """Whether the file still holds the bytes Liner Notes wrote there."""
    try:
        return p.is_file() and _digest(p.read_bytes()) == digest
    except OSError:
        return False


def _put(images: Path, stem: str, what: str, data: bytes, ext: str) -> str:
    images.mkdir(parents=True, exist_ok=True)
    dest = _free(images, stem, what, ext)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return f"images/{dest.name}"


def _copy(images: Path, stem: str, what: str, src: Path) -> tuple[str, bytes]:
    """`src` copied in under a free name: (that name, the bytes it holds)."""
    data = src.read_bytes()
    return _put(images, stem, what, data, src.suffix.lower()), data


class Pictures:
    """Fetches IGDB's pictures, one every IGDB_GAP seconds. `get(url)` returns the bytes (igdb.get)."""

    def __init__(self, get=igdb.get, sleep=time.sleep, clock=time.time, stop=None):
        self.get, self.sleep, self.clock, self.stop = get, sleep, clock, stop
        self._last = 0.0
        self.fetched = 0

    def fetch(self, urls: list[str]) -> tuple[bytes, str] | None:
        """The first of `urls` that gives a picture a handheld shows (bytes, extension), or None.
        A failure that passes is raised: the run stops and tries again later."""
        for url in urls:
            if self.stop is not None and self.stop.is_set():
                raise igdb.Stopped()
            wait = igdb.IMAGE_GAP - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
            self._last = self.clock()
            try:
                data = self.get(url)
            except igdb.TooLarge:
                continue
            except Exception as e:
                if igdb.transient(e):
                    raise
                continue  # 404 and the like: this size isn't there
            ext = igdb.kind_of(data)
            if ext:
                self.fetched += 1
                return data, ext
        return None


def plan(store, g: dict, sdir: Path, art_root: Path, pictures: Pictures | None,
         folder: Path | None = None) -> Fill:
    """``_plan``, whose pictures are taken back when it fails half way (IGDB out of reach, a stop)."""
    fill = Fill(path=g["path"], name=g["name"])
    try:
        return _plan(store, g, sdir, art_root, pictures, folder, fill)
    except BaseException:
        discard(sdir, [fill])
        raise


def _plan(store, g: dict, sdir: Path, art_root: Path, pictures: Pictures | None,
          folder: Path | None, fill: Fill) -> Fill:
    """What to write for one game, its pictures already saved in `sdir`/images. `pictures` None: no
    IGDB (not set up). `folder` is Picture Disc's, for the game's ``takes`` (todo)."""
    rel = g["path"]
    is_dir = (sdir / rel).is_dir()
    stem = PurePosixPath(rel).name if is_dir else PurePosixPath(rel).stem
    written = pictures_of(g)
    try:
        shown = {g["cover"], *json.loads(g["screenshots"] or "[]")}
    except ValueError:
        shown = {g["cover"]}
    taken = []
    for name in g.get("gone") or ():
        src = written.get(name) or {}
        igdb_s = src.get("from") == "igdb"
        if not _ours(sdir / name, src.get("hash", "")) or igdb_s and f"{g['folder']}/{name}" not in shown:
            # Changed since, or (IGDB's) no longer the game's in the library as read (by a tag, or by
            # its name next to the game's): the owner's now, let go.
            fill.unput[name] = ""
            continue
        fill.unput[name] = src["hash"]
        taken.append(name)
    g["gone"] = taken  # only those really coming out leave a gap to fill
    if fill.unput:
        try:
            kept = json.loads(g["screenshots"] or "[]")
        except ValueError:
            kept = []
        lead = f"{g['folder']}/"
        fill.rest = [s[len(lead):] for s in kept if s.startswith(lead) and s not in _gone_paths(g)]
    ig = {}
    if pictures is not None and g.get("igdb_game"):
        row = store.one("SELECT data FROM igdb WHERE key = ?", (g["key"],))
        try:
            ig = json.loads(row["data"]) if row else {}
        except ValueError:
            ig = {}
    from_igdb = igdb.facts(ig) if ig else {}
    had = wrote(g)
    for tag in stale(g):
        fill.replace[tag] = had[tag]["text"]
    gap = {tag: not g[col] or tag in fill.replace for tag, col in TEXT_TAGS.items()}
    by_wd, by_igdb = {"qid": g.get("qid")}, {"igdb": g.get("igdb_game")}
    if gap["desc"]:
        text = article_text(store, g.get("enwiki")) if g.get("revid") else ""
        if text:
            fill.fields["desc"], fill.sources["desc"] = text, by_wd
        elif from_igdb.get("summary"):
            fill.fields["desc"], fill.sources["desc"] = f"{from_igdb['summary']}\n\n{IGDB_CREDIT}", by_igdb
    wd = wikidata_fields(store, g)
    for tag in ("developer", "publisher", "genre"):
        if gap[tag] and (wd.get(tag) or from_igdb.get(tag)):
            fill.fields[tag] = wd.get(tag) or from_igdb[tag]
            fill.sources[tag] = by_wd if wd.get(tag) else by_igdb
    if gap["releasedate"]:
        day = es_date(wd.get("released") or "")
        if day:
            fill.fields["releasedate"], fill.sources["releasedate"] = day, by_wd
        elif es_date(from_igdb.get("released") or ""):
            fill.fields["releasedate"] = es_date(from_igdb["released"])
            fill.sources["releasedate"] = by_igdb
    images = sdir / "images"
    art = g.get("art") or {}

    def local(kind: str) -> Path | None:
        p = Path(art_root) / art[kind] if art.get(kind) else None
        return p if p is not None and p.is_file() else None

    def take(kind: str) -> Path | None:
        """The path of the game's first take of this kind (a pressing's rank 1), when its picture is here."""
        t = next((t for t in g.get("takes") or () if t["kind"] == kind), None)
        p = frames.path(folder, t) if t is not None and folder is not None else None
        return p if p is not None and p.is_file() else None

    def keep(name: str, data: bytes, src: dict) -> str:
        fill.pictures[name] = {**src, "hash": _digest(data)}
        return name

    def from_take(kind: str) -> str:
        t = next(t for t in g["takes"] if t["kind"] == kind)
        name, data = _copy(images, stem, "screenshot", take(kind))
        return keep(name, data, {"from": "frame", "system": g["system"], "listed": t["system"],
                                 "sha1": t["sha1"], "take": t["take"], "kind": kind})

    def from_libretro(kind: str, what: str) -> str:
        name, data = _copy(images, stem, what, local(kind))
        return keep(name, data, {"from": "libretro", "kind": kind})

    def from_igdb(what: str, got: tuple[bytes, str]) -> str:
        return keep(_put(images, stem, what, *got), got[0], {"from": "igdb", "igdb": g.get("igdb_game")})
    if lacks_cover(g):
        got = pictures.fetch([igdb.cover_url(ig["cover"]["image_id"])]) \
            if pictures is not None and (ig.get("cover") or {}).get("image_id") else None
        if got:
            fill.cover = from_igdb("boxart", got)
        elif local("box"):
            fill.cover = from_libretro("box", "boxart")
    if lacks_shots(g):
        # Picture Disc's frames come before libretro's: a take stands in for its snap and title screen.
        if take("snap"):
            fill.shots.append(from_take("snap"))
        elif local("snap"):
            fill.shots.append(from_libretro("snap", "screenshot"))
        title = take("title") or local("title")
        if pictures is not None:
            room = SHOTS - (1 if title else 0)  # the title screen keeps the last place
            for s in (ig.get("screenshots") or []):
                if len(fill.shots) >= room:
                    break
                got = pictures.fetch(igdb.shot_urls(s["image_id"])) if s.get("image_id") else None
                if got:
                    fill.shots.append(from_igdb("screenshot", got))
        if title and len(fill.shots) < SHOTS:
            fill.shots.append(from_take("title") if take("title") else from_libretro("title", "screenshot"))
    else:
        # A frame taken out of a game that keeps other screenshots: the next take of its kind, else
        # libretro's picture of the kind, in its place.
        for kind in [k for k in frames.KINDS[::-1] if k in {(written.get(n) or {}).get("kind") for n in taken}]:
            if take(kind):
                fill.shots.append(from_take(kind))
            elif local(kind):
                fill.shots.append(from_libretro(kind, "screenshot"))
    return fill


# -- the gamelist ---------------------------------------------------------------------------

class Unreadable(Exception):
    """A gamelist.xml that isn't XML: left alone rather than written over."""


def _text(el: ET.Element, tag: str) -> str:
    v = el.findtext(tag)
    return v.strip() if v else ""


NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")  # characters XML 1.0 can't hold


def _parse(gl: Path) -> ET.ElementTree:
    """A gamelist with its owner's comments."""
    return ET.parse(gl, ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True)))


def discard(sdir: Path, fills: list[Fill]) -> None:
    """Take back the pictures `plan` saved for a gamelist that could not be written."""
    for f in fills:
        for name, src in f.pictures.items():
            if _ours(sdir / name, src["hash"]):
                (sdir / name).unlink(missing_ok=True)


def _set(el: ET.Element, tag: str, value: str) -> None:
    sub = el.find(tag)
    if sub is None:
        sub = ET.SubElement(el, tag)
    sub.text = value


def _names_file(sdir: Path, el: ET.Element, tag: str) -> bool:
    rel = library._inside(_text(el, tag))
    return bool(rel) and (sdir / rel).is_file()


def apply(sdir: Path, fills: list[Fill]) -> int:
    """Write `fills` into the system folder's gamelist.xml, filling only what is empty there.
    Returns how many entries changed. Raises ``Unreadable`` for a gamelist that isn't XML."""
    fills = [f for f in fills if not f.empty()]
    for f in fills:
        f.fields = {tag: NOT_XML.sub("", text) for tag, text in f.fields.items()}
    if not fills:
        return 0
    gl = sdir / "gamelist.xml"
    with LOCK:
        mode = None
        if gl.is_file():
            try:
                tree = _parse(gl)
            except (ET.ParseError, ValueError, LookupError) as e:
                raise Unreadable(f"{gl}: {e}") from e
            root = tree.getroot()
            mode = gl.stat().st_mode & 0o777
        else:
            root = ET.Element("gameList")
            tree = ET.ElementTree(root)
        entries = {}
        for el in root.iter("game"):
            rel = library.entry_path(_text(el, "path"), sdir)
            if rel:
                entries.setdefault(rel, el)
        changed = 0
        doomed: list[Path] = []
        for f in fills:
            el = entries.get(f.path)
            before = ET.tostring(el) if el is not None else None
            # The pictures to take out first, so their slots read as empty below: only a file still
            # holding the bytes written, and only the tags that name it. Either way, no longer kept.
            took = False
            for name, digest in f.unput.items():
                if not digest or not _ours(sdir / name, digest):
                    continue  # changed or gone since: not Liner Notes' to take
                doomed.append(sdir / name)
                took = True
                for tag in PICTURE_TAGS if el is not None else ():
                    for sub in el.findall(tag):
                        if library._inside((sub.text or "").strip()) == name:
                            el.remove(sub)
            if el is None and not (f.fields or f.cover or f.shots):
                f.let_go |= set(f.replace)  # its entry is gone: nothing of Liner Notes' is left to undo
                changed += took
                continue
            if el is None:
                el = ET.SubElement(root, "game")
                _set(el, "path", f"./{f.path}")
                _set(el, "name", f.name)
                entries[f.path] = el
            for tag, old in f.replace.items():
                now = _text(el, tag)
                if now != old.strip():
                    f.let_go.add(tag)  # changed since: the owner's now (or already empty: filled below)
                elif tag in f.fields:
                    _set(el, tag, f.fields[tag])
                    f.put[tag] = f.fields[tag]
                else:
                    el.remove(el.find(tag))
                    f.let_go.add(tag)
            for tag, value in f.fields.items():
                if not _text(el, tag):
                    _set(el, tag, value)
                    f.put[tag] = value
                    f.let_go.discard(tag)
            cover = f"./{f.cover}" if f.cover else ""
            if cover:
                for tag in COVER_TAGS:
                    if not _names_file(sdir, el, tag):
                        _set(el, tag, cover)
            if f.shots:
                first = f"./{f.shots[0]}"
                # <image> is the big picture of a game view: a screen from the game, not the box.
                shown = library._inside(_text(el, "image"))
                boxes = {library._inside(_text(el, t)) for t in COVER_TAGS} - {None}
                if not _names_file(sdir, el, "image") or shown in boxes:
                    _set(el, "image", first)
                if not _names_file(sdir, el, "screenshot"):
                    _set(el, "screenshot", first)
            elif cover and not _names_file(sdir, el, "image"):
                _set(el, "image", cover)
            elif took and f.rest:  # a frame taken out with nothing new for its tags: a screen the game keeps
                for tag in ("image", "screenshot"):
                    if not _names_file(sdir, el, tag):
                        _set(el, tag, f"./{f.rest[0]}")
            if took or ET.tostring(el) != before:
                changed += 1
        if not changed:
            return 0
        _save(tree, gl, mode)
        for p in doomed:  # after the gamelist stops naming them
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass  # the gamelist is written: what `fills` brought is in it
        return changed


def _save(tree: ET.ElementTree, gl: Path, mode: int | None) -> None:
    """Write a gamelist whole: to a temporary file, given the old one's mode, renamed into place."""
    gl = Path(os.path.realpath(gl))  # through a symlink: the file it names, not the link
    ET.indent(tree, space="\t")
    tmp = gl.with_name(gl.name + ".part")
    try:
        with open(tmp, "wb") as f:
            f.write(b'<?xml version="1.0"?>\n')  # as scrapers write it
            tree.write(f, encoding="utf-8", xml_declaration=False)
            f.write(b"\n")
        if mode is not None and stat.S_IMODE(tmp.stat().st_mode) != mode:
            try:
                os.chmod(tmp, mode)
            except PermissionError:
                # A ZFS dataset with aclmode=restricted (TrueNAS) refuses chmod: there the
                # folder's inherited ACL, not the mode, decides who may read the new file.
                pass
        os.replace(tmp, gl)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def drop_rough_days(store, roots: dict[str, Path]) -> int:
    """Take out of the gamelists the release dates written from IGDB before Liner Notes asked how
    well IGDB knows them: a release known only to the year is dated 31 December, which a front end
    shows as that day. A date goes only while it is still IGDB's, IGDB now says it isn't a day, and
    Wikidata doesn't give the same day. Needs the matches read with ``release_dates``
    (igdb.refresh). Returns how many dates were taken out; their folders are read again."""
    rows = store.all("""SELECT g.key, g.library, g.folder, g.system, g.path, g.released, m.qid, i.data
                        FROM games g JOIN igdb i ON i.key = g.key LEFT JOIN matches m ON m.key = g.key
                        WHERE i.game IS NOT NULL AND g.released != ''""")
    groups: dict[tuple[str, str], dict[str, str]] = {}
    for r in rows:
        if r["library"] not in roots:
            continue
        try:
            data = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        rough = igdb.first_day(data)
        if ("release_dates" not in data or not rough or r["released"] != rough
                or igdb.facts(data)["released"] == rough or wikidata_fields(store, dict(r)).get("released") == rough):
            continue
        groups.setdefault((r["library"], r["folder"]), {})[r["path"]] = es_date(rough)
    dropped = 0
    for (lib, folder), dates in sorted(groups.items()):
        n = _drop_dates(roots[lib] / folder, dates)
        if n:
            dropped += n
            library.save(store, lib, roots[lib], folders=[folder])
    return dropped


def _drop_dates(sdir: Path, dates: dict[str, str]) -> int:
    """Remove ``releasedate`` from the entries of `dates` ({game path: date}) that still say that date."""
    gl = sdir / "gamelist.xml"
    if not gl.is_file():
        return 0
    with LOCK:
        try:
            tree = _parse(gl)
        except (ET.ParseError, ValueError, LookupError):
            return 0
        dropped = 0
        for el in tree.getroot().iter("game"):
            rel = library._inside(_text(el, "path"))
            sub = el.find("releasedate")
            if rel in dates and sub is not None and (sub.text or "").strip() == dates[rel]:
                el.remove(sub)
                dropped += 1
        if dropped:
            _save(tree, gl, gl.stat().st_mode & 0o777)
        return dropped


def remember(store, done: list[tuple[dict, Fill]]) -> None:
    """Each game written (or found to have nothing to write), with the fill `apply` took: its sig, the
    text it holds that Liner Notes wrote and where that came from, and the pictures it wrote (less
    the frames taken out, or let go as changed since)."""
    now = time.time()
    rows = []
    for g, f in done:
        had = wrote(g)
        for tag in f.let_go:
            had.pop(tag, None)
        for tag, text in f.put.items():
            had[tag] = {"text": text, **f.sources.get(tag, {"qid": g.get("qid")})}
        pics = pictures_of(g)
        for name in f.unput:
            pics.pop(name, None)
        pics.update(f.pictures)
        rows.append((g["key"], g["new_sig"], json.dumps(had, ensure_ascii=False),
                     json.dumps(pics, ensure_ascii=False, sort_keys=True), now))
    store.many("INSERT OR REPLACE INTO written(key, sig, wrote, pictures, at) VALUES(?,?,?,?,?)", rows)
