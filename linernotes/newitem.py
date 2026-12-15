"""A Wikidata item for a game Wikidata doesn't have, drafted for its owner to make.

A game with no Wikidata item (one in the library that matched nothing, or one only
libretro-database names) can't be matched, listed under Missing or given credits. Its owner
can make the item under their own Wikidata account: ``draft`` writes the statements Liner
Notes can stand behind as QuickStatements v1 commands, and a link that opens the tool with
them filled in (quickstatements.toolforge.org, "#/v1=": a tab written as ``|``, a new line as
``||``, the whole URL-encoded). The owner reads them there, changes what they like and runs
the batch. Liner Notes never edits Wikidata, and drafting asks nothing of Wikimedia.

What goes in:

- an English label (libretro's title when it has one, else the library's name) and a
  description, "1993 video game", so the item's label and description differ from another
  game of the same name;
- instance of (P31) video game, and platform (P400) the system's first Wikidata platform,
  the one the system's catalogue is read by, so the next catalogue read finds the new item
  and the game matches as usual;
- publication date (P577): libretro's year, else the gamelist's date at its precision;
- developer (P178) and publisher (P123), when the name is the label of exactly one company
  that games already read from Wikidata credit as developer or publisher. Any other name is
  left for the owner to look up (``todo``), with a search link.

Each statement from libretro-database carries a reference: the file it was read from (S854)
and the day it was read (S813). The library's gamelist has no public page to cite, so its
facts go in without one and the draft says where they came from.
"""

from __future__ import annotations

import re
import time
import urllib.parse

from . import names, systems

TOOL = "https://quickstatements.toolforge.org/#/v1="
VIDEO_GAME = "Q7889"
RDB_PAGE = "https://github.com/libretro/libretro-database/blob/master/rdb/{name}.rdb"
LIBRETRO = "libretro-database"
GAMELIST = "your library's gamelist"
LIBRARY = "where it sits in your library"
COMPANY_PROPS = {"P178": "Developer", "P123": "Publisher"}
DATE_RE = re.compile(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?")


def _text(s: str) -> str:
    """A value QuickStatements can carry: in double quotes, so none inside, and no tab, new line or
    pipe, which the link uses for both."""
    s = re.sub(r"[\t\r\n|]+", " ", s or "").replace('"', "'")
    return '"' + re.sub(r"\s+", " ", s).strip() + '"'


def _time(year: int, month: int = 0, day: int = 0) -> str:
    """A Wikidata time at the precision known: 9 a year, 10 a month, 11 a day."""
    precision = 11 if day else 10 if month else 9
    return f"+{year:04d}-{month:02d}-{day:02d}T00:00:00Z/{precision}"


def _date(released: str, year: int | None) -> tuple[str, str] | None:
    """(QuickStatements time, as people read it) from a gamelist's date or year."""
    m = DATE_RE.match(released or "")
    if m and 1940 <= int(m.group(1)) <= 2100:
        y, mo, d = int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0)
        if not 1 <= mo <= 12:
            mo = d = 0
        if not 1 <= d <= 31:
            d = 0
        return _time(y, mo, d), "-".join(p for p in (m.group(1), m.group(2) if mo else "", m.group(3) if d else "") if p)
    if year and 1940 <= year <= 2100:
        return _time(year), str(year)
    return None


def source_url(system: str) -> str:
    """The libretro-database file a system's names were read from; the repository when there are
    several, as known_names doesn't say which one a name came from."""
    files = names.databases(system)
    if len(files) == 1:
        return RDB_PAGE.format(name=urllib.parse.quote(files[0]))
    return names.SOURCE["url"]


