"""Requests: find a game with your own Prowlarr, fetch it with your own
SABnzbd, and file it in the library.

Optional, and off until both are set up (see config.py). Liner Notes talks
only to those two programs, on addresses you give it; it knows no indexer
or download site of its own.

Prowlarr's download links carry its API key, so search results stay on the
server: the page only ever sees a token per result.

What arrives is checked before it reaches the library: only game files are
taken (never programs, scripts or leftover archives), they are copied
rather than moved, nothing in the library is ever overwritten, and a
download whose folder is outside the downloads folder is refused.
"""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import shutil
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

from . import library, match, releases, screen, systems

# Prowlarr's top categories that are never a game.
NOT_GAMES = {2000, 3000, 5000, 6000, 7000}  # movies, audio, TV, adult, books
CATEGORY_NAMES = {1000: "Console", 4000: "PC", 8000: "Other"}
# Never taken from a download, whatever the system.
BAD_EXT = {".exe", ".bat", ".cmd", ".com", ".scr", ".lnk", ".ps1", ".vbs", ".js", ".msi", ".dll",
           ".jar", ".apk", ".sh", ".py", ".par2", ".sfv", ".nzb", ".md5", ".sha1", ".torrent",
           ".rar", ".url", ".desktop", ".app"}
RAR_PART = re.compile(r"\.(r\d\d|\d{3}|part\d+\.rar)$", re.I)
CARTRIDGE_LIMIT = 64 << 20  # bigger than any cartridge: a collection, or not a ROM
WALK_DEPTH = 3
UNSAFE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class DownloadError(RuntimeError):
    """Prowlarr or SABnzbd said no, or could not be reached."""


