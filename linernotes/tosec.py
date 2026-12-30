"""What a computer's files are, by TOSEC's lists: a disk filed as ``0000006a.d64`` is The Last Ninja
Remix, side A.

Old home computer collections are named by whoever copied the disk: eight letters, a number, or the
first four programs in its directory. A file's name then says nothing, its game can't be matched,
and the shelf shows it as it is. TOSEC (tosecdev.org) lists such files by their hashes, so the
sha1 the cartridge table holds names the file whatever it is called.

The lists are read from the DAT folder (``LINER_NOTES_DATS``): TOSEC's .dat files anywhere under
it, or its DAT pack as downloaded, a .zip. They are big (560,000 files for the Commodore 64 alone),
so only the library's own files are kept, in ``file_names``; nothing is kept of the rest.

An install with no DAT folder gets them from the monthly pressing instead: a computer's
``<system>.tosec.jsonl.gz`` (pressing.merge_tosec keeps it in data/tosec) holds the files of its
lists of games, educational programs, compilations and collections (PRESSED), each by the first 16
hex digits of its sha1 (PREFIX), which no two files of a library share. ``press tosec`` writes them
into masters from TOSEC's pack (``press_lists``). Where both are here, the DAT folder's full lists
come first.

A TOSEC name is "Title (year)(publisher)...(Disk 1 of 2 Side B)[flags].d64", in a list of a
category ("Games - Adventure - [D64]"). From it come:

- ``name``, the title, articles put back ("Last Ninja Remix, The" is "The Last Ninja Remix"), which
  the library shows and matches by in place of one made from the file's name. A name the gamelist
  gives that isn't the file's own is the owner's, and stays (library.save).
- ``kind``: '' for a game, else what it is instead ("collections", "demos", "applications"): those
  are matched to no game (history.match_system).
- ``part``: "Side B", "Disk 2, Side A". The first is '', so a game's first disk has its plain name.
- ``front``: for a later disk or side of a game, the sha1 of the first one here. A second side
  seldom starts by itself, so the game's captured title screen is its first disk's (``face_sql``).

A game that is a folder of files (``Jigsaw/`` with its tape and two snapshots of it) is known by them
all: each is hashed into ``folder_files``, and the one that stands for the game in the cartridge table
is the first TOSEC lists as a game, the first disk before the second (``settle_folders``).
"""

from __future__ import annotations

import hashlib
import html
import re
import zipfile
import zlib
from pathlib import Path

from . import library
from . import match as matching

# The names TOSEC's lists start with, by system.
PREFIXES = {
    "c64": ("Commodore C64",), "amiga": ("Commodore Amiga",), "zxspectrum": ("Sinclair ZX Spectrum",),
    "amstradcpc": ("Amstrad CPC",), "atarist": ("Atari ST",), "atari800": ("Atari 8bit",),
    "apple2": ("Apple II",), "msx": ("MSX MSX", "MSX MSX2"), "coco": ("Tandy Radio Shack TRS-80 Color Computer",),
    "dragon": ("Dragon Data Dragon",), "samcoupe": ("MGT Sam Coupe",),
}
GAMES = ("games", "educational")  # the categories whose files are each a game
READING = 2  # raised when what is made of a name changes, so every file's is made again once
UNKNOWN = "ZZZ-UNK-"  # how TOSEC files what it has not identified: no better a name than the file's own
DOCS = {".txt", ".nfo", ".diz", ".doc", ".pdf", ".htm", ".html", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".dat",
        ".info", ".xml", ".url"}  # what lies beside a game's tapes and disks in its folder
MAX_DAT = 200 * 1024 * 1024  # a list larger than this, unpacked, is not one
PRESSED = GAMES + ("compilations", "collections")  # the categories a pressing carries (the rest never name a game)
HOME = "https://www.tosecdev.org"
PREFIX = 16  # hex digits of a file's sha1 a pressing keeps
PRESSED_SUFFIX = ".tosec.jsonl.gz"  # a pressing's file of a system's lists, as data/tosec keeps it
_ROM = re.compile(r'<rom\b[^>]*?\bname="([^"]*)"[^>]*?\bsha1="([0-9a-fA-F]{40})"')
_YEAR = re.compile(r"\((\d{4}|\d{2}xx|\d{3}x)(?:-\d\d|-xx){0,2}\)")
_VERSION = re.compile(r"\s+v\d+\.[\w.]*$", re.I)  # "Goblins 3 v1.00": which printing, not the title
_PART = re.compile(r"\((?:(Disk|Disc|Tape|File|Part) (\w+)(?: of \w+)?)?(?: ?Side (\w+))?\)")


