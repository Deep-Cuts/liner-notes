"""Behind a game: how it was made and how it sounds, told from what Liner Notes already keeps.

The making of quotes the opening of the article's Development section (or Production, Design,
Background) and names the works the game was inspired by, based on or influenced by; its art, the
opening of a section on its art or graphics when the article has one. The music names the game's
composers, with how many of your games each scored, and quotes the article's Music or Soundtrack
section. Only paragraphs are quoted, never a list (a track listing, a staff roll). The database
only: nothing here reads the network.
"""

from __future__ import annotations

import json
import re

from . import bands, engines, gems, sounds, techniques

MAKING = re.compile(r"^(development|production|creation|conception|background|making|design)\b", re.I)
ART = re.compile(r"\b(art|artwork|graphics|visuals?|art direction|character design|animation)\b", re.I)
MUSIC = re.compile(r"\b(music|soundtrack|audio|sound)\b", re.I)
QUOTE_SENTENCES = 3
QUOTE_MAX = 520  # characters; a quote stops at the sentence that would pass it
WORKS = (("P941", "Inspired by"), ("P144", "Based on"), ("P737", "Influenced by"))
COMPOSERS_SHOWN = 3
_P = re.compile(r"<p>(.*?)</p>", re.S | re.I)


def quote(section_html: str) -> str:
    """The opening sentences of a section's paragraphs, up to QUOTE_SENTENCES or QUOTE_MAX."""
    paras = [gems._plain(p) for p in _P.findall(section_html or "")]
    out: list[str] = []
    for s in gems.sentences("\n".join(p for p in paras if p)):
        if out and (len(out) >= QUOTE_SENTENCES or len(" ".join(out + [s])) > QUOTE_MAX):
            break
        out.append(s)
    return " ".join(out)


def _section(sections: list[dict], pattern: re.Pattern, skip: set[int] = frozenset(),
             avoid: re.Pattern | None = None) -> dict | None:
    """The first section whose title matches, as ``{title, at, quote}``: its own paragraphs, or
    when it is only a heading over subsections, its first subsection with any. `at` is the index of
    the quoted section, the page's anchor for it. A subsection whose title matches `avoid` is passed
    over (the Music under a Development heading is not how the game was made)."""
    for i, s in enumerate(sections):
        if i in skip or not pattern.search(s.get("title") or ""):
            continue
        level, j = s.get("level") or 2, i
        while j < len(sections) and (j == i or (sections[j].get("level") or 2) > level):
            if j != i and avoid and avoid.search(sections[j].get("title") or ""):
                j += 1
                continue
            text = quote(sections[j].get("html") or "")
            if text:
                return {"title": s["title"], "at": j, "quote": text}
            j += 1
    return None


def _article(store, qid: str) -> tuple[str | None, list[dict]]:
    row = store.one("SELECT a.title, a.sections FROM items i JOIN articles a ON a.title = i.enwiki WHERE i.qid = ?", (qid,))
    if not row:
        return None, []
    try:
        return row["title"], json.loads(row["sections"] or "[]")
    except ValueError:
        return row["title"], []


def behind(store, key: str) -> dict:
    """``{making, art, music}`` for the game `key`, each left out when there is nothing to tell.
    making: ``{title, at, quote, works: [{label, pairs: [(system, qid)]}], techniques: [{id, name}], engines: [{id, name}]}``; art: ``{title, at,
    quote}``; music: ``{composers: [{qid, name, games}], title, at, quote, chip}``, chip the
    system's sound chip (sounds.py) as ``{name, system, line}`` (name None for a machine with
    none) or None."""
    from . import fits
    g = store.one("SELECT g.key, g.system, m.qid FROM games g LEFT JOIN matches m ON m.key = g.key WHERE g.key = ?", (key,))
    if not g or not g["qid"]:
        return {}
    qid = g["qid"]
    title, sections = _article(store, qid)
    names = bands._Names(store)
    names.load([qid])
    facts = names.facts(qid)
    out: dict = {}

    made = _section(sections, MAKING, avoid=re.compile(f"{ART.pattern}|{MUSIC.pattern}", re.I))
    works = []
    owned = None
    for prop, label in WORKS:
        ids = [q for q in bands._ids(facts, prop) if q != qid]
        if ids:
            names.load(ids)
            owned = bands._owned(store) if owned is None else owned
            works.append({"label": label, "pairs": [(bands._place(names, owned, q, g["system"]), q) for q in ids]})
    used_tech = techniques.of_article(store, title)
    built = engines.of_game(store, qid)
    if made or works or used_tech or built:
        out["making"] = {**(made or {"title": None, "at": None, "quote": ""}), "works": works, "techniques": used_tech,
                         "engines": built}

    used = {made["at"]} if made else set()
    art = _section(sections, ART, used, avoid=MUSIC)
    if art and art["quote"] != (made or {}).get("quote"):
        out["art"] = art

    composers = []
    for pid in bands._ids(facts, "P86")[:COMPOSERS_SHOWN]:
        name = fits._label(store, pid)
        if name:
            composers.append({"qid": pid, "name": name, "games": len(fits.credited(store, pid))})
    music = _section(sections, MUSIC, used | ({art["at"]} if art else set()))
    if composers or music:
        c = sounds.CHIPS.get(g["system"])
        out["music"] = {"composers": composers, **(music or {"title": None, "at": None, "quote": ""}),
                        "chip": {"name": None if c.get("chipless") else c["name"], "system": g["system"],
                                 "line": "Mixed in software: the machine had no sound chip" if c.get("chipless")
                                 else f"Written for the {c['name']}"} if c else None}
    return out
