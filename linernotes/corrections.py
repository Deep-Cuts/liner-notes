"""Corrections: what someone says Liner Notes has wrong about a game, kept apart from the sources
and applied over them (docs/design/corrections.md).

A correction names a game by IDs every install shares: its system and its Wikidata item ('Q7798922'),
or one of its dumps ('sha1:' and 40 hex digits; a dump-only game by the least of its dumps' sha1, the
one its page key is cut from, dumps.ref). Each is yours (made here) or the shared list's; yours win.

The sources are never written over. ``apply`` runs at the end of every write that reads them again
(a catalogue read, history.refresh_catalog; a dump build, dumps._keep; a join, dumps.link) and after
each save or undo, inside the same transaction, so no page sees an uncorrected row. It first puts
back every value a correction replaced (``catalog.fixed``), then writes the corrected ones again and
records what they replaced, so it can run any number of times.

Corrections to Wikidata games (``apply_catalog``): ``not_on`` (the game never came out on the
system: ``catalog.kind = 'elsewhere'``, which every query that offers games leaves out), ``kind``,
``name`` and ``year``. Corrections to dumps, named by sha1: ``same`` and ``apart`` regroup them
(``apply_groups``: a dump keeps the clone group its lists gave it in ``dumps.grp``, so they can be
put back), ``kind``, ``name`` and ``year`` set what its game is called (``apply_titles``, with
``titles.fixed`` as catalog.fixed), and ``is`` (a dump is that Wikidata game) and ``same`` on two
items (one game here) are applied inside the join itself (``apply_joins``, called by dumps.link
before it marks what is dumped). Saving, undoing or reading one of those marks the system's dumps
for joining again (``dump_state.linked_at``), which the service does at once in the background.

A ``picture`` correction says a Picture Disc frame of a dump is wrong (frames.py): one of its takes,
or every take of a kind ("none of these"). It is yours only: the shared list refuses it, and nothing
is applied to the database. frames.py leaves the takes it names out wherever frames show
(``pictures``); the frame itself stays on disk, so Undo brings it back.

Share (``share``) never edits anything either: it drafts what a correction says for the source that
has it wrong, to open in the user's own browser and account (section 6 of the design). A picture's
goes to Picture Disc's wrong-frame form.
"""

from __future__ import annotations

import calendar
import collections
import json
import re
import shutil
import time
import urllib.error
import urllib.parse
import weakref
from pathlib import Path

from . import adult, boxart, library, names, newitem, systems

# The kinds of correction, by what they name: a Wikidata game (qid) or a dump (sha1).
KINDS = ("not_on", "kind", "name", "year", "is", "same", "apart", "picture", "adult")
CATALOG_KINDS = ("not_on", "kind", "name", "year")  # on a qid: apply_catalog
GROUP_KINDS = ("same", "apart")  # on a sha1: apply_groups
TITLE_KINDS = ("kind", "name", "year")  # on a sha1: apply_titles
JOIN_KINDS = ("is", "same")  # is on a sha1, same on a qid: apply_joins, inside dumps.link
# What `kind` may say a game is, and the catalog.kind each writes ('' is a game as sold).
GAME_KINDS = {"sold": "", "hack": "hack", "bootleg": "bootleg", "homebrew": "homebrew",
              "unreleased": "unreleased", "unlicensed": "unlicensed", "aftermarket": "aftermarket",
              "not_game": "not_game"}
# And the titles.kind each writes on a dump's game (the lists say pirate for a bootleg, proto for
# a game never released).
DUMP_GAME_KINDS = {"sold": "", "hack": "hack", "bootleg": "pirate", "homebrew": "homebrew",
                   "unreleased": "proto", "unlicensed": "unlicensed", "aftermarket": "aftermarket",
                   "not_game": "not_game"}
ELSEWHERE = "elsewhere"  # catalog.kind of a game that never came out on the system
FIELD = {"not_on": "kind", "kind": "kind", "name": "label", "year": "year"}  # the column each writes
APART = "apart:"  # titles.grp of a game an apart correction made: 'apart:' and the dump's sha1
QID_RE = re.compile(r"Q[1-9]\d{0,11}")
SHA1_RE = re.compile(r"sha1:[0-9a-f]{40}")
FIRST_YEAR = 1947  # the cathode-ray tube amusement device
# A picture correction's value: one mark a wrong frame, '<kind>:<take>:<reason>', sorted and joined by
# spaces; the take is 16 hex digits, or '*' for every take of that kind (none of them fits). The
# reasons are Picture Disc's (takes.REASONS) that a person gives, as its wrong-frame form lists them.
FRAME_KINDS = ("title", "snap")
FRAME_REASONS = ("wrong", "boot", "text", "story", "blank", "title", "other")
FRAME_MARK_RE = re.compile(r"(title|snap):([0-9a-f]{16}|\*):(" + "|".join(FRAME_REASONS) + ")")
FRAME_MARKS = 40  # marks in one correction at most: far more takes than a game has
SAID = {"hack": "a hack", "bootleg": "a bootleg", "homebrew": "homebrew", "unreleased": "never released",
        "unlicensed": "unlicensed", "aftermarket": "an aftermarket release", "not_game": "not a game",
        "sold": "a game that was sold"}


def check(system: str, kind: str, subject: str, value) -> str:
    """The correction's value as it is stored, or ValueError saying what is wrong with it. A
    Wikidata game may be said not to be on the system, of another kind, name or year, or the
    same game as another item; a dump may be said to be a Wikidata game (is), the same game as
    another dump, a game apart from the rest of its clone group, or of another kind, name or year."""
    if kind == "picture":  # a frame of a dump: any system Picture Disc captures
        if not systems.get(system):
            raise ValueError("Not a system Liner Notes knows.")
        if not SHA1_RE.fullmatch(subject or ""):
            raise ValueError("Name the dump: 'sha1:' and its 40 hex digits.")
        return picture_value(value)
    if kind == "adult":
        if not systems.get(system):
            raise ValueError("Not a system Liner Notes knows.")
        if not (QID_RE.fullmatch(subject or "") or SHA1_RE.fullmatch(subject or "")):
            raise ValueError("Not a Wikidata item or a dump.")
        value = "" if value is None else str(value).strip()
        if value not in ("0", "1"):
            raise ValueError("An adult correction takes '1' or '0'.")
        return value
    if not systems.get(system) or not systems.get(system).platforms:
        raise ValueError("Not a system Liner Notes reads a catalogue for.")
    if kind not in KINDS:
        raise ValueError("Not a kind of correction: " + str(kind)[:40])
    qid, sha = QID_RE.fullmatch(subject or ""), SHA1_RE.fullmatch(subject or "")
    if not (qid or sha):
        raise ValueError("Not a Wikidata item or a dump.")
    if kind == "not_on" and not qid:
        raise ValueError("Only a Wikidata game can be said not to be on a system.")
    if kind in ("is", "apart") and not sha:
        raise ValueError("Name the dump: 'sha1:' and its 40 hex digits.")
    value = "" if value is None else str(value).strip()
    if kind == "is":
        if not QID_RE.fullmatch(value):
            raise ValueError("Which Wikidata game is it? Not a Wikidata item.")
        return value
    if kind == "same":
        if not (QID_RE if qid else SHA1_RE).fullmatch(value) or value == subject:
            raise ValueError("The same game as which? Another Wikidata game, or another dump.")
        return value
    if kind == "apart":
        return ""
    return _value(kind, value)


def _value(kind: str, value) -> str:
    """A not_on's, kind's, name's or year's value as it is stored, or ValueError."""
    value = "" if value is None else str(value).strip()
    if kind == "not_on":
        return ""
    if kind == "kind":
        if value not in GAME_KINDS:
            raise ValueError("Not a kind of game: " + value[:40])
        return value
    if kind == "name":
        value = " ".join(value.split())
        if not value or len(value) > 200:
            raise ValueError("A name is 1 to 200 characters.")
        return value
    if not value.isdigit() or not FIRST_YEAR <= int(value) <= time.gmtime().tm_year + 2:
        raise ValueError("Not a year a game came out.")
    return str(int(value))


def picture_value(value) -> str:
    """A picture correction's value as it is stored (its marks, sorted, one a kind's '*' alone), or
    ValueError. A list of marks is taken too."""
    marks = value.split() if isinstance(value, str) else list(value or [])
    if not marks or len(marks) > FRAME_MARKS:
        raise ValueError("Say which picture is wrong.")
    out: dict[tuple[str, str], str] = {}
    for m in marks:
        m = str(m).strip().lower()
        hit = FRAME_MARK_RE.fullmatch(m)
        if not hit:
            raise ValueError("Not a picture: " + m[:60])
        out[(hit.group(1), hit.group(2))] = hit.group(3)
    none = {k for k, take in out if take == "*"}
    return " ".join(f"{k}:{take}:{why}" for (k, take), why in sorted(out.items(), key=lambda x: (
        FRAME_KINDS.index(x[0][0]), x[0][1])) if take == "*" or k not in none)


def picture_marks(value: str) -> list[tuple[str, str, str]]:
    """A stored picture correction's marks: (kind, take or '*', reason)."""
    return [tuple(m.split(":")) for m in (value or "").split() if FRAME_MARK_RE.fullmatch(m)]


def _picture_says(value: str) -> str:
    """"a title screen is wrong", "2 gameplay pictures are wrong", "none of its title screens is right"."""
    marks = picture_marks(value)
    parts = []
    for kind, one, many in (("title", "a title screen", "title screens"),
                            ("snap", "a gameplay picture", "gameplay pictures")):
        mine = [m for m in marks if m[0] == kind]
        if any(m[1] == "*" for m in mine):
            parts.append(f"none of its {many} is right")
        elif len(mine) == 1:
            parts.append(f"{one} is wrong")
        elif mine:
            parts.append(f"{len(mine)} {many} are wrong")
    return " and ".join(parts) or "a picture is wrong"


_pictures: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # store -> (_moved when read, what it said)
_moved = [0]  # goes up with every save, undo, set-aside and import: what ``pictures`` kept is read again


def pictures(store) -> dict[tuple[str, str], dict[str, str]]:
    """The frames your picture corrections say are wrong: (system, sha1) -> {take or kind: reason},
    a kind ('title', 'snap') standing for every take of it. Read once per change, so a list of cards
    asks once (frames.takes)."""
    hit = _pictures.get(store)
    if hit and hit[0] == _moved[0]:
        return hit[1]
    out: dict[tuple[str, str], dict[str, str]] = {}
    for r in store.all("SELECT system, subject, value FROM corrections WHERE kind = 'picture' "
                       "AND source = 'yours' AND aside = 0"):
        if SHA1_RE.fullmatch(r["subject"]):
            out[(r["system"], r["subject"][5:])] = {(k if take == "*" else take): why
                                                    for k, take, why in picture_marks(r["value"])}
    _pictures[store] = (_moved[0], out)
    return out