def _lists(folder: Path | None, pressed: Path | None = None) -> dict[str, list[Path]]:
    """{system: its .dat files, then the pressing's file of it in `pressed`}, and under '' the .zip
    packs, in the DAT folder."""
    out: dict[str, list[Path]] = {}
    for p in sorted(Path(pressed).iterdir()) if pressed and Path(pressed).is_dir() else ():
        sid = p.name[:-len(PRESSED_SUFFIX)] if p.name.endswith(PRESSED_SUFFIX) else ""
        if sid in PREFIXES and p.is_file():
            out.setdefault(sid, []).append(p)
    if not folder or not Path(folder).is_dir():
        return out
    for p in sorted(Path(folder).rglob("*")):
        ext = p.suffix.lower()
        if ext == ".zip" and "tosec" in p.name.lower():
            out.setdefault("", []).append(p)
        elif ext == ".dat" and (sid := _system(p.name)):
            out.setdefault(sid, []).insert(0, p)
    for sid in out:
        if sid:  # the DAT folder's lists before the pressing's, each in name order
            out[sid].sort(key=lambda p: (p.name.endswith(PRESSED_SUFFIX), p.name))
    return out


def _system(name: str) -> str | None:
    """The system a list is of, by its file's name."""
    for sid, starts in PREFIXES.items():
        if any(name.startswith(s + " - ") for s in starts):
            return sid
    return None


def _category(name: str) -> str:
    """'Commodore C64 - Games - Adventure - [D64] (TOSEC-v2025-01-15_CM).dat' -> 'games'."""
    return name.split(" - ")[1].split(" (TOSEC")[0].strip().lower()


