"""The name of every game a system had, for search, from its dump lists or libretro-database.

libretro-database (github.com/libretro/libretro-database, CC BY-SA 4.0)
compiles what it knows of each system's dumps into one file,
``rdb/<System>.rdb``: a record per dump with its name and, when known, the
developer, publisher, release year and genre. The page credits it wherever
its names show.

Liner Notes reads that file for each system in the library once, and again
a month later (``REREAD_DAYS``), through the same GitHub gate as the
pictures. The dumps of one game ("(USA)", "(Europe) (Rev 1)", "[b]") become
one name per system in ``known_names``, with the year, developer, publisher
and genre most of its dumps agree on. Prototypes, demos, hacks and pirate
copies are left out.

Where a system's verified dump lists are read (dumps.py: the consoles,
handhelds and arcade), its names are its games' there instead
(dumps.search_names): every name each was sold under, joined to the Wikidata
game its game joined, so only games someone has dumped are found, and a game
only the lists know opens its own page. The rdb still gives what the lists
don't: years, makers and genres, fan translations and enhancement chips.

``link`` joins each name to the system's Wikidata catalogue by name, so a
search result Wikidata knows opens the page for a game you don't have, and
adds the catalogue games libretro has no name for. Only names, years and
makers are kept: no pictures, no text. Two things more about the cartridge
come along: the size of its dumps and the enhancement chip its board carries
(``enhancement_hw``, listed for the Super NES and the Mega Drive; the Super
NES boards it leaves out, the DSP and SA-1 among them, from boardchips.py).
Inside the cartridge tells them with no library (bands.py), where there is
no header to read.

``search`` finds names by their words, and, with a typo, by their trigrams
(SQLite FTS5's trigram tokenizer, when this SQLite has it).
"""

from __future__ import annotations

import collections
import difflib
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import adult, boardchips, boxart, match

RDB = "https://raw.githubusercontent.com/libretro/libretro-database/master/rdb/{name}.rdb"
SOURCE = {"name": "libretro-database", "url": "https://github.com/libretro/libretro-database",
          "license": "CC BY-SA 4.0", "license_url": "https://creativecommons.org/licenses/by-sa/4.0/"}
MAX_BYTES = 48 * 1024 * 1024  # the largest today, the ZX Spectrum's, is 15 MB
TIMEOUT = 120
REREAD_DAYS = 30
RETRY_DAYS = (1, 7, 30)  # a system's file refused once, twice, more: asked for again after
FAILED = "libretro names"  # the wiki_failures kind
# Systems libretro-thumbnails has no repository for, but libretro-database has a file for.
EXTRA = {"apple2": ("Apple - II",)}
# Dumps that are not the game as sold. Unlicensed, aftermarket and homebrew games stay: they are games.
SKIP = {"beta", "proto", "prototype", "demo", "sample", "hack", "pirate", "kiosk", "debug", "bootleg",
        "program", "test program"}
CATALOG_SKIP = {"hack", "bootleg", "accessory"}  # catalogue kinds that are not a game to search for
CUT_RE = re.compile(r"\s*[\(\[]")
TAGS_RE = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")
# GoodTools' and TOSEC's flags for a hack ("[h]", "[h2 Vimm]", "[hM04]") and a pirate cart ("[p]", "[p1]").
# Lower case only: "[P1 mode]" is a Vs. cabinet's player side, "[pt-br]" a translation's language.
HACK_RE = re.compile(r"\[h[A-Z\d]*[\s\]]")
PIRATE_RE = re.compile(r"\[p\d*[\s\]]")
ARTICLE_RE = re.compile(r"^(.+?), (The|A|An)( - .+)?$")
# DOS names mark a demo without brackets: "Tin Knight Demo", "Hollow Family, The Beta".
TRAILING_RE = re.compile(r"\s(?:demo|beta|proto|prototype|preview|shareware demo)$", re.I)
FUZZY = 0.85  # how alike a name's words must be to the words searched for, without every word in it
WIDE = 2000  # the most names one search looks at


def databases(system_id: str) -> tuple[str, ...]:
    """libretro-database's names for the system's files, in the order to read them."""
    if system_id in EXTRA:
        return EXTRA[system_id]
    return tuple(r.replace("_", " ") for r in boxart.REPOS.get(system_id, ()))


def fetch_bytes(url: str, timeout: float = TIMEOUT) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": boxart.AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(MAX_BYTES + 1)
        length = r.headers.get("Content-Length")
    if len(data) > MAX_BYTES:
        raise ValueError("file too large")
    if length and length.isdigit() and len(data) < int(length):
        raise boxart.Incomplete(f"got {len(data)} of {length} bytes")
    return data


# -- a large file, a block at a time ---------------------------------------------------------------
# A file that may pass MAX_BYTES (a pressing's or Picture Disc's frames tar: hundreds of MB once the
# computers' frames ship) is never held whole: it is written to disk as it arrives and hashed on
# the way, under a cap of its own. A fetch that can do this carries it as ``fetch.save`` (saver).

BLOCK = 1 << 20


def stream(r, path: Path, cap: int) -> str:
    """Write an open response's body to `path` a block at a time, hashing it as it comes, and
    return its sha256. ValueError past `cap` bytes (or a Content-Length over it, before any is
    read), boxart.Incomplete when it ends short of its Content-Length. It is written beside `path`
    as a .part and moved into place only whole, so a stop never leaves half a file there."""
    path = Path(path)
    length = (r.headers or {}).get("Content-Length")
    length = int(length) if length and str(length).isdigit() else None
    if length is not None and length > cap:
        raise ValueError(f"file too large: {length} bytes, more than {cap}")
    tmp = path.with_name(path.name + ".part")
    digest, got = hashlib.sha256(), 0
    try:
        with open(tmp, "wb") as f:
            while block := r.read(min(BLOCK, cap + 1 - got)):
                got += len(block)
                if got > cap:
                    raise ValueError(f"file too large: more than {cap} bytes")
                digest.update(block)
                f.write(block)
        if length is not None and got < length:
            raise boxart.Incomplete(f"got {got} of {length} bytes")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return digest.hexdigest()


