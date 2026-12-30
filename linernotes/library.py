"""Reads a game library laid out the way EmulationStation front ends expect.

    <library>/<system>/<game file or folder>
    <library>/<system>/gamelist.xml       optional, EmulationStation format
    <library>/<system>/images/...         optional, art the gamelist points at

This is the layout Knulli, Batocera and RetroPie read, and what most
scrapers write. Games named in a gamelist take their name, description,
dates and art from it; files the gamelist does not name are still listed,
named after the file. A folder inside a system folder is one game (a
multi-disc set, or a computer game kept with its extras), unless it holds
folders only, or many files of unrelated games: then it is a shelf of games.
A game whose gamelist gives no date takes the year Wikidata or IGDB knows
(``borrow_years``), kept here and never written into the gamelist.

Nothing here writes to the library.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import systems

SAVING = threading.Lock()  # one read of the library is stored at a time

NOT_ROM_EXT = {
    ".part",
    ".xml", ".txt", ".nfo", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".pdf",
    ".srm", ".sav", ".state", ".eep", ".rtc", ".sra", ".fla", ".mpk", ".cfg", ".db",
    ".ini", ".log", ".json", ".tsv", ".csv", ".bak", ".auto", ".lnk", ".url", ".html",
    ".htm", ".mp4", ".mkv", ".avi", ".mp3", ".ogg", ".wav", ".nvram", ".hi", ".dat",
    ".ips", ".bps", ".ups", ".xdelta", ".sh", ".py", ".exe.bak", ".keep", ".directory",
}
STATE_RE = re.compile(r"\.state\d*$|\.srm$|\.sav$", re.I)
MEDIA_DIRS = {"images", "media", "videos", "manuals", "downloaded_images", "snap", "snaps",
              "boxart", "screenshots", "titles", "marquees", "wheel", "covers", "thumbnails"}
SHOT_SUFFIXES = ("screenshot", "image", "snap", "title", "shot", "load", "ingame")
COVER_SUFFIXES = ("boxart", "cover", "thumb", "box", "box2d", "boxfront")
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


@dataclass
class Game:
    key: str
    library: str
    folder: str
    system: str
    path: str
    name: str
    sort_name: str
    description: str = ""
    released: str = ""
    year: int | None = None
    developer: str = ""
    publisher: str = ""
    genre: str = ""
    players: str = ""
    cover: str = ""  # its box art; '' with none, whatever screenshots it has: those stand in where it is shown
    screenshots: list[str] = field(default_factory=list)
    size: int = 0
    mtime: float = 0.0
    hidden: bool = False
    unread: bool = False  # its folder's gamelist could not be read: all but the file is only a guess


# -- names ------------------------------------------------------------------

TAG_RE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
ARTICLE_TAIL_RE = re.compile(r"^(.*?),\s*(The|A|An|Le|La|Les|Der|Die|Das|El)(\s*[-:].*)?$", re.I)


def name_from_file(stem: str) -> str:
    """'Saga of Wren, The - Lantern's Wake (USA) (Rev 2)' ->
    'The Saga of Wren - Lantern's Wake'."""
    name = TAG_RE.sub("", stem).strip()
    name = name.replace("_", " ").strip()
    m = ARTICLE_TAIL_RE.match(name)
    if m:
        name = f"{m.group(2)} {m.group(1)}{m.group(3) or ''}"
    return re.sub(r"\s+", " ", name).strip() or stem


def sort_key(name: str) -> str:
    s = name.lower().strip()
    for art in ("the ", "a ", "an "):
        if s.startswith(art):
            s = s[len(art):]
            break
    return re.sub(r"[^a-z0-9 ]+", "", s).strip() or s


def parse_date(value: str) -> tuple[str, int | None]:
    """EmulationStation writes 19920901T000000; return ('1992-09-01', 1992)."""
    v = (value or "").strip()
    m = re.match(r"^(\d{4})(\d{2})?(\d{2})?", v)
    if not m:
        return "", None
    year = int(m.group(1))
    if year < 1940 or year > 2100 or v.startswith("19700101"):
        return "", None
    parts = [m.group(1)]
    if m.group(2) and m.group(2) != "00":
        parts.append(m.group(2))
        if m.group(3) and m.group(3) != "00":
            parts.append(m.group(3))
    return "-".join(parts), year


# -- paths ------------------------------------------------------------------

