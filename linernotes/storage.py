"""Storage: where games sit. The library at home, and the cards games are copied to.

A card (an SD card, a handheld's own boot card, a USB stick) is independent of any device. It is
known by a small label file Liner Notes writes at the top of it, ``.liner-notes-card``, holding a
random id and the name you gave it. A card is never searched for: it is read only when you ask,
and what was on it then is kept so it can be shown while it sits in a drawer.

A card may be *filled for* a device: that device's profile (needs.py) decides its plan, the games
that suit it, laid out as a send would lay them out. ``manifest`` lists every file of that plan
with its size and where it comes from; ``diff`` compares it with what a card holds. A browser
fills a card through the File System Access API: it reads the card's files, posts the list, and
copies only what the diff says is missing or changed, one file at a time from ``source``.
"""

from __future__ import annotations

import io
import json
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import devices, library, systems

LABEL = ".liner-notes-card"
BIOS_FOLDERS = ("bios", "BIOS")
ID_RE = re.compile(r"[0-9a-f]{8,32}")
# Folders a front end keeps beside the games in a system folder: never a game of their own.
NOT_GAMES = {"images", "videos", "manuals", "media", "downloaded_images", "downloaded_videos",
             "gamelist.xml", "gamelist.xml.old"}
MANIFEST_TTL = 600.0
MAX_FILES = 400_000


class Changed(OSError):
    """A library file that is no longer the one planned."""

    def __init__(self, path):
        super().__init__(f"{path} changed since the card was planned")


@dataclass
class Entry:
    """One file of a card's plan: its size, the game it belongs to ("" for a gamelist or the
    BIOS) and where its bytes come from: a file, a member of a zip, or bytes made here."""
    size: int
    key: str = ""
    kind: str = "game"  # game, art, list or bios
    src: object = None  # Path, (zip Path, member name) or bytes

    def open(self):
        if isinstance(self.src, bytes):
            return io.BytesIO(self.src)
        if isinstance(self.src, tuple):
            zf = zipfile.ZipFile(self.src[0])
            try:
                same = zf.getinfo(self.src[1]).file_size == self.size
            except KeyError:
                same = False
            if not same:
                zf.close()
                raise Changed(self.src[0])
            fh = zf.open(self.src[1])
            close = fh.close

            def both():
                close()
                zf.close()
            fh.close = both
            return fh
        fh = open(self.src, "rb")
        if os.fstat(fh.fileno()).st_size != self.size:
            fh.close()
            raise Changed(self.src)
        return fh


@dataclass
class Manifest:
    device_id: int
    made: float
    files: dict[str, Entry] = field(default_factory=dict)
    games: dict[str, dict] = field(default_factory=dict)  # key -> {name, system, folder, path, paths}
    folders: dict[str, str] = field(default_factory=dict)  # card folder -> system id
    plan: dict = field(default_factory=dict)  # Service.device_plan's answer, games left out
    failed: list[str] = field(default_factory=list)


def gamelist(entries: list[dict]) -> bytes:
    import xml.etree.ElementTree as ET
    root = ET.Element("gameList")
    for e in entries:
        g = ET.SubElement(root, "game")
        for k in ("path", "name", "desc", "image", "thumbnail", "releasedate", "developer", "publisher",
                  "genre", "players"):
            if e.get(k):
                ET.SubElement(g, k).text = e[k]
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