def _get(opener, url: str, headers: dict, timeout: float, who: str):
    req = urllib.request.Request(url, headers={"User-Agent": "LinerNotes", **headers})
    try:
        with opener(req, timeout=timeout) as r:
            body = r.read(16 << 20)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise DownloadError(f"{who} refused the API key") from e
        raise DownloadError(f"{who} answered {e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        # Never the URL: it may hold a key.
        reason = getattr(e, "reason", e)
        raise DownloadError(f"could not reach {who}: {reason}") from e
    try:
        return json.loads(body)
    except ValueError as e:
        raise DownloadError(f"{who} sent something that is not JSON") from e


def check_url(url: str, who: str) -> str:
    url = (url or "").strip().rstrip("/")
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.query or p.fragment:
        raise ValueError(f"{who} needs an address like http://192.168.1.50:9696")
    if p.username or p.password:
        raise ValueError(f"{who}'s address must not hold a user name or password; its API key is enough.")
    return url


# Letters NFKD leaves whole: release names spell them out in plain ASCII.
SPELLED = str.maketrans({"ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ø": "o", "Ø": "O",
                         "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "þ": "th", "ð": "d", "’": "'", "‘": "'",
                         "“": '"', "”": '"', "\u2013": "-", "\u2014": "-", "×": "x"})


def search_words(title: str) -> str:
    """The title as release names spell it: "Pokémon" is "Pokemon" on an indexer, and searching with
    the accent finds less."""
    text = unicodedata.normalize("NFKD", " ".join(str(title or "").split()))
    return "".join(c for c in text if not unicodedata.combining(c)).translate(SPELLED)


class Prowlarr:
    def __init__(self, url: str, key: str, opener=urllib.request.urlopen, timeout: float = 100):
        self.url, self.key, self.opener, self.timeout = check_url(url, "Prowlarr"), key, opener, timeout

    def search(self, query: str) -> list[dict]:
        q = urllib.parse.urlencode({"query": query, "type": "search", "limit": 100})
        data = _get(self.opener, f"{self.url}/api/v1/search?{q}", {"X-Api-Key": self.key},
                    self.timeout, "Prowlarr")
        if not isinstance(data, list):
            raise DownloadError("Prowlarr sent an unexpected answer")
        return [r for r in data if isinstance(r, dict)]


class Sabnzbd:
    def __init__(self, url: str, key: str, category: str = "liner-notes",
                 opener=urllib.request.urlopen, timeout: float = 20):
        self.url, self.key, self.opener, self.timeout = check_url(url, "SABnzbd"), key, opener, timeout
        self.category = category or "*"

    def _call(self, **params) -> dict:
        q = urllib.parse.urlencode({**params, "apikey": self.key, "output": "json"})
        data = _get(self.opener, f"{self.url}/api?{q}", {}, self.timeout, "SABnzbd")
        if not isinstance(data, dict):
            raise DownloadError("SABnzbd sent an unexpected answer")
        if data.get("status") is False or data.get("error"):
            raise DownloadError(f"SABnzbd: {data.get('error') or 'refused'}")
        return data

    def add(self, nzb_url: str, name: str) -> str:
        data = self._call(mode="addurl", name=nzb_url, nzbname=name, cat=self.category)
        ids = data.get("nzo_ids") or []
        if not ids:
            raise DownloadError("SABnzbd did not take the download")
        return str(ids[0])

    def jobs(self, ids: list[str]) -> dict[str, dict]:
        """{nzo_id: {where: queue|history, status, percentage, timeleft, storage, fail}}"""
        out: dict[str, dict] = {}
        wanted = set(ids)
        if not wanted:
            return out
        q = self._call(mode="queue", nzo_ids=",".join(ids), limit=len(ids) + 50)
        for s in _slots(q, "queue"):
            if s.get("nzo_id") in wanted:
                out[s["nzo_id"]] = {"where": "queue", "status": str(s.get("status", ""))[:40],
                                    "percentage": _num(s.get("percentage")),
                                    "timeleft": str(s.get("timeleft", ""))[:20]}
        h = self._call(mode="history", nzo_ids=",".join(ids), category=self.category, limit=200)
        for s in _slots(h, "history"):
            if s.get("nzo_id") in wanted and s["nzo_id"] not in out:
                out[s["nzo_id"]] = {"where": "history", "status": str(s.get("status", "")),
                                    "storage": s.get("storage") if isinstance(s.get("storage"), str) else "",
                                    "fail": str(s.get("fail_message") or "")[:300]}
        return out

    def delete(self, nzo_id: str) -> None:
        for mode in ("queue", "history"):
            try:
                self._call(mode=mode, name="delete", value=nzo_id, del_files=1)
            except DownloadError:
                pass


def _slots(answer: dict, part: str) -> list[dict]:
    """SABnzbd's job list, or an error when the answer is not shaped like one."""
    body = answer.get(part)
    slots = body.get("slots") if isinstance(body, dict) else None
    if not isinstance(slots, list):
        raise DownloadError(f"SABnzbd sent an unexpected {part}")
    return [s for s in slots if isinstance(s, dict) and isinstance(s.get("nzo_id"), str)]


def _num(v) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return 0.0
    return min(100.0, max(0.0, n)) if math.isfinite(n) else 0.0


# -- choosing a release ----------------------------------------------------------------------

def _category(c: int) -> int:
    return (int(c) % 100000) // 1000 * 1000


def system_words(sid: str) -> set[str]:
    s = systems.get(sid)
    words = {sid}
    if s:
        words |= set(s.aliases)
        for name in (s.name, *s.name.split(" / ")):
            toks = match.tokens(name)
            words.add("".join(toks))
            if len(toks) > 1:
                words.add(" ".join(toks))
    return {w for w in words if w}


def rank(results: list[dict], title: str, sid: str) -> list[dict]:
    """Usenet results for `title` on system `sid`, best first. Each is read for people
    (releases.describe: its name, system, region, kind) and carries a `verdict` for the system asked
    for, a sentence saying what it means (`says`), and plain-language `warnings`. Drops what is
    clearly not a game, and lists a release posted to several indexers once."""
    want = [t for t in match.tokens(title) if t not in match.STOP] or match.tokens(title)
    if not want:
        return []
    nums = match.numbers(want)
    sysdef = systems.get(sid)
    limit = CARTRIDGE_LIMIT if sysdef and sysdef.header else None
    hints = system_words(sid)
    out: list[dict] = []
    seen: dict[str, dict] = {}
    for r in results:
        if r.get("protocol") != "usenet" or not r.get("downloadUrl") or not r.get("title"):
            continue
        cats = {_category(c.get("id", 0)) for c in r.get("categories") or [] if isinstance(c, dict)}
        if cats & NOT_GAMES and not cats & {1000, 4000}:
            continue  # films, music, TV, books: "Other" beside them doesn't make them games
        toks = match.tokens(r["title"])
        found = sum(1 for t in want if t in toks) / len(want)
        if found < 0.6:
            continue
        about = releases.describe(r["title"], wanted=title)
        if about["kind"] in ("film", "music", "book"):
            continue
        size = int(r.get("size") or 0)
        indexer = str(r.get("indexer") or "")[:80]
        same = seen.get(str(r["title"]).strip().lower())
        if same:  # one release, posted to several indexers: one row
            if indexer and indexer not in same["indexers"]:
                same["indexers"].append(indexer)
                same["indexer"] = ", ".join(same["indexers"])
            continue
        joined = " ".join(toks)
        flat = "".join(toks)
        labelled = any((" " in w and f" {w} " in f" {joined} ") or w in toks or
                       (len(w) > 6 and w in flat) for w in hints)
        large = bool(limit and size > limit)
        verdict, says = releases.verdict(about, sid, large=large, size=size)
        warnings = []
        score = found * 0.6
        if nums - set(toks):
            warnings.append("Different numbers in the name: maybe another game in the series")
            score -= 0.3
        if verdict == "fits" or (labelled and verdict == "unknown"):
            score += 0.25
        if large:
            warnings.append(f"Large for one {sysdef.name} game: another system's, or a collection")
            score -= 0.25
        elif size:
            score += 0.1
        if cats and not cats & {1000, 4000, 8000}:
            warnings.append("Filed in a category that is not games")
            score -= 0.1
        row = {
            "title": str(r["title"])[:300], "indexer": indexer, "indexers": [indexer] if indexer else [],
            "size": size, "age": int(r.get("age") or 0), "grabs": r.get("grabs"),
            "category": ", ".join(CATEGORY_NAMES.get(c, str(c)) for c in sorted(cats)) or "",
            "score": round(score, 3), "warnings": warnings,
            "verdict": verdict, "says": says, "about": about,
            "_url": r["downloadUrl"],
        }
        seen[row["title"].strip().lower()] = row
        out.append(row)
    out.sort(key=lambda x: (releases.ORDER.get(x["verdict"], 9), -x["score"], x["size"] or 1 << 62))
    return out[:40]


# -- filing a download -------------------------------------------------------------------------

def local_folder(storage: str, downloads: Path, sab_downloads: str = "") -> Path | None:
    """Where SABnzbd's finished job is, seen from here; None unless it is a
    folder or file directly inside the downloads folder. Never the folder
    itself, and never anything deeper, so a hostile or misconfigured answer
    cannot point the import (and the cleanup after it) at anything else."""
    if not storage or not isinstance(storage, str) or "\x00" in storage:
        return None
    root = Path(downloads)
    remote = (sab_downloads or "").rstrip("/")
    if remote and (storage == remote or storage.startswith(remote + "/")):
        p = root / storage[len(remote):].lstrip("/")
    else:
        p = Path(storage)
    try:
        top = root.resolve()
        if p.is_symlink():
            return None
        real = p.resolve()
    except OSError:
        return None
    if real.parent != top or not real.exists():
        return None
    return real


def why_not(storage: str, downloads: Path, sab_downloads: str = "") -> str:
    """Why local_folder refused a finished job, in words a person can act on."""
    root = Path(downloads)
    remote = (sab_downloads or "").rstrip("/")
    p = root / storage[len(remote):].lstrip("/") if remote and storage.startswith(remote + "/") \
        else Path(storage or "/")
    try:
        real, top = p.resolve(), root.resolve()
    except OSError:
        real, top = p, root
    if top in real.parents and real.parent != top:
        return (f"The finished download is in {real.parent}, a folder inside the downloads folder. "
                "Point LINER_NOTES_DOWNLOADS at the folder that holds each download "
                f"({real.parent}).")
    return ("The finished download is not in the downloads folder Liner Notes was given "
            "(LINER_NOTES_DOWNLOADS, and LINER_NOTES_SABNZBD_DOWNLOADS if SABnzbd names it "
            "differently).")


def game_files(job: Path) -> list[str]:
    """The game files in a finished download, relative to it: discs and
    tracks ride with their playlist or cue sheet and are not listed."""
    found: list[str] = []
    base = len(job.parts)
    if job.is_file():
        return [job.name] if _takes(job, main=True) else []
    for dirpath, dirs, files in os.walk(job, followlinks=False):
        here = Path(dirpath)
        depth = len(here.parts) - base
        dirs[:] = [] if depth >= WALK_DEPTH else sorted(
            d for d in dirs if not d.startswith(".") and d.lower() not in library.MEDIA_DIRS
            and not (here / d).is_symlink())
        for f in sorted(files):
            p = here / f
            if _takes(p, main=True):
                found.append(p.relative_to(job).as_posix())
    riders = set()
    for rel in found:
        if os.path.splitext(rel)[1].lower() in library.INDEX_EXT:
            riders.update(library.referenced(job, rel))
    return [r for r in found if r not in riders]


# Fine as a CD's audio track, never a game on its own.
AUDIO_EXT = {".wav", ".ogg", ".mp3", ".flac", ".ape", ".opus"}
# Never in a game download for any system Liner Notes takes requests for.
MEDIA_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".srt", ".ass", ".diz", ".epub",
             ".mobi", ".cbz", ".cbr", ".doc", ".docx", ".rtf"}