def of_picture(store, system: str, sha1: str) -> dict | None:
    """Your picture correction of a dump's frames as a page lists it (with what it says), or None."""
    r = store.one("SELECT id, source, kind, subject, value, aside, ref, at, state FROM corrections "
                  "WHERE source = 'yours' AND system = ? AND kind = 'picture' AND subject = ?",
                  (system, "sha1:" + (sha1 or "").lower()))
    if not r:
        return None
    return {**dict(r), "aside": bool(r["aside"]), "says": _picture_says(r["value"])}


def says(c: dict, subject: str = "", other: str = "") -> str:
    """What a correction says, as a line ends: "never came out on the PSP". For is and same,
    `other` names the game it says this one is, and `subject` this one when the line isn't on its
    own page ("Spider-Man is Spider-Man vs. The Kingpin"); for apart, `other` names the dump."""
    where = systems.display(c["system"])
    lead = f"{subject} " if subject else ""
    if c["kind"] == "is":
        return f"{lead}is {other or c['value']}"
    if c["kind"] == "same":
        return f"{lead}is the same game as {other or c['value']}"
    if c["kind"] == "apart":
        return f"{other or 'one of its dumps'} is a game of its own"
    if c["kind"] == "not_on":
        return f"never came out on the {where}"
    if c["kind"] == "kind":
        return "is " + SAID.get(c["value"], c["value"])
    if c["kind"] == "name":
        return f'is called "{c["value"]}"'
    if c["kind"] == "picture":
        return _picture_says(c["value"])
    if c["kind"] == "adult":
        return "is an adult game" if c["value"] == "1" else "is not an adult game"
    return f"came out on the {where} in {c['value']}"


# What a correction's "How do you know?" may say of your copy: the facts its header and hashes give,
# never the file's name or where it is (cartridge.describe).
EVIDENCE_FACTS = ("Title", "Internal title", "Overseas title", "Japanese title", "Cartridge name", "Game code",
                  "Serial", "Product code", "Region", "Regions", "Destination", "Version", "Maker", "Licensee",
                  "Manufacturer", "Copyright")


SOURCES = {"redump": "Redump", "mame": "MAME"}  # whose list a dump is in; else No-Intro's (dumps.SOURCE_NAMES)


def evidence(facts: dict) -> str:
    """What your copy says, as a correction's evidence: the verified dump it is, its header's title,
    serial and region, its size and hashes. '' when nothing was read."""
    parts = []
    if facts.get("dat"):
        parts.append(f"No-Intro: {facts['dat']}")
    elif facts.get("dump"):
        d = facts["dump"]
        parts.append(f"{SOURCES.get(d.get('source'), 'No-Intro')}: {d.get('name')}")
    parts += [f"{k}: {v}" for k, v in facts.get("facts") or [] if k in EVIDENCE_FACTS and str(v).strip()]
    if facts.get("size"):
        parts.append(f"{int(facts['size']):,} bytes")
    parts += [f"{label} {facts[k]}" for k, label in (("crc32", "CRC32"), ("sha1", "SHA-1")) if facts.get(k)]
    return f"My copy: {'; '.join(parts)}." if parts else ""


def of_game(store, system: str, qid: str) -> dict | None:
    """What a Wikidata game's page needs for Something wrong?: the catalogue's name, year and kind as
    shown, what the sources said where a correction replaced them (catalog.fixed), and the
    corrections of it, oldest first, each with what it says: its own, and those saying a dump is
    it (is) or another item is the same game (same). None when the system's catalogue doesn't list
    the game: nothing of it is here to correct."""
    if not qid:
        return None
    cat = store.one("SELECT label, year, kind, fixed FROM catalog WHERE system = ? AND qid = ?", (system, qid))
    if not cat:
        return None
    with store.connect() as db:
        rows = _listed(db, system, "subject = ? OR (kind IN ('is', 'same') AND value = ?)", (qid, qid))
        listed = [_shown(db, system, r, page=(qid,)) for r in rows]
    return {"label": cat["label"], "year": cat["year"], "kind": cat["kind"] or "", "fixed": _json(cat["fixed"]),
            "dump_lists": dump_lists(store, system), "list": listed}


def of_dump(store, system: str, title_id: int) -> dict | None:
    """The same for a game only the dump lists know (titles.id): its name, year and kind as shown
    (the kind as a correction says it), what the lists said where a correction replaced them
    (titles.fixed), its dumps ({sha1, name}, for apart) and the corrections of any of them, or
    saying another dump is the same game as one of them. None when there is no such game."""
    t = store.one("SELECT name, year, kind, fixed FROM titles WHERE id = ? AND system = ?", (title_id, system))
    if not t:
        return None
    ds = store.all("SELECT sha1, name FROM dumps WHERE title = ? ORDER BY name, sha1", (title_id,))
    shas = ["sha1:" + d["sha1"] for d in ds]
    marks = ",".join("?" * len(shas))
    with store.connect() as db:
        rows = _listed(db, system, f"(subject IN ({marks}) AND kind != 'picture') "
                                   f"OR (kind = 'same' AND value IN ({marks}))", (*shas, *shas)) if shas else []
        listed = [_shown(db, system, r, page=tuple(shas)) for r in rows]
    was = _json(t["fixed"])
    fixed = {k: was[f] for k, f in (("label", "name"), ("year", "year"), ("kind", "kind")) if f in was}
    back = {v: k for k, v in DUMP_GAME_KINDS.items() if k != "sold"}
    return {"label": t["name"], "year": t["year"], "kind": back.get(t["kind"] or "", t["kind"] or ""),
            "fixed": fixed, "dump_lists": dump_lists(store, system), "dumps": ds, "list": listed}


WHO = ("", "yours", "shared", "check")  # what a system's list of corrections may be filtered to


def of_system(store, system: str, who: str = "", q: str = "", offset: int = 0, limit: int = 50) -> dict:
    """A system page's corrections: how many there are, yours and the shared list's (a set-aside of
    yours is not one: it shows on the shared row it sets aside), and how many to check (a not_on
    whose game a dump joins all the same, section 3). With `limit`, a page of them too: those to
    check first, then yours, the newest first, then the shared list's by name; `who` keeps one of
    those (WHO) and `q` those whose game's name or what they say holds it. Each carries the game's
    name as its source gives it, its page key (a qid, or a dump-only game's 'd-...'; None when
    nothing here knows it), what it says, and for the shared list's, whether one of yours wins over
    it (``beaten``) or the id of your set-aside of it (``aside_id``). Two small queries when the
    system has none."""
    counts = {r["source"]: r["n"] for r in store.all(
        "SELECT source, COUNT(*) AS n FROM corrections WHERE system = ? AND aside = 0 GROUP BY source", (system,))}
    out = {"system": {"id": system, "name": systems.display(system), "short": systems.short(system)},
           "yours": counts.get("yours", 0), "shared": counts.get("shared", 0)}
    out["total"] = out["yours"] + out["shared"]
    out["check"] = store.one(
        "SELECT COUNT(*) AS n FROM corrections c JOIN catalog k ON k.system = c.system AND k.qid = c.subject "
        "WHERE c.system = ? AND c.kind = 'not_on' AND c.aside = 0 AND c.state = '' AND k.dumped = 1",
        (system,))["n"] if out["total"] else 0
    if not limit or not out["total"]:
        return out
    with store.connect() as db:
        rows = [dict(r) for r in db.execute(
            """SELECT c.id, c.source, c.kind, c.subject, c.value, c.aside, c.ref, c.at, c.state,
                      k.label AS klabel, k.fixed AS kfixed, k.dumped, i.label AS ilabel,
                      t.name AS tname, t.fixed AS tfixed
               FROM corrections c
               LEFT JOIN catalog k ON k.system = c.system AND k.qid = c.subject
               LEFT JOIN items i ON i.qid = c.subject
               LEFT JOIN dumps d ON d.system = c.system AND d.sha1 = substr(c.subject, 6) AND c.subject LIKE 'sha1:%'
               LEFT JOIN titles t ON t.id = d.title
               WHERE c.system = ?""", (system,)).fetchall()]
        asides = {(r["kind"], r["subject"]): r["id"] for r in rows if r["source"] == "yours" and r["aside"]}
        mine = {(r["kind"], r["subject"]) for r in rows if r["source"] == "yours" and not r["aside"]}
        listed = []
        for r in rows:
            if r["aside"]:
                continue
            if SHA1_RE.fullmatch(r["subject"]):
                name = names.display(_json(r["tfixed"]).get("name") or r["tname"]) if r["tname"] else ""
                key = "d-" + r["subject"][5:17] if r["tname"] else None  # dumps.ref
                if not name and r["kind"] == "picture":
                    name = _library_name(db, r["subject"][5:])
            else:
                name = _json(r["kfixed"]).get("label") or r["klabel"] or r["ilabel"] or ""
                key = r["subject"] if r["klabel"] or r["ilabel"] else None
            c = {k: r[k] for k in ("id", "source", "kind", "subject", "value", "aside", "ref", "at", "state")}
            shown = _shown(db, system, c, page=(r["subject"],))
            listed.append({**shown, "name": name or "A game no longer in the lists", "key": key,
                           "check": r["kind"] == "not_on" and not r["state"] and r["dumped"] == 1,
                           "beaten": r["source"] == "shared" and (r["kind"], r["subject"]) in mine,
                           "aside_id": asides.get((r["kind"], r["subject"])) if r["source"] == "shared" else None})
    listed.sort(key=lambda c: (not c["check"], c["source"] != "yours",
                               -c["at"] if c["source"] == "yours" else 0, c["name"].casefold(), c["id"]))
    if who == "yours":
        listed = [c for c in listed if c["source"] == "yours"]
    elif who == "shared":
        listed = [c for c in listed if c["source"] == "shared"]
    elif who == "check":
        listed = [c for c in listed if c["check"]]
    words = (q or "").casefold().split()
    if words:
        listed = [c for c in listed if all(w in f"{c['name']} {c['says']}".casefold() for w in words)]
    out["shown"] = len(listed)
    out["list"] = listed[max(0, offset):max(0, offset) + max(1, min(limit, 200))]
    return out


def _listed(db, system: str, where: str, args: tuple) -> list[dict]:
    """The corrections on a page, oldest first, with the set-asides of yours on the same kind and
    subject as any of them."""
    rows = [dict(r) for r in db.execute(
        f"SELECT id, source, kind, subject, value, aside, ref, at, state FROM corrections "
        f"WHERE system = ? AND ({where}) ORDER BY at, id", (system, *args)).fetchall()]
    keys = {(r["kind"], r["subject"]) for r in rows}
    seen = {r["id"] for r in rows}
    for r in db.execute("SELECT id, source, kind, subject, value, aside, ref, at, state FROM corrections "
                        "WHERE system = ? AND source = 'yours' AND aside = 1", (system,)).fetchall():
        if (r["kind"], r["subject"]) in keys and r["id"] not in seen:
            rows.append(dict(r))
    return sorted(rows, key=lambda r: (r["at"], r["id"]))