def merged(theirs: str, ours: bytes, folder: str = "") -> bytes:
    """A card's own gamelist.xml with the library's entries put in. What the handheld keeps in it
    (favourites, play counts, games only the card has) stays. A list that can't be read is replaced.
    `folder` is its system folder: some programs name a game by its full path on the device."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(theirs, ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
    except ET.ParseError:
        return ours
    if root.tag != "gameList":
        return ours

    news = {g.findtext("path").removeprefix("./"): g for g in ET.fromstring(ours).findall("game")}

    def path(g) -> str:
        p = (g.findtext("path") or "").removeprefix("./")
        parts = p.split("/")
        return next((rel for i, part in enumerate(parts) if part == folder and (rel := "/".join(parts[i + 1:])) in news),
                    p) if p.startswith("/") else p
    there = {path(g): g for g in root.findall("game")}
    for rel, new in news.items():
        g = there.get(rel)
        if g is None:
            root.append(new)
            continue
        for el in new:
            old = g.find(el.tag)
            if old is None:
                g.append(el)
            elif el.tag != "path":
                old.text = el.text
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


def bios_files(svc) -> list[tuple[str, Path]]:
    """The library's BIOS folder, as (path on a card, file), from the first library that has one."""
    out = []
    for lib in svc.config.libraries:
        for name in BIOS_FOLDERS:
            src = lib.path / name
            if src.is_dir():
                for dirpath, dirs, found in os.walk(src):
                    dirs.sort()
                    for f in sorted(found):
                        full = Path(dirpath) / f
                        if not full.is_symlink() and full.is_file():
                            out.append(("bios/" + full.relative_to(src).as_posix(), full))
                return out
    return out


def build(svc, device_id: int, skip: tuple[str, ...] = (), log=None) -> Manifest:
    """Every file a card filled for `device_id` holds: the BIOS folder, each game that suits the
    device with its pictures, and each system folder's gamelist.xml. A game whose files can't be
    read is left out and named in `failed`."""
    log = log or (lambda _m: None)
    plan = svc.device_plan(device_id, skip)
    m = Manifest(device_id, time.time(), plan=plan)
    for arc, full in bios_files(svc):
        try:
            m.files[arc] = Entry(full.stat().st_size, "", "bios", full)
        except OSError:
            continue
    keys = {g["key"]: g for g in plan["games"]}
    rows = {r["key"]: r for r in svc.store.all("SELECT * FROM games WHERE hidden=0") if r["key"] in keys}
    lists: dict[str, list[dict]] = {}
    for n, g in enumerate(plan["games"], 1):
        row = rows.get(g["key"])
        lib = svc.config.library(row["library"]) if row else None
        if not row or not lib:
            continue
        base = f"roms/{g['folder']}"
        try:
            rel, stem, members, art, zf = devices.contents(row, lib.path)
        except devices.DeviceError:
            m.failed.append(g["key"])
            continue
        mine: list[str] = []
        try:
            for path, arc in members:
                if isinstance(path, devices._Dir) or (isinstance(path, Path) and path.is_dir()):
                    continue
                if isinstance(path, devices._Zipped):
                    if path.info.is_dir():
                        continue
                    entry = Entry(path.info.file_size, g["key"], "game", (Path(zf.filename), path.info.filename))
                else:
                    entry = Entry(path.stat().st_size, g["key"], "game", path)
                m.files[f"{base}/{arc}"] = entry
                mine.append(f"{base}/{arc}")
            for path, arc in art:
                m.files[f"{base}/{arc}"] = Entry(path.stat().st_size, g["key"], "art", path)
                mine.append(f"{base}/{arc}")
        except OSError:
            m.failed.append(g["key"])
            for p in mine:
                m.files.pop(p, None)
            continue
        finally:
            if zf is not None:
                zf.close()
        m.games[g["key"]] = {"name": row.get("name") or stem, "system": g["system"], "folder": g["folder"],
                             "main": f"{base}/{rel}", "paths": mine, "size": sum(m.files[p].size for p in mine),
                             "saves": row["system"] in library.PACKED_SYSTEMS}
        m.folders[g["folder"]] = g["system"]
        lists.setdefault(g["folder"], []).append(devices.gamelist_entry(row, rel, stem, art))
        if n % 2000 == 0:
            log(f"{n:,} of {len(plan['games']):,} games")
    for f, entries in sorted(lists.items()):
        data = gamelist(entries)
        m.files[f"roms/{f}/gamelist.xml"] = Entry(len(data), "", "list", data)
    return m