def _takes(p: Path, main: bool = False) -> bool:
    name = p.name
    low = name.lower()
    ext = os.path.splitext(low)[1]
    named_ok = library.is_rom_name(name) or (not main and ext in AUDIO_EXT and not name.startswith("."))
    if p.is_symlink() or not p.is_file() or not named_ok:
        return False
    if ext in BAD_EXT or ext in MEDIA_EXT or RAR_PART.search(low) or (main and ext in AUDIO_EXT):
        return False
    if re.search(r"(^|[^a-z])sample([^a-z]|$)", low):
        return False
    try:
        return p.stat().st_size > 0
    except OSError:
        return False


def pick(files: list[dict], title: str) -> str | None:
    """The one file to take, or None when it needs a person. `files` are
    {path, dat}: dat is the No-Intro name when the file is a known dump."""
    if len(files) == 1:
        return files[0]["path"]
    want = match.tokens(title)

    def score(f):
        name = f["dat"] or os.path.splitext(PurePosixPath(f["path"]).name)[0]
        return match.similarity(want, match.tokens(library.name_from_file(name)))
    close = [f for f in files if score(f) >= match.THRESHOLD]
    if len(close) > 1:
        close = [f for f in close if f["dat"]] or close
    return close[0]["path"] if len(close) == 1 else None