def _shown(db, system: str, r: dict, page: tuple = ()) -> dict:
    """A correction as a page lists it: with what it says, naming the games it names other than
    the page's own (`page`: its qid, or its dumps' sha1s)."""
    c = {**r, "aside": bool(r["aside"]), "system": system}
    other = subject = ""
    if c["kind"] in ("is", "same") and c["value"]:
        if SHA1_RE.fullmatch(c["value"]):  # two dumps, both of the page's game once it applies
            subject, other = label(db, system, c["subject"], dump=True), label(db, system, c["value"], dump=True)
        elif c["value"] in page:  # said of another game: name that one
            subject, other = label(db, system, c["subject"]), "this game"
        else:
            other = label(db, system, c["value"], dump=c["kind"] == "same")
            if c["subject"] not in page:
                subject = label(db, system, c["subject"])
    elif c["kind"] == "apart":
        other = label(db, system, c["subject"], dump=True)
    del c["system"]
    return {**c, "says": says({**c, "system": system}, subject, other)}


def _library_name(db, sha1: str) -> str:
    """The library's name for a file with this sha1 (a picture of a file no dump list names), or ''."""
    r = db.execute("SELECT g.name FROM cartridge c JOIN games g ON g.key = c.key WHERE c.sha1 = ? LIMIT 1",
                   (sha1,)).fetchone()
    return r[0] if r else ""


def label(db, system: str, ref: str, dump: bool = False) -> str:
    """A game's name for a line that names it: a Wikidata game's as the system's catalogue shows it
    (else its item's), a dump's game's for a sha1, or with `dump` the dump's own name in its list.
    The ID itself when nothing here knows it."""
    if QID_RE.fullmatch(ref or ""):
        r = db.execute("SELECT label FROM catalog WHERE system = ? AND qid = ?", (system, ref)).fetchone() \
            or db.execute("SELECT label FROM items WHERE qid = ? AND label IS NOT NULL", (ref,)).fetchone()
        return r[0] if r else ref
    if SHA1_RE.fullmatch(ref or ""):
        r = db.execute("SELECT d.name, t.name FROM dumps d JOIN titles t ON t.id = d.title "
                       "WHERE d.system = ? AND d.sha1 = ?", (system, ref[5:])).fetchone()
        if r:
            return r[0] if dump else names.display(r[1])
        return "a dump no longer in the lists"
    return ref


# -- applying ---------------------------------------------------------------------------------------

def apply(db, system: str) -> None:
    """Every pass over the system's rows that runs outside the join, inside the caller's write
    (`db`): the catalogue's, then the dumps' groups, then their games' names, years and kinds. The
    join (dumps.link) applies is and same on items itself (apply_joins)."""
    apply_catalog(db, system)
    rows = _rows(db, system)
    apply_groups(db, system, rows)
    apply_titles(db, system, rows)


def _rows(db, system: str) -> list[dict]:
    return [dict(zip(("id", "source", "kind", "subject", "value", "aside", "at", "state"), r)) for r in db.execute(
        "SELECT id, source, kind, subject, value, aside, at, state FROM corrections WHERE system = ?",
        (system,)).fetchall()]


def _order(rows: list[dict], keep) -> tuple[list[dict], dict[int, str]]:
    """The corrections `keep` picks, the winner of each kind and subject last (yours after the
    shared list's, then by when they were made), less the set-asides: with the state of those."""
    aside = {(r["kind"], r["subject"]) for r in rows if r["source"] == "yours" and r["aside"]}
    out, states = [], {}
    for c in sorted(rows, key=lambda r: (r["source"] == "yours", r["at"], r["id"])):
        if not keep(c):
            continue
        if c["aside"] or (c["source"] == "shared" and (c["kind"], c["subject"]) in aside):
            states[c["id"]] = "" if c["aside"] else "aside"
            continue
        out.append(c)
    return out, states


def write_states(db, states: dict[int, str]) -> None:
    db.executemany("UPDATE corrections SET state = ? WHERE id = ? AND state != ?",
                   [(s, i, s) for i, s in states.items()])


def apply_catalog(db, system: str) -> None:
    """Put back what corrections replaced in the system's catalogue, then apply the ones that hold:
    for each game and column, yours (unless it only sets aside the shared one), else the shared
    list's, the newer first. Each correction's state says whether it applies (''), waits for its
    game (``waiting``: not in the catalogue, or the catalogue not read), is what the sources say
    now (``agrees``: a game Wikidata no longer files here, for ``not_on``) or, for the shared
    list's, is set aside by you (``aside``)."""
    for r in db.execute("SELECT qid, fixed FROM catalog WHERE system = ? AND fixed != '{}'", (system,)).fetchall():
        _put(db, system, r[0], _json(r[1]), "{}")
    rows = [dict(zip(("id", "source", "kind", "subject", "value", "aside", "at", "state"), r)) for r in db.execute(
        "SELECT id, source, kind, subject, value, aside, at, state FROM corrections WHERE system = ?",
        (system,)).fetchall()]
    if not rows:
        return
    read = db.execute("SELECT 1 FROM catalog_state WHERE system = ? AND fetched_at > 0", (system,)).fetchone()
    aside = {(r["kind"], r["subject"]) for r in rows if r["source"] == "yours" and r["aside"]}
    win: dict[tuple[str, str], dict] = {}
    states = {}
    for c in sorted(rows, key=lambda r: (r["source"] == "yours", r["at"], r["id"])):  # the winner last
        if c["kind"] not in CATALOG_KINDS or not QID_RE.fullmatch(c["subject"]):  # another pass's
            continue
        if c["aside"] or (c["source"] == "shared" and (c["kind"], c["subject"]) in aside):
            states[c["id"]] = "" if c["aside"] else "aside"
            continue
        row = db.execute("SELECT label, aliases, year, kind, released FROM catalog WHERE system = ? AND qid = ?",
                         (system, c["subject"])).fetchone()
        if row is None:
            states[c["id"]] = "agrees" if c["kind"] == "not_on" and read else "waiting"
            continue
        label, _aliases, year, kind, _released = row
        same = {"kind": (kind or "") == GAME_KINDS.get(c["value"]), "name": label == c["value"],
                "year": str(year) == c["value"]}.get(c["kind"], False)
        states[c["id"]] = "agrees" if same else ""
        if same:  # the source stands, over any weaker correction of the same column
            win.pop((c["subject"], FIELD[c["kind"]]), None)
        else:
            win[(c["subject"], FIELD[c["kind"]])] = c
    for (qid, _field), c in win.items():
        row = db.execute("SELECT label, aliases, year, kind, released, fixed FROM catalog "
                         "WHERE system = ? AND qid = ?", (system, qid)).fetchone()
        label, aliases, year, kind, released, fixed = row
        was, now = _json(fixed), {}
        if c["kind"] in ("not_on", "kind"):
            now["kind"] = ELSEWHERE if c["kind"] == "not_on" else GAME_KINDS[c["value"]]
            was.setdefault("kind", kind or "")
        elif c["kind"] == "name":
            # The name it goes by now first, so the library's files are matched by it too
            # (history.load_catalog); the source's stays among the rest.
            names = _list(aliases)
            now["label"], now["aliases"] = c["value"], json.dumps(
                [c["value"], *[n for n in names if n != c["value"]]], ensure_ascii=False)
            was.setdefault("label", label)
            was.setdefault("aliases", aliases)
        else:
            now["year"] = int(c["value"])
            was.setdefault("year", year)
            if released and released[:4] != c["value"]:  # a day of another system's release
                now["released"] = ""
                was.setdefault("released", released)
        _put(db, system, qid, now, json.dumps(was, ensure_ascii=False, sort_keys=True))
    write_states(db, states)


# -- dumps: their groups, their games, and the join -------------------------------------------------
# A dump keeps the clone group its lists put it in (dumps.grp), and a game a correction changed
# keeps what it replaced in titles.fixed, beside two marks: "merged" on a game whose dumps a same
# moved into another's (kept, marked gone), "apart" on one an apart made (titles.grp 'apart:<sha1>').
# Each pass first puts every dump back in its own group and every value back, then applies again.

TITLE_COLUMNS = ("name", "sort_name", "year", "month", "kind")


def _dump(db, system: str, subject: str):
    """(title, name, flags, how many dumps its game has) of a dump named 'sha1:...', or None."""
    return db.execute("SELECT d.title, d.name, d.flags, (SELECT COUNT(*) FROM dumps e WHERE e.title = d.title) "
                      "FROM dumps d WHERE d.system = ? AND d.sha1 = ?", (system, subject[5:])).fetchone()


def _put_back(db, system: str) -> None:
    """Every dump in the game its lists group it in, every value a correction replaced back, a game
    a same emptied shown again (while its lists still hold it), one an apart made marked gone."""
    marked = db.execute("SELECT id, grp, fixed FROM titles WHERE system = ? AND fixed != '{}'", (system,)).fetchall()
    if not marked:
        return
    for tid, _grp, fixed in marked:
        was = _json(fixed)
        cols = [k for k in TITLE_COLUMNS if k in was]
        if cols:
            db.execute(f"UPDATE titles SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?",
                       (*[was[k] for k in cols], tid))
    db.execute("""UPDATE dumps SET title = (SELECT h.id FROM titles h WHERE h.system = dumps.system AND h.grp = dumps.grp)
                  WHERE system = ? AND grp IS NOT NULL
                  AND grp != (SELECT t.grp FROM titles t WHERE t.id = dumps.title)
                  AND EXISTS (SELECT 1 FROM titles h WHERE h.system = dumps.system AND h.grp = dumps.grp)""", (system,))
    now = time.time()
    for tid, grp, fixed in marked:
        if grp.startswith(APART):
            db.execute("UPDATE titles SET gone_at = COALESCE(gone_at, ?) WHERE id = ?", (now, tid))
        elif "merged" in _json(fixed) and db.execute("SELECT 1 FROM dumps WHERE title = ? LIMIT 1", (tid,)).fetchone():
            db.execute("UPDATE titles SET gone_at = NULL WHERE id = ?", (tid,))
    db.execute("UPDATE titles SET fixed = '{}' WHERE system = ? AND fixed != '{}'", (system,))


def _mark(db, tid: int, **values) -> None:
    was = _json(db.execute("SELECT fixed FROM titles WHERE id = ?", (tid,)).fetchone()[0])
    db.execute("UPDATE titles SET fixed = ? WHERE id = ?",
               (json.dumps({**was, **values}, ensure_ascii=False, sort_keys=True), tid))