def _inside(rel: str) -> str | None:
    """Normalise a gamelist path ('./images/x.png') to a clean relative path,
    or None when it would leave the system folder."""
    if not rel:
        return None
    rel = rel.strip().replace("\\", "/")
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or rel.startswith("~"):
        return None
    parts = []
    for p in PurePosixPath(rel).parts:
        if p in ("", "."):
            continue
        if p == "..":
            return None
        parts.append(p)
    return "/".join(parts) if parts else None


def _utf8(name: str) -> bool:
    try:
        name.encode()
    except UnicodeEncodeError:
        return False
    return True


def entry_path(text: str, sdir: Path) -> str | None:
    """The game a gamelist entry names, in its system folder: a full path (Skyscraper writes them, for
    the device) by what follows the system folder's name in it, when that is here."""
    rel = _inside(text)
    if rel or not text:
        return rel
    parts = text.strip().replace("\\", "/").split("/")
    for i, p in enumerate(parts):
        if p.lower() == sdir.name.lower() and (r := _inside("/".join(parts[i + 1:]))) and (sdir / r).exists():
            return r
    return None


def is_rom_name(name: str) -> bool:
    if name.startswith(".") or name.lower() in ("gamelist.xml", "gamelist.xml.old"):
        return False
    if not _utf8(name):
        return False  # not UTF-8 on disk: SQLite and a gamelist can hold no such name
    low = name.lower()
    ext = os.path.splitext(low)[1]
    if ext in NOT_ROM_EXT or STATE_RE.search(low):
        return False
    return True


# -- scanning ---------------------------------------------------------------

def _text(el: ET.Element, tag: str) -> str:
    v = el.findtext(tag)
    return v.strip() if v else ""


def _images_index(system_dir: Path) -> dict[str, list[str]]:
    """Files under images/ grouped by the game stem they belong to."""
    out: dict[str, list[str]] = {}
    for sub in ("images", "media", "snaps"):
        d = system_dir / sub
        if not d.is_dir():
            continue
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            stem, ext = os.path.splitext(n)
            if ext.lower() not in IMAGE_EXT or not _utf8(n):
                continue
            base, _, suffix = stem.rpartition("-")
            if base and suffix.rstrip("0123456789").lower() in SHOT_SUFFIXES + COVER_SUFFIXES + ("marquee", "wheel", "fanart", "map", "manual", "video"):
                out.setdefault(base, []).append(f"{sub}/{n}")
            else:
                out.setdefault(stem, []).append(f"{sub}/{n}")
    return out


def _classify(paths: list[str]) -> tuple[str, list[str]]:
    cover, shots = "", []
    for p in paths:
        stem = os.path.splitext(os.path.basename(p))[0]
        suffix = stem.rpartition("-")[2].rstrip("0123456789").lower()
        if suffix in COVER_SUFFIXES and not cover:
            cover = p
        elif suffix in SHOT_SUFFIXES:
            shots.append(p)
    return cover, shots


INDEX_EXT = {".m3u", ".cue", ".gdi", ".ccd"}
# Systems whose games are folders of folders (a DOS install, a Wii U title):
# a folder there is always one game, never a category.
FOLDER_GAME_SYSTEMS = {"dos", "pc", "windows", "wiiu", "ps3", "switch", "xbox360", "vita",
                       "scummvm", "ports", "steam", "lutris", "flatpak"}
# Folder systems whose requested games are kept packed, one .zip each, in the library and
# unpacked on a device as the game's folder: a download of a DOS game is a tree of programs,
# which never sit loose on the library's share.
PACKED_SYSTEMS = {"dos"}
# Folder names that mark a folder as one game wherever it sits ("Game.pc").
# Any other dot ("Hacks v1.2") is just part of a name.
GAME_DIR_EXT = {".pc", ".ps3", ".wiiu", ".psvita", ".vita", ".xbox360", ".game", ".dosbox",
                ".exe", ".scummvm", ".squashfs", ".daphne", ".singe", ".mugen", ".ports"}
# A disk's place in a set, at the end of its name: "Disk 2", "side B", "_3", "a".
DISK_MARK = re.compile(r"(?i)[ _\-.]*(disk|disc|side|part|vol|d|s)?[ _\-.]*(\d{1,2}|[a-h])$")


