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
import os
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

from . import library, match, systems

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
    return url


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
        for s in (q.get("queue") or {}).get("slots") or []:
            if s.get("nzo_id") in wanted:
                out[s["nzo_id"]] = {"where": "queue", "status": s.get("status", ""),
                                    "percentage": _num(s.get("percentage")),
                                    "timeleft": s.get("timeleft", "")}
        h = self._call(mode="history", nzo_ids=",".join(ids), category=self.category, limit=200)
        for s in (h.get("history") or {}).get("slots") or []:
            if s.get("nzo_id") in wanted and s["nzo_id"] not in out:
                out[s["nzo_id"]] = {"where": "history", "status": s.get("status", ""),
                                    "storage": s.get("storage") or "",
                                    "fail": s.get("fail_message") or ""}
        return out

    def delete(self, nzo_id: str) -> None:
        for mode in ("queue", "history"):
            try:
                self._call(mode=mode, name="delete", value=nzo_id, del_files=1)
            except DownloadError:
                pass


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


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
    """Usenet results for `title` on system `sid`, best first, each with
    `score` and plain-language `warnings`. Drops what is clearly not a game."""
    want = [t for t in match.tokens(title) if t not in match.STOP] or match.tokens(title)
    if not want:
        return []
    nums = match.numbers(want)
    sysdef = systems.get(sid)
    limit = CARTRIDGE_LIMIT if sysdef and sysdef.header else None
    hints = system_words(sid)
    out = []
    for r in results:
        if r.get("protocol") != "usenet" or not r.get("downloadUrl") or not r.get("title"):
            continue
        cats = {_category(c.get("id", 0)) for c in r.get("categories") or [] if isinstance(c, dict)}
        if cats and cats <= NOT_GAMES:
            continue
        toks = match.tokens(r["title"])
        found = sum(1 for t in want if t in toks) / len(want)
        if found < 0.6:
            continue
        joined = " ".join(toks)
        flat = "".join(toks)
        on_system = any((" " in w and f" {w} " in f" {joined} ") or w in toks or
                        (len(w) > 6 and w in flat) for w in hints)
        warnings = []
        score = found * 0.6
        if nums - set(toks):
            warnings.append("Different numbers in the name: maybe another game in the series")
            score -= 0.3
        if on_system:
            score += 0.25
        else:
            warnings.append(f"Not labelled {sysdef.name if sysdef else sid}")
        size = int(r.get("size") or 0)
        if limit and size > limit:
            warnings.append(f"Large for one {sysdef.name} game: probably a collection")
            score -= 0.25
        elif size:
            score += 0.1
        if cats and not cats & {1000, 4000, 8000}:
            warnings.append("Filed in a category that is not games")
            score -= 0.1
        out.append({
            "title": str(r["title"])[:300], "indexer": str(r.get("indexer") or "")[:80],
            "size": size, "age": int(r.get("age") or 0), "grabs": r.get("grabs"),
            "category": ", ".join(CATEGORY_NAMES.get(c, str(c)) for c in sorted(cats)) or "",
            "score": round(score, 3), "warnings": warnings,
            "_url": r["downloadUrl"],
        })
    out.sort(key=lambda x: (-x["score"], x["size"] or 1 << 62))
    return out[:40]


# -- filing a download -------------------------------------------------------------------------

def local_folder(storage: str, downloads: Path, sab_downloads: str = "") -> Path | None:
    """Where SABnzbd's finished folder is, seen from here; None when it is
    not inside the downloads folder (or is the downloads folder itself)."""
    if not storage:
        return None
    root = Path(downloads)
    remote = (sab_downloads or "").rstrip("/")
    if remote and (storage == remote or storage.startswith(remote + "/")):
        p = root / storage[len(remote):].lstrip("/")
    else:
        p = Path(storage)
    try:
        real, top = p.resolve(), root.resolve()
        real.relative_to(top)
    except (OSError, ValueError):
        return None
    if real == top or not real.exists():
        return None
    return real


def game_files(job: Path) -> list[str]:
    """The game files in a finished download, relative to it: discs and
    tracks ride with their playlist or cue sheet and are not listed."""
    found: list[str] = []
    base = len(job.parts)
    if job.is_file():
        return [job.name] if _takes(job) else []
    for dirpath, dirs, files in os.walk(job, followlinks=False):
        here = Path(dirpath)
        depth = len(here.parts) - base
        dirs[:] = [] if depth >= WALK_DEPTH else sorted(
            d for d in dirs if not d.startswith(".") and d.lower() not in library.MEDIA_DIRS
            and not (here / d).is_symlink())
        for f in sorted(files):
            p = here / f
            if _takes(p):
                found.append(p.relative_to(job).as_posix())
    riders = set()
    for rel in found:
        if os.path.splitext(rel)[1].lower() in library.INDEX_EXT:
            riders.update(library.referenced(job, rel))
    return [r for r in found if r not in riders]


def _takes(p: Path) -> bool:
    name = p.name
    low = name.lower()
    if p.is_symlink() or not p.is_file() or not library.is_rom_name(name):
        return False
    if os.path.splitext(low)[1] in BAD_EXT or RAR_PART.search(low):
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


def title_stem(title: str, rel: str) -> str:
    """A file name for a game no DAT knows: the title asked for, plus the
    region and version tags the download's own name carried ("(USA)")."""
    stem = os.path.splitext(PurePosixPath(rel).name)[0]
    tags = [t for t in TAGS.findall(stem) if t not in title][:4]
    return " ".join([title, *tags])


def safe_stem(name: str) -> str:
    return UNSAFE_NAME.sub("-", name).strip(" .")[:180]


def file_into(job: Path, rel: str, dest: Path, stem: str | None = None) -> str:
    """Copy one game (and its discs or tracks) from a download into the
    system folder `dest`. Returns its path relative to `dest`. Never
    overwrites: an existing file of the same name is an error."""
    src = job / rel if job.is_dir() else job
    parts = library.referenced(job, rel) if job.is_dir() else []
    name = Path(rel).name
    if stem and not parts:
        name = safe_stem(stem) + Path(rel).suffix.lower()
    if not name or name.startswith("."):
        raise ValueError("That file name cannot go in the library.")
    plan = [(src, name)]
    base = PurePosixPath(rel).parent
    for p in parts:
        # Discs keep their place next to the playlist that names them.
        try:
            inner = library._inside(str(PurePosixPath(p).relative_to(base)))
        except ValueError:
            inner = None
        if not inner:
            raise ValueError("A disc of that game sits outside its folder.")
        plan.append((job / p, inner))
    dest.mkdir(parents=True, exist_ok=True)
    for _s, n in plan:
        if (dest / n).exists():
            raise FileExistsError(f"{n} is already in the library")
    done: list[Path] = []
    try:
        for s, n in plan:
            target = dest / n
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f".liner-notes-{target.name}.part")
            shutil.copyfile(s, tmp)
            os.replace(tmp, target)
            done.append(target)
    except BaseException:
        for t in done:
            t.unlink(missing_ok=True)
        for _s, n in plan:
            (dest / n).with_name(f".liner-notes-{Path(n).name}.part").unlink(missing_ok=True)
        raise
    return name


def remove_job(folder: Path, downloads: Path) -> None:
    """Delete a finished download's folder once its game is filed: only a
    folder strictly inside the downloads folder."""
    try:
        real, top = folder.resolve(), Path(downloads).resolve()
        real.relative_to(top)
    except (OSError, ValueError):
        return
    if real == top or real.is_symlink():
        return
    if real.is_dir():
        shutil.rmtree(real, ignore_errors=True)
    else:
        real.unlink(missing_ok=True)