def _dump_kind(flags: str) -> str:
    """A game of one dump's kind, as dumps._kind gives it from its flags alone."""
    f = set((flags or "").split())
    for flag, kind in (("demo", "demo"), ("proto", "proto"), ("beta", "proto"), ("addon", "not_game"),
                       ("pirate", "pirate"), ("aftermarket", "aftermarket"), ("unl", "unlicensed")):
        if flag in f:
            return kind
    return ""


def apply_groups(db, system: str, rows: list[dict] | None = None) -> None:
    """Put the system's dumps back in their lists' groups, then apply same and apart on dumps: an
    apart dump becomes a game of its own (titles.grp 'apart:<sha1>', its name its own, no year or
    makers, which the lists give only for the group), and the game of a same's dump joins the
    other's (its own kept, marked gone). Aparts go first. A correction whose dump is not in the
    lists waits; one the lists already agree with (a dump alone in its group; two dumps in one)
    agrees. Runs in dumps._keep, after the lists' groups are written, and wherever apply runs."""
    _put_back(db, system)
    rows = _rows(db, system) if rows is None else rows
    todo, states = _order(rows, lambda c: c["kind"] in GROUP_KINDS and bool(SHA1_RE.fullmatch(c["subject"])))
    if not todo and not states:
        return
    win: dict[tuple[str, str], dict] = {}
    for c in todo:
        a = _dump(db, system, c["subject"])
        if c["kind"] == "apart":
            state = "waiting" if a is None else "agrees" if a[3] == 1 else ""
        else:
            b = _dump(db, system, c["value"])
            state = "waiting" if a is None or b is None else "agrees" if a[0] == b[0] else ""
        states[c["id"]] = state
        if state:
            win.pop((c["kind"], c["subject"]), None)
        else:
            win[(c["kind"], c["subject"])] = c
    now = time.time()
    for c in sorted(win.values(), key=lambda c: (c["kind"] != "apart", c["at"], c["id"])):
        a = _dump(db, system, c["subject"])
        if c["kind"] == "apart":
            if a[3] == 1:
                continue
            name = names.display(names.CUT_RE.split(a[1], maxsplit=1)[0].strip()) or a[1]
            grp = APART + c["subject"][5:]
            vals = (name, library.sort_key(name), None, None, "", "", "", _dump_kind(a[2]))
            got = db.execute("SELECT id FROM titles WHERE system = ? AND grp = ?", (system, grp)).fetchone()
            if got:
                tid = got[0]
                db.execute("UPDATE titles SET name=?, sort_name=?, year=?, month=?, developer=?, publisher=?, genre=?, "
                           "kind=?, gone_at=NULL WHERE id=?", (*vals, tid))
            else:
                tid = db.execute("INSERT INTO titles(system, grp, name, sort_name, year, month, developer, publisher, "
                                 "genre, kind, seen_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                 (system, grp, *vals, now)).lastrowid
            _mark(db, tid, apart=1)
            db.execute("UPDATE dumps SET title = ? WHERE system = ? AND sha1 = ?", (tid, system, c["subject"][5:]))
        else:
            b = _dump(db, system, c["value"])
            if a[0] == b[0]:
                continue
            db.execute("UPDATE dumps SET title = ? WHERE title = ?", (b[0], a[0]))
            db.execute("UPDATE titles SET gone_at = COALESCE(gone_at, ?) WHERE id = ?", (now, a[0]))
            _mark(db, a[0], merged=b[0])
    write_states(db, states)


def apply_titles(db, system: str, rows: list[dict] | None = None) -> None:
    """Apply kind, name and year on dumps to their games (titles), keeping what the lists said in
    titles.fixed: for each game and column, the winner of the corrections on any of its dumps.
    Runs after apply_groups, so a correction follows its dump into the game it was put in."""
    rows = _rows(db, system) if rows is None else rows
    todo, states = _order(rows, lambda c: c["kind"] in TITLE_KINDS and bool(SHA1_RE.fullmatch(c["subject"])))
    if not todo and not states:
        return
    win: dict[tuple[int, str], dict] = {}
    for c in todo:
        t = db.execute("SELECT t.id, t.name, t.year, t.kind FROM dumps d JOIN titles t ON t.id = d.title "
                       "WHERE d.system = ? AND d.sha1 = ?", (system, c["subject"][5:])).fetchone()
        if t is None:
            states[c["id"]] = "waiting"
            continue
        same = {"kind": (t[3] or "") == DUMP_GAME_KINDS.get(c["value"]), "name": t[1] == c["value"],
                "year": str(t[2]) == c["value"]}[c["kind"]]
        states[c["id"]] = "agrees" if same else ""
        if same:
            win.pop((t[0], c["kind"]), None)
        else:
            win[(t[0], c["kind"])] = c
    for (tid, kind), c in win.items():
        name, sort_name, year, month, was_kind, fixed = db.execute(
            "SELECT name, sort_name, year, month, kind, fixed FROM titles WHERE id = ?", (tid,)).fetchone()
        was, now = _json(fixed), {}
        if kind == "kind":
            now["kind"] = DUMP_GAME_KINDS[c["value"]]
            was.setdefault("kind", was_kind or "")
        elif kind == "name":
            now["name"], now["sort_name"] = c["value"], library.sort_key(c["value"])
            was.setdefault("name", name)
            was.setdefault("sort_name", sort_name)
        else:
            now["year"], now["month"] = int(c["value"]), None
            was.setdefault("year", year)
            was.setdefault("month", month)
        db.execute(f"UPDATE titles SET {''.join(f'{k} = ?, ' for k in now)}fixed = ? WHERE id = ?",
                   (*now.values(), json.dumps(was, ensure_ascii=False, sort_keys=True), tid))
    write_states(db, states)


def apply_joins(db, system: str, qid: dict, work_qid: dict) -> dict[int, str]:
    """Inside the join (dumps.link), before it works out what is dumped: ``is`` (the game of this
    dump is that Wikidata game: ``qid[title] = (it, 'correction')``) and then ``same`` on two items
    (one game here: the games joined to either take the other as their broader item, ``work_qid``,
    so both count as dumped). `qid` is {title id: (qid, how)} for the system's games still in the
    lists, as the joiner gave them; both are changed in place. An is joins an item whether or not
    the system's catalogue lists it: the game then joins it at once, and counts as dumped once a
    catalogue read files it here. Returns {correction id: state}: waiting when the dump isn't in the
    lists (or no game is joined to either item), agrees when the joiner said so already."""
    todo, states = _order(_rows(db, system), lambda c: (c["kind"] == "is" and bool(SHA1_RE.fullmatch(c["subject"])))
                          or (c["kind"] == "same" and bool(QID_RE.fullmatch(c["subject"]))))
    win: dict[tuple, dict] = {}
    joined = collections.defaultdict(set)  # qid -> the games the joiner joined to it
    for t, (q, _) in qid.items():
        if q:
            joined[q].add(t)
    for c in todo:
        if c["kind"] == "is":
            r = db.execute("SELECT title FROM dumps WHERE system = ? AND sha1 = ?", (system, c["subject"][5:])).fetchone()
            key = ("is", r[0] if r else None)
            state = "waiting" if r is None or r[0] not in qid else "agrees" if qid[r[0]][0] == c["value"] else ""
        else:
            key = ("same", c["subject"])
            a, b = joined.get(c["subject"]), joined.get(c["value"])
            state = "waiting" if not a and not b else "agrees" if a and b else ""
        states[c["id"]] = state
        if state:
            win.pop(key, None)
        else:
            win[key] = c
    for (kind, t), c in win.items():
        if kind == "is":
            qid[t] = (c["value"], "correction")
            if work_qid.get(t) == c["value"]:
                del work_qid[t]
    for (kind, _), c in win.items():
        if kind == "same":
            now = {q for t, (q, _) in qid.items()}
            for this, other in ((c["subject"], c["value"]), (c["value"], c["subject"])):
                if this in now and other not in now:
                    for t, (q, _) in qid.items():
                        if q == this:
                            work_qid[t] = other
    return states


def joins_moved(kind: str, subject: str) -> bool:
    """Whether a correction changes how the system's dumps join its catalogue, or their games'
    names for search: then its dumps are joined again (``relink``)."""
    return kind not in ("picture", "adult") and (kind in ("is", "same", "apart") or bool(SHA1_RE.fullmatch(subject or "")))


def relink(db, system: str) -> None:
    """Mark the system's dumps for joining again at the next names pass (dumps.link_due)."""
    db.execute("UPDATE dump_state SET linked_at = 0 WHERE system = ?", (system,))


COLUMNS = ("label", "aliases", "year", "kind", "released")


def _put(db, system: str, qid: str, values: dict, fixed: str) -> None:
    cols = [k for k in COLUMNS if k in values]
    db.execute(f"UPDATE catalog SET {''.join(f'{k} = ?, ' for k in cols)}fixed = ? WHERE system = ? AND qid = ?",
               (*[values[k] for k in cols], fixed, system, qid))


def _json(raw) -> dict:
    try:
        d = json.loads(raw or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _list(raw) -> list[str]:
    try:
        d = json.loads(raw or "[]")
    except ValueError:
        return []
    return [x for x in d if isinstance(x, str)] if isinstance(d, list) else []


# -- saving and undoing -----------------------------------------------------------------------------

def save(store, system: str, kind: str, subject: str, value="", evidence: str = "") -> dict:
    """Save a correction of yours and apply it at once. A second of the same kind on the same game
    replaces the first, and so do `not_on` and `kind` each other, since both say what the game is
    here, as do `is` and `same` on a dump (both say which game it is). Returns {correction,
    replaced: [the corrections of yours it replaced], rejoin: whether the system's dumps are to be
    joined again for it (``joins_moved``; dump_state is marked so)}."""
    subject = str(subject or "").strip()
    subject = subject.lower() if subject.lower().startswith("sha1:") else subject
    value = check(system, kind, subject, value)
    evidence = str(evidence or "").strip()[:2000]
    with store._write_lock, store.connect() as db:
        rival = (kind,)
        if kind in ("not_on", "kind") and QID_RE.fullmatch(subject):
            rival = ("not_on", "kind")
        elif kind in ("is", "same") and SHA1_RE.fullmatch(subject):
            rival = ("is", "same")
        gone = [_row(r) for r in db.execute(
            f"SELECT * FROM corrections WHERE source = 'yours' AND system = ? AND subject = ? AND aside = 0 "
            f"AND kind IN ({','.join('?' * len(rival))})", (system, subject, *rival)).fetchall()]
        # A set-aside of the shared list's rival stays: undoing this doesn't bring that one back.
        db.execute(f"DELETE FROM corrections WHERE source = 'yours' AND system = ? AND subject = ? "
                   f"AND kind IN ({','.join('?' * len(rival))}) AND (aside = 0 OR kind = ?)",
                   (system, subject, *rival, kind))
        cid = db.execute("INSERT INTO corrections(source, system, kind, subject, value, evidence, at) "
                         "VALUES('yours', ?, ?, ?, ?, ?, ?)",
                         (system, kind, subject, value, evidence, time.time())).lastrowid
        apply(db, system)
        rejoin = joins_moved(kind, subject)
        if rejoin:
            relink(db, system)
        c = _row(db.execute("SELECT * FROM corrections WHERE id = ?", (cid,)).fetchone())
        name, said = _name(db, system, subject), _said_of(db, system, c)
    _moved[0] += 1
    if kind == "adult":
        adult.rebuild(store)
    store.log("corrections", f"Corrected {name} ({systems.display(system)}): {said}.")
    return {"correction": c, "replaced": [g for g in gone if (g["kind"], g["value"]) != (kind, value)],
            "rejoin": rejoin}


def undo(store, cid: int) -> dict:
    """Take back a correction of yours: what it replaced is put back at once."""
    with store._write_lock, store.connect() as db:
        r = db.execute("SELECT * FROM corrections WHERE id = ? AND source = 'yours'", (cid,)).fetchone()
        if not r:
            raise KeyError(cid)
        c = _row(r)
        db.execute("DELETE FROM corrections WHERE id = ?", (cid,))
        apply(db, c["system"])
        rejoin = joins_moved(c["kind"], c["subject"])
        if rejoin:
            relink(db, c["system"])
        name = _name(db, c["system"], c["subject"])
        if c["aside"]:  # bringing the shared list's back: say what it says
            shared = db.execute("SELECT value FROM corrections WHERE source = 'shared' AND system = ? AND kind = ? "
                                "AND subject = ?", (c["system"], c["kind"], c["subject"])).fetchone()
            c = {**c, "value": shared[0] if shared else c["value"]}
        said = _said_of(db, c["system"], c)
    _moved[0] += 1
    if c["kind"] == "adult":
        adult.rebuild(store)
    if c["aside"]:
        store.log("corrections", f"Brought back the shared list's correction of {name} "
                  f"({systems.display(c['system'])}): {said}.")
    else:
        store.log("corrections", f"Took back the correction of {name} ({systems.display(c['system'])}): {said}.")
    return {"undone": c, "rejoin": rejoin}


def set_aside(store, cid: int) -> dict:
    """Set aside a correction of the shared list on this install: a row of yours with ``aside`` says
    so, and what the shared one replaced is put back at once. Undo on that row brings it back.
    KeyError when there is no such shared correction; ValueError when one of yours already wins
    over it."""
    with store._write_lock, store.connect() as db:
        r = db.execute("SELECT * FROM corrections WHERE id = ? AND source = 'shared'", (cid,)).fetchone()
        if not r:
            raise KeyError(cid)
        s = _row(r)
        mine = db.execute("SELECT aside FROM corrections WHERE source = 'yours' AND system = ? AND kind = ? "
                          "AND subject = ?", (s["system"], s["kind"], s["subject"])).fetchone()
        if mine and not mine[0]:
            raise ValueError("Your own correction of it already wins over the shared list's.")
        if not mine:
            db.execute("INSERT INTO corrections(source, system, kind, subject, aside, at) "
                       "VALUES('yours', ?, ?, ?, 1, ?)", (s["system"], s["kind"], s["subject"], time.time()))
        apply(db, s["system"])
        rejoin = joins_moved(s["kind"], s["subject"])
        if rejoin:
            relink(db, s["system"])
        c = _row(db.execute("SELECT * FROM corrections WHERE source = 'yours' AND system = ? AND kind = ? "
                            "AND subject = ?", (s["system"], s["kind"], s["subject"])).fetchone())
        name, said = _name(db, s["system"], s["subject"]), _said_of(db, s["system"], s)
    _moved[0] += 1
    if s["kind"] == "adult":
        adult.rebuild(store)
    store.log("corrections", f"Set aside the shared list's correction of {name} "
              f"({systems.display(s['system'])}): {said}.")
    return {"correction": c, "shared": s, "rejoin": rejoin}


def _row(r) -> dict:
    d = dict(r)
    d["aside"] = bool(d["aside"])
    return d


def _name(db, system: str, subject: str) -> str:
    """The game's name as its source gives it, for the events log: a dump's, its game's as the
    lists name it."""
    if SHA1_RE.fullmatch(subject or ""):
        r = db.execute("SELECT t.name, t.fixed FROM dumps d JOIN titles t ON t.id = d.title "
                       "WHERE d.system = ? AND d.sha1 = ?", (system, subject[5:])).fetchone()
        return names.display(_json(r[1]).get("name") or r[0]) if r else (_library_name(db, subject[5:]) or subject)
    r = db.execute("SELECT label, fixed FROM catalog WHERE system = ? AND qid = ?", (system, subject)).fetchone()
    if not r:
        return subject
    return _json(r[1]).get("label") or r[0]


def _said_of(db, system: str, c: dict) -> str:
    """What a correction says, for the events log, after the game's own name."""
    return _shown(db, system, {k: c.get(k) for k in ("id", "source", "kind", "subject", "value", "aside", "ref",
                                                       "at", "state")}, page=(c["subject"],))["says"]


# -- sharing upstream -------------------------------------------------------------------------------
# Liner Notes never edits a source. Share builds a draft that opens in the user's own browser, under
# their own account, after showing exactly what it sends: QuickStatements for what Wikidata has wrong
# (as newitem.draft does for a missing item), a prefilled GitHub issue for the shared list when no
# source can say it, and links to No-Intro or Redump when a dump list has it wrong.

CLASSES = {"hack": "Q64139617", "bootleg": "Q2910554", "homebrew": "Q123002395",
           "unreleased": "Q61475894"}  # the instance of (P31) classes wikidata.py reads as kinds
CLASS_NAMES = {"hack": "video game hack", "bootleg": "bootleg video game", "homebrew": "homebrew video game",
               "unreleased": "unreleased video game"}
ISSUES = "https://github.com/Deep-Cuts/liner-notes/issues/new"  # an issue, never a pull request
ISSUE_LABEL = "corrections"
LIST_HEADER = "# Liner Notes corrections, format 1: system, kind, subject, value, evidence, ref, day"
# Where each dump list takes reports. Neither site is ever fetched: these are only links.
DUMP_LISTS = {
    "no-intro": {"name": "No-Intro", "links": [
        {"label": "DAT-o-MATIC", "url": "https://datomatic.no-intro.org/"},
        {"label": "how to submit", "url": "https://wiki.no-intro.org/index.php?title=Submitting_dump_info"}]},
    "redump": {"name": "Redump", "links": [
        {"label": "how to submit", "url": "https://forum.redump.info/viewtopic.php?t=66357"},
        {"label": "the dumping guide", "url": "https://dumping.guide/submission/general"}]},
}
URL_RE = re.compile(r"https?://[^\s<>\"'|]+")
_LISTS: dict[tuple[str, str], tuple[float, list]] = {}


def evidence_link(evidence: str) -> str:
    """The first link in a correction's evidence, for a Wikidata reference (S854); '' when none."""
    m = URL_RE.search(evidence or "")
    return m.group(0).rstrip(".,;:!?)]}") if m else ""


def dump_lists(store, system: str) -> list[dict]:
    """The dump lists this system's dumps come from, each with where it takes reports: No-Intro's
    for cartridges, Redump's for discs, both for a system with both (the PSP). None for MAME's
    systems or one whose dumps were never read. Kept an hour: the dumps change monthly."""
    key = (store.path, system)
    hit = _LISTS.get(key) if store.path != ":memory:" else None
    if hit and hit[0] > time.time():
        return hit[1]
    found = [dict(DUMP_LISTS[src], source=src) for src in DUMP_LISTS
             if store.one("SELECT 1 AS x FROM dumps WHERE system = ? AND source = ? LIMIT 1", (system, src))]
    _LISTS[key] = (time.time() + 3600, found)
    return found


def _day(now: float) -> tuple[str, str]:
    """(a Wikidata time for the day, the day as YYYY-MM-DD)."""
    t = time.gmtime(now)
    return f"+{t.tm_year:04d}-{t.tm_mon:02d}-{t.tm_mday:02d}T00:00:00Z/11", time.strftime("%Y-%m-%d", t)


def wikidata_draft(c: dict, was: dict, has: set | None, link: str = "", now: float | None = None) -> dict | None:
    """What a correction says, as QuickStatements v1 commands for its item on Wikidata, or None when
    Wikidata can't say it (then it is the shared list's). `was` is what the source said before the
    correction (catalog.fixed over the row), `has` the item's platforms (P400) when its statements
    were read. A link in the evidence goes in as the reference (S854) with the day (S813), on the
    statements that are added; removing a statement takes no reference.

    ``whole`` is False when Wikidata takes only part of it (a hack Wikidata files as such that is
    unlicensed, not a hack: the hack class can go, but unlicensed is no class Liner Notes reads)."""
    sysdef = systems.get(c["system"])
    if not sysdef or not sysdef.platforms:
        return None
    platform, where = sysdef.platforms[0], systems.display(c["system"])
    qid = c["value"] if c["kind"] == "is" else c["subject"]
    if not QID_RE.fullmatch(qid or ""):
        return None
    stamp, _ = _day(now if now is not None else time.time())
    cite = ["S854", newitem._text(link), "S813", stamp] if link else []
    lines, shown, whole = [], [], True
    if c["kind"] == "not_on":
        if has is not None and platform not in has:
            return None  # filed under another of the system's platforms: Wikidata is right, the reading isn't
        lines.append(f"-{qid}\tP400\t{platform}")
        shown.append({"change": "remove", "what": "Platform", "shown": f"{where} ({platform})"})
    elif c["kind"] == "kind":
        old = was.get("kind", "")
        if old in CLASSES and old != c["value"]:
            lines.append(f"-{qid}\tP31\t{CLASSES[old]}")
            shown.append({"change": "remove", "what": "Instance of", "shown": f"{CLASS_NAMES[old]} ({CLASSES[old]})"})
        if c["value"] in CLASSES:
            lines.append("\t".join([qid, "P31", CLASSES[c["value"]], *cite]))
            shown.append({"change": "add", "what": "Instance of",
                          "shown": f"{CLASS_NAMES[c['value']]} ({CLASSES[c['value']]})"})
        elif c["value"] != "sold":
            whole = False
    elif c["kind"] == "name":
        lines.append(f"{qid}\tLen\t{newitem._text(c['value'])}")
        shown.append({"change": "set", "what": "English label", "shown": c["value"]})
        old = was.get("label") or ""
        if old and old != c["value"]:  # kept as an alias, so the old name still finds it
            lines.append(f"{qid}\tAen\t{newitem._text(old)}")
            shown.append({"change": "add", "what": "Also known as", "shown": old})
    elif c["kind"] == "year":
        lines.append("\t".join([qid, "P577", newitem._time(int(c["value"])), "P400", platform, *cite]))
        shown.append({"change": "add", "what": "Publication date", "shown": f"{c['value']}, on the {where}"})
    elif c["kind"] == "is":
        if has is not None and platform in has:
            return None  # the item is right: only the join was wrong
        lines.append("\t".join([qid, "P400", platform, *cite]))
        shown.append({"change": "add", "what": "Platform", "shown": f"{where} ({platform})"})
    if not lines:
        return None
    commands = "\n".join(lines)
    cited = bool(cite) and any(cite[1] in line for line in lines)  # only added statements carry it
    return {"commands": commands, "url": newitem.link(commands), "statements": shown, "reference": link if cited else "",
            "item": qid, "whole": whole}


def _cell(s: str) -> str:
    """A value the shared list's tab-separated line can carry: no tab or new line."""
    return " ".join(str(s or "").split())


def report_draft(c: dict, name: str, version: str, now: float | None = None, sentence: str = "") -> dict:
    """A prefilled GitHub issue for the shared list: a title, the `corrections` label, and a body with
    the list's line in a code block (the ref left for the issue's number, the day today), the item
    on Wikidata and the app's version. Only this game's IDs, the value and the evidence: never a
    file's name or path, never another game but the one it says this one is. `sentence` is what
    it says, the game named (``sentence``), else the name and says(c)."""
    _, day = _day(now if now is not None else time.time())
    line = "\t".join([c["system"], c["kind"], c["subject"], _cell(c["value"]), _cell(c.get("evidence")), "", day])
    title = f"Correction: {sentence or f'{name} {says(c)}'}"[:200]
    item = c["value"] if c["kind"] == "is" else c["subject"]
    body = "\n".join([
        f"A correction for Liner Notes' shared list, `corrections/{c['system']}.tsv`:", "",
        "```", LIST_HEADER, line, "```", "",
        f"- Game: {name}" + (f", https://www.wikidata.org/wiki/{item}" if QID_RE.fullmatch(item or "") else ""),
        f"- How I know: {_cell(c.get('evidence')) or 'not given'}",
        f"- Liner Notes {version}"])
    query = urllib.parse.urlencode({"title": title, "body": body, "labels": ISSUE_LABEL}, quote_via=urllib.parse.quote)
    return {"title": title, "body": body, "line": line, "url": f"{ISSUES}?{query}"}


def share(store, cid: int, version: str = "", now: float | None = None) -> dict:
    """What Share opens for a correction of yours, shown first exactly as it is sent: ``wikidata``
    (QuickStatements) when Wikidata can say it, ``report`` (a GitHub issue for the shared list) when
    no source can, or for the part Wikidata can't; ``dumps``, the dump lists to tell when a dump's
    flags may be wrong too (a kind). KeyError when there is no such correction of yours."""
    r = store.one("SELECT * FROM corrections WHERE id = ? AND source = 'yours'", (cid,))
    if not r:
        raise KeyError(cid)
    c = _row(r)
    system = c["system"]
    if c["kind"] == "picture":
        return _share_picture(store, c, version)
    with store.connect() as db:
        said = _said_of(db, system, c)
        dumped = _name(db, system, c["subject"]) if SHA1_RE.fullmatch(c["subject"]) else ""
    cat = store.one("SELECT label, kind, fixed FROM catalog WHERE system = ? AND qid = ?", (system, c["subject"]))
    fixed = _json(cat["fixed"]) if cat else {}
    was = {"label": fixed.get("label", cat["label"] if cat else ""),
           "kind": fixed.get("kind", (cat["kind"] or "") if cat else "")}
    item = c["value"] if c["kind"] == "is" else c["subject"]
    it = store.one("SELECT label, json_extract(facts, '$.facts.P400') AS p FROM items WHERE qid = ?", (item,))
    has = None
    if it and it["p"]:
        try:
            has = {p.get("id") for p in json.loads(it["p"]) if isinstance(p, dict)}
        except ValueError:
            has = None
    if c["kind"] == "is" and has is None and store.one("SELECT 1 AS x FROM catalog WHERE system = ? AND qid = ?",
                                                        (system, item)):
        has = {systems.get(system).platforms[0]}  # read by the system's platforms: only the join was wrong
    name = dumped or was["label"] or (it["label"] if it else "") or c["subject"]
    # A line naming the dumps (same, apart) says it whole; the rest follow the game's name.
    sentence = said if c["kind"] == "apart" or (c["kind"] == "same" and dumped) else f"{name} {said}"
    wd = wikidata_draft(c, was, has, evidence_link(c["evidence"]), now)
    out = {"correction": {**c, "says": said}, "name": name, "sentence": sentence,
           "system_name": systems.display(system), "wikidata": wd, "report": None, "note": "", "dumps": []}
    if not wd or not wd["whole"]:
        out["report"] = report_draft(c, name, version, now, sentence)
    if c["kind"] == "is" and not wd:
        out["note"] = (f"Wikidata already files {label_or(it, item)} under the {systems.display(system)}: "
                       f"only how Liner Notes joined the dump was wrong, which is the shared list's to fix.")
    if c["kind"] == "not_on" and not wd:
        other = [systems.display(s.id) for s in systems.SYSTEMS if s.platforms and s.platforms[0] in (has or ())
                 and s.id != system]
        out["note"] = (f"Wikidata files {name} under the {other[0] if other else 'another platform'}, not the "
                       f"{systems.display(system)} itself, so it has nothing to take away: the list Liner Notes "
                       f"reads it into is what's wrong.")
    elif c["kind"] == "kind" and wd and not wd["whole"]:
        out["note"] = f"Wikidata can take away what it has wrong, but has no class for {SAID[c['value']]}."
    elif c["kind"] == "kind" and not wd:
        out["note"] = f"Wikidata has no class Liner Notes reads for {SAID.get(c['value'], c['value'])}."
    if c["kind"] == "kind" or (c["kind"] in ("same", "apart") and dumped):
        out["dumps"] = dump_lists(store, system)
    return out


def _share_picture(store, c: dict, version: str) -> dict:
    """Share for a picture correction: Picture Disc's wrong-frame form, filled in, one for each mark
    (its form takes one take). The game is named by the dump lists' name for it only, never the
    library's, which can be a file's name."""
    from . import frames  # frames reads the dump lists, which read corrections
    system, sha1 = c["system"], c["subject"][5:]
    said = _picture_says(c["value"])
    with store.connect() as db:
        r = db.execute("SELECT t.name, t.fixed FROM dumps d JOIN titles t ON t.id = d.title "
                       "WHERE d.system = ? AND d.sha1 = ?", (system, sha1)).fetchone()
        listed = names.display(_json(r[1]).get("name") or r[0]) if r else ""
        name = listed or _library_name(db, sha1) or "This game"
    drafts = [frames.wrong_frame(system, sha1, kind, take, why, listed, c.get("evidence") or "", version)
              for kind, take, why in picture_marks(c["value"])]
    return {"correction": {**c, "says": said}, "name": name, "sentence": f"{name}: {said}",
            "system_name": systems.display(system), "wikidata": None, "report": None, "note": "", "dumps": [],
            "frames": drafts}


def label_or(it: dict | None, qid: str) -> str:
    return (it or {}).get("label") or qid


# -- the shared list --------------------------------------------------------------------------------
# What no source will take (how dumps join items, a game a system's catalogue reads in from another
# platform) is kept in the repository, one file a system: corrections/<system>.tsv, a header naming
# the format, then one tab-separated line a correction. It ships with the app (BUNDLED, read at
# start when it changed) and each install reads GitHub's copy monthly for lines added since. Either
# replaces that system's shared rows; yours still win, and any of them can be set aside.

BUNDLED = Path(__file__).resolve().parent.parent / "corrections"  # the repository's corrections/
REPO = "Deep-Cuts/liner-notes"
LIST_LISTING = f"https://api.github.com/repos/{REPO}/contents/corrections"
LIST_RAW = f"https://raw.githubusercontent.com/{REPO}/main/corrections/{{name}}"
LIST_FORMAT = 1
LIST_FIELDS = ("system", "kind", "subject", "value", "evidence", "ref", "day")
LIST_KINDS = ("is", "same", "apart", "not_on", "kind", "name", "year", "adult")  # what a line may say
LIST_HEADER_RE = re.compile(r"# Liner Notes corrections, format (\d+)\b.*")
REF_RE = re.compile(r"#[1-9]\d{0,6}")
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
SHARED = "shared corrections"  # the setting that keeps what was read, and the wiki_failures kind
fetch_bytes = names.fetch_bytes  # GitHub's listing and files; tests swap in a fake (tests/offline.py)


class UnknownKind(ValueError):
    """A line of a kind this version doesn't know: skipped and counted, never an error at home."""


def list_line(fields: list[str], system: str, aside: bool = False, own: bool = False) -> dict:
    """One line of corrections/<system>.tsv as a correction, or ValueError saying what is wrong:
    seven fields, the file's system, a known kind, and a subject and value of the forms its kind
    takes (a Wikidata item, 'sha1:' and 40 hex digits, a kind of game, a name, a year), a ref
    that is an issue number ('#12') or empty, and the day it was added. With `aside` (an
    exported set-aside, ``aside:<kind>``) the value is empty: it only names what it sets aside.
    `own` reads a line of your own export, which may say a picture is wrong: the shared list may
    not (Picture Disc's verdict list is where a wrong frame goes)."""
    if len(fields) != len(LIST_FIELDS):
        raise ValueError(f"{len(fields)} fields, not {len(LIST_FIELDS)}")
    line_system, kind, subject, value, evidence, ref, day = fields
    if line_system != system:
        raise ValueError(f"the system is {line_system!r}, not the file's {system!r}")
    if kind == "picture":
        if not own:
            raise ValueError("a picture is yours only: a wrong frame goes to Picture Disc's verdict list")
        if aside or not SHA1_RE.fullmatch(subject) or not systems.get(system):
            raise ValueError("picture names a dump of a system Liner Notes knows: 'sha1:' and 40 hex digits")
        value = picture_value(value)
        if not DAY_RE.fullmatch(day):
            raise ValueError(f"the day is YYYY-MM-DD, not {day[:20]!r}")
        try:
            at = calendar.timegm(time.strptime(day, "%Y-%m-%d"))
        except ValueError:
            raise ValueError(f"no such day: {day}") from None
        return {"system": system, "kind": kind, "subject": subject, "value": value, "evidence": _cell(evidence),
                "ref": "", "at": float(at)}
    if kind == "adult":
        if not systems.get(system):
            raise ValueError(f"{system[:40]!r} is no system Liner Notes knows")
        if not (QID_RE.fullmatch(subject) or SHA1_RE.fullmatch(subject)):
            raise ValueError(f"not a Wikidata item or a dump: {subject[:60]!r}")
        if aside:
            if value:
                raise ValueError("a set-aside takes no value")
        elif value not in ("0", "1"):
            raise ValueError("adult takes '1' or '0'")
        if ref and not REF_RE.fullmatch(ref):
            raise ValueError(f"the ref is an issue number ('#12') or empty, not {ref[:20]!r}")
        if not DAY_RE.fullmatch(day):
            raise ValueError(f"the day is YYYY-MM-DD, not {day[:20]!r}")
        try:
            at = calendar.timegm(time.strptime(day, "%Y-%m-%d"))
        except ValueError:
            raise ValueError(f"no such day: {day}") from None
        if evidence != _cell(evidence):
            raise ValueError("the evidence has a tab, a new line or doubled spaces")
        return {"system": system, "kind": kind, "subject": subject, "value": value, "evidence": evidence,
                "ref": ref, "at": float(at)}
    if not systems.get(system) or not systems.get(system).platforms:
        raise ValueError(f"{system[:40]!r} is no system Liner Notes reads a catalogue for")
    if kind not in LIST_KINDS:
        raise UnknownKind(f"not a kind of correction: {kind[:40]!r}")
    qid, sha = QID_RE.fullmatch(subject), SHA1_RE.fullmatch(subject)
    if kind == "not_on" and not qid:
        raise ValueError("not_on names a Wikidata item")
    if kind in ("is", "apart") and not sha:
        raise ValueError(f"{kind} names a dump: 'sha1:' and 40 lower-case hex digits")
    if not (qid or sha):
        raise ValueError(f"not a Wikidata item or a dump: {subject[:60]!r}")
    if aside:
        if value:
            raise ValueError("a set-aside takes no value")
    elif kind == "is":
        if not QID_RE.fullmatch(value):
            raise ValueError("is says which Wikidata item the dump is")
    elif kind == "same":
        if not (QID_RE if qid else SHA1_RE).fullmatch(value) or value == subject:
            raise ValueError("same names another of the subject's form: an item for an item, a dump for a dump")
    elif kind == "apart":
        if value:
            raise ValueError("apart takes no value")
    elif kind == "not_on" and value:
        raise ValueError("not_on takes no value")
    else:
        value = _value(kind, value)
        if kind == "name" and value != fields[3]:
            raise ValueError("a name with spaces at its ends or doubled")
    if ref and not REF_RE.fullmatch(ref):
        raise ValueError(f"the ref is an issue number ('#12') or empty, not {ref[:20]!r}")
    if not DAY_RE.fullmatch(day):
        raise ValueError(f"the day is YYYY-MM-DD, not {day[:20]!r}")
    try:
        at = calendar.timegm(time.strptime(day, "%Y-%m-%d"))
    except ValueError:
        raise ValueError(f"no such day: {day}") from None
    if evidence != _cell(evidence):
        raise ValueError("the evidence has a tab, a new line or doubled spaces")
    return {"system": system, "kind": kind, "subject": subject, "value": value, "evidence": evidence,
            "ref": ref, "at": float(at)}


def read_list(text: str, system: str) -> tuple[list[dict], list[str], int]:
    """(the corrections a system's file says, its problems by line number, how many lines were of a
    kind this version doesn't know). The first line is the header; blank lines and lines starting
    with '#' are skipped. Of two lines on one kind and subject, or two that can't both hold (not_on
    and kind on one item; not_on an item a dump is said to be), the first is kept and the other
    counted as a problem. A file of a newer format is all one problem."""
    lines = text.splitlines()
    head = LIST_HEADER_RE.fullmatch(lines[0].rstrip("\r")) if lines else None
    if not head:
        return [], ["line 1: not the list's header, " + repr(LIST_HEADER)], 0
    if int(head.group(1)) > LIST_FORMAT:
        return [], [f"line 1: format {head.group(1)}, newer than this version reads ({LIST_FORMAT})"], 0
    rows, problems, unknown = [], [], 0
    seen: dict[tuple, int] = {}  # (kind, subject): the line that said it
    joined: dict[str, int] = {}  # an item a dump is said to be: the line that said it
    for n, raw in enumerate(lines[1:], 2):
        line = raw.rstrip("\r")
        if not line.strip() or line.startswith("#"):
            continue
        try:
            c = list_line(line.split("\t"), system)
        except UnknownKind:
            unknown += 1
            continue
        except ValueError as e:
            problems.append(f"line {n}: {e}")
            continue
        rival = {"kind": "not_on", "not_on": "kind", "is": "same", "same": "is"}.get(c["kind"])
        clash = seen.get((c["kind"], c["subject"])) or seen.get((rival, c["subject"]))
        if c["kind"] == "is":  # a dump of an item said never to have come out here
            clash = clash or seen.get(("not_on", c["value"]))
        elif c["kind"] == "not_on":
            clash = clash or joined.get(c["subject"])
        if clash:
            problems.append(f"line {n}: {c['kind']} {c['subject']} can't stand beside line {clash}")
            continue
        seen[(c["kind"], c["subject"])] = n
        if c["kind"] == "is":
            joined.setdefault(c["value"], n)
        rows.append(c)
    return rows, problems, unknown


def check_file(path: Path) -> list[str]:
    """What is wrong with one file of the shared list, for make check: its name, its header (exactly
    LIST_HEADER), and every line (read_list). [] when nothing is."""
    system = path.stem
    if path.suffix != ".tsv" or not systems.get(system) or not systems.get(system).platforms:
        return [f"{path.name}: not <system>.tsv for a system Liner Notes reads a catalogue for"]
    text = path.read_text(encoding="utf-8")
    out = [] if text.split("\n", 1)[0] == LIST_HEADER else [f"{path.name} line 1: not exactly {LIST_HEADER!r}"]
    if text and not text.endswith("\n"):
        out.append(f"{path.name}: no new line at the end")
    rows, problems, unknown = read_list(text, system)
    out += [f"{path.name} {p}" for p in problems]
    if unknown:
        out.append(f"{path.name}: {unknown} line(s) of a kind this version doesn't know")
    return out


def load_shared(store, system: str, text: str) -> dict:
    """Make a system's shared rows what its file says, in one write, and apply them at once.
    {lines: kept, skipped: lines that would not read, unknown: lines of a kind this version
    doesn't know}."""
    rows, problems, unknown = read_list(text, system)
    adult_changed = False
    with store._write_lock, store.connect() as db:
        adult_changed = any(c["kind"] == "adult" for c in rows) or bool(
            db.execute("SELECT 1 FROM corrections WHERE source = 'shared' AND system = ? AND kind = 'adult' LIMIT 1",
                       (system,)).fetchone())
        if _dumpish(db, system) or any(joins_moved(c["kind"], c["subject"]) for c in rows):
            relink(db, system)
        db.execute("DELETE FROM corrections WHERE source = 'shared' AND system = ?", (system,))
        db.executemany("INSERT INTO corrections(source, system, kind, subject, value, evidence, ref, at) "
                       "VALUES('shared', ?, ?, ?, ?, ?, ?, ?)",
                       [(c["system"], c["kind"], c["subject"], c["value"], c["evidence"], c["ref"], c["at"])
                        for c in rows])
        apply(db, system)
    if adult_changed:
        adult.rebuild(store)
    return {"lines": len(rows), "skipped": len(problems), "unknown": unknown}


def drop_shared(store, system: str) -> None:
    """A system's file left the list: its shared rows go, and what they replaced comes back."""
    with store._write_lock, store.connect() as db:
        adult_changed = bool(
            db.execute("SELECT 1 FROM corrections WHERE source = 'shared' AND system = ? AND kind = 'adult' LIMIT 1",
                       (system,)).fetchone())
        if _dumpish(db, system):
            relink(db, system)
        db.execute("DELETE FROM corrections WHERE source = 'shared' AND system = ?", (system,))
        apply(db, system)
    if adult_changed:
        adult.rebuild(store)


def _dumpish(db, system: str) -> bool:
    """Whether the shared list has a correction of the system's dumps or how they join (joins_moved)."""
    return bool(db.execute("SELECT 1 FROM corrections WHERE source = 'shared' AND system = ? AND "
                           "(kind IN ('is', 'same', 'apart') OR subject LIKE 'sha1:%') LIMIT 1", (system,)).fetchone())


def _kept(store) -> dict:
    kept = store.setting(SHARED) or {}
    if not isinstance(kept, dict):
        kept = {}
    return {"files": dict(kept.get("files") or {}), "bundled": dict(kept.get("bundled") or {}),
            "at": float(kept.get("at") or 0)}


def _said(store, system: str, out: dict, where: str) -> None:
    n = out["lines"]
    extra = [f"{out['skipped']} that would not read"] if out["skipped"] else []
    extra += [f"{out['unknown']} of a kind this version doesn't know"] if out["unknown"] else []
    store.log("corrections", f"Liner Notes' shared list for the {systems.display(system)}, {where}: "
              f"{n:,} correction{'' if n == 1 else 's'}" + (f" ({', '.join(extra)} left out)" if extra else "") + ".")


def settle_shared(store, folder: Path | None = None) -> list[str]:
    """Read the shared list that came with this version, for each system whose file is new to this
    install (its blob sha unlike the one the last version brought). A list read from GitHub since
    that is the same file is not read again; a file this version no longer brings goes, unless
    GitHub's copy was read over it. The systems whose shared rows changed."""
    from . import dumps  # which imports this module
    folder = BUNDLED if folder is None else folder
    kept = _kept(store)
    now: dict[str, bytes] = {}
    if folder.is_dir():
        for p in sorted(folder.glob("*.tsv")):
            if systems.get(p.stem) and systems.get(p.stem).platforms:
                now[p.stem] = p.read_bytes()
    changed = []
    for system, data in now.items():
        sha = dumps.blob_sha(data)
        if kept["bundled"].get(system) == sha:
            continue
        if kept["files"].get(system) != sha:
            _said(store, system, load_shared(store, system, data.decode("utf-8", "replace")), "as this version brings it")
            kept["files"][system] = sha
            changed.append(system)
    for system, sha in kept["bundled"].items():
        if system not in now and kept["files"].get(system) == sha:
            drop_shared(store, system)
            kept["files"].pop(system, None)
            changed.append(system)
    kept["bundled"] = {s: dumps.blob_sha(d) for s, d in now.items()}
    store.set_setting(SHARED, kept)
    return changed


def shared_due(store, now: float | None = None) -> bool:
    """Whether GitHub's copy of the shared list is due a reading: monthly (names.REREAD_DAYS), and
    not while a failure waits (names._failure's backoff)."""
    now = time.time() if now is None else now
    return _kept(store)["at"] < now - names.REREAD_DAYS * 86400 and not names._failed(store, "", SHARED)


def fetch_shared(store, followed: list[str], fetch=None, gate=None, now: float | None = None) -> list[str]:
    """Read GitHub's copy of the shared list: one listing of corrections/ through the contents API,
    then, through the same gate, each file of a followed system (or one already read) whose blob sha
    moved since it was read. A file whose bytes don't hash to the listing's sha (a cache not caught
    up) waits for the next reading. A file gone from the listing takes its shared rows with it. A
    404 means the list isn't published: what came with this version stays, and it is asked again
    in a month. The systems whose shared rows changed."""
    from . import dumps  # which imports this module
    now = time.time() if now is None else now
    fetch, gate = fetch or fetch_bytes, gate or boxart.GATE
    kept = _kept(store)
    try:
        listing = json.loads(gate.get(fetch, LIST_LISTING))
    except boxart.NotNow:
        raise
    except urllib.error.HTTPError as e:
        if e.code != 404:
            names._failure(store, "", e, SHARED)
            raise
        listing = None
    except Exception as e:
        names._failure(store, "", e, SHARED)
        raise
    changed = []
    if listing is not None:
        if not isinstance(listing, list):
            e = ValueError("GitHub's listing of the shared list is not a list")
            names._failure(store, "", e, SHARED)
            raise e
        files = {str(e["name"])[:-4]: e["sha"] for e in listing if isinstance(e, dict) and e.get("type") == "file"
                 and str(e.get("name", "")).endswith(".tsv") and isinstance(e.get("sha"), str)}
        files = {s: sha for s, sha in files.items() if systems.get(s) and systems.get(s).platforms}
        for system, sha in files.items():
            if kept["files"].get(system) == sha or (system not in followed and system not in kept["files"]):
                continue
            data = gate.get(fetch, LIST_RAW.format(name=urllib.parse.quote(system + ".tsv")))
            if dumps.blob_sha(data) != sha:
                continue
            _said(store, system, load_shared(store, system, data.decode("utf-8", "replace")), "read from GitHub")
            kept["files"][system] = sha
            changed.append(system)
        for system in [s for s in kept["files"] if s not in files]:
            drop_shared(store, system)
            kept["files"].pop(system)
            changed.append(system)
    store.run("DELETE FROM wiki_failures WHERE kind = ? AND key = ''", (SHARED,))
    kept["at"] = now
    store.set_setting(SHARED, kept)
    return changed


# -- export, import and the mirror ------------------------------------------------------------------
# Your corrections are the work in the database worth keeping: the rest is mostly a cache of public
# data that people delete to rebuild. Export writes them in the shared list's format, one file for
# every system, a set-aside as ``aside:<kind>``; import reads such a file back, the newer of two for
# one kind and subject winning. After each change the same file is written to the data folder
# (MIRROR), and a start with no corrections of yours fills them from it.

EXPORT_NAME = "liner-notes-corrections.tsv"  # what a download is called
MIRROR = "corrections.tsv"  # in the data folder
ASIDE = "aside:"
IMPORT_MAX = 8 * 1024 * 1024  # characters: far more than anyone corrects by hand


def export(store, now: float | None = None) -> str:
    """Every correction of yours, set-asides included, as a file in the shared list's format: the
    header, a comment saying what it is, then one line each, by system and game."""
    _, today = _day(time.time() if now is None else now)
    lines = [LIST_HEADER, f"# Your corrections, from Liner Notes on {today}. "
             f"A line whose kind starts {ASIDE} sets aside the shared list's correction of that kind."]
    for r in store.all("SELECT * FROM corrections WHERE source = 'yours' ORDER BY system, subject, kind, id"):
        lines.append("\t".join([r["system"], (ASIDE if r["aside"] else "") + r["kind"], r["subject"],
                                "" if r["aside"] else _cell(r["value"]), _cell(r["evidence"]), "",
                                _day(r["at"])[1]]))
    return "\n".join(lines) + "\n"


def read_export(text: str) -> tuple[list[dict], list[str], int]:
    """(the corrections an exported file says, its problems by line number, how many lines were of
    a kind this version doesn't know). Each line is read as a line of the shared list is
    (list_line), for its own system; a set-aside carries ``aside``. A file of a newer format, or
    with no header, is all one problem."""
    lines = text.splitlines()
    head = LIST_HEADER_RE.fullmatch(lines[0].strip().lstrip("﻿")) if lines else None
    if not head:
        return [], ["line 1: not a file of corrections (its first line is " + repr(LIST_HEADER) + ")"], 0
    if int(head.group(1)) > LIST_FORMAT:
        return [], [f"line 1: format {head.group(1)}, newer than this version reads ({LIST_FORMAT})"], 0
    rows, problems, unknown = [], [], 0
    for n, raw in enumerate(lines[1:], 2):
        line = raw.rstrip("\r")
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split("\t")
        aside = len(fields) > 1 and fields[1].startswith(ASIDE)
        if aside:
            fields[1] = fields[1][len(ASIDE):]
        try:
            rows.append({**list_line(fields, fields[0], aside, own=True), "aside": aside, "line": n})
        except UnknownKind:
            unknown += 1
        except ValueError as e:
            problems.append(f"line {n}: {e}")
    return rows, problems, unknown


def import_text(store, text: str, preview: bool = False) -> dict:
    """Save the corrections an exported file says as yours, or with `preview` only count what it
    would do. Each line is taken in the order of its day, as saving it would be: it replaces any
    correction of yours on the same kind and game (and, as `not_on` and `kind` do each other, its
    rival) when its day is later than theirs, and is left out when one of them says the same or is
    as new. A set-aside is kept even before the shared list has what it sets aside.

    {lines, new, newer (replacing one of yours), same (already here), older (one of yours is as
    new or newer), waiting (of those saved, for a system whose catalogue isn't read yet), later
    (of those saved, of a kind this version keeps but doesn't apply yet), skipped (lines that
    would not read), unknown, problems (the first few), systems (those whose corrections moved),
    said (all that as a sentence)}."""
    if len(text) > IMPORT_MAX:
        raise ValueError("That file is too large to be corrections.")
    rows, problems, unknown = read_export(text)
    if problems and problems[0].startswith("line 1: format"):
        raise ValueError("That file comes from a newer Liner Notes: update this one to read it.")
    if problems and problems[0].startswith("line 1:"):
        raise ValueError("That isn't a file of corrections: Export writes one.")
    out = {"lines": len(rows), "new": 0, "newer": 0, "same": 0, "older": 0, "waiting": 0, "later": 0,
           "skipped": len(problems), "unknown": unknown, "problems": problems[:5], "systems": [], "rejoin": set()}
    moved: set[str] = set()
    adult_changed = False
    with store._write_lock, store.connect() as db:
        read = {r[0] for r in db.execute("SELECT system FROM catalog_state WHERE fetched_at > 0").fetchall()}
        for c in sorted(rows, key=lambda c: (c["at"], c["line"])):
            kinds = [c["kind"]]
            if not c["aside"] and c["kind"] in ("not_on", "kind") and QID_RE.fullmatch(c["subject"]):
                kinds = ["not_on", "kind"]
            elif not c["aside"] and c["kind"] in ("is", "same") and SHA1_RE.fullmatch(c["subject"]):
                kinds = ["is", "same"]
            here = [dict(r) for r in db.execute(
                f"SELECT id, kind, value, aside, at FROM corrections WHERE source = 'yours' AND system = ? "
                f"AND subject = ? AND kind IN ({','.join('?' * len(kinds))})", (c["system"], c["subject"], *kinds))
                    if r["kind"] == c["kind"] or not r["aside"]]
            if any(r["kind"] == c["kind"] and bool(r["aside"]) == c["aside"] and r["value"] == c["value"]
                   for r in here):
                out["same"] += 1
                continue
            if any(_day(r["at"])[1] >= _day(c["at"])[1] for r in here):
                out["older"] += 1
                continue
            out["newer" if here else "new"] += 1
            out["waiting"] += c["system"] not in read
            out["later"] += not c["aside"] and c["kind"] not in KINDS
            db.executemany("DELETE FROM corrections WHERE id = ?", [(r["id"],) for r in here])
            db.execute("INSERT INTO corrections(source, system, kind, subject, value, aside, evidence, at) "
                       "VALUES('yours', ?, ?, ?, ?, ?, ?, ?)",
                       (c["system"], c["kind"], c["subject"], c["value"], int(c["aside"]), c["evidence"], c["at"]))
            moved.add(c["system"])
            if c["kind"] == "adult":
                adult_changed = True
            if joins_moved(c["kind"], c["subject"]):
                out["rejoin"].add(c["system"])
                relink(db, c["system"])
        if preview:
            db.rollback()
        else:
            for system in sorted(moved):
                apply(db, system)
            _moved[0] += 1
    if not preview and adult_changed:
        adult.rebuild(store)
    out["systems"] = sorted(moved)
    out["rejoin"] = sorted(out["rejoin"]) if not preview else []
    out["said"] = import_said(out)
    return out


def import_said(out: dict) -> str:
    """"12 corrections: 9 new, 2 already here, 1 for a system not read yet." """
    n = out["lines"]
    parts = [f"{out[k]:,} {say}" for k, say in (
        ("new", "new"), ("newer", "newer than yours"), ("same", "already here"),
        ("older", "older than yours, left out"), ("waiting", "for a system not read yet"),
        ("later", "kept for a later version"), ("skipped", "that would not read"),
        ("unknown", "of a kind this version doesn't know")) if out[k]]
    head = f"{n:,} correction{'' if n == 1 else 's'}"
    return f"{head}: {', '.join(parts)}." if parts else f"{head}."


def write_mirror(store, folder: Path) -> None:
    """Write the export to the data folder, whole or not at all."""
    path = Path(folder) / MIRROR
    tmp = path.with_name(MIRROR + ".part")
    tmp.write_text(export(store), encoding="utf-8")
    tmp.replace(path)


def _keep_mirror(path: Path) -> None:
    """Copy the mirror aside, beside any copy kept before: the older one may be the better."""
    data, n = path.read_bytes(), 0
    while (to := path.with_name(MIRROR + ".bak" + (f".{n}" if n else ""))).exists() and to.read_bytes() != data:
        n += 1
    to.write_bytes(data)


def settle_mirror(store, folder: Path) -> dict | None:
    """At start: with no corrections of yours (a database made anew) and a mirror in the data
    folder, bring them back from it, and say so in the events log; with corrections of yours and
    no mirror yet (the first start of a version that writes one), write it. What import_text
    said when it brought some back, else None."""
    path = Path(folder) / MIRROR
    if store.one("SELECT 1 AS x FROM corrections WHERE source = 'yours' LIMIT 1"):
        if not path.exists():
            write_mirror(store, folder)
        return None
    if not path.is_file():
        return None
    try:
        out = import_text(store, path.read_text(encoding="utf-8", errors="replace"))
    except ValueError:  # a newer format, or no file of corrections: the next save writes over it
        _keep_mirror(path)
        raise
    if out["skipped"] or out["unknown"]:  # the next save writes the mirror without what this version can't read
        _keep_mirror(path)
    if not out["lines"]:
        return None
    store.log("corrections", f"Brought back your corrections from {MIRROR} in the data folder, "
              f"the database being new: {out['said']}")
    return out