def unrelated(names: list[str]) -> bool:
    """Whether the files in a folder are many different games rather than
    the disks of one. A set's disks share a name once their tags and disk
    marks are gone ("Wasteland (Disk 1 of 4)", "srogue1", "masterA"), or
    at least a first word ("Eamon 012 - ...", "Eamon 013 - ...")."""
    if len(names) < 8:
        return False
    bases, firsts = {}, {}
    for n in names:
        s = re.sub(r"\s*[(\[].*$", "", os.path.splitext(n)[0])
        for _ in range(3):
            s = DISK_MARK.sub("", s)
        b = re.sub(r"[^a-z0-9]", "", s.lower())
        bases[b] = bases.get(b, 0) + 1
        w = (re.findall(r"[a-z0-9]+", s.lower()) or [""])[0]
        firsts[w] = firsts.get(w, 0) + 1
    return len(bases) >= 6 and max(firsts.values()) * 2 < len(names)


GDI_TRACK = re.compile(r'^\s*\d+\s+\d+\s+\d+\s+\d+\s+(?:"([^"]+)"|(\S+))', re.M)


def referenced(sdir: Path, rel: str, _depth: int = 0) -> list[str]:
    """The files an index file (.m3u, .cue, .gdi, .ccd) needs, relative to
    `sdir`: the discs of a playlist, the tracks of a cue sheet. Only files
    that exist inside `sdir` count."""
    p = sdir / rel
    ext = p.suffix.lower()
    if ext not in INDEX_EXT or _depth > 2:
        return []
    try:
        if not p.is_file() or p.stat().st_size > 1_000_000:
            return []
        text = p.read_text(errors="replace")
    except OSError:
        return []
    if ext == ".m3u":
        names = [l.strip() for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    elif ext == ".cue":
        names = [a or b for a, b in re.findall(r'(?im)^\s*FILE\s+(?:"([^"]+)"|(\S+))', text)]
    elif ext == ".gdi":
        names = [a or b for a, b in GDI_TRACK.findall(text)]
    else:
        stem = PurePosixPath(rel).stem
        names = [stem + e for e in (".img", ".sub", ".IMG", ".SUB")]
    base = PurePosixPath(rel).parent
    try:
        top = sdir.resolve()
    except OSError:
        return []
    out: list[str] = []
    for n in names:
        r = _inside(str(base / n.replace("\\", "/")))
        if not r or r == rel or r in out:
            continue
        parts = PurePosixPath(r).parts
        # Never the gamelist, art folders, or anything a symlinked folder
        # would reach outside the system folder. Audio tracks (.wav, .ogg)
        # count: a CD game is broken without them.
        if parts[-1].startswith(".") or parts[-1].lower() in ("gamelist.xml", "gamelist.xml.old") \
                or any(p.lower() in MEDIA_DIRS for p in parts[:-1]):
            continue
        try:
            real = (sdir / r).resolve()
            real.relative_to(top)
        except (OSError, ValueError):
            continue
        if not real.is_file():
            continue
        out.append(r)
        out += [x for x in referenced(sdir, r, _depth + 1) if x not in out]
    return out


def scan_system(library: str, root: Path, folder: str) -> list[Game] | None:
    """The games in one system folder, or None when it cannot be read."""
    system = systems.canonical(folder)
    if not system:
        return []
    sdir = root / folder
    try:
        entries = sorted(os.listdir(sdir))
    except OSError:
        return None
    images = _images_index(sdir)
    games: dict[str, Game] = {}
    # Discs of a playlist and tracks of a cue sheet belong to that game.
    parts: dict[str, list[str]] = {}
    for e in entries:
        if os.path.splitext(e)[1].lower() in INDEX_EXT:
            parts[e] = referenced(sdir, e)
    hidden_parts = {r for refs in parts.values() for r in refs}

    def hide_parts_in(rel_dir: str) -> None:
        """Discs and tracks named by index files in one subfolder."""
        try:
            names = os.listdir(sdir / rel_dir)
        except OSError:
            return
        for n in names:
            if os.path.splitext(n)[1].lower() in INDEX_EXT:
                r = f"{rel_dir}/{n}"
                parts[r] = referenced(sdir, r)
                hidden_parts.update(parts[r])

    def size_of(rel: str) -> tuple[int, float]:
        size, mtime = file_info(rel)
        for r in parts.get(rel) or referenced(sdir, rel):
            size += file_info(r)[0]
        return size, mtime

    def file_info(rel: str) -> tuple[int, float]:
        p = sdir / rel
        try:
            st = p.stat()
        except OSError:
            return 0, 0.0
        if p.is_dir():
            total = 0
            for dirpath, _dirs, files in os.walk(p):
                for f in files:
                    try:
                        total += os.path.getsize(os.path.join(dirpath, f))
                    except OSError:
                        pass
            return total, st.st_mtime
        return st.st_size, st.st_mtime

    def exists(rel: str) -> bool:
        return (sdir / rel).is_file()

    gl, unread = sdir / "gamelist.xml", False
    if gl.is_file():
        try:
            tree = ET.parse(gl)
        except (ET.ParseError, OSError, ValueError, LookupError):  # the last two: an encoding expat can't read
            tree, unread = None, True
        if tree is not None:
            # A playlist or cue sheet the gamelist names hides its discs and
            # tracks, wherever they sit and in whatever order they appear.
            for g in tree.getroot().iter("game"):
                rel = entry_path(_text(g, "path"), sdir)
                if rel and os.path.splitext(rel)[1].lower() in INDEX_EXT and rel not in parts:
                    parts[rel] = referenced(sdir, rel)
                    hidden_parts.update(parts[rel])
            for g in tree.getroot().iter("game"):
                rel = entry_path(_text(g, "path"), sdir)
                if not rel or rel in games or rel in hidden_parts:
                    continue
                if not (sdir / rel).exists():
                    continue
                name = _text(g, "name") or name_from_file(Path(rel).stem)
                released, year = parse_date(_text(g, "releasedate"))
                cover = ""
                for tag in ("boxart", "cover", "thumbnail"):
                    c = _inside(_text(g, tag))
                    if c and exists(c):
                        cover = c
                        break
                shots: list[str] = []
                for tag in ("screenshot", "image", "titleshot"):
                    s = _inside(_text(g, tag))
                    if s and s != cover and s not in shots and exists(s):
                        shots.append(s)
                stem = Path(rel).stem if not (sdir / rel).is_dir() else Path(rel).name
                extra_cover, extra_shots = _classify(images.get(stem, []))
                if not cover and extra_cover:
                    cover = extra_cover
                for s in extra_shots:
                    if s not in shots and s != cover:
                        shots.append(s)
                size, mtime = size_of(rel)
                games[rel] = Game(
                    key=f"{library}/{folder}/{rel}", library=library, folder=folder,
                    system=system, path=rel, name=name, sort_name=sort_key(name),
                    description=_text(g, "desc"), released=released, year=year,
                    developer=_text(g, "developer"), publisher=_text(g, "publisher"),
                    genre=_text(g, "genre"), players=_text(g, "players"),
                    cover=cover, screenshots=shots[:12], size=size, mtime=mtime,
                    hidden=_text(g, "hidden").lower() == "true")

    # Folders the gamelist reaches into ("./USA/Game.sfc") are not games.
    gamelist_dirs = {k.split("/", 1)[0] for k in games if "/" in k}

    def add(rel: str, depth: int = 0) -> None:
        base = PurePosixPath(rel).name
        if rel in games or rel in hidden_parts or base.lower() in MEDIA_DIRS or not is_rom_name(base):
            return
        p = sdir / rel
        if p.is_dir():
            try:
                names = sorted(os.listdir(p))
            except OSError:
                return
            inner = [n for n in names if is_rom_name(n) and (p / n).is_file()]
            # A folder of folders is a category ("Amiga/", "Hacks/"), and so
            # is a folder of many unrelated games ("Disk Images/"): look one
            # level in for the games. Not where games are folders of
            # folders, nor for a name like "Game.pc".
            # A shelf can hold shelves of unrelated games ("D64/A/", "D64/B/"),
            # but a folder of folders inside a shelf is still one game.
            loose = depth <= 1 and system not in FOLDER_GAME_SYSTEMS \
                and folder.lower() not in FOLDER_GAME_SYSTEMS \
                and Path(base).suffix.lower() not in GAME_DIR_EXT
            category = loose and depth == 0
            shelf = loose and unrelated(inner)
            if shelf:
                inner = []
            elif not inner:
                if not category and any((p / n).is_dir() for n in names):
                    inner = names
            if not inner:
                if depth == 0 or shelf:
                    hide_parts_in(rel)
                    for n in names:
                        add(f"{rel}/{n}", depth + 1)
                return
            stem = base
        else:
            stem = Path(base).stem
            # A .bin beside its .cue is part of the .cue's game.
            if base.lower().endswith(".bin") and (p.parent / (stem + ".cue")).exists():
                return
        cover, shots = _classify(images.get(stem, []))
        name = name_from_file(stem)
        size, mtime = size_of(rel)
        games[rel] = Game(
            key=f"{library}/{folder}/{rel}", library=library, folder=folder, system=system,
            path=rel, name=name, sort_name=sort_key(name), cover=cover,
            screenshots=shots[:12], size=size, mtime=mtime)

    for entry in entries:
        if entry in gamelist_dirs:
            # The gamelist names some games in here; list the rest too.
            hide_parts_in(entry)
            try:
                for n in sorted(os.listdir(sdir / entry)):
                    add(f"{entry}/{n}", 1)
            except OSError:
                pass
        else:
            add(entry)

    for g in games.values():
        g.cover = f"{folder}/{g.cover}" if g.cover else ""
        g.screenshots = [f"{folder}/{s}" for s in g.screenshots]
        g.unread = unread
    try:
        if entries and not os.listdir(sdir):
            return None  # its own drive's mount point, left empty
    except OSError:
        return None  # it went away while it was read: what was found is only part
    return list(games.values())


def _scan(library: str, root: Path, folder: str) -> list[Game] | None:
    try:
        return scan_system(library, root, folder)
    except OSError:  # Python 3.11 and 3.12 raise what 3.14 answers False to (a folder with no x)
        return None


def scan_library(library: str, root: Path):
    """Yield (folder, games) for each system folder under `root`; None for the games of one that can't
    be read, a link to a drive that is away included."""
    try:
        folders = sorted(os.listdir(root))
    except OSError:
        return
    for folder in folders:
        if not systems.canonical(folder):
            continue
        sdir = root / folder
        if sdir.is_dir():
            yield folder, _scan(library, root, folder)
        elif not sdir.is_file():  # a link to nowhere, or listed a moment ago and gone: the share dropped
            yield folder, None


# What a scan reads of a game: from its gamelist or its file's name, and in all.
SAID = ("name", "sort_name", "description", "released", "year", "developer", "publisher", "genre", "players",
        "cover", "screenshots", "hidden")
KEPT = ("folder", "system", "size", "mtime", *(c for c in SAID if c != "screenshots"))


def save(store, library: str, root: Path, progress=None, folders: list[str] | None = None) -> dict:
    """Scan `root` into the store, or only the system `folders` named: what is new or changed since,
    with ``seen_at`` the time of that scan, and out with what is gone. Returns counts."""
    with SAVING:
        return _save(store, library, root, progress, folders)


def _save(store, library: str, root: Path, progress, folders: list[str] | None) -> dict:
    from . import tosec  # it names by this module's rules
    started = time.time()
    added = updated = 0
    present: list[str] = []
    found = gone = 0
    if folders is not None:
        scanned = [(f, _scan(library, root, f)) for f in folders
                   if systems.canonical(f) and (root / f).is_dir()]
    else:
        scanned = list(scan_library(library, root))
    known = store.one("SELECT COUNT(*) AS n FROM games WHERE library=?", (library,))["n"]
    if folders is None and known and not any(games for _f, games in scanned):
        # An unmounted share looks like an empty folder. Never take that as
        # "every game was deleted".
        store.log("library", f"{root} looks empty or unreadable; kept the {known} games already known")
        return {"added": 0, "updated": 0, "removed": 0, "skipped": "library looks empty",
                "seconds": round(time.time() - started, 1)}
    for folder, games in scanned:
        present.append(folder)
        if games is None:
            store.log("library", f"Could not read {root / folder}; kept its games")
            continue
        if not games and not os.listdir(root / folder) and store.one(
                "SELECT 1 AS x FROM games WHERE library=? AND folder=? LIMIT 1", (library, folder)):
            store.log("library", f"{root / folder} is empty, as a drive that isn't mounted is; kept its games. "
                                 "If they are gone for good, remove the folder.")
            continue
        if games and games[0].unread:
            store.log("library", f"Could not read {root / folder / 'gamelist.xml'}; kept what it said before")
            if store.one("SELECT 1 AS x FROM games WHERE library=? AND folder=? AND instr(path, '/') > 0 LIMIT 1",
                         (library, folder)):
                continue  # which folders hold games and which are one is the list's to say
        found += len(games)
        if progress:
            progress(f"Reading {folder}: {len(games)} games")
        before = {r["key"]: r for r in store.all("SELECT * FROM games WHERE library=? AND folder=?", (library, folder))}
        named = tosec.names_in(store, library, folder)
        # A folder seen for the first time: date its games by their files,
        # so "recently added" means something from day one.
        first = not before
        rows = []
        for g in games:
            old = before.get(g.key)
            if old and g.unread:
                for col in SAID:
                    setattr(g, col, json.loads(old[col] or "[]") if col == "screenshots" else old[col])
            elif g.key in named and tosec.from_file(g.name, g.path):
                g.name, g.sort_name = named[g.key], sort_key(named[g.key])
            if old and not g.released and not old["released"]:
                g.year = old["year"]  # borrowed: borrow_years settles it
            if old and all(getattr(g, col) == old[col] for col in KEPT) and _json(g.screenshots) == old["screenshots"]:
                continue  # as it was: most of a library, at every scan
            rows.append((g.key, g.library, g.folder, g.system, g.path, g.name, g.sort_name,
                         g.description, g.released, g.year, g.developer, g.publisher, g.genre,
                         g.players, g.cover, _json(g.screenshots), g.size, g.mtime,
                         int(g.hidden), min(g.mtime or started, started) if first else started, started))
        store.many(
            """INSERT INTO games(key, library, folder, system, path, name, sort_name, description,
                   released, year, developer, publisher, genre, players, cover, screenshots,
                   size, mtime, hidden, added_at, seen_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(key) DO UPDATE SET
                   folder=excluded.folder, system=excluded.system, name=excluded.name,
                   sort_name=excluded.sort_name, description=excluded.description,
                   released=excluded.released, year=excluded.year,
                   developer=excluded.developer, publisher=excluded.publisher,
                   genre=excluded.genre, players=excluded.players, cover=excluded.cover,
                   screenshots=excluded.screenshots, size=excluded.size,
                   mtime=excluded.mtime, hidden=excluded.hidden, seen_at=excluded.seen_at""",
            rows)
        if tosec.apply(store, library_=library, folder=folder) + borrow_years(store, library, folder) and not rows:
            store.run("UPDATE games SET seen_at=? WHERE key=(SELECT key FROM games WHERE library=? AND folder=? "
                      "ORDER BY hidden LIMIT 1)", (started, library, folder))  # a name or a year changed
        keys = {g.key for g in games}
        added += len(keys - before.keys())
        updated += len(keys & before.keys())
        store.many("DELETE FROM games WHERE key=?", [(k,) for k in before.keys() - keys])
        gone += len(before.keys() - keys)
    # System folders that are gone altogether.
    if present and folders is None:
        marks = ",".join("?" * len(present))
        gone += store.run(f"DELETE FROM games WHERE library=? AND folder NOT IN ({marks})",
                          (library, *present)) or 0
    return {"added": added, "updated": updated, "removed": gone or 0,
            "seconds": round(time.time() - started, 1)}


# The year a game with no date of its own is given: its Wikidata game's on its system, else the year
# of IGDB's first release (which IGDB may know only to the year, dated 31 December), else the year
# TOSEC gives the very file (tosec.py), when that is a game: a collection's disk has the collection's year.
BORROWED_YEAR = """COALESCE(
    (SELECT c.year FROM matches m JOIN catalog c ON c.system = games.system AND c.qid = m.qid
     WHERE m.key = games.key),
    (SELECT CAST(strftime('%Y', json_extract(i.data, '$.first_release_date'), 'unixepoch') AS INTEGER)
     FROM igdb i WHERE i.key = games.key AND i.game IS NOT NULL),
    (SELECT n.year FROM cartridge k JOIN file_names n ON n.sha1 = k.sha1
     WHERE k.key = games.key AND k.size = games.size AND k.mtime = games.mtime AND n.system = games.system
       AND n.kind = ''))"""


def borrow_years(store, library: str | None = None, folder: str | None = None, system: str | None = None) -> int:
    """Give the games whose gamelist has no date the year Wikidata or IGDB knows (BORROWED_YEAR), or
    none when neither does: games.year only, never the gamelist, where a year alone would read as
    1 January. Run after each read of a folder and whenever matches change. Only `library`'s
    `folder` when named. Returns how many years changed."""
    where, args = "", ()
    if library is not None:
        where, args = " AND library = ? AND folder = ?", (library, folder)
    if system is not None:
        where, args = f"{where} AND system = ?", (*args, system)
    return store.run(f"UPDATE games SET year = {BORROWED_YEAR} WHERE released = ''"
                     f" AND year IS NOT {BORROWED_YEAR}{where}", args) or 0


def _json(v) -> str:
    return json.dumps(v, ensure_ascii=False)
