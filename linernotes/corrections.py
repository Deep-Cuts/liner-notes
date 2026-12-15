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

This version applies corrections to Wikidata games (``apply_catalog``): ``not_on`` (the game never
came out on the system: ``catalog.kind = 'elsewhere'``, which every query that offers games leaves
out), ``kind``, ``name`` and ``year``. Dump corrections (is, same, apart; kind, name and year on a
dump) come with the dump layer's pass.
"""

from __future__ import annotations

import json
import re
import time

from . import systems

KINDS = ("not_on", "kind", "name", "year")  # the kinds this version applies
# What `kind` may say a game is, and the catalog.kind each writes ('' is a game as sold).
GAME_KINDS = {"sold": "", "hack": "hack", "bootleg": "bootleg", "homebrew": "homebrew",
              "unreleased": "unreleased", "unlicensed": "unlicensed", "aftermarket": "aftermarket",
              "not_game": "not_game"}
ELSEWHERE = "elsewhere"  # catalog.kind of a game that never came out on the system
FIELD = {"not_on": "kind", "kind": "kind", "name": "label", "year": "year"}  # the column each writes
QID_RE = re.compile(r"Q[1-9]\d{0,11}")
SHA1_RE = re.compile(r"sha1:[0-9a-f]{40}")
FIRST_YEAR = 1947  # the cathode-ray tube amusement device
SAID = {"hack": "a hack", "bootleg": "a bootleg", "homebrew": "homebrew", "unreleased": "never released",
        "unlicensed": "unlicensed", "aftermarket": "an aftermarket release", "not_game": "not a game",
        "sold": "a game that was sold"}


def check(system: str, kind: str, subject: str, value) -> str:
    """The correction's value as it is stored, or ValueError saying what is wrong with it."""
    if not systems.get(system) or not systems.get(system).platforms:
        raise ValueError("Not a system Liner Notes reads a catalogue for.")
    if kind not in KINDS:
        raise ValueError("Not a kind of correction: " + str(kind)[:40])
    if SHA1_RE.fullmatch(subject or ""):
        raise ValueError("Corrections to a dump come later: name its Wikidata game.")
    if not QID_RE.fullmatch(subject or ""):
        raise ValueError("Not a Wikidata item.")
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


def says(c: dict) -> str:
    """What a correction says, as a line ends: "never came out on the PSP"."""
    where = systems.display(c["system"])
    if c["kind"] == "not_on":
        return f"never came out on the {where}"
    if c["kind"] == "kind":
        return "is " + SAID.get(c["value"], c["value"])
    if c["kind"] == "name":
        return f'is called "{c["value"]}"'
    return f"came out on the {where} in {c['value']}"


# What a correction's "How do you know?" may say of your copy: the facts its header and hashes give,
# never the file's name or where it is (cartridge.describe).
EVIDENCE_FACTS = ("Title", "Internal title", "Overseas title", "Japanese title", "Cartridge name", "Game code",
                  "Serial", "Product code", "Region", "Regions", "Destination", "Version", "Maker", "Licensee",
                  "Manufacturer", "Copyright")


def evidence(facts: dict) -> str:
    """What your copy says, as a correction's evidence: the verified dump it is, its header's title,
    serial and region, its size and hashes. '' when nothing was read."""
    parts = []
    if facts.get("dat"):
        parts.append(f"No-Intro: {facts['dat']}")
    elif facts.get("dump"):
        d = facts["dump"]
        parts.append(f"{'Redump' if d.get('source') == 'redump' else 'No-Intro'}: {d.get('name')}")
    parts += [f"{k}: {v}" for k, v in facts.get("facts") or [] if k in EVIDENCE_FACTS and str(v).strip()]
    if facts.get("size"):
        parts.append(f"{int(facts['size']):,} bytes")
    parts += [f"{label} {facts[k]}" for k, label in (("crc32", "CRC32"), ("sha1", "SHA-1")) if facts.get(k)]
    return f"My copy: {'; '.join(parts)}." if parts else ""