class Manifests:
    """Built manifests, kept a while: building one reads every file's size in the library."""

    def __init__(self, svc):
        self.svc = svc
        self._lock = threading.Lock()
        self._kept: dict[int, Manifest] = {}

    def get(self, device_id: int, fresh: bool = False, any_age: bool = False) -> Manifest:
        """The manifest for a card filled for `device_id`: a kept one unless `fresh` or it is old.
        A fill in progress asks for `any_age`, so its files stay the ones it was told to copy."""
        with self._lock:
            m = self._kept.get(device_id)
            if m and not fresh and (any_age or time.time() - m.made < MANIFEST_TTL):
                return m
            m = build(self.svc, device_id)
            self._kept[device_id] = m
            return m

    def forget(self) -> None:
        with self._lock:
            self._kept.clear()


# -- the cards -------------------------------------------------------------------------------

def new_id() -> str:
    return secrets.token_hex(8)


def check_id(card_id: str) -> str:
    card_id = str(card_id or "").strip().lower()
    if not ID_RE.fullmatch(card_id):
        raise ValueError("A card's id is 8 to 32 hex digits, from its label file.")
    return card_id


def label(card: dict) -> str:
    """The label file's text for `card` (a cards row)."""
    return json.dumps({"liner_notes_card": 1, "id": card["id"], "name": card["name"], "hue": card["hue"],
                       "capacity": card["capacity"]}, indent=2) + "\n"


def read_label(text: str) -> dict:
    """What a label file says, or ValueError."""
    try:
        d = json.loads(text)
    except ValueError as e:
        raise ValueError("The card's label file isn't one Liner Notes wrote.") from e
    if not isinstance(d, dict) or "id" not in d:
        raise ValueError("The card's label file isn't one Liner Notes wrote.")
    return {"id": check_id(d["id"]), "name": str(d.get("name") or "")[:40],
            "hue": _hue(d.get("hue")), "capacity": _capacity(d.get("capacity"))}


def _hue(v) -> int:
    try:
        return int(v) % 360
    except (TypeError, ValueError):
        return 214


def _capacity(v) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return n if 0 < n < 1 << 50 else 0


def clean_files(raw) -> dict[str, int]:
    """A card's files as a browser reports them: [[path, size], ...] relative to the card's top
    folder. Paths that could leave the card are dropped."""
    if not isinstance(raw, list):
        raise ValueError("files must be a list of [path, size]")
    if len(raw) > MAX_FILES:
        raise ValueError(f"A card with more than {MAX_FILES:,} files is more than Liner Notes keeps.")
    out = {}
    for item in raw:
        if not isinstance(item, list) or len(item) != 2:
            continue
        path, size = item
        if not isinstance(path, str) or not isinstance(size, int) or size < 0:
            continue
        try:
            path = devices.safe_rel(path)
        except devices.DeviceError:
            continue
        out[path] = size
    return out


def _game_name(rest: str) -> str:
    """The game a file under a system folder belongs to, by its first part: "Foo (USA).cue"."""
    return rest.split("/", 1)[0]