TAGS = re.compile(r"\s*([\(\[][^\)\]]{1,40}[\)\]])")
NAME_BYTES = 200  # well under the 255 most file systems allow


def title_stem(title: str, rel: str) -> str:
    """A file name for a game no DAT knows: the title asked for, plus the
    region and version tags the download's own name carried ("(USA)")."""
    stem = os.path.splitext(PurePosixPath(rel).name)[0]
    tags = [t for t in TAGS.findall(stem) if t not in title][:4]
    return " ".join([title, *tags])


def safe_stem(name: str, room: int = NAME_BYTES) -> str:
    out = UNSAFE_NAME.sub("-", name).strip(" .")
    while len(out.encode("utf-8")) > room:
        out = out[:-1]
    return out.strip(" .")


def _name_ok(rel: str, track: bool = False) -> bool:
    """A library path that is safe to create and to send to a device. A
    disc's audio track (.wav, .ogg) is fine; a game named so is not."""
    parts = PurePosixPath(rel).parts
    last_ok = bool(parts) and (library.is_rom_name(parts[-1]) or (
        track and os.path.splitext(parts[-1])[1].lower() in AUDIO_EXT))
    return last_ok and all(
        p == safe_stem(p) and not p.startswith(".") and len(p.encode("utf-8")) <= NAME_BYTES
        and p.lower() not in ("gamelist.xml", "gamelist.xml.old") for p in parts) \
        and not any(p.lower() in library.MEDIA_DIRS for p in parts[:-1])