def save(url: str, path: Path, cap: int, timeout: float = TIMEOUT) -> str:
    """``fetch_bytes`` for a large file: `url` streamed to `path` under `cap` (``stream``); its
    sha256."""
    req = urllib.request.Request(url, headers={"User-Agent": boxart.AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return stream(r, path, cap)


fetch_bytes.save = save


def saving(fetch):
    """A save(url, path, cap) for a fetch that returns bytes whole: a test's fake host, or one
    with no ``save`` of its own. The same cap holds, and the file is written as ``stream`` writes."""
    def save_(url: str, path: Path, cap: int) -> str:
        data = fetch(url)
        if len(data) > cap:
            raise ValueError(f"file too large: {len(data)} bytes, more than {cap}")
        path = Path(path)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        return hashlib.sha256(data).hexdigest()
    return save_


def saver(fetch):
    """How `fetch` saves a large file to disk: its own ``save`` when it has one (fetch_bytes,
    pressbuild.GitHub), else whole through ``saving``."""
    return getattr(fetch, "save", None) or saving(fetch)


# -- reading an rdb file --------------------------------------------------------------------------

def records(data: bytes):
    """Each record of an rdb file, as a dict. The file is "RARCHDB\\0", where its index starts
    (8 bytes), then one MessagePack map per dump, ended by a nil."""
    if data[:8] != b"RARCHDB\0":
        raise ValueError("not a libretro-database file")
    try:
        yield from _maps(memoryview(data), 16)
    except IndexError:
        raise ValueError("libretro-database file cut short") from None


def _maps(data, pos: int):
    def value(pos):
        b = data[pos]
        pos += 1
        if b <= 0x7f:
            return b, pos
        if b >= 0xe0:
            return b - 256, pos
        if 0x80 <= b <= 0x8f:
            return mapping(b & 0x0f, pos)
        if 0x90 <= b <= 0x9f:
            return array(b & 0x0f, pos)
        if 0xa0 <= b <= 0xbf:
            n = b & 0x1f
            return str(data[pos:pos + n], "utf-8", "replace"), pos + n
        if b == 0xc0:
            return None, pos
        if b in (0xc2, 0xc3):
            return b == 0xc3, pos
        width = {0xc4: 1, 0xc5: 2, 0xc6: 4, 0xd9: 1, 0xda: 2, 0xdb: 4, 0xcc: 1, 0xcd: 2, 0xce: 4, 0xcf: 8,
                 0xd0: 1, 0xd1: 2, 0xd2: 4, 0xd3: 8, 0xdc: 2, 0xdd: 4, 0xde: 2, 0xdf: 4}.get(b)
        if width is None:
            raise ValueError(f"unknown MessagePack type {b:#x}")
        n = int.from_bytes(data[pos:pos + width], "big", signed=0xd0 <= b <= 0xd3)
        if len(data[pos:pos + width]) < width:
            raise IndexError
        pos += width
        if b in (0xc4, 0xc5, 0xc6):
            return bytes(data[pos:pos + n]), pos + n
        if b in (0xd9, 0xda, 0xdb):
            return str(data[pos:pos + n], "utf-8", "replace"), pos + n
        if b in (0xdc, 0xdd):
            return array(n, pos)
        if b in (0xde, 0xdf):
            return mapping(n, pos)
        return n, pos

    def mapping(n, pos):
        out = {}
        for _ in range(n):
            k, pos = value(pos)
            v, pos = value(pos)
            if isinstance(k, str):
                out[k] = v
        return out, pos

    def array(n, pos):
        out = []
        for _ in range(n):
            v, pos = value(pos)
            out.append(v)
        return out, pos

    while data[pos] != 0xc0:
        rec, pos = value(pos)
        if isinstance(rec, dict):
            yield rec


# -- names ----------------------------------------------------------------------------------------

def display(title: str) -> str:
    """'Hollow Family, The - Night Shift' as 'The Hollow Family - Night Shift'."""
    m = ARTICLE_RE.match(title)
    return f"{m.group(2)} {m.group(1)}{m.group(3) or ''}" if m else title


def parse_name(name: str) -> str | None:
    """A dump's name as the game's title, or None for a dump that is not the game as sold.

    No-Intro ("Tin Knight II (USA) (Rev 1)"), TOSEC ("Tin Knight (1990)(Acme)[a]") and plain
    names ("Tin Knight") all lose what follows the title."""
    m = CUT_RE.search(name)
    title = (name[:m.start()] if m else name).strip()
    if not title or TRAILING_RE.search(title):
        return None
    if m:
        # A fan translation is often patched onto a hacked dump ("Uchuusen - Cosmo Carrier (Japan)[h]
        # [tr en Gil Galad]"): it stays, for its fan language.
        if PIRATE_RE.search(name, m.start()) or (HACK_RE.search(name, m.start()) and not FAN_RE.search(name)):
            return None
        for tag in TAGS_RE.findall(name[m.start():]):
            t = tag.strip().lower()
            if t in SKIP or t.split(" ")[0] in SKIP:
                return None
    return display(title)


# The language a dump is in, from its tags, when it names no languages of its own ("(En,Fr,De)"):
# the region's (No-Intro "(USA)", GoodTools "(U)", TOSEC "(US)"). Europe's dumps name their
# languages when they have more than English.
REGION_LANGS = {
    "usa": "en", "europe": "en", "world": "en", "uk": "en", "united kingdom": "en", "australia": "en",
    "canada": "en", "new zealand": "en", "japan": "ja", "korea": "ko", "china": "zh", "taiwan": "zh",
    "hong kong": "zh", "germany": "de", "france": "fr", "spain": "es", "italy": "it", "brazil": "pt",
    "portugal": "pt", "netherlands": "nl", "sweden": "sv", "russia": "ru", "denmark": "da",
    "norway": "no", "finland": "fi", "poland": "pl", "greece": "el",
    "u": "en", "e": "en", "w": "en", "j": "ja", "k": "ko", "g": "de", "f": "fr", "s": "es", "i": "it",
    "b": "pt", "us": "en", "eu": "en", "jp": "ja", "kr": "ko", "de": "de", "fr": "fr", "es": "es",
    "it": "it", "br": "pt", "nl": "nl",
}
LANG_CODES = {"en", "ja", "fr", "de", "es", "it", "pt", "nl", "sv", "no", "da", "fi", "pl", "ru", "ko",
              "zh", "el", "ca", "cs", "hu", "tr", "ar", "he"}
# Fan translations: libretro's "[tr en]", GoodTools' "[T+Eng]" and "[T-En by ...]".
FAN_RE = re.compile(r"\[(?:tr\s+([a-z]{2})|T[+-]([A-Za-z]{2,3}))", re.I)
FAN_LONG = {"eng": "en", "fre": "fr", "fra": "fr", "ger": "de", "deu": "de", "spa": "es", "ita": "it",
            "por": "pt", "rus": "ru", "chi": "zh", "kor": "ko", "dut": "nl", "swe": "sv", "pol": "pl",
            "nor": "no", "dan": "da", "fin": "fi", "gre": "el", "cat": "ca"}


def languages(name: str) -> tuple[set[str], set[str]]:
    """What a dump's name says of its language: (official, fan). A fan translation or hack says
    nothing of the game as sold; its translation's language is a fan one. A dump that names no
    region nor language says nothing."""
    fan = set()
    for short, long in FAN_RE.findall(name):
        code = (short or FAN_LONG.get(long.lower()[:3], long.lower()[:2])).lower()
        if code in LANG_CODES:
            fan.add(code)
    if fan or HACK_RE.search(name):
        return set(), fan
    named, regional = set(), set()
    # A language list on a dump GoodTools flags (a bad dump, an alternate, one patched: "[b2]") may
    # be its patch's: "Clock Tower (Japan) (En,Ja)[b2]". Its region still says where it was sold.
    flagged = any(t != "!" for t in re.findall(r"\[([^\]]*)\]", name))
    for tag in TAGS_RE.findall(name):
        if name[name.find(tag) - 1] != "(":
            continue  # [brackets] are GoodTools flags, not regions
        parts = [p.strip() for p in re.split(r"[,+]|\s-\s", tag) if p.strip()]
        if parts and all(re.fullmatch(r"[A-Z][a-z]", p) and p.lower() in LANG_CODES for p in parts):
            named |= set() if flagged else {p.lower() for p in parts}  # No-Intro's "(En,Fr,De)"
        elif parts and all(re.fullmatch(r"[a-z]{2}(-[a-z]{2})*", p) for p in parts):
            named |= set() if flagged else {c for p in parts for c in p.split("-") if c in LANG_CODES}  # TOSEC's "(en-de)"
        else:
            for p in parts:
                low = p.lower()
                if low in REGION_LANGS:
                    regional.add(REGION_LANGS[low])
                elif re.fullmatch(r"[UEJW]{2,4}", p):  # GoodTools' "(UE)", "(JU)"
                    regional |= {REGION_LANGS[c.lower()] for c in p}
    return (named or regional), set()


LANGUAGE_NAMES = {"en": "English", "ja": "Japanese", "fr": "French", "de": "German", "es": "Spanish",
                  "it": "Italian", "pt": "Portuguese", "nl": "Dutch", "sv": "Swedish", "no": "Norwegian",
                  "da": "Danish", "fi": "Finnish", "pl": "Polish", "ru": "Russian", "ko": "Korean",
                  "zh": "Chinese", "el": "Greek", "ca": "Catalan", "cs": "Czech", "hu": "Hungarian",
                  "tr": "Turkish", "ar": "Arabic", "he": "Hebrew"}


def readers(store) -> tuple[list[str], bool]:
    """The languages you read (Settings, English unless changed) and whether a fan translation
    into one of them counts as yours (unless Settings say not)."""
    langs = [x for x in (store.setting("languages", ["en"]) or []) if x in LANGUAGE_NAMES] or ["en"]
    return langs, bool(store.setting("fan_translations", True))


def unreadable_sql(store, sys_col: str = "c.system", qid_col: str = "c.qid",
                   japan_col: str | None = "b.japan") -> tuple[str, list]:
    """An SQL condition true for a catalogue game you can't read: its dumps say what languages it
    came out in and none is yours (nor a fan translation's, when those count). A game no dump says
    anything of falls back on its box art: Japan-only, unless you read Japanese."""
    langs, fan = readers(store)
    pair = f"k.system = {sys_col} AND k.qid = {qid_col}"
    known = f"EXISTS (SELECT 1 FROM known_names k WHERE {pair} AND (k.langs != '' OR k.fan_langs != ''))"
    listed = "',' || k.langs || ',' || " + ("k.fan_langs || ','" if fan else "','")
    yours = (f"EXISTS (SELECT 1 FROM known_names k WHERE {pair} AND ("
             + " OR ".join(f"({listed}) LIKE ?" for _ in langs) + "))")
    args = [f"%,{x},%" for x in langs]
    sql = f"({known} AND NOT {yours})"
    if japan_col and "ja" not in langs:
        sql = f"({sql} OR (NOT {known} AND COALESCE({japan_col}, 0) = 1))"
    return sql, args


def language_of(store, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], dict]:
    """What the dumps say of each (system, qid)'s languages: {"langs": [...], "fan": [...]}, only
    for those some dump says something of."""
    out: dict[tuple[str, str], dict] = {}
    pairs = list(dict.fromkeys(p for p in pairs if p[1]))
    for i in range(0, len(pairs), 400):
        batch = pairs[i:i + 400]
        for r in store.all(f"""SELECT system, qid, langs, fan_langs FROM known_names
                               WHERE (langs != '' OR fan_langs != '')
                               AND (system, qid) IN (VALUES {",".join("(?,?)" for _ in batch)})""",
                           [v for p in batch for v in p]):
            got = out.setdefault((r["system"], r["qid"]), {"langs": set(), "fan": set()})
            got["langs"] |= {x for x in r["langs"].split(",") if x}
            got["fan"] |= {x for x in r["fan_langs"].split(",") if x}
    return {k: {"langs": sorted(v["langs"]), "fan": sorted(v["fan"] - v["langs"])} for k, v in out.items()}


def readable(who: tuple[list[str], bool], langs: list[str], fan: list[str]) -> bool:
    """Whether a game whose dumps say these languages is in one you read (a fan translation's
    counting when Settings say so). With nothing said, it is. ``who`` is ``readers``' answer, read
    once for a whole list: reading the settings for each of a broad search's games took seconds."""
    yours, fan_ok = who
    return (not langs and not fan) or bool(set(yours) & (set(langs) | (set(fan) if fan_ok else set())))


def language_note(who: tuple[list[str], bool], langs: list[str], fan: list[str]) -> str:
    """A card's note when the game didn't come out in a language you read: "Japanese only",
    "Japanese only: English fan translation". '' when it did, or nothing says. ``who`` as for
    ``readable``."""
    yours, _ = who
    if not langs and not fan or set(langs) & set(yours):
        return ""
    said = " and ".join(LANGUAGE_NAMES.get(x, x) for x in langs[:2]) + " only" if langs else "Not released in English"
    if not langs and yours != ["en"]:
        said = "No official release in your language"
    tr = [LANGUAGE_NAMES.get(x, x) for x in fan if x in yours]
    return f"{said}: {tr[0]} fan translation" if tr else said


def name_key(title: str) -> str:
    """The key names are grouped and joined by: match.key, or for a name in another script
    (which match.key folds to nothing) the name itself, lower case, without spaces."""
    return match.key(title) or re.sub(r"\s+", "", title.lower())


def words(title: str) -> str:
    """What search looks in: the name's words, normalised as matching normalises them."""
    return " ".join(match.tokens(title)) or title.lower().strip()


def collapse(recs) -> list[dict]:
    """One row per game from a system's dumps: {key, title, year, developer, publisher, genre,
    langs, fan_langs, chip, size}. The title most dumps carry, the earliest year, the maker most
    dumps agree on, the languages it was sold in and those fans translated it into ("en,ja"), the
    enhancement chip on its board ('' for none) and the size most of its dumps have (None unknown)."""
    groups: dict[str, dict] = {}
    for r in recs:
        name = r.get("name")
        if not isinstance(name, str):
            continue
        title = parse_name(name)
        if not title:
            continue
        key = name_key(title)
        g = groups.get(key)
        if g is None:
            g = groups[key] = {"titles": collections.Counter(), "years": [],
                               "developer": collections.Counter(), "publisher": collections.Counter(),
                               "genre": collections.Counter(), "langs": set(), "fan": set(),
                               "chip": collections.Counter(), "size": collections.Counter()}
        g["titles"][title] += 1
        official, fan = languages(name)
        g["langs"] |= official
        g["fan"] |= fan
        year = r.get("releaseyear")
        if isinstance(year, int) and 1940 <= year <= 2100:
            g["years"].append(year)
        for field, have in (("developer", "developer"), ("publisher", "publisher"), ("genre", "genre"),
                            ("enhancement_hw", "chip")):
            v = r.get(field)
            if isinstance(v, str) and v.strip():
                g[have][v.strip()] += 1
        size = r.get("size")
        if isinstance(size, int) and not isinstance(size, bool) and size > 0:
            g["size"][size] += 1
    out = []
    for key, g in groups.items():
        out.append({"key": key, "title": g["titles"].most_common(1)[0][0],
                    "year": min(g["years"]) if g["years"] else None,
                    "langs": ",".join(sorted(g["langs"])), "fan_langs": ",".join(sorted(g["fan"] - g["langs"])),
                    "size": g["size"].most_common(1)[0][0] if g["size"] else None,
                    **{f: (g[f].most_common(1)[0][0] if g[f] else "") for f in ("developer", "publisher", "genre", "chip")}})
    return out


# -- reading and keeping --------------------------------------------------------------------------

# Raised when what is read from the dumps' names changes, so every system's are read again once.
READING = 3
# Raised when how names are joined to the catalogue changes (link), so every system's are joined
# again once, without reading them again. 3: a main title with another English subtitle joins no game.
LINKING = 3


def settle(store) -> None:
    """Read every system's names again at the next pass when they were read by an older READING,
    and join them again when they were joined by an older LINKING; dump lists likewise
    (dumps.settle). The names kept before boardchips.CHIPS changed take its chips now, with no
    download."""
    if int(store.setting("names_chips", 0) or 0) < boardchips.VERSION:
        store.many("UPDATE known_names SET chip = ? WHERE system = ? AND key = ? AND COALESCE(chip, '') = ''",
                   [(c, s, k) for s, chips in boardchips.CHIPS.items() for k, c in chips.items()])
        store.set_setting("names_chips", boardchips.VERSION)
    if int(store.setting("names_reading", 1) or 1) < READING:
        store.run("UPDATE known_state SET fetched_at = 0")
        store.set_setting("names_reading", READING)
    if int(store.setting("names_linking", 1) or 1) < LINKING:
        store.run("UPDATE known_state SET linked_at = 0")
        store.set_setting("names_linking", LINKING)
    from . import dumps
    dumps.settle(store)


def _due(state: dict | None, since: float | None = None, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    return not state or state["fetched_at"] < now - REREAD_DAYS * 86400 \
        or (since is not None and state["fetched_at"] < since)


def _failed(store, system_id: str, kind: str = FAILED) -> bool:
    row = store.one("SELECT retry_at FROM wiki_failures WHERE kind = ? AND key = ?", (kind, system_id))
    return bool(row) and row["retry_at"] > time.time()


def _failure(store, system_id: str, e: Exception, kind: str = FAILED) -> None:
    """As a box art list's failure (boxart._names_failure): trouble that passes waits ten minutes,
    doubling up to a day; a refusal waits a day, then a week, then a month."""
    row = store.one("SELECT tries FROM wiki_failures WHERE kind = ? AND key = ?", (kind, system_id))
    tries = (row["tries"] if row else 0) + 1
    if boxart.transient(e) or boxart.transient(e.__cause__):
        wait = min(boxart.RETRY_SOON * 2 ** (tries - 1), 86400)
    else:
        wait = RETRY_DAYS[min(tries, len(RETRY_DAYS)) - 1] * 86400
    store.run("INSERT OR REPLACE INTO wiki_failures(kind, key, tries, retry_at, error) VALUES(?,?,?,?,?)",
              (kind, system_id, tries, time.time() + wait, str(e)[:300] or type(e).__name__))


def due(store, system_id: str) -> bool:
    """Whether ``refresh`` would read the system's names or its dump lists (dumps.due), or join
    its names or its dumps' games (dumps.link_due) to its catalogue again."""
    from . import dumps
    if not databases(system_id) or not _catalogued(store, system_id):
        return False
    state = store.one("SELECT * FROM known_state WHERE system=?", (system_id,))
    return (_due(state) and not _failed(store, system_id)) or (state is not None and _link_due(store, state)) \
        or dumps.due(store, system_id) or dumps.link_due(store, system_id)


def _catalogued(store, system_id: str) -> bool:
    return bool(store.one("SELECT 1 AS x FROM catalog_state WHERE system=?", (system_id,)))


def _link_due(store, state: dict) -> bool:
    cat = store.one("SELECT fetched_at, reread FROM catalog_state WHERE system=?", (state["system"],))
    return bool(cat) and not cat["reread"] and cat["fetched_at"] > (state["linked_at"] or 0)


def refresh(store, system_id: str, fetch=fetch_bytes, gate: boxart.Gate | None = None,
            since: float | None = None, force: bool = False, clonelists=None, dumps_fetch=None) -> int | None:
    """Read the system's names if they were never read, were read a month ago, or (a refresh,
    `since`) before the refresh began; then join them to the catalogue if it was read since.
    The number of names kept, or None for a system libretro-database has no file for, or whose
    Wikidata catalogue has not been read yet (the names wait for it, to be joined at once).

    Given the folder its `clonelists` are kept in, the same pass reads the system's dump lists
    (dumps.read) when they are due, through `dumps_fetch` (else `fetch`): their years and makers
    come from the records read here, so the names are read again with them. Their trouble is
    logged and waits on its own; it never stops the names. The dumps' games are joined to the
    catalogue (dumps.link) when they or the catalogue were read since they last were. A system
    whose lists hold dumps takes its names from their games (dumps.search_names), made again
    whenever those are joined again; any other, from the rdb's records (collapse)."""
    from . import dumps, systems
    names = databases(system_id)
    if not names or not _catalogued(store, system_id):
        return None
    state = store.one("SELECT * FROM known_state WHERE system=?", (system_id,))
    names_due = force or (_due(state, since) and (since is not None or not _failed(store, system_id)))
    listed = None
    if clonelists is not None and dumps.listed(system_id) and (force or dumps.due(store, system_id, since)):
        try:
            listed = dumps.listing(store, dumps_fetch or fetch, gate, since=since)
        except boxart.NotNow:
            if not names_due:
                raise
        except Exception as e:
            store.log("history", f"Dump lists failed: {e}")
    if not names_due and listed is None:
        if _link_dumps(store, system_id) and dumps.kept(store, system_id):
            _keep(store, system_id, dumps.search_names(store, system_id))  # their games joined again
            link(store, system_id)
        elif state is not None and _link_due(store, state):
            link(store, system_id)
        return state["count"] if state else None
    recs: list[dict] = []
    try:
        for i, name in enumerate(names):
            try:
                data = (gate or boxart.GATE).get(fetch, RDB.format(name=urllib.parse.quote(name)))
            except urllib.error.HTTPError as e:
                if e.code != 404 or i == 0:
                    raise
                continue  # a second file not there (Philips - Videopac): the first one still counts
            recs.extend(records(data))
    except boxart.NotNow:
        raise  # a 429's stop is the gate's to keep
    except Exception as e:
        _failure(store, system_id, e)
        raise
    store.run("DELETE FROM wiki_failures WHERE kind = ? AND key = ?", (FAILED, system_id))
    if listed is not None:
        try:
            dumps.read(store, system_id, recs, listed, dumps_fetch or fetch, clonelists, gate, force=force)
        except boxart.NotNow:
            pass  # the gate keeps its stop; the lists are read at the next pass
        except Exception as e:
            store.log("history", f"Dump lists for {systems.display(system_id)} failed: {e}")
    _link_dumps(store, system_id)
    rows = dumps.search_names(store, system_id, recs) if dumps.kept(store, system_id) else collapse(recs)
    _keep(store, system_id, rows, read=True)
    link(store, system_id)
    return len(rows)


def board_chip(system_id: str, key: str, listed: str) -> str:
    """The enhancement chip on the board of the game a name is (its key): the one libretro-database
    lists (`listed`), else the one boardchips.py names, else ''."""
    return listed or boardchips.CHIPS.get(system_id, {}).get(key, "")


def _keep(store, system_id: str, rows: list[dict], read: bool = False) -> None:
    """Write the system's names (collapse's rows, or dumps.search_names' with their game and its
    Wikidata game), in place of every name it had; `read`, as read from libretro-database now.
    Their chips are board_chip's."""
    with store._write_lock, store.connect() as db:
        keep_into(db, system_id, rows, time.time() if read else None)


def keep_into(db, system_id: str, rows: list[dict], read: float | None = None) -> None:
    """``_keep`` inside the caller's write (`db`); `read` the time the names were read from
    libretro-database (a pressing's merge, pressing.py, gives its own), None when they weren't."""
    db.execute("DELETE FROM known_names WHERE system=?", (system_id,))
    db.executemany("INSERT INTO known_names(system, key, title, search, year, developer, publisher, genre, "
                   "langs, fan_langs, chip, size, qid, title_id, source) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'libretro')",
                   [(system_id, r["key"], r["title"], words(r["title"]), r["year"], r["developer"],
                     r["publisher"], r["genre"], r["langs"], r["fan_langs"], board_chip(system_id, r["key"], r["chip"]),
                     r["size"], r.get("qid"), r.get("title_id")) for r in rows])
    if read is not None:
        db.execute("INSERT OR REPLACE INTO known_state(system, fetched_at, count, linked_at) VALUES(?,?,?,0)",
                   (system_id, read, len(rows)))
    else:
        db.execute("UPDATE known_state SET count = ?, linked_at = 0 WHERE system = ?", (len(rows), system_id))


def rejoin(store, system_id: str) -> bool:
    """Join the system's dumps' games to its catalogue again now (dumps.link), then its names for
    search with them, from what is kept: no download. For a correction of its dumps (corrections.py),
    which marks them for the next names pass too. Whether its catalogue was read to join to."""
    from . import dumps
    if not _catalogued(store, system_id):
        return False
    dumps.link(store, system_id)
    if dumps.kept(store, system_id):
        _keep(store, system_id, dumps.search_names(store, system_id))
    if store.one("SELECT 1 AS x FROM known_state WHERE system=?", (system_id,)):
        link(store, system_id)
    return True


def _link_dumps(store, system_id: str) -> bool:
    """Join the system's dumped games to its catalogue when due (dumps.link); whether they were.
    Trouble is logged."""
    from . import dumps, systems
    if dumps.link_due(store, system_id):
        try:
            dumps.link(store, system_id)
            return True
        except Exception as e:
            store.log("history", f"Joining the dump lists for {systems.display(system_id)} failed: {e}")
    return False


# -- joining names to the catalogue --------------------------------------------------------------

# Wikidata's places of release (P577's P291) as the language a dump sold there is in, as
# REGION_LANGS has a dump's region: Europe's in English, unless its dumps list their languages.
PLACES = {
    "Q17": "ja", "Q49": "en", "Q30": "en", "Q16": "en", "Q2017699": "en", "Q19464773": "en", "Q145": "en",
    "Q408": "en", "Q45256": "en", "Q664": "en", "Q46": "en", "Q2729044": "en", "Q105973": "en", "Q458": "en",
    "Q466039": "en", "Q21195": "en", "Q34": "en", "Q183": "de", "Q142": "fr", "Q38": "it", "Q29": "es",
    "Q155": "pt", "Q159": "ru", "Q148": "zh", "Q865": "zh", "Q8646": "zh", "Q884": "ko", "Q18097": "ko",
}
EUROPE = {"Q46", "Q2729044", "Q105973", "Q458", "Q466039", "Q21195", "Q34"}  # and its languages' dumps
EUROPEAN = frozenset({"en", "fr", "de", "es", "it", "nl", "sv", "pt", "da", "no", "fi", "pl", "el"})
# Wikidata's English titles for the Pokémon games No-Intro names in Japanese ("Pocket Monsters -
# Midori"): no Wikidata name of theirs is romanized, so these words are the only way to them.
POCKET_MONSTERS = {"aka": "red", "midori": "green", "ao": "blue", "pikachu": "yellow", "kin": "gold",
                   "gin": "silver"}
REVISION_RE = re.compile(r"\s+(?:Rev\s+[\w.]+|v\d+(?:\.\d+)+[a-z]?)$", re.I)  # "Midori Rev 0", "PRG1"
SUBTITLE_RE = re.compile(r"\s+[-\u2013\u2014]\s+|:\s+")  # "Dragon Quest V - Tenkuu no Hanayome", "Gaiden: Ensei"
YEARS_APART = 1  # a name joined by its main title alone must be this close to the game's year
# How alike (match.similarity) a name's subtitle must be to one of the game's for its main title alone
# to join them, when both are in English: "Quest - Brian's Journey" is not Quest: Fantasy Challenge
# (_other_subtitle).
SAME_SUBTITLE = 0.5
# Words that mark a subtitle as in another language than English: a French one ("Tintin: Le Temple
# du Soleil") says nothing of whether an English one ("Prisoners of the Sun") is another game.
FOREIGN = frozenset({"le", "la", "les", "du", "et", "un", "une", "der", "die", "das", "des", "dem", "und",
                     "ein", "eine", "el", "los", "las", "del", "de", "il", "di", "della", "och", "het", "een"})


def place_langs(places: str | None, wide: bool = False) -> set[str] | None:
    """The languages a game came out in, from where Wikidata says it was released; None when it
    doesn't say, or names a place (worldwide, Asia, a publisher) that says no one language.
    `wide`: Europe's dumps in any of its languages, as a name's dumps may be ("(Germany)")."""
    langs: set[str] = set()
    for p in (places or "").split():
        if p not in PLACES:
            return None
        langs |= EUROPEAN if wide and p in EUROPE else {PLACES[p]}
    return langs or None


def _fits(name_langs: str, langs: set[str] | None) -> bool:
    """Whether a name's dumps were sold where the game came out (true when either doesn't say)."""
    have = {x for x in (name_langs or "").split(",") if x}
    return not have or langs is None or bool(have & langs)


def romanized(toks: list[str]) -> list[str]:
    """A name's words with its long vowels and particles written one way: "Kōbōki", "Koubouki" and
    "Kooboki" all as "koboki"; "Jashin no Kuni he" as "kuni e"; "Ai wo" as "ai o"."""
    out = []
    for t in toks:
        t = {"he": "e", "wo": "o"}.get(t, t) if out else t
        for long, short in (("ou", "o"), ("oo", "o"), ("uu", "u"), ("aa", "a")):
            t = t.replace(long, short)
        out.append(t)
    return out


def loose_keys(title: str) -> list[str]:
    """Other keys a name may be filed under: romanized one way, without a revision ("Rev 1"), a
    Satellaview "BS ", or a trailing "Version" or "Edition", and Pokémon's Japanese colours."""
    forms = [title]
    bare = REVISION_RE.sub("", title)
    if bare.startswith("BS "):
        bare = bare[3:]
    forms.append(bare)
    toks = match.tokens(bare)
    if len(toks) > 2 and toks[-1] in ("version", "edition"):
        forms.append(" ".join(toks[:-1]))
    if toks[:2] == ["pocket", "monsters"]:
        forms.append(" ".join(["pokemon", *(POCKET_MONSTERS.get(t, t) for t in toks[2:])]))
    keys = []
    for f in forms:
        t = match.tokens(f)
        keys += ["".join(t), "".join(romanized(t))]
    return [k for k in dict.fromkeys(keys) if k]


def _main(title: str) -> tuple[str, str] | None:
    """A name's main title and subtitle, as keys: ("dragonquest5", "tenkuunohanayome")."""
    parts = SUBTITLE_RE.split(title, maxsplit=1)
    if len(parts) < 2:
        return None
    main, sub = "".join(romanized(match.tokens(parts[0]))), "".join(match.tokens(parts[1]))
    return (main, sub) if main and sub else None


def _subtitle(title: str) -> str:
    """A name's subtitle ("Dragon Quest V - Tenkuu no Hanayome": "Tenkuu no Hanayome"), or ""."""
    parts = SUBTITLE_RE.split(title, maxsplit=1)
    return parts[1] if len(parts) == 2 else ""


def _alike(a: str, b: str) -> bool:
    """Whether two subtitles, or a subtitle and a name, are one: most of their words the same,
    numbers aside ("Chapter I: The Sarien Encounter", "The Sarien Encounter"), a letter or two
    apart ("Buckeroo$!", "Buckaroo$!"), or one the other's initials ("A.T.P.")."""
    ta, tb = match.tokens(a), match.tokens(b)
    if match.similarity([t for t in ta if not t.isdigit()], [t for t in tb if not t.isdigit()]) >= SAME_SUBTITLE:
        return True
    if difflib.SequenceMatcher(None, "".join(ta), "".join(tb)).ratio() >= 0.8:
        return True
    letters = (lambda t: re.sub(r"[^a-z0-9]", "", match.fold(t).lower()))
    return any(len(w) >= 2 and letters(x) == "".join(t[0] for t in w) for x, w in ((a, tb), (b, ta)))


def _english(langs: str | None) -> bool:
    """Whether a name's dumps are in English, or don't say."""
    have = {x for x in (langs or "").split(",") if x}
    return not have or "en" in have


TIERS = ("label", "alias", "other")  # how a name joined, by the tier of the game's name it is


def join(cat: list[dict], rows: list[dict]) -> tuple[list[dict], dict]:
    """Which catalogue game each row of names is: (the games, {row id: (game index, how)}).

    `cat` is the system's catalogue rows; each row is {id, names: [(key, title)], langs, year}, one
    name for a libretro name, every name of its clone group for a game the dumps know (dumps.link).
    A row goes to the catalogue game one of whose names one of its own is (as match.key has it, or
    written another way: loose_keys); its label before its aliases, those before its names in other
    languages; then one released where the row's dumps were sold (place_langs), then one from the
    row's year. A game sold comes before one Wikidata marks unreleased. A row still left whose main
    title ("Dragon Quest V - Tenkuu no Hanayome") is one game's, the only one it can be, goes to it,
    unless both are in English and the game's names give that main title another subtitle
    (_other_subtitle). `how` is label, alias, other or main. Games of a kind that is no
    game to search for are left out."""
    games = []
    exact: dict[str, dict[int, int]] = collections.defaultdict(dict)  # key -> {game: tier}
    loose: dict[str, dict[int, int]] = collections.defaultdict(dict)
    fulls: dict[str, set[int]] = collections.defaultdict(set)  # a name's key, romanized -> games
    mains: dict[str, set[int]] = collections.defaultdict(set)  # its main title's -> games
    for c in cat:
        if (c["kind"] or "") in CATALOG_SKIP:
            continue
        own = list(dict.fromkeys([c["label"], *_strings(c["aliases"])]))
        others = [n for n in _strings(c["others"]) if n not in own]
        gi = len(games)
        games.append({**c, "names": own, "langs": place_langs(c["places"], wide=True)})
        for tier, ns in ((0, [c["label"]]), (1, own[1:]), (2, others)):
            for n in ns:
                k = name_key(n)
                if k:
                    exact[k].setdefault(gi, tier)
                    fulls["".join(romanized(match.tokens(n)))].add(gi)
                for lk in loose_keys(n):
                    loose[lk].setdefault(gi, tier)
                m = _main(n)
                if m:
                    mains[m[0]].add(gi)

    # A name an unreleased game shares is the game sold under it: SNES SimCity's dumps went to its
    # prototype's item (Q106936768) on the year. An unreleased game still takes a name no game sold
    # has: a prototype MAME names without the tag (Dan-Ku-Ga), or one Wikidata calls unreleased
    # though it came out on other systems (Spy vs. Spy: The Island Caper).
    unreleased = {gi for gi, g in enumerate(games) if g["kind"] == "unreleased"}

    def rank(r, gi, tier, how):
        g = games[gi]
        gap = abs(r["year"] - g["year"]) if r["year"] and g["year"] else 0
        return (gi in unreleased, tier, how, not _fits(r["langs"], g["langs"]), gap, gi)

    joined: dict = {}  # row id -> (game, how)
    for r in rows:
        found = [rank(r, gi, tier, 0) for key, _ in r["names"] for gi, tier in exact.get(key, {}).items()]
        found += [rank(r, gi, tier, 1) for _, title in r["names"] for k in loose_keys(title)
                  for gi, tier in loose.get(k, {}).items()]
        if found:
            best = min(found)
            joined[r["id"]] = (best[-1], TIERS[best[1]])
    # Main titles: the name's must be one game's, and no other row left over's. A game named
    # just that ("Dragon Quest V") is it, unless their years are apart; one that only begins so
    # ("Shining Force Gaiden II: Jashin no Mezame") must be from the same year as well.
    left = [(r, [(title, m) for _, title in r["names"] if (m := _main(title))]) for r in rows if r["id"] not in joined]
    by_main = collections.Counter(m0 for _, ms in left for m0 in {m[0] for _, m in ms})
    for r, ms in left:
        for title, m in ms:
            can = fulls.get(m[0], set()) | mains.get(m[0], set())
            can = (can - unreleased) or can
            if len(can) != 1 or by_main[m[0]] != 1:
                continue
            gi = next(iter(can))
            g = games[gi]
            numbers = match.numbers(match.tokens(title))
            if numbers - set().union(*(match.numbers(match.tokens(n)) for n in g["names"])):
                continue  # "Persona 3" is not Persona
            if _english(r["langs"]) and _other_subtitle(title, g, m[0]):
                continue  # "Quest - Brian's Journey" is not Quest: Fantasy Challenge
            dated = bool(r["year"] and g["year"])
            if not _fits(r["langs"], g["langs"]) or (dated and abs(r["year"] - g["year"]) > YEARS_APART) \
                    or (gi not in fulls.get(m[0], ()) and not dated):
                continue
            joined[r["id"]] = (gi, "main")
            break
    return games, joined


def _other_subtitle(title: str, g: dict, main: str) -> bool:
    """Whether a name joined to game `g` by its main title alone (`main`) is another game: one of the
    game's names gives that main title a subtitle not in another language (FOREIGN), and no name of
    the game, nor any subtitle of that main title, is the name's subtitle (_alike). "Sesame Street -
    Elmo's Number Journey" is not Sesame Street: Elmo's Letter Adventure; "Boulder Dash II -
    Rockford's Riot" is Boulder Dash II: Rockford's Revenge, also named Rockford's Riot."""
    sub = _subtitle(title)
    foreign = (lambda t: bool(FOREIGN.intersection(match.tokens(t))))
    if not sub or foreign(sub):
        return False
    every = g["names"] + _strings(g.get("others"))
    if not any((m := _main(n)) and m[0] == main and not foreign(_subtitle(n)) for n in every):
        return False
    theirs = [_subtitle(n) for n in every if (m := _main(n)) and m[0] == main] + every
    return not any(_alike(sub, t) for t in theirs)


def link(store, system_id: str) -> int:
    """Join the system's names to its Wikidata catalogue (join). A game takes every name that is
    its own: its Japanese release's, its European one's. A name from the dump lists keeps the
    Wikidata game its game joined (dumps.link). Joined names search by the game's names too. Catalogue games no name matched are added as names of
    their own, in the languages of where Wikidata says they came out (place_langs).
    Returns how many names were joined."""
    cat = store.all("SELECT qid, label, aliases, others, places, year, kind FROM catalog WHERE system=?",
                    (system_id,))
    rows = store.all("SELECT id, key, title, search, qid, langs, year, title_id FROM known_names "
                     "WHERE system=? AND source='libretro'", (system_id,))
    games, found = join(cat, [{**r, "names": [(r["key"], r["title"])]} for r in rows if r["title_id"] is None])
    joined = {i: gi for i, (gi, _) in found.items()}
    at = {g["qid"]: gi for gi, g in enumerate(games)}
    joined.update({r["id"]: at[r["qid"]] for r in rows if r["title_id"] is not None and r["qid"] in at})
    has = set(joined.values())
    extra = []
    for gi, g in enumerate(games):
        if gi not in has:
            keys = [k for k in dict.fromkeys(name_key(n) for n in g["names"]) if k]
            if keys:
                said = " ".join(dict.fromkeys(words(n) for n in g["names"]))
                # No dump says what language it came out in: where Wikidata says it was released does.
                langs = ",".join(sorted(place_langs(g["places"]) or ()))
                extra.append((system_id, keys[0], g["label"], said, g["year"], g["qid"], langs))
    changes = []
    for r in rows:
        gi = joined.get(r["id"])
        qid, search = (r["qid"] if r["title_id"] is not None else None), words(r["title"])
        if gi is not None:
            qid = games[gi]["qid"]
            more = " ".join(w for w in dict.fromkeys(words(n) for n in games[gi]["names"]) if w != search)
            search = f"{search} {more}".strip()
        if (qid, search) != (r["qid"], r["search"]):
            changes.append((qid, search, r["id"]))
    with store._write_lock, store.connect() as db:
        db.execute("DELETE FROM known_names WHERE system=? AND source='wikidata'", (system_id,))
        db.executemany("UPDATE known_names SET qid=?, search=? WHERE id=?", changes)
        db.executemany("INSERT OR IGNORE INTO known_names(system, key, title, search, year, source, qid, langs) "
                       "VALUES(?,?,?,?,?,'wikidata',?,?)", extra)
        db.execute("UPDATE known_state SET linked_at=? WHERE system=?", (time.time(), system_id))
    return len(joined)


def _strings(raw: str | None) -> list[str]:
    try:
        return [a for a in json.loads(raw or "[]") if isinstance(a, str)]
    except ValueError:
        return []


# -- search ---------------------------------------------------------------------------------------

def search(store, q: str) -> list[dict]:
    """Names for the text, best first, at most ``WIDE``: each known_names row (a game's, once) with ``tier``
    (0 the name itself, 1 a name that starts with it, 2 one with every word in it, 3 one alike
    with a typo), ``score`` (how alike, for tier 3) and ``links`` (its catalogue game's fame)."""
    toks = match.tokens(q)
    text = " ".join(toks) or q.lower().strip()
    if len(text) < 2:
        return []
    qkey = name_key(q)
    long_ = [t for t in toks if len(t) >= 3] or ([text] if not toks and len(text) >= 3 else [])
    short = [t for t in toks if len(t) < 3]
    trigram = getattr(store, "trigram", False)
    where, args = [], []
    if long_ and trigram:
        where.append("k.id IN (SELECT rowid FROM known_fts WHERE known_fts MATCH ?)")
        args.append(" AND ".join(_quote(t) for t in long_))
    else:
        for t in long_:
            where.append("k.search LIKE ?")
            args.append(f"%{t}%")
    for t in short:
        where.append("(' ' || k.search || ' ') LIKE ?")
        args.append(f"% {t} %")
    if not where:
        return []
    found: dict[int, dict] = {}
    hide = adult.known_sql(store, "k")
    for r in store.all(f"SELECT k.*, COALESCE(c.links, 0) AS links FROM known_names k {FAME} "
                       f"WHERE {' AND '.join(where)}{hide} LIMIT ?", args + [WIDE]):
        s = r["search"]
        r["tier"] = 0 if r["key"] == qkey else 1 if s.startswith(text) else 2
        r["score"] = 1.0
        found[r["id"]] = r
    if trigram and len(found) < 30 and long_:
        grams = list(dict.fromkeys(t[i:i + 3] for t in long_ for i in range(len(t) - 2)))
        rows = store.all(f"SELECT k.*, COALESCE(c.links, 0) AS links FROM known_fts f "
                         f"JOIN known_names k ON k.id = f.rowid {FAME} "
                         f"WHERE known_fts MATCH ?{hide} ORDER BY f.rank LIMIT 500",
                         (" OR ".join(_quote(g) for g in grams),))
        for r in rows:
            if r["id"] in found:
                continue
            score = alike(toks or [text], r["search"].split())
            if score >= FUZZY:
                r["tier"], r["score"] = 3, score
                found[r["id"]] = r
    # The name itself first; then, of those with every word, the games Wikidata knows, best known
    # first (how many Wikipedias write about them), so "zelda" leads with Nintendo's and not a fan's;
    # then the rest; names alike only with a typo last. A game with several names (its Japanese
    # release's, its European one's) shows once, by its best: a Wikidata game's, or the dump lists'.
    ranked = sorted(found.values(), key=lambda r: (r["tier"] > 0, r["tier"] == 3, -r["links"], r["tier"],
                                                   -r["score"], len(r["search"]), r["title"].lower()))
    seen: set[tuple] = set()
    out = []
    for r in ranked:
        game = (r["system"], r["qid"]) if r["qid"] else (r["system"], r["title_id"]) if r["title_id"] else None
        if game:
            if game in seen:
                continue
            seen.add(game)
        out.append(r)
    return out


FAME = "LEFT JOIN catalog c ON c.system = k.system AND c.qid = k.qid"


def alike(want: list[str], have: list[str]) -> float:
    """How alike two names' words are: for each word searched for, the closest word the name has
    (difflib's ratio), averaged. Numbers must be there as they are."""
    if not want or not have:
        return 0.0
    total = 0.0
    for w in want:
        if w.isdigit():
            total += 1.0 if w in have else 0.0
            continue
        total += max(difflib.SequenceMatcher(None, w, h).ratio() for h in have)
    return total / len(want)


def _quote(s: str) -> str:
    return '"' + s.replace('"', '""') + '"'