def diff(m: Manifest, files: dict[str, int], read: bool = True, lists: dict[str, list] | None = None) -> dict:
    """What filling a card holding `files` (path -> size) does: the games it lacks, the games with
    a file that differs (only when the files were just `read`: sizes kept from an earlier read may
    be out of date only because the library changed), the games on it no longer in the plan, and
    the files to copy. A DOS game saves into its own files: those that are there are left as they
    are, also when others are not (a browser never shows some names, "tenhom~1.url"). `lists`
    are the gamelists a fill put together from the card's own (``merged``): path -> [the size of the
    library's it took, its size], right as they are while the library's is that one."""
    missing, outdated, copy = [], [], []
    for key, g in m.games.items():
        absent = [p for p in g["paths"] if p not in files]
        changed = [p for p in g["paths"] if p in files and files[p] != m.files[p].size]
        lacks = any(m.files[p].kind == "game" for p in absent)
        if g["saves"]:
            changed = [p for p in changed if m.files[p].kind != "game"]
        if lacks:
            missing.append(key)
            copy += absent + changed
        elif absent or changed:
            outdated.append(key)
            copy += absent + changed
    for path, e in m.files.items():
        if e.kind in ("bios", "list") and files.get(path) != e.size and \
                [e.size, files.get(path)] != (lists or {}).get(path):
            copy.append(path)
    planned = {p for g in m.games.values() for p in g["paths"]}
    gone: dict[tuple[str, str], int] = {}
    for path, size in files.items():
        parts = path.split("/", 2)
        if len(parts) < 3 or parts[0] != "roms" or parts[1] not in m.folders or path in planned:
            continue
        name = _game_name(parts[2])
        if name in NOT_GAMES or name.startswith("."):
            continue
        gone[(parts[1], name)] = gone.get((parts[1], name), 0) + size
    # A disc's tracks sit beside its cue: a planned game's own name covers them.
    mains = {(g["folder"], PurePosixPath(_game_name(g["main"].split("/", 2)[2])).stem) for g in m.games.values()}
    gone = {k: v for k, v in gone.items() if (k[0], PurePosixPath(k[1]).stem.split(" (Track")[0]) not in mains}
    sizes = {p: m.files[p].size for p in copy}
    return {"missing": missing, "outdated": outdated if read else [],
            "gone": [{"folder": f, "name": n, "system": m.folders[f], "bytes": b} for (f, n), b in sorted(gone.items())],
            "copy": sorted(set(copy)), "bytes": sum(sizes.values())}


def tracks(files: dict[str, int], m: Manifest | None = None) -> list[dict]:
    """What is on a card per system folder, biggest first: its games, bytes, and how many games
    its plan would add there."""
    per: dict[str, dict] = {}
    for path, size in files.items():
        parts = path.split("/", 2)
        if len(parts) < 3 or parts[0] != "roms":
            continue
        t = per.setdefault(parts[1], {"folder": parts[1], "names": set(), "bytes": 0, "add": 0})
        t["bytes"] += size
        name = _game_name(parts[2])
        if name not in NOT_GAMES and not name.startswith("."):
            t["names"].add(PurePosixPath(name).stem.split(" (Track")[0])
    if m:
        for key, g in m.games.items():
            if any(m.files[p].kind == "game" and p not in files for p in g["paths"]):
                per.setdefault(g["folder"], {"folder": g["folder"], "names": set(), "bytes": 0, "add": 0})["add"] += 1
    out = []
    for t in per.values():
        sid = (m.folders.get(t["folder"]) if m else None) or systems.canonical(t["folder"]) or t["folder"]
        out.append({"folder": t["folder"], "system": sid,
                    "name": systems.display(sid) if systems.get(sid) else t["folder"],
                    "games": len(t.pop("names")), "bytes": t["bytes"], "add": t["add"]})
    return sorted(out, key=lambda t: (-t["bytes"], t["name"]))


def library_view(svc) -> dict:
    """The library as storage: its games, bytes and systems, the disk it is on, and per system
    how many bytes it takes."""
    rows = svc.store.all("SELECT system, COUNT(*) n, SUM(size) b FROM games WHERE hidden=0 GROUP BY system")
    per = sorted(({"id": r["system"], "name": systems.display(r["system"]), "games": r["n"],
                   "bytes": r["b"] or 0} for r in rows),
                 key=lambda s: -s["bytes"])
    free = total = 0
    seen = set()
    for lib in svc.config.libraries:
        try:
            st = os.stat(lib.path)
            if st.st_dev in seen:
                continue
            seen.add(st.st_dev)
            du = shutil.disk_usage(lib.path)
            free += du.free
            total += du.total
        except OSError:
            continue
    return {"games": sum(s["games"] for s in per), "bytes": sum(s["bytes"] for s in per),
            "systems": per, "free": free, "disk": total,
            "where": ", ".join(str(lib.path) for lib in svc.config.libraries)}