def of_game(store, system: str, qid: str) -> dict | None:
    """What a Wikidata game's page needs for Something wrong?: the catalogue's name, year and kind as
    shown, what the sources said where a correction replaced them (catalog.fixed), and the
    corrections of it, oldest first, each with what it says. None when the system's catalogue
    doesn't list the game: nothing of it is here to correct."""
    if not qid:
        return None
    cat = store.one("SELECT label, year, kind, fixed FROM catalog WHERE system = ? AND qid = ?", (system, qid))
    if not cat:
        return None
    rows = store.all("SELECT id, source, kind, value, aside, ref, at, state FROM corrections "
                     "WHERE system = ? AND subject = ? ORDER BY at, id", (system, qid))
    return {"label": cat["label"], "year": cat["year"], "kind": cat["kind"] or "", "fixed": _json(cat["fixed"]),
            "list": [{**r, "aside": bool(r["aside"]), "says": says({**r, "system": system})}
                     for r in rows if r["kind"] in KINDS]}


# -- applying ---------------------------------------------------------------------------------------

def apply(db, system: str) -> None:
    """Every pass this version has, over the system's rows, inside the caller's write (`db`)."""
    apply_catalog(db, system)


def apply_catalog(db, system: str) -> None:
    """Put back what corrections replaced in the system's catalogue, then apply the ones that hold:
    for each game and column, yours (unless it only sets aside the shared one), else the shared
    list's, the newer first. Each correction's state says whether it applies (''), waits for its
    game (``waiting``: not in the catalogue, or the catalogue not read) or is what the sources say
    now (``agrees``: a game Wikidata no longer files here, for ``not_on``)."""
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
        if c["kind"] not in KINDS:  # a later pass's
            continue
        if c["aside"] or (c["source"] == "shared" and (c["kind"], c["subject"]) in aside):
            states[c["id"]] = ""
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
    db.executemany("UPDATE corrections SET state = ? WHERE id = ? AND state != ?",
                   [(s, i, s) for i, s in states.items()])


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
    here. Returns {correction, replaced: [the corrections of yours it replaced]}."""
    value = check(system, kind, subject, value)
    evidence = str(evidence or "").strip()[:2000]
    with store._write_lock, store.connect() as db:
        rival = ("not_on", "kind") if kind in ("not_on", "kind") else (kind,)
        gone = [_row(r) for r in db.execute(
            f"SELECT * FROM corrections WHERE source = 'yours' AND system = ? AND subject = ? AND aside = 0 "
            f"AND kind IN ({','.join('?' * len(rival))})", (system, subject, *rival)).fetchall()]
        db.execute(f"DELETE FROM corrections WHERE source = 'yours' AND system = ? AND subject = ? "
                   f"AND kind IN ({','.join('?' * len(rival))})", (system, subject, *rival))
        cid = db.execute("INSERT INTO corrections(source, system, kind, subject, value, evidence, at) "
                         "VALUES('yours', ?, ?, ?, ?, ?, ?)",
                         (system, kind, subject, value, evidence, time.time())).lastrowid
        apply(db, system)
        c = _row(db.execute("SELECT * FROM corrections WHERE id = ?", (cid,)).fetchone())
        name = _name(db, system, subject)
    store.log("corrections", f"Corrected {name} ({systems.display(system)}): {says(c)}.")
    return {"correction": c, "replaced": [g for g in gone if (g["kind"], g["value"]) != (kind, value)]}


def undo(store, cid: int) -> dict:
    """Take back a correction of yours: what it replaced is put back at once."""
    with store._write_lock, store.connect() as db:
        r = db.execute("SELECT * FROM corrections WHERE id = ? AND source = 'yours'", (cid,)).fetchone()
        if not r:
            raise KeyError(cid)
        c = _row(r)
        db.execute("DELETE FROM corrections WHERE id = ?", (cid,))
        apply(db, c["system"])
        name = _name(db, c["system"], c["subject"])
    store.log("corrections", f"Took back the correction of {name} ({systems.display(c['system'])}): {says(c)}.")
    return {"undone": c}


def _row(r) -> dict:
    d = dict(r)
    d["aside"] = bool(d["aside"])
    return d


def _name(db, system: str, subject: str) -> str:
    """The game's name as its source gives it, for the events log."""
    r = db.execute("SELECT label, fixed FROM catalog WHERE system = ? AND qid = ?", (system, subject)).fetchone()
    if not r:
        return subject
    return _json(r[1]).get("label") or r[0]