def file_into(job: Path, rel: str, dest: Path, stem: str | None = None) -> str:
    """Copy one game (and its discs or tracks) from a download into the
    system folder `dest`. Returns its path relative to `dest`. Never
    overwrites, and refuses a game whose files are not all game files or
    whose names are unsafe."""
    single = job.is_file()
    parts = [] if single else library.referenced(job, rel)
    suffix = PurePosixPath(rel).suffix.lower()
    if parts:
        name = PurePosixPath(rel).name  # a playlist names its discs: it keeps its own name
    else:
        name = safe_stem(stem or os.path.splitext(PurePosixPath(rel).name)[0],
                         NAME_BYTES - len(suffix.encode("utf-8"))) + suffix
    if not _name_ok(name):
        raise ValueError("That game's file name cannot go in the library.")
    plan = [(job if single else job / rel, name)]
    base = PurePosixPath(rel).parent
    for p in parts:
        # Discs keep their place next to the playlist that names them.
        try:
            inner = library._inside(str(PurePosixPath(p).relative_to(base)))
        except ValueError:
            inner = None
        if not inner:
            raise ValueError("A disc of that game sits outside its folder.")
        if not _takes(job / p) or not _name_ok(inner, track=True):
            raise ValueError(f"The game's playlist names a file that is not a game file: {inner[:80]!r}")
        plan.append((job / p, inner))
    top = job.resolve()
    made: list[Path] = []
    try:
        dest.mkdir(parents=True, exist_ok=True)
        _sweep(dest)
        for s, n in plan:
            target = dest / n
            target.parent.mkdir(parents=True, exist_ok=True)
            _copy_new(s, target, top, made)
    except BaseException:
        for t in reversed(made):
            t.unlink(missing_ok=True)
        raise
    return name


PART_PREFIX = ".liner-notes-"


def _sweep(folder: Path) -> None:
    """Remove temp files a crash left behind, a day or more old."""
    try:
        for p in folder.glob(PART_PREFIX + "*.part"):
            if p.is_file() and not p.is_symlink() and time.time() - p.stat().st_mtime > 86400:
                p.unlink(missing_ok=True)
    except OSError:
        pass


def _copy_new(src: Path, target: Path, top: Path, made: list[Path]) -> None:
    """Copy `src` to a file that must not exist yet. The source is opened
    without following a link (nor waiting on a pipe) and must still be a
    plain file inside the download, so swapping it after the checks gets
    nowhere. The copy is written to a hidden temp file and only then linked
    in under its name, so a crash never leaves half a game in the library."""
    fd = os.open(src, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    try:
        import stat
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"{src.name} is not a plain file")
        where = Path(os.path.realpath(f"/proc/self/fd/{fd}")) if Path("/proc/self/fd").is_dir() \
            else src.resolve()
        if top not in where.parents and where != top:
            raise ValueError(f"{src.name} is not inside the download")
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"{target.name} is already in the library")
        tmp = _part_for(target)
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        try:
            with os.fdopen(out, "wb") as w, os.fdopen(os.dup(fd), "rb") as r:
                shutil.copyfileobj(r, w, 1 << 20)
                w.flush()
                os.fsync(w.fileno())
            _put_new(tmp, target)
            made.append(target)
        finally:
            tmp.unlink(missing_ok=True)
    finally:
        os.close(fd)


def _part_for(target: Path) -> Path:
    return target.with_name(f"{PART_PREFIX}{secrets.token_hex(4)}-{target.name[:150]}.part")


def _put_new(tmp: Path, target: Path) -> None:
    """Give the finished temp file `tmp` its name, never replacing a file of that name."""
    try:
        os.link(tmp, target)  # never replaces: fails if the name is taken
    except FileExistsError as e:
        raise FileExistsError(f"{target.name} is already in the library") from e
    except OSError:
        # No hard links here (some network shares): rename, checking first.
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"{target.name} is already in the library")
        os.rename(tmp, target)


# Left over from the download itself, never part of a packed game.
PACK_SKIP_EXT = {".par2", ".nfo", ".sfv", ".srr", ".srs", ".nzb", ".url", ".md5", ".sha1", ".rar"}
PACK_SKIP_DIRS = {"sample", "samples", "__macosx"}
DISC_EXT = {".iso", ".cue", ".bin", ".img", ".ccd", ".mdf", ".mds", ".nrg"}
PROGRAM_EXT = {".exe", ".com", ".bat"}


def _packs(p: Path) -> bool:
    low = p.name.lower()
    if p.name.startswith(".") or p.is_symlink():
        return False
    if p.is_dir():
        return low not in PACK_SKIP_DIRS
    return p.is_file() and os.path.splitext(low)[1] not in PACK_SKIP_EXT and not RAR_PART.search(low)