def company(store, name: str) -> str | None:
    """The Wikidata item of a developer or publisher by its name: the one item with that label
    (any case) that a game already read credits as developer or publisher. None when there is no
    such item, or more than one."""
    if not (name or "").strip():
        return None
    found = set()
    for r in store.all("SELECT qid FROM labels WHERE lower(label) = lower(?)", (name.strip(),)):
        used = store.one(
            """SELECT 1 AS x FROM items WHERE instr(facts, ?1) > 0 AND (
                 EXISTS (SELECT 1 FROM json_each(items.facts, '$.facts.P178') j
                         WHERE json_extract(j.value, '$.id') = ?1) OR
                 EXISTS (SELECT 1 FROM json_each(items.facts, '$.facts.P123') j
                         WHERE json_extract(j.value, '$.id') = ?1)) LIMIT 1""", (r["qid"],))
        if used:
            found.add(r["qid"])
    return found.pop() if len(found) == 1 else None


def libretro_row(store, system: str, title: str) -> dict | None:
    return store.one("SELECT * FROM known_names WHERE system = ? AND key = ? AND source = 'libretro'",
                     (system, names.name_key(title)))


def draft(store, system: str, title: str, game: dict | None = None) -> dict:
    """The statements for a new item for `title` on `system`, and the link that opens QuickStatements
    with them. `game` is the library's row for a game you have (its gamelist's facts); without it
    the game is one libretro-database names. ``exists`` is set instead when libretro's name for it
    is already joined to a Wikidata item: then it wants matching, not making."""
    sysdef = systems.get(system)
    if not sysdef or not sysdef.platforms:
        raise ValueError("Liner Notes doesn't know this system's Wikidata platform.")
    lr = libretro_row(store, system, title)
    if lr and lr["qid"]:
        return {"exists": lr["qid"]}
    if not lr and not game:
        raise KeyError(title)
    game = game or {}
    state = store.one("SELECT fetched_at FROM known_state WHERE system = ?", (system,)) if lr else None
    read = time.gmtime(state["fetched_at"]) if state and state["fetched_at"] else None
    ref = [("S854", _text(source_url(system)))]
    if read:
        ref.append(("S813", _time(read.tm_year, read.tm_mon, read.tm_mday)))

    label = (lr["title"] if lr else "") or game.get("name") or title
    statements: list[dict] = []
    todo: list[dict] = []

    def add(prop: str, what: str, value: str, shown: str, source: str):
        statements.append({"prop": prop, "what": what, "value": value, "shown": shown, "source": source,
                           "cited": source == LIBRETRO, "gamelist": source == GAMELIST})

    add("P31", "Instance of", VIDEO_GAME, "video game", "")
    add("P400", "Platform", sysdef.platforms[0], sysdef.name, LIBRETRO if lr else LIBRARY)
    year_text = ""
    if lr and lr["year"]:
        add("P577", "Publication date", _time(lr["year"]), str(lr["year"]), LIBRETRO)
        year_text = str(lr["year"])
    else:
        d = _date(game.get("released") or "", game.get("year"))
        if d:
            add("P577", "Publication date", d[0], d[1], GAMELIST)
            year_text = d[1][:4]
    for prop, what in COMPANY_PROPS.items():
        field = "developer" if prop == "P178" else "publisher"
        name, source = ((lr[field], LIBRETRO) if lr and lr[field] else (game.get(field) or "", GAMELIST))
        name = name.strip()
        if not name:
            continue
        qid = company(store, name)
        if qid:
            add(prop, what, qid, name, source)
        else:
            todo.append({"prop": prop, "what": what, "name": name, "source": source,
                         "search": "https://www.wikidata.org/w/index.php?search=" + urllib.parse.quote(name)})

    description = f"{year_text} video game" if year_text else "video game"
    lines = ["CREATE", f"LAST\tLen\t{_text(label)}", f"LAST\tDen\t{_text(description)}"]
    for s in statements:
        cite = [x for pair in ref for x in pair] if s["cited"] else []
        lines.append("\t".join(["LAST", s["prop"], s["value"], *cite]))
    commands = "\n".join(lines)
    return {"label": label, "description": description, "system": system, "statements": statements,
            "todo": todo, "commands": commands, "url": link(commands),
            "source": {**names.SOURCE, "file": source_url(system)} if lr else None}


def link(commands: str) -> str:
    """QuickStatements opened with these v1 commands, ready to run."""
    return TOOL + urllib.parse.quote(commands.replace("\t", "|").replace("\n", "||"), safe="")