def _texts(system: str, lists: dict[str, list[Path]]):
    """(category, text) of each of the system's lists, loose or in a pack. One that won't read is
    passed over, and so is a pressing's (_pressed_rows reads those)."""
    for p in lists.get(system, []):
        if p.name.endswith(PRESSED_SUFFIX):
            continue
        try:
            if p.stat().st_size <= MAX_DAT:
                yield _category(p.name), p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    for pack in lists.get("", []):
        try:
            with zipfile.ZipFile(pack) as z:
                for i in z.infolist():
                    base = i.filename.rsplit("/", 1)[-1]
                    if base.lower().endswith(".dat") and _system(base) == system and i.file_size <= MAX_DAT:
                        yield _category(base), z.read(i).decode("utf-8", "replace")
        except (OSError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
            continue


def _pressed_rows(system: str, lists: dict[str, list[Path]]):
    """(sha1 prefix, TOSEC's name, category) of each file a pressing's lists of the system name.
    A file that won't read is passed over; pressing.merge_tosec checked it before keeping it."""
    import gzip
    import json
    for p in lists.get(system, []):
        if not p.name.endswith(PRESSED_SUFFIX):
            continue
        try:
            with gzip.open(p, "rt", encoding="utf-8") as f:
                next(f, None)  # the header
                for line in f:
                    row = json.loads(line)
                    sha1, name, cat = row.get("sha1"), row.get("name"), row.get("category")
                    if isinstance(sha1, str) and len(sha1) == PREFIX and isinstance(name, str) and isinstance(cat, str):
                        yield sha1, name, cat
        except (OSError, EOFError, ValueError, AttributeError, zlib.error):
            continue


def systems(folder: Path | None, pressed: Path | None = None) -> set[str]:
    """The systems the DAT folder, or a pressing kept in `pressed`, has TOSEC lists for."""
    lists = _lists(folder, pressed)
    out = set(lists) - {""}
    for pack in lists.get("", []):
        try:
            with zipfile.ZipFile(pack) as z:
                out |= {s for n in z.namelist() if (s := _system(n.rsplit("/", 1)[-1]))}
        except (OSError, zipfile.BadZipFile):
            continue
    return out


def parse(listed: str, category: str) -> dict:
    """What a TOSEC file name says: {name, kind, year, publisher, part, rank, release}. ``rank``
    orders a game's disks, the first 0; ``release`` is the same for the disks of one copy."""
    stem = re.sub(r"\.[A-Za-z0-9]{1,4}$", "", listed)
    m = _YEAR.search(stem)
    title = (stem[:m.start()] if m else re.split(r"[(\[]", stem, maxsplit=1)[0]).strip()
    title = _VERSION.sub("", re.sub(r"\s*\(demo[^)]*\)$", "", title, flags=re.I))
    rest = stem[m.end():] if m else ""
    pub = re.match(r"\(([^)]*)\)", rest)
    publisher = pub.group(1) if pub and pub.group(1) != "-" else ""
    part, rank = "", 0
    for p in _PART.finditer(rest):
        what, n, side = p.groups()
        if not (what or side):
            continue
        first = {"1": 0, "A": 0}
        a = first.get(n, ord(n[0]) if not n.isdigit() else int(n)) if n else 0
        b = first.get(side, ord(side[0]) if not side.isdigit() else int(side)) if side else 0
        rank = a * 1000 + b
        if rank:
            part = ", ".join(x for x in (f"{what} {n}" if what else "", f"Side {side}" if side else "") if x)
        break
    crack = re.search(r"\[cr[^\]]*\]", rest)
    return {"name": library.name_from_file(title) or listed, "kind": "" if category in GAMES else category,
            "year": int(m.group(1)) if m and m.group(1).isdigit() else None, "publisher": publisher,
            "part": part, "rank": rank, "release": (crack.group(0) if crack else "")}


def shown(row: dict) -> str:
    """A file's name on the shelf: its title, and which disk or side when it isn't the first."""
    return f"{row['name']} ({row['part']})" if row["part"] else row["name"]


def refresh(store, folder: Path | None, stop=None, pressed: Path | None = None) -> set[str]:
    """Name the library's hashed files by the lists in the DAT folder and those a pressing gave
    (kept in `pressed`), system by system. A system is read again only when its lists or its hashes
    changed. Returns the systems whose names did. With no lists here, the names kept stay: a folder
    unmounted is not a list withdrawn."""
    lists = _lists(folder, pressed)
    if not lists:
        return set()
    state = store.setting("tosec_read", {}) or {}
    changed = set()
    for sid in PREFIXES:
        if stop is not None and stop.is_set():
            break
        files = lists.get(sid, []) + lists.get("", [])
        want = {r["sha1"] for r in store.all(
            "SELECT c.sha1 FROM cartridge c JOIN games g ON g.key = c.key WHERE g.system = ? AND c.sha1 IS NOT NULL "
            "UNION SELECT f.sha1 FROM folder_files f JOIN games g ON g.key = f.key WHERE g.system = ?",
            (sid, sid))} if files else set()
        if not want:
            continue
        stats = [(p.name, p.stat().st_size, int(p.stat().st_mtime)) for p in files]
        sig = hashlib.sha1(repr((READING, stats, sorted(want))).encode()).hexdigest()
        if state.get(sid) == sig:
            continue
        rows = _rows(store, sid, _find(sid, lists, want))
        had = {tuple(r.values()) for r in store.all(
            "SELECT sha1, name, kind, listed, year, publisher, part, front FROM file_names WHERE system = ?", (sid,))}
        if had != set(rows):
            with store.connect() as db:
                db.execute("DELETE FROM file_names WHERE system = ?", (sid,))
                db.executemany("INSERT INTO file_names(system, sha1, name, kind, listed, year, publisher, part, front) "
                               "VALUES(?,?,?,?,?,?,?,?,?)", [(sid, *r) for r in rows])
            changed.add(sid)
        if settle_folders(store, sid):
            changed.add(sid)
        state[sid] = sig
        store.set_setting("tosec_read", state)
    return changed


def folder_order(path: str) -> tuple:
    """Where a file stands among those of its game's folder: its first disk or side, then by name."""
    p = parse(path.rsplit("/", 1)[-1], "games")
    return p["rank"], path.count("/"), path.casefold()


def settle_folders(store, system: str) -> int:
    """Let each folder game of the system go by one of its files: the first TOSEC lists as a game of
    the folder's own title (or the gamelist's name for it), since a folder may hold its sequel too;
    else the first it lists as a game, the first it lists at all, or its first. Returns how many
    changed."""
    best: dict[str, tuple] = {}
    now = {}
    for r in store.all("""SELECT f.key, f.sha1, f.place, g.name, g.path, c.sha1 AS now, n.name AS title, n.kind, n.part
                          FROM folder_files f JOIN games g ON g.key = f.key JOIN cartridge c ON c.key = f.key
                          LEFT JOIN file_names n ON n.system = g.system AND n.sha1 = f.sha1
                          WHERE g.system = ?""", (system,)):
        own = {matching.key(n) for n in (r["name"], library.name_from_file(Path(r["path"]).name))}
        order = (r["title"] is None, bool(r["kind"]), not r["title"] or matching.key(r["title"]) not in own,
                 bool(r["part"]), r["place"], r["sha1"])
        now[r["key"]] = r["now"]
        best[r["key"]] = min(best.get(r["key"], order), order)
    todo = [(o[-1], k) for k, o in best.items() if o[-1] != now[k]]
    store.many("UPDATE cartridge SET sha1 = ? WHERE key = ?", todo)
    return len(todo)


def _find(system: str, lists: dict, want: set[str]) -> dict[str, tuple[str, str]]:
    """{sha1: (TOSEC's name, its category)} for the files wanted. A file two lists name is a game's
    first, then the shorter name's. A pressing's lists name a file by its sha1's first PREFIX
    digits; the DAT folder's, where it has any for the system, are read instead of them."""
    out: dict[str, tuple[str, str]] = {}

    def order(x):
        return x[1] not in GAMES, len(x[0]), x

    def keep(sha1, new):
        if sha1 not in out or order(new) < order(out[sha1]):
            out[sha1] = new
    full = False
    for category, text in _texts(system, lists):
        full = True
        for m in _ROM.finditer(text):
            sha1 = m.group(2).lower()
            if sha1 not in want or m.group(1).startswith(UNKNOWN):
                continue
            keep(sha1, (html.unescape(m.group(1)), category))
    if not full:
        by_prefix = {s[:PREFIX]: s for s in want}
        for prefix, listed, category in _pressed_rows(system, lists):
            sha1 = by_prefix.get(prefix)
            if sha1 and not listed.startswith(UNKNOWN):
                keep(sha1, (listed, category))
    return out


def press_lists(folder: Path) -> dict[str, list[tuple[str, str, str]]]:
    """What a pressing carries of TOSEC's lists in `folder` (a DAT folder, or TOSEC's pack as a
    .zip): {system: [(sha1 prefix, TOSEC's name, category)]}, sorted, of the PRESSED categories. A
    file two lists name keeps the name _find would give it; two files whose sha1s share a prefix
    are both left out, as neither can be told apart from the other."""
    folder = Path(folder)
    lists = {"": [folder]} if folder.suffix.lower() == ".zip" else _lists(folder)
    out = {}
    for sid in PREFIXES:
        best: dict[str, tuple[str, str]] = {}
        for category, text in _texts(sid, lists):
            if category not in PRESSED:
                continue
            for m in _ROM.finditer(text):
                if m.group(1).startswith(UNKNOWN):
                    continue
                sha1, new = m.group(2).lower(), (html.unescape(m.group(1)), category)
                if sha1 not in best or (new[1] not in GAMES, len(new[0]), new) < \
                        (best[sha1][1] not in GAMES, len(best[sha1][0]), best[sha1]):
                    best[sha1] = new
        prefixes: dict[str, list[str]] = {}
        for sha1 in best:
            prefixes.setdefault(sha1[:PREFIX], []).append(sha1)
        rows = sorted((p, *best[s[0]]) for p, s in prefixes.items() if len(s) == 1)
        if rows:
            out[sid] = rows
    return out


def version(folder: Path) -> str:
    """The TOSEC release the lists in `folder` are of ("2025-03-13"), from a list's or the pack's
    name, or ''."""
    m = re.search(r"TOSEC-v(\d{4}-\d{2}-\d{2})", Path(folder).name)
    if m:
        return m.group(1)
    found = sorted({m.group(1) for p in Path(folder).rglob("*.dat")
                    if (m := re.search(r"TOSEC-v(\d{4}-\d{2}-\d{2})", p.name))}) if Path(folder).is_dir() else []
    return found[-1] if found else ""


def _rows(store, system: str, found: dict[str, tuple[str, str]]) -> list[tuple]:
    """``file_names``' rows, each later disk with the first one here of the same copy (the same
    cracker's, so its title screen is the one that disk goes with), else of the same game."""
    said = {s: parse(*f) for s, f in found.items()}
    firsts: dict[tuple, str] = {}
    for sha1, p in sorted(said.items(), key=lambda x: (found[x[0]][0], x[0])):
        if not p["kind"] and not p["rank"]:
            game = (p["name"].lower(), p["year"], p["publisher"])
            firsts.setdefault((*game, p["release"]), sha1)
            firsts.setdefault(game, sha1)
    out = []
    for sha1, p in said.items():
        game = (p["name"].lower(), p["year"], p["publisher"])
        front = (firsts.get((*game, p["release"])) or firsts.get(game) or "") if p["rank"] and not p["kind"] else ""
        out.append((sha1, p["name"], p["kind"], found[sha1][0], p["year"], p["publisher"], p["part"], front))
    return out


# A file is known by its hash only while it is as the library last read it.
_KNOWN = ("FROM games g JOIN cartridge c ON c.key = g.key AND c.size = g.size AND c.mtime = g.mtime "
          "JOIN file_names n ON n.system = g.system AND n.sha1 = c.sha1")


def of_system(store, system: str) -> dict[str, dict]:
    """{game key: its ``file_names`` row} for the system's library files TOSEC names."""
    return {r["key"]: r for r in store.all(
        f"SELECT g.key, n.name, n.kind, n.year, n.part, n.listed {_KNOWN} WHERE g.system = ?", (system,))}


def match(index, game: dict, row: dict) -> tuple[dict | None, list[dict]]:
    """The catalogue game a file TOSEC names is (as match.Index.match gives it), by its title there:
    with its year, then without, since the two often date a game a year apart. A title found no way
    ("Mercenary - Escape from Targ") leaves the game its file's name finds, when that name is in the
    title ("Mercenary"): not one that says another ("Cyber-1" for Cyborg). A disk of a collection, a
    demo or a tool is no one game, unless its file is named exactly for one. The name a gamelist gives
    comes after TOSEC's title, so "Asterix y el Caldero Magico" is still the game its owner's list
    calls Asterix and the Magic Cauldron."""
    own = {**game, "name": library.name_from_file(Path(game["path"]).stem)}
    if row["kind"]:
        if ", " in Path(game["path"]).stem:  # named from its directory: it holds several
            return None, []
        best, cands = index.match({**own, "year": None})  # the year here would be the collection's
        return (best, cands) if best and best["exact"] else (None, cands)
    said = {**game, "name": row["name"], "path": "", "year": row["year"] or game["year"]}
    best, cands = index.match(said)
    if not best:
        best, _ = index.match({**said, "year": None})
        best = best if best and best["exact"] else None  # a near title of another year is another game
    if not best and not from_file(game["name"], game["path"]):  # its gamelist's name, in other words than TOSEC's
        best, _ = index.match(game)
    if not best:
        other, _ = index.match(own)
        if other and set(matching.tokens(other["label"])) <= set(matching.tokens(row["name"])):
            best = other
    return best, cands


def apply(store, system: str | None = None, library_: str | None = None, folder: str | None = None) -> int:
    """Show the library's files by their TOSEC names, where the name they have is only their file's.
    A disk of many programs matched to a game by its file's name keeps that name. Run after each read
    of a folder, which names them by file again, and when the names change. Returns how many changed."""
    where, args = "", []
    for col, v in (("g.system", system), ("g.library", library_), ("g.folder", folder)):
        if v is not None:
            where += f" AND {col} = ?"
            args.append(v)
    rows = [(name, library.sort_key(name), key) for key, (path, now, name) in _names(store, where, args).items()
            if now != name and from_file(now, path)]
    store.many("UPDATE games SET name = ?, sort_name = ? WHERE key = ?", rows)
    return len(rows)


def names_in(store, library_: str, folder: str) -> dict[str, str]:
    """The names ``apply`` gives the games of a library's folder, where theirs are only their files'."""
    return {key: name for key, (_path, _now, name) in
            _names(store, " AND g.library = ? AND g.folder = ?", [library_, folder]).items()}


def _names(store, where: str, args: list) -> dict[str, tuple[str, str, str]]:
    """{game key: (path, the name it has, the one TOSEC gives it)}"""
    out = {}
    for r in store.all("SELECT g.key, g.path, g.name AS now, n.name, n.part, n.kind, "
                       "EXISTS (SELECT 1 FROM folder_files ff WHERE ff.key = g.key) AS whole, "
                       f"(SELECT m.qid FROM matches m WHERE m.key = g.key) AS qid {_KNOWN} WHERE 1{where}", args):
        if not (r["kind"] and r["qid"]):
            out[r["key"]] = r["path"], r["now"], r["name"] if r["whole"] else shown(r)  # a folder holds all the game's disks
    return out


def from_file(name: str, path: str) -> bool:
    """Whether a game's name is just its file's, or its folder's, so nobody chose it."""
    return name.casefold() in {n.casefold() for s in (Path(path).stem, Path(path).name)
                               for n in (s, library.name_from_file(s))}


def face_sql(system: str, sha1: str) -> str:
    """SQL for the sha1 whose captured pictures a file shows: the first disk's for a later one (even
    when it has none), else its own."""
    return (f"COALESCE((SELECT NULLIF(n.front, '') FROM file_names n WHERE n.system = {system} AND n.sha1 = {sha1}), "
            f"{sha1})")