def pack_root(job: Path) -> Path:
    """The folder that holds the game: past wrapper folders that hold nothing else."""
    root = job
    for _ in range(8):
        kids = [k for k in root.iterdir() if _packs(k)] if root.is_dir() else []
        if len(kids) != 1 or not kids[0].is_dir():
            break
        root = kids[0]
    return root


def _zip_name_ok(name: str) -> bool:
    parts = name.replace("\\", "/").split("/")
    return bool(name) and not name.startswith(("/", "\\")) and ":" not in parts[0] \
        and ".." not in parts and "\0" not in name


class _Entry:
    """One file going into a packed game: its name there, its size, and how to read it."""

    def __init__(self, arc: str, size: int, path: Path | None = None, zf=None, info=None):
        self.arc, self.size, self.path, self.zf, self.info = arc, size, path, zf, info

    def open(self):
        return open(self.path, "rb") if self.path is not None else self.zf.open(self.info)


def _entries(root: Path, opened: list) -> tuple[list[_Entry], list[str], int]:
    """What the game at `root` holds: its files, its folders (names in the packed game) and how
    many names were left out for leaving the game's folder. A download that is one zip is read
    from inside."""
    import zipfile
    if root.is_file() and root.suffix.lower() == ".zip":
        zf = zipfile.ZipFile(root)
        opened.append(zf)
        files, dirs, unsafe = [], [], 0
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if not _zip_name_ok(name.rstrip("/")):
                unsafe += 1
                continue
            if info.flag_bits & 0x1:
                raise screen.Refused("it is password-locked, as fake posts are", delete=True)
            if info.is_dir():
                dirs.append(name.rstrip("/"))
            elif not (os.path.splitext(name.lower())[1] in PACK_SKIP_EXT or RAR_PART.search(name.lower())
                      or any(part.lower() in PACK_SKIP_DIRS or part.startswith(".")
                             for part in name.split("/"))):
                files.append(_Entry(name, info.file_size, zf=zf, info=info))
        return files, dirs, unsafe
    if root.is_file():
        return ([_Entry(root.name, root.stat().st_size, path=root)] if _packs(root) else []), [], 0
    files, dirs = [], []
    for dirpath, subdirs, names in os.walk(root, followlinks=False):
        here = Path(dirpath)
        subdirs[:] = sorted(d for d in subdirs if _packs(here / d))
        dirs += [(here / d).relative_to(root).as_posix() for d in subdirs]
        files += [_Entry((here / n).relative_to(root).as_posix(), (here / n).stat().st_size, path=here / n)
                  for n in sorted(names) if _packs(here / n)]
    if len(files) == 1 and files[0].path.suffix.lower() == ".zip":
        return _entries(files[0].path, opened)  # the game came as one zip
    return files, dirs, 0


def _inner_zip(e: _Entry) -> None:
    """A zip inside the game: refused if it is password-locked or holds what a game never does."""
    import zipfile
    try:
        with e.open() as raw, zipfile.ZipFile(raw) as z:
            for info in z.infolist():
                if info.flag_bits & 0x1:
                    raise screen.Refused(f"{e.arc} inside it is password-locked, as fake posts are", delete=True)
                if os.path.splitext(info.filename.lower())[1] in screen.REFUSED_EXT:
                    raise screen.Refused(f"{e.arc} inside it holds {info.filename}, a kind of file no "
                                         "DOS game needs and fake posts use", delete=True)
    except (zipfile.BadZipFile, OSError, EOFError):
        pass  # not one Python can read: it goes in as it is


def pack_into(job: Path, dest: Path, stem: str, scanner: "screen.Scanner | None" = None) -> dict:
    """File a folder game (a DOS game's tree) from a finished download as one .zip in the system
    folder `dest`, named `stem`.zip: its files and folders as the game has them, without what the
    download brought along (par2, nfo, samples), after screen.py has looked at every file. A
    download that is one zip is read from inside; a Windows installer is unpacked first. Never
    overwrites. Returns its name, how many files it holds, whether it holds a disc image, what was
    left out, and how many files the scanner read. Raises screen.Refused when it is not filed."""
    import zipfile
    name = safe_stem(stem, NAME_BYTES - 4) + ".zip"
    if not _name_ok(name):
        raise ValueError("That game's name cannot go in the library.")
    opened: list = []
    unpacked: Path | None = None
    try:
        files, dirs, unsafe = _entries(pack_root(job), opened)
        if not files:
            raise ValueError("No game files came in that download.")
        fates = {}
        for e in files:
            with e.open() as f:
                fates[e.arc] = screen.judge(e.arc, f, e.size)
        if not any(v == ("keep", "dos") for v in fates.values()):
            # No DOS program: perhaps a Windows installer (GOG's) with the game inside.
            for e in files:
                if e.path is not None and fates[e.arc] == ("drop", "windows") and e.size > 256 * 1024 \
                        and screen.installer(e.path):
                    unpacked = screen.scratch(job if job.is_dir() else job.parent)
                    screen.unpack_installer(e.path, unpacked)
                    files, dirs, unsafe = _entries(pack_root(unpacked), opened)
                    fates = {}
                    for x in files:
                        with x.open() as f:
                            fates[x.arc] = screen.judge(x.arc, f, x.size)
                    break
        for arc, (fate, why) in fates.items():
            if fate == "refuse":
                raise screen.Refused(why, delete=True)
        left = [e for e in files if fates[e.arc][0] == "drop"]
        keep = [e for e in files if fates[e.arc][0] == "keep"]
        if not any(fates[e.arc] == ("keep", "dos") for e in keep):
            others = sorted({fates[e.arc][1] for e in left})
            raise screen.Refused("it holds no DOS program" + (
                f", only {' and '.join(o.capitalize() if o != 'mac' else 'macOS' for o in others)} ones: "
                "not a DOS game, or not what it says" if others else ""), delete=bool(others))
        for e in keep:
            if os.path.splitext(e.arc.lower())[1] == ".zip":
                _inner_zip(e)
        scanned = 0
        if scanner is not None:
            for e in keep + left:
                if e.size <= screen.SCAN_MAX:
                    with e.open() as f:
                        found = scanner.scan(f)
                    scanned += 1
                    if found:
                        raise screen.Refused(f"the virus scanner found {found} in {e.arc}", delete=True)
        exts = {os.path.splitext(e.arc.lower())[1] for e in keep}
        about = {"name": name, "files": len(keep), "image": bool(exts & DISC_EXT), "programs": True,
                 "left_out": [(e.arc, fates[e.arc][1]) for e in left], "unsafe": unsafe,
                 "scanned": scanned, "installer": unpacked is not None,
                 "archives": sum(1 for x in exts if x in screen.NESTED_EXT)}
        dest.mkdir(parents=True, exist_ok=True)
        _sweep(dest)
        target = dest / name
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"{name} is already in the library")
        tmp = _part_for(target)
        try:
            gone = {e.arc for e in left}
            with zipfile.ZipFile(tmp, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                for d in dirs:
                    z.writestr(zipfile.ZipInfo(d.rstrip("/") + "/"), b"")
                for e in keep:
                    if e.arc in gone:
                        continue
                    if e.path is not None:
                        z.write(e.path, e.arc)
                    else:
                        info = zipfile.ZipInfo(e.arc, e.info.date_time)
                        info.compress_type = zipfile.ZIP_DEFLATED
                        with e.open() as src, z.open(info, "w", force_zip64=e.size > 2**31) as out:
                            shutil.copyfileobj(src, out, 1 << 20)
            _put_new(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
        return about
    finally:
        for zf in opened:
            zf.close()
        if unpacked is not None:
            shutil.rmtree(unpacked, ignore_errors=True)


def remove_job(folder: Path, downloads: Path) -> None:
    """Delete a finished download once its game is filed: only something
    directly inside the downloads folder, never the folder itself."""
    try:
        top = Path(downloads).resolve()
        if folder.is_symlink():
            return
        real = folder.resolve()
    except OSError:
        return
    if real.parent != top:
        return
    if real.is_dir():
        shutil.rmtree(real, ignore_errors=True)
    else:
        real.unlink(missing_ok=True)


def overlaps(a: Path, b: Path) -> bool:
    """True when one folder is the other or holds it."""
    try:
        a, b = Path(a).resolve(), Path(b).resolve()
    except OSError:
        return True
    return a == b or a in b.parents or b in a.parents
