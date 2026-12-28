"""Building a pressing from the sources themselves (docs/design/shared-data.md, section 5).

``build`` reads every source for the systems asked for with the app's own readers, into a store of
its own (never an install's), then writes that store out as a pressing (``pressing.export``), so a
pressing's rows are exactly what an install would have read. Given the previous pressing, it merges
that first and reads only what moved since:

- Wikidata's catalogue: the system's queries, every build (``history.refresh_catalog``).
- Credits: ``wbgetentities props=info`` 50 items a call for when each item was last edited
  (``wikidata.edited``), then the full read only for items edited since they were read, new ones and
  ones read by an older reading; labels the store has read lately are not asked for again
  (``history.refresh_facts``).
- Articles: the 50-titles revision check, then only moved revisions and new titles
  (``history.refresh_articles``).
- GitHub: libretro-database's listings, then only the DATs whose blob sha moved (``dumps.read``),
  its rdb files and Retool's lists (``names.refresh``) only for a system where one of its rdb files,
  DATs or clone lists moved since the previous pressing (``unmoved``: the rdb and clone-list
  folders are listed once a build, their blobs kept in the index), MAME's latest release, read only
  when it is a new one (``needs.read_mame``), and each libretro-thumbnails repository's three trees,
  a link known from its blob's sha, a tree too large for the API through a shallow git clone of the
  trees alone (``read_pictures``). Never redump.info.
- The machines, their engineers' and the years' articles, the studios the credits name, Wikipedia's
  input-device categories and the hidden-gem search, when last read a month ago or more.

Wikimedia is asked through ``wiki/client.Polite`` with a gate of its own: one request at a time,
the 0.5 s floor, the pause after a slow request, ``maxlag``, Retry-After, a stop on 403, and the
build's own daily ceiling. Its User-Agent names the pressings build, this repository and the
contact of whoever runs it. GitHub is asked through a ``boxart.Gate``, with ``GITHUB_TOKEN`` on
api.github.com when it is set (Actions).

Picture Disc's frames come from its latest frames release (``read_frames``, section 9): every
asset checked against its ``SHA256SUMS``, its ``takedowns.tsv`` honoured, and for each title the
takes of its best-region dump that has any, packed as ``<system>.frames.tar`` with ``frames`` rows
in the system's data file. A release that can't be read leaves the previous pressing's frames.

The rows ``withdrawn.tsv`` lists are left out, and the release gets ``CREDITS.md`` and
``LICENCE.md`` (section 7). Nothing is published: that is the owner's, and later the workflow's.
"""

from __future__ import annotations

import datetime
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import adult, art, bands, boxart, dumps, frames, gems, history, machines, names, needs, pressing, studios
from . import systems, years
from .store import Store
from .wiki import client as wclient
from .wiki import wikidata, wikipedia

NAME = "LinerNotes-pressings"  # the build's name in its User-Agent
HOME = "https://github.com/Deep-Cuts/liner-notes"
CEILING = 40_000  # Wikimedia requests a day the build may send (an install's is wclient.DAILY_CEILING)
MONTH = 20 * 86400  # a reading older than this when a build starts is read again
FETCH_MAX = 64 * 1024 * 1024  # MAME's zipped list, the largest file read, is about 20 MB
FETCH_TIMEOUT = 300
TREE = "https://api.github.com/repos/libretro-thumbnails/{repo}/git/trees/master:{folder}"
# A folder the trees API cuts short (it stops at 100,000 entries; the C64's Named_Snaps has 119,217)
# is listed through git instead: one shallow clone of the repository's trees, without its pictures.
GIT = "https://github.com/libretro-thumbnails/{repo}.git"
GIT_TIMEOUT = 900
COMMIT = "https://api.github.com/repos/{repo}/commits/{ref}"
DATABASE = ("libretro/libretro-database", "master")
RETOOL = ("unexpectedpanda/retool-clonelists-metadata", "main")
RETOOL_LICENCE = "https://raw.githubusercontent.com/unexpectedpanda/retool-clonelists-metadata/main/LICENSE"
# The folders listed once a build for their files' blob shas: libretro-database's rdb files and
# Retool's clone lists. A system whose rdb, DATs and clone lists all kept their blobs since the
# previous pressing is not read again (``unmoved``).
RDB_LISTING = "https://api.github.com/repos/libretro/libretro-database/contents/rdb"
RETOOL_LISTING = "https://api.github.com/repos/unexpectedpanda/retool-clonelists-metadata/contents/clonelists"
LINK = "120000"  # a git tree entry's mode for a symlink
WITHDRAWN_KINDS = ("article", "item", "dump", "picture", "frame")
# Picture Disc's frames releases (its docs/design.md, section 10): the latest release's tag, then
# its assets from that tag, so a release cut mid-build can't mix two.
FRAMES_REPO = "Deep-Cuts/picture-disc-frames"
FRAMES_LATEST = f"https://api.github.com/repos/{FRAMES_REPO}/releases/latest"
FRAMES_DOWNLOAD = f"https://github.com/{FRAMES_REPO}/releases/download/{{tag}}/"
FRAMES_HOME = f"https://github.com/{FRAMES_REPO}"
FRAMES_INDEX = "# Picture Disc index, format "
FRAMES_OWN = "NOT-FOR-UPLOAD"  # picture-disc publish --own: a folder for one's own install, never shared
# A frame withdrawal's key: a dump's sha1, sha1/take, or (Picture Disc's DOS games, named by a
# program, not a dump) program:<crc32>:<size>, which only Picture Disc's publish can match.
_FRAME_KEY = re.compile(r"[0-9a-f]{40}(/[0-9a-f]{16})?|program:[0-9a-f]{8}:[1-9][0-9]*")
_SUBJECT = re.compile(r"sha1:([0-9a-f]{40})|take:([0-9a-f]{40}):([0-9a-f]{16})")
_RELEASE_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
PICTURE_DISC_IDS = frames.PICTURE_DISC_IDS  # a system Picture Disc names otherwise: Liner Notes' id -> its


# -- clients ---------------------------------------------------------------------------------------

def client(contact: str, interval: float = wclient.MIN_INTERVAL_FLOOR, ceiling: int | None = None) -> wclient.Polite:
    """The build's Wikimedia client: a gate of its own with the build's ceiling (or `ceiling`: what
    is left of a workflow run's budget for this leg), and a User-Agent naming the pressings build,
    this repository and `contact`."""
    gate = wclient.Gate()
    gate.ceiling = CEILING if ceiling is None else max(0, int(ceiling))
    return wclient.Polite(contact, min_interval=interval, gate=gate, name=NAME, home=HOME)


class GitHub:
    """GitHub, as a fetch for ``boxart.Gate.get``: the app's User-Agent, ``token`` on
    api.github.com only, and a count of the requests and bytes."""

    def __init__(self, token: str | None = None, opener=None):
        self.token = token
        self._open = opener or urllib.request.urlopen
        self.requests = 0
        self.bytes = 0

    def _request(self, url: str) -> urllib.request.Request:
        headers = {"User-Agent": boxart.AGENT}
        if urllib.parse.urlsplit(url).hostname == "api.github.com":
            headers["Accept"] = "application/vnd.github+json"
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
        self.requests += 1
        return urllib.request.Request(url, headers=headers)

    def save(self, url: str, path: Path, cap: int) -> str:
        """A large file (Picture Disc's frames tar) streamed to `path` under `cap` (names.stream),
        never held whole; its sha256."""
        with self._open(self._request(url), timeout=FETCH_TIMEOUT) as r:
            digest = names.stream(r, path, cap)
        self.bytes += Path(path).stat().st_size
        return digest

    def __call__(self, url: str, timeout: float | None = None) -> bytes:
        with self._open(self._request(url), timeout=timeout or FETCH_TIMEOUT) as r:
            data = r.read(FETCH_MAX + 1)
            length = r.headers.get("Content-Length")
        if len(data) > FETCH_MAX:
            raise ValueError(f"{url}: larger than {FETCH_MAX} bytes")
        if length and length.isdigit() and len(data) < int(length):
            raise boxart.Incomplete(f"got {len(data)} of {length} bytes")
        self.bytes += len(data)
        return data


# -- withdrawn rows --------------------------------------------------------------------------------

def read_withdrawn(path: Path | None, why: bool = False) -> list[dict]:
    """``withdrawn.tsv``: one withdrawal a line, ``kind, system, key, day, ref`` separated by tabs,
    an empty system for every system, and in masters' log a sixth field, ``why`` (`why` asks for
    it); blank lines and ``#`` comments skipped. A line that doesn't parse stops the build: a
    takedown must never be missed quietly. The why stays out of a pressing's index (write_index)."""
    if path is None:
        return []
    out = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) not in ((6,) if why else (5, 6)):
            raise ValueError(f"{path}:{n}: a withdrawal is kind, system, key, day, ref"
                             f"{' and why' if why else ' (and why)'}, separated by tabs")
        kind, system, key, day, ref = (p.strip() for p in parts[:5])
        if kind not in WITHDRAWN_KINDS or not key or (system and not systems.get(system)) \
                or not pressing._DAY.fullmatch(day) or (kind == "frame" and not _FRAME_KEY.fullmatch(key.lower())):
            raise ValueError(f"{path}:{n}: not a withdrawal this build knows: {line!r}")
        out.append({"kind": kind, "system": system, "key": key, "day": day, "ref": ref,
                    "why": parts[5].strip() if len(parts) == 6 else ""})
    return out


def withdraw(store, withdrawn: list[dict]) -> int:
    """Delete the withdrawn rows from the build's store, so the pressing written from it leaves them
    out. A picture's key is its repository and file name, ``repo/name``. Frames are left out as
    they are chosen (``read_frames``, ``_frames_withdrawn``). How many rows went."""
    gone = 0
    for w in withdrawn:
        only, key = w["system"], w["key"]
        if w["kind"] == "article":
            gone += store.run("DELETE FROM articles WHERE title = ?", (key,))
            gone += store.run("DELETE FROM gems WHERE title = ?", (key,))
        elif w["kind"] == "item":
            sql = "DELETE FROM catalog WHERE qid = ?" + (" AND system = ?" if only else "")
            gone += store.run(sql, (key, only) if only else (key,))
            gone += store.run("DELETE FROM items WHERE qid = ?", (key,))
        elif w["kind"] == "dump":
            sql = "DELETE FROM dumps WHERE sha1 = ?" + (" AND system = ?" if only else "")
            gone += store.run(sql, (key.lower(), only) if only else (key.lower(),))
        elif w["kind"] == "picture" and "/" in key:
            repo, name = key.split("/", 1)
            gone += store.run("DELETE FROM art_names WHERE repo = ? AND (name = ? OR target = ?)", (repo, name, name))
    return gone


# -- what is read ----------------------------------------------------------------------------------

def _in(store, sql: str, keys: list[str]) -> list[dict]:
    return pressing._in(store, sql, keys)


def credits(store, client_, sid: str, start: float, leave_out: set[str], progress=None) -> dict:
    """Credits for every game of the system's catalogue: when each held item was last edited, 50
    a call, then the full read of the new ones, the edited ones and those read by an older
    reading."""
    qids = [r["qid"] for r in store.all("SELECT qid FROM catalog WHERE system = ? ORDER BY links DESC, qid",
                                        (sid,)) if r["qid"] not in leave_out]
    held = {r["qid"]: r for r in _in(store, "SELECT qid, label, facts, fetched_at FROM items WHERE qid IN ({})", qids)}
    fresh = {q for q in qids if q in held and held[q]["fetched_at"] >= start}  # another system's, this build
    current = [q for q in qids if q in held and q not in fresh and held[q]["label"] is not None
               and pressing._loads(held[q]["facts"], {}).get("identifiers_read", 1) >= wikidata.IDENTIFIERS_READ]
    if progress and current:
        progress(f"{systems.display(sid)}: when {len(current):,} games' credits were last edited")
    edited = wikidata.edited(client_, current) if current else {}
    todo = [q for q in qids if q not in fresh and (q not in held or q not in edited
                                                   or edited[q] > held[q]["fetched_at"])]
    say = (lambda m: progress(f"{systems.display(sid)}: {m}")) if progress else None
    read = history.refresh_facts(store, client_, todo, progress=say) if todo else 0
    return {"checked": len(current), "read": read}


def articles(store, client_, sid: str, start: float, leave_out: set[str], progress=None) -> dict:
    """The system's games' articles: the revision check for those held, then the new and moved."""
    titles = sorted({r["enwiki"] for r in store.all("SELECT enwiki FROM catalog WHERE system = ? AND enwiki IS NOT NULL",
                                                    (sid,))}
                    | {r["enwiki"] for r in store.all("SELECT i.enwiki FROM items i JOIN catalog c ON c.qid = i.qid "
                                                      "WHERE c.system = ? AND i.enwiki IS NOT NULL", (sid,))})
    titles = [t for t in titles if t not in leave_out]
    say = (lambda m: progress(f"{systems.display(sid)}: {m}")) if progress else None
    return history.refresh_articles(store, client_, titles, progress=say, since=start)


def git_trees(repo: str, folders, url: str = GIT) -> dict[str, list[dict]]:
    """The entries of a libretro-thumbnails repository's folders as the trees API gives them
    ({path, mode, type, sha}), read through git: a shallow clone of the trees only (``--filter=
    blob:none``), so not one picture comes. For a folder the API cuts short. A folder the
    repository lacks is left out."""
    if not shutil.which("git"):
        raise ValueError(f"GitHub cut {repo}'s trees short, and git, which reads them whole, isn't here")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    with tempfile.TemporaryDirectory(prefix="press-trees-") as tmp:
        def git(*args: str) -> bytes:
            return subprocess.run(["git", "-C", tmp, *args], check=True, capture_output=True, env=env,
                                  timeout=GIT_TIMEOUT).stdout
        git("init", "-q", "--bare")
        git("fetch", "-q", "--depth", "1", "--filter=blob:none", url.format(repo=repo), "master")
        out = {}
        for folder in folders:
            try:
                listing = git("ls-tree", "-z", f"FETCH_HEAD:{folder}")
            except subprocess.CalledProcessError:
                continue  # no such folder
            entries = []
            for line in listing.decode("utf-8", "replace").split("\0"):
                head, _, path = line.partition("\t")
                if not path:
                    continue
                mode, kind, sha = head.split(" ")
                entries.append({"path": path, "mode": mode, "type": kind, "sha": sha})
            out[folder] = entries
    return out


def read_pictures(store, sid: str, fetch, gate: boxart.Gate, now: float | None = None,
                  trees=git_trees) -> dict:
    """The picture-name index for the system's libretro-thumbnails repositories: each one's
    Named_Boxarts, Named_Titles and Named_Snaps trees (one request each), every link resolved to
    the file it leads to in the same folder. A git link's blob is the path it holds, so a link to a
    name in its folder is known from its sha; only one that holds anything else is asked for
    (raw.githubusercontent.com). A link that leads out of its folder or to nothing is left out.
    A tree the API cuts short is read whole through git (``trees``, ``git_trees``), once a
    repository. {repo: {names, links_asked}} of those read."""
    now = time.time() if now is None else now
    out = {}
    for repo in boxart.REPOS.get(sid, ()):
        rows, links_asked, whole = [], 0, None
        for kind, folder in art.KINDS.items():
            try:
                doc = json.loads(gate.get(fetch, TREE.format(repo=repo, folder=folder)))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    continue  # a repository with no such folder yet
                raise
            if doc.get("truncated"):
                whole = trees(repo, list(art.KINDS.values())) if whole is None else whole
                if folder not in whole:
                    raise ValueError(f"GitHub cut {repo}'s {folder} tree short, and git didn't find it")
                doc = {"tree": whole[folder]}
            files, links = set(), {}
            for t in doc.get("tree") or []:
                path = str(t.get("path", ""))
                if t.get("type") != "blob" or not path.endswith(".png") or "/" in path:
                    continue
                if t.get("mode") == LINK:
                    links[path] = str(t.get("sha", ""))
                else:
                    files.add(path)
            # A link's blob is the path it holds, so one that holds a name in its own folder is known
            # by its sha without a request.
            by_sha = {dumps.blob_sha(n.encode("utf-8")): n for n in files | set(links)}
            to: dict[str, str] = {}
            for name, sha in links.items():
                if sha in by_sha:
                    to[name] = by_sha[sha]
                    continue
                raw = gate.get(fetch, boxart.RAW.format(repo=repo, path=urllib.parse.quote(f"{folder}/{name}")))
                links_asked += 1
                target = raw.decode("utf-8", "replace").strip() if len(raw) <= 512 and not boxart.is_png(raw) else ""
                to[name] = target
            rows += [(repo, kind, name, "") for name in sorted(files)]
            for name in sorted(links):
                target, hops = to[name], 0
                while target in links and hops < 3:  # a link to a link: to the file at its end
                    target, hops = to[target], hops + 1
                if target in files:
                    rows.append((repo, kind, name, target))
        with store._write_lock, store.connect() as db:
            db.execute("DELETE FROM art_names WHERE repo = ?", (repo,))
            db.executemany("INSERT INTO art_names(repo, kind, name, target) VALUES(?,?,?,?)", rows)
            db.execute("INSERT OR REPLACE INTO art_names_state(repo, read_at, count) VALUES(?,?,?)",
                       (repo, now, len(rows)))
        out[repo] = {"names": len(rows), "links_asked": links_asked}
    return out


def _stale(at, start: float) -> bool:
    return not isinstance(at, (int, float)) or at < start - MONTH


def _state_at(store, key: str):
    st = store.setting(key)
    return st.get("at") if isinstance(st, dict) else None


def shared(store, client_, fetch, system_ids: list[str], start: float, leave_out: set[str], progress=None) -> dict:
    """What every system's file points into: the machines and their engineers, the years, the
    studios the credits name, the input-device categories, the hidden gems."""
    report: dict = {"machines": 0, "studios": 0, "errors": []}
    for sid in system_ids:
        sysdef = systems.get(sid)
        if not sysdef.platforms or sysdef.kind == "arcade":
            continue
        row = store.one("SELECT fetched_at, json_extract(facts, '$.reader') AS reader FROM machines WHERE system = ?",
                        (sid,))
        if row and row["reader"] == machines.READER and not _stale(row["fetched_at"], start):
            continue
        if progress:
            progress(f"Reading the {sysdef.name}")
        try:
            machines._read_one(store, client_, sid)
            report["machines"] += 1
        except (wclient.Unavailable, wclient.Stopped):
            raise
        except Exception as e:
            report["errors"].append(f"machine {sid}: {e}")
    last = datetime.date.today().year
    held_years = {r["year"] for r in _in(store, "SELECT DISTINCT year FROM catalog WHERE year IS NOT NULL AND system IN ({})",
                                         system_ids)}
    titles = [e["title"] for e in machines.ENGINEERS if any(m[0] in system_ids for m in e["machines"])]
    titles += [years.title(y) for y in sorted(held_years) if years.FIRST <= y <= last]
    titles = [t for t in titles if t not in leave_out]
    if titles:
        say = (lambda m: progress(f"Engineers and years: {m}")) if progress else None
        report["articles"] = history.refresh_articles(store, client_, titles, progress=say, since=start)
    # The studios two games or more of these systems were developed by, read a long while ago or never.
    made: dict[str, int] = {}
    for r in _in(store, "SELECT DISTINCT i.qid, i.facts FROM items i JOIN catalog c ON c.qid = i.qid "
                        "WHERE c.system IN ({})", system_ids):
        for d in set(bands._ids(bands._facts(r["facts"]), "P178")):
            made[d] = made.get(d, 0) + 1
    read = {r["qid"]: r["fetched_at"] for r in store.all(
        "SELECT qid, fetched_at FROM studios WHERE json_extract(facts, '$.reader') = ?", (studios.READER,))}
    todo = sorted((q for q, n in made.items() if n >= studios.MIN_READ and start - read.get(q, 0) > studios.REFRESH),
                  key=lambda q: (-made[q], q))
    if todo:
        if progress:
            progress(f"Reading about {len(todo):,} studios")
        report["studios"] = studios.read(store, client_, todo=todo)["studios"]
    if _stale(_state_at(store, needs.WIKI_STATE), start):
        if progress:
            progress("Reading Wikipedia's input-device categories")
        got = needs.refresh(store, client_, fetch, ["wikipedia"])
        report["errors"] += got.get("errors", [])
    if _stale(_state_at(store, gems.STATE), start):
        if progress:
            progress("Searching Wikipedia for hidden gems")
        try:
            report["gems"] = gems.refresh(store, client_, force=True)
        except (wclient.Unavailable, wclient.Stopped):
            raise
        except Exception as e:
            report["errors"].append(f"gems: {e}")
    return report


# -- names and dump lists that didn't move ----------------------------------------------------------

def blobs(gate: boxart.Gate, fetch, url: str) -> dict[str, str] | None:
    """{file name: blob sha} of a folder the contents API lists (RDB_LISTING, RETOOL_LISTING), or
    None when it can't be read. One request."""
    try:
        data = json.loads(gate.get(fetch, url))
    except boxart.NotNow:
        raise
    except Exception:
        return None
    if not isinstance(data, list):
        return None
    return {e["name"]: e["sha"] for e in data if isinstance(e, dict) and e.get("type") == "file"
            and isinstance(e.get("name"), str) and isinstance(e.get("sha"), str)}


def inputs(store, sid: str, rdbs: dict | None, lists: dict | None, fetch, gate: boxart.Gate,
           start: float) -> dict[str, str] | None:
    """The blob shas of what the system's names pass reads beside its DATs (whose shas dump_state
    keeps): ``{"rdb/<name>.rdb": sha}`` for each of its rdb files and, where its dump lists are read,
    ``{"retool/<file>": sha}`` for each clone list ('' for a file not there). None when a listing
    couldn't be read."""
    if rdbs is None:
        return None
    out = {f"rdb/{n}.rdb": rdbs.get(f"{n}.rdb", "") for n in names.databases(sid)}
    if dumps.listed(sid):
        if lists is None:
            return None
        try:
            listed = dumps.listing(store, fetch, gate, since=start)
        except boxart.NotNow:
            raise
        except Exception:
            return None
        out.update({f"retool/{f}": lists.get(f, "") for f in dumps.clone_files(sid, listed)})
    return out


def unmoved(store, sid: str, now: dict | None, before: dict, fetch, gate: boxart.Gate, start: float) -> bool:
    """Whether the system's names and dump lists, as merged from the previous pressing (`before`,
    its index's libretro-database source), are what a names pass would read now: its rdb files and
    clone lists have the blobs that pressing read (``inputs``), its DATs the blobs ``dump_state``
    keeps, and both were read by this version's readings and joins (a merge from an older reading
    leaves their read time 0)."""
    if now is None or (before.get("blobs") or {}).get(sid) != now or before.get("dumps_linking") != dumps.LINKING:
        return False
    state = store.one("SELECT fetched_at FROM known_state WHERE system = ?", (sid,))
    if not state or not state["fetched_at"]:
        return False
    if dumps.listed(sid):
        held = store.one("SELECT fetched_at, files FROM dump_state WHERE system = ?", (sid,))
        if not held or not held["fetched_at"]:
            return False
        listed = dumps.listing(store, fetch, gate, since=start)  # kept from ``inputs``: no request
        try:
            files = json.loads(held["files"] or "{}")
        except ValueError:
            return False
        if files != {p: listed[p] for p in dumps.files(sid, listed)}:
            return False
    return True


def _read_since(store, sid: str, start: float) -> bool:
    """Whether the names pass read the system's names, and its dump lists where it has them, in
    this build."""
    state = store.one("SELECT fetched_at FROM known_state WHERE system = ?", (sid,))
    if not state or (state["fetched_at"] or 0) < start:
        return False
    if dumps.listed(sid):
        held = store.one("SELECT fetched_at FROM dump_state WHERE system = ?", (sid,))
        return bool(held) and (held["fetched_at"] or 0) >= start
    return True


def keep_unmoved(store, sid: str, start: float) -> str:
    """For a system whose sources didn't move: join its games and names to the catalogue read this
    build (names.rejoin, no download), and mark them read now, which they are: the same blobs."""
    names.rejoin(store, sid)
    store.run("UPDATE known_state SET fetched_at = ? WHERE system = ?", (start, sid))
    store.run("UPDATE dump_state SET fetched_at = ? WHERE system = ?", (start, sid))
    return "unmoved"


def _commit(gate: boxart.Gate, fetch, repo: str, ref: str) -> str | None:
    try:
        doc = json.loads(gate.get(fetch, COMMIT.format(repo=repo, ref=ref)))
    except boxart.NotNow:
        raise
    except Exception:
        return None
    sha = doc.get("sha") if isinstance(doc, dict) else None
    return sha if isinstance(sha, str) and pressing._SHA1.fullmatch(sha) else None


# -- Picture Disc's frames ----------------------------------------------------------------------------

def frames_source(value: str | None) -> str | Path | None:
    """Where the build reads frames: '' for Picture Disc's latest release on GitHub, None for 'off',
    a URL of a folder holding a release's assets, or a release folder on disk (``picture-disc
    publish``'s)."""
    v = str(value or "").strip()
    if v.lower() in ("off", "no", "none"):
        return None
    if not v or re.match(r"https?://", v, re.I):
        return v
    return Path(v).expanduser().resolve()


def _frames_gone(withdrawn: list[dict]) -> list[tuple[str, str, str]]:
    """withdrawn.tsv's frames: (system or '', sha1, take or '')."""
    out = []
    for w in withdrawn:
        if w["kind"] == "frame" and not w["key"].lower().startswith("program:"):
            sha1, _, take = w["key"].lower().partition("/")
            out.append((w["system"], sha1, take))
    return out


def _takedowns(text: str) -> tuple[set, set]:
    """A frames release's takedowns.tsv (system, subject, ref, day, note): the dumps and the takes it
    keeps out. A line that doesn't parse refuses the release: a takedown is never missed quietly."""
    dumps_, takes = set(), set()
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.startswith("#"):
            continue
        cells = raw.split("\t")
        m = _SUBJECT.fullmatch(cells[1].strip()) if len(cells) >= 2 else None
        if not m or not cells[0].strip():
            raise ValueError(f"takedowns.tsv:{n}: not a takedown line: {raw!r}")
        if m.group(1):
            dumps_.add((cells[0].strip(), m.group(1)))
        else:
            takes.add((cells[0].strip(), m.group(2), m.group(3)))
    return dumps_, takes


def _png_size(data: bytes) -> tuple[int, int] | None:
    """A PNG's width and height from its header, or None for anything that isn't one."""
    if not data.startswith(pressing.PNG_SIGNATURE) or len(data) < 24 or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def read_frames(store, src, system_ids: list[str], fetch, gate: boxart.Gate, out: Path,
                withdrawn: list[dict] | None = None) -> dict:
    """Read Picture Disc's frames release from `src` (``frames_source``) and lay out in `out`, as
    frames.py reads a folder, the takes the pressing carries for `system_ids`:

    - every asset read is checked against the release's SHA256SUMS, and one that differs refuses
      the release (ValueError);
    - takes the release's takedowns.tsv or withdrawn.tsv names are left out, and so are takes whose
      picture isn't in the system's tar at the size its line gives;
    - a dump the build's lists know (its sha1 in ``dumps``) goes by its title's clone group: each
      title keeps the takes of its best dump that has any (dumps._best: sold first, then World,
      USA, Europe, the fewest tags), rank 1 first; a dump no list here knows keeps its own;
    - each line keeps Picture Disc's columns as they are, with the title's group and the release's
      tag beside them, and Liner Notes' id for its system (PICTURE_DISC_IDS: Picture Disc's `zx` is
      `zxspectrum` here, in the lines and the pictures' paths alike).

    Returns {tag, takes, titles, systems: {id: takes}, left: {why: n}}, or {} when nothing is
    published (a 404). A folder built with --own is refused: it holds unreviewed takes."""
    if isinstance(src, Path):
        if (src / FRAMES_OWN).exists():
            raise ValueError(f"{src} was built with --own, for one install: never for a pressing")

        def get(name):
            return (src / name).read_bytes()
        base = None
    else:
        if src:
            base = src if src.endswith("/") else src + "/"
            tag = None
        else:
            try:
                doc = json.loads(gate.get(fetch, FRAMES_LATEST))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return {}
                raise
            tag = doc.get("tag_name") if isinstance(doc, dict) else None
            if not isinstance(tag, str) or not _RELEASE_TAG.fullmatch(tag):
                raise ValueError("Picture Disc's latest release has no tag this build reads")
            base = FRAMES_DOWNLOAD.format(tag=urllib.parse.quote(tag))

        def get(name):
            return gate.get(fetch, base + name)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    sums = {}
    for raw in get("SHA256SUMS").decode("utf-8").splitlines():
        digest, _, name = raw.partition("  ")
        if re.fullmatch(r"[0-9a-f]{64}", digest) and name:
            sums[name] = digest

    def asset(name):
        data = get(name)
        if sums.get(name) != hashlib.sha256(data).hexdigest():
            raise ValueError(f"Picture Disc's {name} doesn't match its SHA256SUMS")
        return data

    def tar_of(name) -> Path:
        """A system's tar, never held whole: read where it is in a folder, else streamed beside
        `out` under pressing.FRAMES_MAX; either way hashed a block at a time against SHA256SUMS."""
        if isinstance(src, Path):
            path = src / name
            digest = pressing.sha256_of(path)
        else:
            path = out.parent / f"{out.name}.{name}"
            save = names.saver(fetch)
            digest = gate.get(lambda url: save(url, path, pressing.FRAMES_MAX), base + name)
        if sums.get(name) != digest:
            if not isinstance(src, Path):
                path.unlink(missing_ok=True)
            raise ValueError(f"Picture Disc's {name} doesn't match its SHA256SUMS")
        return path
    credits = asset("CREDITS.md").decode("utf-8", "replace")
    if base is None or tag is None:
        m = re.match(r"# Picture Disc frames, (\S+)", credits)
        tag = m.group(1) if m and _RELEASE_TAG.fullmatch(m.group(1)) else \
            (src.name if isinstance(src, Path) and _RELEASE_TAG.fullmatch(src.name) else "")
    text = gzip.decompress(asset("index.tsv.gz")).decode("utf-8")
    head = text.split("\n", 1)[0]
    if not head.startswith(FRAMES_INDEX) or not head[len(FRAMES_INDEX):].split(":")[0].strip() == "1":
        raise ValueError(f"Picture Disc's index is not format 1: {head[:80]!r}")
    gone_dumps, gone_takes = _takedowns(asset("takedowns.tsv").decode("utf-8"))
    mine = _frames_gone(withdrawn or [])
    taken = frames.parse(text)
    left: dict[str, int] = {}

    def leave(why, n=1):
        left[why] = left.get(why, 0) + n
    raw_adults: list[str] = []
    if isinstance(src, Path):
        if (src / "adult.tsv").is_file():
            raw_adults.append((src / "adult.tsv").read_text(encoding="utf-8"))
        if (src / "adult").is_dir():
            for p in sorted((src / "adult").glob("*.tsv")):
                if p.is_file() and not p.name.startswith("."):
                    raw_adults.append(p.read_text(encoding="utf-8"))
    elif "adult.tsv" in sums:
        raw_adults.append(asset("adult.tsv").decode("utf-8"))
    kept_adult: list[tuple[str, str, str]] = []
    if raw_adults:
        want = set(system_ids)
        kept_adult = [
            (s, sh, d)
            for raw_adult in raw_adults
            for s, sh, d in adult.parse_adult_tsv(raw_adult, frames._OURS)
            if s in want and not any((not s_ or s_ == s) and s_sh == sh and not tk for s_, s_sh, tk in mine)
        ]
    adult_dumps = {(s, sh.lower()) for s, sh, _ in kept_adult}
    chosen: list[dict] = []
    by_system: dict[str, int] = {}
    titles = 0
    for sid in system_ids:
        pd = PICTURE_DISC_IDS.get(sid, sid)
        held = {k: v for k, v in taken.items() if k[0] == pd}
        if not held:
            continue
        path = tar_of(f"{pd}.tar")
        try:
            titles += _frames_of(store, sid, pd, path, held, gone_dumps, gone_takes, mine, tag, leave, chosen,
                                 by_system, out, adult_dumps)
        finally:
            if not isinstance(src, Path):
                path.unlink(missing_ok=True)
    frames.press(out, set(), chosen)
    if kept_adult:
        (out / "adult.tsv").write_text(adult.format_adult_tsv(kept_adult), encoding="utf-8")
    return {"tag": tag, "takes": len(chosen), "titles": titles, "systems": by_system, "left": left}


def _frames_of(store, sid: str, pd: str, path: Path, held: dict, gone_dumps: set, gone_takes: set, mine: list,
               tag: str, leave, chosen: list[dict], by_system: dict[str, int], out: Path,
               adult_dumps: set[tuple[str, str]] | None = None) -> int:
    """One system's takes from its tar at `path` (read_frames): each checked against its line,
    each title's best dump's kept, their lines added to `chosen` and their pictures written to
    `out` as they are chosen, so no more than one title's pictures are held at a time. How many
    titles (of a clone group) kept takes."""
    titles = 0
    with tarfile.open(path, mode="r:") as tar:
        inside = {m.name: m for m in tar.getmembers() if m.isfile() and m.size <= pressing.PNG_MAX}
        known = {r["sha1"]: r for r in store.all(
            "SELECT d.sha1, d.name, d.region, d.flags, COALESCE(NULLIF(d.grp, ''), t.grp) AS grp FROM dumps d "
            "LEFT JOIN titles t ON t.id = d.title WHERE d.system = ?", (sid,))}
        groups: dict[str, list] = {}
        for (_s, sha1), takes in sorted(held.items()):
            keep = []
            for t in takes:
                if (pd, sha1) in gone_dumps or (pd, sha1, t["take"]) in gone_takes:
                    leave("takedown")
                    continue
                if any((not s_ or s_ == sid) and sh == sha1 and (not tk or tk == t["take"]) for s_, sh, tk in mine):
                    leave("withdrawn")
                    continue
                if adult_dumps and (sid, sha1.lower()) in adult_dumps:
                    leave("adult")
                    continue
                m = inside.get(frames.key(t) + ".png")
                data = tar.extractfile(m).read() if m is not None else None
                size = _png_size(data) if data else None
                if size is None or str(len(data)) != str(t["bytes"]) \
                        or (t["width"] and t["height"] and size != (t["width"], t["height"])):
                    leave("no picture")
                    continue
                keep.append((t, m))  # the member, read again if this dump is the title's best
            if not keep:
                continue
            d = known.get(sha1)
            grp = d["grp"] if d and d["grp"] and not d["grp"].startswith("apart:") else ""
            if not grp:
                groups[f"\0{sha1}"] = [((), sha1, keep)]
                continue
            best = dumps._best({"flags": d["flags"] or "", "region": d["region"] or "", "name": d["name"]})
            groups.setdefault(grp, []).append((best, sha1, keep))
        for grp, dumps_ in sorted(groups.items()):
            best = min(dumps_, key=lambda x: (x[0], x[1]))
            for other in dumps_:
                if other is not best:
                    leave("another dump of the title", len(other[2]))
            titles += not grp.startswith("\0")
            pictures = {}
            for t, m in best[2]:
                row = {**t, "system": sid, "grp": "" if grp.startswith("\0") else grp, "tag": tag}
                chosen.append(row)
                pictures[frames.key(row)] = tar.extractfile(m).read()
                by_system[sid] = by_system.get(sid, 0) + 1
            frames.press(out, set(), [], pictures)
    return titles


def _frames_withdrawn(folder: Path, withdrawn: list[dict]) -> int:
    """Take withdrawn.tsv's frames out of a frames folder carried from the previous pressing."""
    mine = _frames_gone(withdrawn)
    if not mine:
        return 0
    hit = {frames.key(t) for (sid, sha1), takes in frames.index(folder).items() for t in takes
           if any((not s_ or s_ == sid) and sh == sha1 and (not tk or tk == t["take"]) for s_, sh, tk in mine)}
    if hit:
        frames.press(folder, hit, [])
    return len(hit)


# -- the build -------------------------------------------------------------------------------------

def every_system() -> list[str]:
    """Every system with a source the pressing carries: a catalogue, an rdb, dump lists, MAME's
    list or pictures."""
    return [s.id for s in systems.SYSTEMS
            if s.platforms or names.databases(s.id) or s.id in dumps.FROM_MAME or boxart.REPOS.get(s.id)]


def _frames_at(index: dict, only) -> list[float]:
    """When the frames rows of `only`'s data files were read, as the index says."""
    return [f["read_at"][pressing.FRAMES] for f in index["files"] if f.get("system") in only
            and pressing._time((f.get("read_at") or {}).get(pressing.FRAMES)) is not pressing.BAD]


def _merge_parts(store, parts: list[Path], previous: Path | None, system_ids: list[str], shots: Path,
                 report: dict, say) -> dict:
    """The join's start: each leg's pressing in `parts` merged for its own systems (shared always,
    for the labels its credits read), and `previous` for the systems of `system_ids` no part has,
    which carry over as they were. A part that isn't a pressing is an error in the report and its
    systems carry over. Returns what the index needs of them: each system's libretro-database
    blobs, and the frames' read time and source."""
    held: list[tuple[Path, dict, list[str]]] = []
    for p in parts:
        try:
            idx = pressing.read_index(Path(p))
        except pressing.Refused as e:
            report["errors"].append(f"part {Path(p).parent.name or p}: {e}")
            continue
        own = sorted({f["system"] for f in idx["files"] if f["part"] != "shared"} & set(system_ids))
        own = [s for s in own if not any(s in o for _p, _i, o in held)]  # one part a system
        held.append((Path(p), idx, own))
    have = {s for _p, _i, own in held for s in own}
    carried = [s for s in system_ids if s not in have]
    report["carried"] = carried
    blobs: dict[str, dict] = {}
    frames_at: list[float] = []
    said = None
    if previous is not None:
        say(f"Carrying over from the pressing in {previous}: {', '.join(carried) or 'only its shared file'}")
        before = pressing.read_index(Path(previous))
        report["from"] = pressing.merge(store, Path(previous), carried, progress=say, frames_dir=shots)["tag"]
        old = ((before.get("sources") or {}).get("libretro-database") or {}).get("blobs") or {}
        blobs.update({s: old[s] for s in carried if isinstance(old.get(s), dict)})
        frames_at += _frames_at(before, set(carried))
        said = (before.get("sources") or {}).get("picture-disc")
    for p, idx, own in held:
        say(f"Joining {', '.join(own) or 'a part with no system'} from {p}")
        pressing.merge(store, p, own, progress=say, frames_dir=shots)
        src = idx.get("sources") or {}
        got = (src.get("libretro-database") or {}).get("blobs") or {}
        blobs.update({s: got[s] for s in own if isinstance(got.get(s), dict)})
        frames_at += _frames_at(idx, set(own))
        said = src.get("picture-disc") or said
    return {"blobs": blobs, "frames_read": max(frames_at, default=None), "frames_said": said}


def _wants_mame(store, system_ids: list[str]) -> bool:
    """Whether the join must read MAME's list itself: a system of the build comes from it, and the
    merged parts left no reading of it (an install's merge marks MAME read only once both its
    systems' lists came from one release, which no single leg's pressing holds)."""
    if not any(s in dumps.FROM_MAME for s in system_ids):
        return False
    return not pressing._read(store.setting(needs.MAME_STATE))


def build(out: Path, system_ids: list[str], client_, fetch=None, gate: boxart.Gate | None = None,
          previous: Path | None = None, work: Path | None = None, tag: str | None = None,
          withdrawn: list[dict] | None = None, progress=None, frames=None, shared_reads: bool = True,
          parts: list[Path] | None = None) -> dict:
    """Read the sources for `system_ids` and write a pressing to `out`, starting from `previous`
    (a pressing's folder) when given. `frames` is where Picture Disc's frames release is read
    (``frames_source``; None reads none, and the previous pressing's frames go on as they were).
    `work` keeps the build's own store and Retool's lists (a temporary folder, removed after, when
    not given). A system whose reading fails keeps what the previous pressing had of it, with its
    older read time, and the failure is in the report; a closed Wikimedia gate (Unavailable) stops
    the build. Returns a report: the index, the time, the requests and the errors.

    The monthly workflow splits a build in two (section 5, "Phase 4 as built"): one leg a system,
    each with `shared_reads` off, so the readings every system shares (machines, years, studios,
    Wikipedia's categories, the gems) and the commits CREDITS.md names are left to the join; then
    the join, given the legs' pressings as `parts`, reads nothing per system: it merges each part
    for its own systems and `previous` for the systems no part has (carried over, with their older
    read times, in the report's ``carried``), makes the shared readings once for every system,
    and writes the whole pressing."""
    start = time.time()
    fetch = fetch or GitHub(os.environ.get("GITHUB_TOKEN") or None)
    gate = gate or boxart.Gate()
    withdrawn = withdrawn or []
    for sid in system_ids:
        if not systems.get(sid):
            raise ValueError(f"Not a system Liner Notes knows: {sid}")
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty: a pressing is written to a folder of its own")
    say = progress or (lambda m: None)
    tmp = None
    if work is None:
        tmp = tempfile.TemporaryDirectory(prefix="pressing-")
        work = Path(tmp.name)
    try:
        store = Store(Path(work) / "build.db")
        report: dict = {"systems": {}, "errors": []}
        shots = Path(work) / "frames"
        frames_read, frames_said = None, None
        joined: dict | None = None
        if parts is not None:
            joined = _merge_parts(store, parts, previous, system_ids, shots, report, say)
            frames_read, frames_said = joined["frames_read"], joined["frames_said"]
            if previous is None:  # nothing to carry over: a system no leg finished is left out
                report["left_out"], report["carried"] = report["carried"], []
                system_ids = [s for s in system_ids if s not in report["left_out"]]
        elif previous is not None:
            say(f"Starting from the pressing in {previous}")
            merged = pressing.merge(store, Path(previous), system_ids, progress=say, frames_dir=shots)
            report["from"] = merged["tag"]
            before = pressing.read_index(Path(previous))
            frames_read = max((f["read_at"][pressing.FRAMES] for f in before["files"]
                               if pressing._time((f.get("read_at") or {}).get(pressing.FRAMES)) is not pressing.BAD),
                              default=None)
            frames_said = (before.get("sources") or {}).get("picture-disc")
        gone = {w["key"] for w in withdrawn if w["kind"] in ("item", "article")}
        clonelists = Path(work) / "clonelists"
        was = {}  # the previous pressing's libretro-database source: the blobs it read
        if previous is not None and joined is None:
            was = (before.get("sources") or {}).get("libretro-database") or {}
        listings: dict = {}  # the rdb and Retool folders, listed once a build when a system needs them
        read_blobs: dict[str, dict] = joined["blobs"] if joined else {}  # each system's inputs as read
        for sid in system_ids if joined is None else ():
            sysdef = systems.get(sid)
            rep: dict = {}
            report["systems"][sid] = rep

            def step(name, work_):
                try:
                    rep[name] = work_()
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except Exception as e:  # this source keeps what the previous pressing had
                    report["errors"].append(f"{sid} {name}: {type(e).__name__}: {e}")
            if sysdef.platforms:
                say(f"{sysdef.name}: Wikidata's catalogue")
                step("catalog", lambda: history.refresh_catalog(store, client_, sid, since=start))
                step("credits", lambda: credits(store, client_, sid, start, gone, say))
                step("articles", lambda: articles(store, client_, sid, start, gone, say))
            if sid in dumps.FROM_MAME and "mame" not in report:
                say("MAME's machine list")
                got = needs.refresh(store, client_, fetch, ["mame"])
                report["mame"] = got.get("mame") or {}
                report["errors"] += got.get("errors", [])
            if names.databases(sid):
                if not listings:
                    listings.update(rdb=blobs(gate, fetch, RDB_LISTING), retool=blobs(gate, fetch, RETOOL_LISTING))
                now = inputs(store, sid, listings["rdb"], listings["retool"], fetch, gate, start)
                if previous is not None and unmoved(store, sid, now, was, fetch, gate, start):
                    say(f"{sysdef.name}: libretro-database's names and dump lists haven't moved")
                    step("names", lambda: keep_unmoved(store, sid, start))
                else:
                    say(f"{sysdef.name}: libretro-database's names and dump lists")
                    step("names", lambda: names.refresh(store, sid, fetch, gate, since=start,
                                                        clonelists=clonelists, dumps_fetch=fetch))
                if now is not None and _read_since(store, sid, start):
                    read_blobs[sid] = now
            if boxart.REPOS.get(sid):
                say(f"{sysdef.name}: libretro-thumbnails' picture names")
                step("pictures", lambda: read_pictures(store, sid, fetch, gate))
        if joined is not None and _wants_mame(store, system_ids):
            say("MAME's machine list")  # the parts' arcade lists without what MAME says games need
            got = needs.refresh(store, client_, fetch, ["mame"])
            report["mame"] = got.get("mame") or {}
            report["errors"] += got.get("errors", [])
        if frames is not None and joined is None:
            say("Picture Disc's frames")
            try:
                got = read_frames(store, frames, system_ids, fetch, gate, Path(work) / "frames-read", withdrawn)
            except boxart.NotNow:
                raise
            except Exception as e:  # the previous pressing's frames go on
                got = None
                report["errors"].append(f"frames: {type(e).__name__}: {e}")
            if got:
                shutil.rmtree(shots, ignore_errors=True)
                os.replace(Path(work) / "frames-read", shots)
                frames_read = time.time()
                frames_said = {"licence": "text CC0-1.0; no rights claimed in the frames", "url": FRAMES_HOME,
                               "tag": got["tag"]}
            report["frames"] = got if got is not None else {"error": True}
        report["frames_withdrawn"] = _frames_withdrawn(shots, withdrawn) if shots.exists() else 0
        sources: dict = {}
        retool_licence = ""
        if shared_reads:
            report["shared"] = shared(store, client_, fetch, system_ids, start, gone, say)
            report["errors"] += report["shared"].pop("errors")
            for key, (repo, ref) in (("libretro-database", DATABASE), ("retool", RETOOL)):
                sha = _commit(gate, fetch, repo, ref)
                if sha:
                    sources[key] = {"commit": sha}
            try:
                retool_licence = gate.get(fetch, RETOOL_LICENCE).decode("utf-8", "replace")
            except boxart.NotNow:
                raise
            except Exception as e:
                report["errors"].append(f"Retool's licence: {e}")
        if read_blobs:  # for the next build: what each system's names pass read beside its DATs
            sources.setdefault("libretro-database", {})["blobs"] = read_blobs
        report["withdrawn"] = withdraw(store, withdrawn)
        say("Writing the pressing")
        if frames_said and frames_read:
            sources["picture-disc"] = frames_said
        index = pressing.export(store, out, system_ids, tag, withdrawn=withdrawn, sources=sources,
                                frames_from=shots if frames_read else None, frames_read=frames_read)
        write_credits(out, index, retool_licence)
        write_licence(out, index)
        report["index"] = index
        report["seconds"] = round(time.time() - start, 1)
        report["requests"] = {"wikimedia": getattr(client_, "requests", 0), "github": getattr(fetch, "requests", 0),
                              "github_bytes": getattr(fetch, "bytes", 0)}
        report["bytes"] = sum(f["bytes"] for f in index["files"])
        if store._memory is not None:
            store._memory.close()
        return report
    finally:
        if tmp is not None:
            tmp.cleanup()


# -- monthly masters update ------------------------------------------------------------------------

SLICES = 12


def slice_of(key: str) -> int:
    """Which of the 12 monthly slices (0 to 11) `key` belongs to: stable across runs and Python
    versions, never Python's salted hash()."""
    return int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big") % SLICES


def _refresh_catalog_safe(store, client_, sid: str, start: float) -> int | None:
    """Refresh `sid`'s catalogue, refusing an empty answer or >20% drop when it already had rows."""
    prev_count = store.one("SELECT COUNT(*) AS n FROM catalog WHERE system = ?", (sid,))["n"]
    if prev_count == 0:
        return history.refresh_catalog(store, client_, sid, since=start)
    items = wikidata.catalog(client_, list(systems.get(sid).platforms))
    if not items or (prev_count >= 10 and len(items) < prev_count * 0.8):
        raise RuntimeError(f"catalogue shrank from {prev_count:,} to {len(items):,}; keeping existing rows")
    history.clear_failure(store, "catalog", sid)
    history._save_catalog(store, sid, items, time.time())
    return len(items)


def _missed_rows(store, table: str, qids: list[str], start: float) -> list[str]:
    fresh = {r["qid"] for r in _in(store, f"SELECT qid, fetched_at FROM {table} WHERE qid IN ({{}})", qids)
             if r["fetched_at"] >= start}
    return [q for q in qids if q not in fresh]


def update(root: Path, system_ids: list[str] | None, client_, fetch=None, gate: boxart.Gate | None = None,
           work: Path | None = None, slice_: int | None = None, progress=None) -> dict:
    """Update a masters tree's data/ in place (docs/design/masters.md section 4): read every
    system's catalogue and GitHub sources, read credits/articles/machines/studios that are new or
    in `slice_` (default: UTC month - 1) and moved since masters stored them, keep unchanged
    entries byte-for-byte intact, refuse anything withdrawn.tsv covers, and export back as text."""
    from . import masters

    start = time.time()
    root = Path(root)
    withdrawn = read_withdrawn(root / "withdrawn.tsv", why=True)
    gone = masters._Gone(withdrawn)
    system_ids = list(every_system()) if system_ids is None else list(system_ids)
    for sid in system_ids:
        if not systems.get(sid):
            raise ValueError(f"Not a system Liner Notes knows: {sid}")
    slice_ = (datetime.datetime.now(datetime.timezone.utc).month - 1) if slice_ is None else int(slice_)
    if not 0 <= slice_ < SLICES:
        raise ValueError(f"slice must be between 0 and {SLICES - 1}, not {slice_}")
    fetch = fetch or GitHub(os.environ.get("GITHUB_TOKEN") or None)
    gate = gate or boxart.Gate()
    say = progress or (lambda m: None)
    tmp = None
    if work is None:
        tmp = tempfile.TemporaryDirectory(prefix="masters-update-")
        work = Path(tmp.name)
    try:
        store = Store(Path(work) / "update.db")
        try:
            loaded = pressing.load_text(store, root, progress=say)
            files_state = loaded["state"].get("files") if isinstance(loaded["state"].get("files"), dict) else {}
            prev_sources = loaded["state"].get("sources") if isinstance(loaded["state"].get("sources"), dict) else {}
            was = prev_sources.get("libretro-database") or {}
            stale_libretro = (
                pressing._older(prev_sources, "libretro-database", "dumps_reading", dumps.READING)
                or pressing._older(prev_sources, "libretro-database", "names_reading", names.READING)
                or pressing._older(prev_sources, "libretro-database", "dumps_linking", dumps.LINKING)
            )
            read_blobs: dict[str, dict] = {} if stale_libretro else {
                s: dict(b) for s, b in (was.get("blobs") or {}).items() if isinstance(b, dict)
            }
            all_systems = sorted(set(loaded["systems"]) | set(system_ids))
            report: dict = {"slice": slice_, "systems": {}, "errors": []}
            slice_ok = True
            clonelists = Path(work) / "clonelists"
            listings: dict = {}

            # 1. Per-system catalogues and GitHub sources.
            for sid in system_ids:
                sysdef = systems.get(sid)
                rep: dict = {}
                report["systems"][sid] = rep

                def step(name, work_):
                    try:
                        rep[name] = work_()
                    except (wclient.Unavailable, wclient.Stopped, boxart.NotNow):
                        raise
                    except Exception as e:
                        report["errors"].append(f"{sid} {name}: {type(e).__name__}: {e}")

                if sysdef.platforms:
                    say(f"{sysdef.name}: Wikidata's catalogue")
                    step("catalog", lambda: _refresh_catalog_safe(store, client_, sid, start))
                if sid in dumps.FROM_MAME and "mame" not in report:
                    say("MAME's machine list")
                    got = needs.refresh(store, client_, fetch, ["mame"])
                    report["mame"] = got.get("mame") or {}
                    report["errors"] += got.get("errors", [])
                if names.databases(sid):
                    orig_read = ((files_state.get(pressing.text_name(sid, "data")) or {}).get("read_at")) or {}
                    if not listings:
                        listings.update(rdb=blobs(gate, fetch, RDB_LISTING), retool=blobs(gate, fetch, RETOOL_LISTING))
                    now_blobs = inputs(store, sid, listings["rdb"], listings["retool"], fetch, gate, start)
                    if unmoved(store, sid, now_blobs, was, fetch, gate, start):
                        say(f"{sysdef.name}: libretro-database's names and dump lists haven't moved")
                        step("names", lambda: keep_unmoved(store, sid, start))
                    else:
                        say(f"{sysdef.name}: libretro-database's names and dump lists")
                        step("names", lambda: names.refresh(store, sid, fetch, gate, since=start,
                                                            clonelists=clonelists, dumps_fetch=fetch))
                    read_ok = _read_since(store, sid, start)
                    if now_blobs is not None and read_ok:
                        read_blobs[sid] = now_blobs
                    else:
                        read_blobs.pop(sid, None)
                        if "names" in rep and not read_ok:
                            report["errors"].append(f"{sid} dumps: not read; kept the previous lists")
                        if pressing._time(orig_read.get(pressing.DUMPS)) is not pressing.BAD:
                            store.run("UPDATE dump_state SET fetched_at = ? WHERE system = ? AND fetched_at = 0",
                                      (orig_read[pressing.DUMPS], sid))
                        if pressing._time(orig_read.get(pressing.NAMES)) is not pressing.BAD:
                            store.run("UPDATE known_state SET fetched_at = ? WHERE system = ? AND fetched_at = 0",
                                      (orig_read[pressing.NAMES], sid))
                if boxart.REPOS.get(sid):
                    say(f"{sysdef.name}: libretro-thumbnails' picture names")
                    step("pictures", lambda: read_pictures(store, sid, fetch, gate))

            # Strip withdrawn rows early so withdrawn items' articles are not fetched.
            removed_early = withdraw(store, withdrawn)

            # 2. Credits across system_ids (new + slice_).
            qids = [r["qid"] for r in _in(
                store,
                "SELECT qid FROM catalog WHERE system IN ({}) GROUP BY qid ORDER BY MAX(links) DESC, qid",
                system_ids,
            ) if r["qid"] not in gone.items]
            held = {r["qid"]: r for r in _in(
                store, "SELECT qid, label, facts, fetched_at FROM items WHERE qid IN ({})", qids
            )}
            new_qids = [q for q in qids if q not in held or held[q]["label"] is None
                        or pressing._loads(held[q]["facts"], {}).get("identifiers_read", 1) < wikidata.IDENTIFIERS_READ]
            new_set = set(new_qids)
            slice_qids = [q for q in qids if q not in new_set and slice_of(q) == slice_]
            moved_qids: list[str] = []
            if slice_qids:
                say(f"Credits: checking {len(slice_qids):,} items in slice {slice_ + 1}/{SLICES}")
                try:
                    edited = wikidata.edited(client_, slice_qids)
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except Exception as e:
                    slice_ok = False
                    report["errors"].append(f"credits edited: {type(e).__name__}: {e}")
                else:
                    moved_qids = [q for q in slice_qids if q not in edited or edited[q] > held[q]["fetched_at"]]
            todo_qids = new_qids + moved_qids
            still_missed_qids: list[str] = []
            if todo_qids:
                history.refresh_facts(store, client_, todo_qids, progress=say)
                missed_qids = _missed_rows(store, "items", todo_qids, start)
                if missed_qids:
                    say(f"Credits: retrying {len(missed_qids):,} items")
                    history.refresh_facts(store, client_, missed_qids, progress=say)
                    still_missed_qids = _missed_rows(store, "items", missed_qids, start)
                if still_missed_qids:
                    slice_ok = False
                    report["errors"].append(f"credits: {len(still_missed_qids)} items failed after retry")
            credits_read = len(todo_qids) - len(still_missed_qids)
            report["credits"] = {"new": len(new_qids), "checked": len(slice_qids),
                                 "moved": len(moved_qids), "read": credits_read,
                                 "failed": len(still_missed_qids)}

            # 3. Shared readings: machines (new + slice_), studios (new + slice_), wikipedia-needs, gems.
            fetched_articles: set[str] = set()
            machine_ids = [s for s in system_ids if systems.get(s).platforms and systems.get(s).kind != "arcade"]
            held_m = {r["system"]: r for r in _in(
                store,
                "SELECT system, qid, enwiki, fetched_at, json_extract(facts, '$.reader') AS reader "
                "FROM machines WHERE system IN ({})",
                machine_ids,
            )}
            new_m = [s for s in machine_ids if s not in held_m or held_m[s]["reader"] != machines.READER]
            slice_m = [s for s in machine_ids if s in held_m and held_m[s]["reader"] == machines.READER
                       and slice_of(s) == slice_]
            moved_m: list[str] = []
            m_edited: dict[str, float] | None = {}
            m_revs: dict[str, int | None] | None = {}
            m_titles: list[str] = []
            if slice_m:
                m_qids = [systems.get(s).platforms[0] for s in slice_m]
                try:
                    m_edited = wikidata.edited(client_, m_qids)
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except Exception as e:
                    m_edited = None
                    slice_ok = False
                    report["errors"].append(f"machines edited: {type(e).__name__}: {e}")
                m_titles = [held_m[s]["enwiki"] for s in slice_m
                            if held_m[s]["enwiki"] and held_m[s]["enwiki"] not in gone.articles]
                have_m_art = {r["title"]: r["revid"] for r in _in(
                    store, "SELECT title, revid FROM articles WHERE title IN ({})", m_titles
                )}
                if m_titles:
                    try:
                        m_revs = wikipedia.revisions(client_, m_titles)
                    except (wclient.Unavailable, wclient.Stopped):
                        raise
                    except Exception as e:
                        m_revs = None
                        slice_ok = False
                        report["errors"].append(f"machines revisions: {type(e).__name__}: {e}")
                for s in slice_m:
                    qid = systems.get(s).platforms[0]
                    title = held_m[s]["enwiki"]
                    wd_moved = m_edited is not None and (qid not in m_edited or m_edited[qid] > held_m[s]["fetched_at"])
                    wp_moved = False
                    if title and title not in gone.articles and m_revs is not None:
                        if title not in have_m_art:
                            wp_moved = True
                        else:
                            rev = m_revs.get(title)
                            wp_moved = bool(rev and rev != have_m_art[title])
                    if wd_moved or wp_moved:
                        moved_m.append(s)
            machines_read = 0
            for s in new_m + moved_m:
                say(f"Reading the {systems.display(s)}")
                try:
                    machines._read_one(store, client_, s)
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except Exception as e:
                    slice_ok = False
                    report["errors"].append(f"machine {s}: {type(e).__name__}: {e}")
                    continue
                machines_read += 1
                row = store.one("SELECT enwiki FROM machines WHERE system = ?", (s,))
                if row and row["enwiki"]:
                    fetched_articles.add(row["enwiki"])
            report["machines"] = {"new": len(new_m), "checked": len(slice_m),
                                  "moved": len(moved_m), "read": machines_read}

            made: dict[str, int] = {}
            for r in _in(store, "SELECT DISTINCT i.qid, i.facts FROM items i JOIN catalog c ON c.qid = i.qid "
                                "WHERE c.system IN ({})", all_systems):
                for d in set(bands._ids(bands._facts(r["facts"]), "P178")):
                    made[d] = made.get(d, 0) + 1
            eligible = sorted((q for q, n in made.items() if n >= studios.MIN_READ and q not in gone.items),
                              key=lambda q: (-made[q], q))
            read_s = {r["qid"]: r["fetched_at"] for r in store.all(
                "SELECT qid, fetched_at FROM studios WHERE json_extract(facts, '$.reader') = ?", (studios.READER,)
            )}
            new_s = [q for q in eligible if q not in read_s]
            slice_s = [q for q in eligible if q in read_s and slice_of(q) == slice_]
            moved_s: list[str] = []
            if slice_s:
                say(f"Studios: checking {len(slice_s):,} in slice {slice_ + 1}/{SLICES}")
                try:
                    s_edited = wikidata.edited(client_, slice_s)
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except Exception as e:
                    slice_ok = False
                    report["errors"].append(f"studios edited: {type(e).__name__}: {e}")
                else:
                    moved_s = [q for q in slice_s if q not in s_edited or s_edited[q] > read_s[q]]
            todo_s = new_s + moved_s
            still_missed_s: list[str] = []
            if todo_s:
                prev_studios = {r["qid"]: dict(r) for r in _in(
                    store, "SELECT qid, label, enwiki, facts, fetched_at FROM studios WHERE qid IN ({})", todo_s
                )}
                studio_err: Exception | None = None
                retry_studio_err: Exception | None = None
                try:
                    studios.read(store, client_, todo=todo_s, progress=say)
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except Exception as e:
                    studio_err = e
                    say(f"Studios read failed: {type(e).__name__}: {e}")
                missed_s = _missed_rows(store, "studios", todo_s, start)
                if missed_s:
                    say(f"Studios: retrying {len(missed_s):,}")
                    try:
                        studios.read(store, client_, todo=missed_s, progress=say)
                    except (wclient.Unavailable, wclient.Stopped):
                        raise
                    except Exception as e:
                        retry_studio_err = e
                        say(f"Studios retry failed: {type(e).__name__}: {e}")
                    still_missed_s = _missed_rows(store, "studios", missed_s, start)
                missing_labels: list[str] = []
                if studio_err is not None or retry_studio_err is not None:
                    s_refs: set[str] = set()
                    for r in _in(store, "SELECT facts FROM studios WHERE qid IN ({})", todo_s):
                        s_refs |= pressing._refs(r["facts"])
                    if s_refs:
                        have_labels = {r["qid"] for r in _in(
                            store, "SELECT qid FROM labels WHERE qid IN ({})", sorted(s_refs)
                        )}
                        missing_labels = sorted(s_refs - have_labels)
                    if missing_labels:
                        say(f"Studios: retrying {len(missing_labels):,} missing labels")
                        try:
                            now_l = time.time()
                            got_l = wikidata.entities(client_, missing_labels, props="labels|sitelinks")
                            store.many(
                                "INSERT OR REPLACE INTO labels(qid, label, enwiki, fetched_at) VALUES(?,?,?,?)",
                                [(q, wikidata._label(e),
                                  ((e.get("sitelinks") or {}).get("enwiki") or {}).get("title"), now_l)
                                 for q, e in got_l.items()],
                            )
                        except (wclient.Unavailable, wclient.Stopped):
                            raise
                        except Exception as e:
                            missing_set = set(missing_labels)
                            for r in _in(store, "SELECT qid, facts FROM studios WHERE qid IN ({})", todo_s):
                                if pressing._refs(r["facts"]) & missing_set:
                                    prev = prev_studios.get(r["qid"])
                                    if prev is not None:
                                        store.run(
                                            "INSERT OR REPLACE INTO studios(qid, label, enwiki, facts, fetched_at) "
                                            "VALUES(?,?,?,?,?)",
                                            (prev["qid"], prev["label"], prev["enwiki"], prev["facts"],
                                             prev["fetched_at"]),
                                        )
                                    else:
                                        store.run("DELETE FROM studios WHERE qid = ?", (r["qid"],))
                            slice_ok = False
                            report["errors"].append(f"studios labels: {type(e).__name__}: {e}")
                if still_missed_s:
                    slice_ok = False
                    report["errors"].append(f"studios: {len(still_missed_s)} studios failed after retry")
                elif retry_studio_err is not None and not missing_labels:
                    slice_ok = False
                    report["errors"].append(f"studios: {type(retry_studio_err).__name__}: {retry_studio_err}")
            studios_read = len(todo_s) - len(still_missed_s)
            report["studios"] = {"new": len(new_s), "checked": len(slice_s),
                                 "moved": len(moved_s), "read": studios_read,
                                 "failed": len(still_missed_s)}

            if _stale(_state_at(store, needs.WIKI_STATE), start):
                say("Reading Wikipedia's input-device categories")
                got = needs.refresh(store, client_, fetch, ["wikipedia"])
                report["errors"] += got.get("errors", [])
            if _stale(_state_at(store, gems.STATE), start):
                say("Searching Wikipedia for hidden gems")
                try:
                    report["gems"] = gems.refresh(store, client_, force=True)
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except Exception as e:
                    report["errors"].append(f"gems: {type(e).__name__}: {e}")

            # 4. Articles (game + engineer + year articles across system_ids: new + slice_).
            last_year = datetime.date.today().year
            held_years = {r["year"] for r in _in(
                store, "SELECT DISTINCT year FROM catalog WHERE year IS NOT NULL AND system IN ({})", system_ids
            )}
            titles = sorted(
                ({r["enwiki"] for r in _in(
                    store, "SELECT enwiki FROM catalog WHERE system IN ({}) AND enwiki IS NOT NULL", system_ids
                )}
                 | {r["enwiki"] for r in _in(
                    store,
                    "SELECT i.enwiki FROM items i JOIN catalog c ON c.qid = i.qid "
                    "WHERE c.system IN ({}) AND i.enwiki IS NOT NULL",
                    system_ids,
                )}
                 | {e["title"] for e in machines.ENGINEERS if any(m[0] in system_ids for m in e["machines"])}
                 | {years.title(y) for y in held_years if years.FIRST <= y <= last_year})
                - gone.articles - fetched_articles
            )
            have_art = {r["title"]: r["revid"] for r in store.all("SELECT title, revid FROM articles")}
            new_titles = [t for t in titles if t not in have_art]
            slice_titles = [t for t in titles if t in have_art and slice_of(t) == slice_]
            changed_titles: list[str] = []
            failed_rev_batches: list[list[str]] = []
            revisions_failed = 0
            for i in range(0, len(slice_titles), 50):
                batch = slice_titles[i:i + 50]
                say(f"Articles: checking revisions {i + len(batch)} of {len(slice_titles)}")
                try:
                    revs = wikipedia.revisions(client_, batch)
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except wclient.WikiError as e:
                    failed_rev_batches.append(batch)
                    say(f"Checking {len(batch)} articles for edits failed: {e}")
                    continue
                for t in batch:
                    rev = revs.get(t)
                    if rev and rev != have_art[t]:
                        changed_titles.append(t)
            for batch in failed_rev_batches:
                say(f"Articles: retrying revisions for {len(batch)} titles")
                try:
                    revs = wikipedia.revisions(client_, batch)
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except wclient.WikiError as e:
                    revisions_failed += len(batch)
                    slice_ok = False
                    report["errors"].append(f"articles revisions: {len(batch)} titles failed after retry: {e}")
                    continue
                for t in batch:
                    rev = revs.get(t)
                    if rev and rev != have_art[t]:
                        changed_titles.append(t)
            todo_titles = new_titles + changed_titles
            art_fetched = art_failed = 0
            failed_articles: list[str] = []
            for n, t in enumerate(todo_titles, 1):
                say(f"Reading Wikipedia: {n} of {len(todo_titles)} ({t})")
                try:
                    doc = wikipedia.fetch(client_, t)
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except Exception as e:
                    failed_articles.append(t)
                    say(f"Could not fetch '{t}': {e}")
                    continue
                history.save_article(store, t, doc)
                art_fetched += 1
            still_failed_articles: list[str] = []
            for t in failed_articles:
                say(f"Retrying Wikipedia: {t}")
                try:
                    doc = wikipedia.fetch(client_, t)
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except Exception as e:
                    art_failed += 1
                    still_failed_articles.append(t)
                    say(f"Could not fetch '{t}' on retry: {e}")
                    continue
                history.save_article(store, t, doc)
                art_fetched += 1
            if still_failed_articles:
                slice_ok = False
                report["errors"].append(
                    f"articles: {len(still_failed_articles)} failed after retry "
                    f"({', '.join(still_failed_articles[:5])})"
                )
            report["articles"] = {"new": len(new_titles), "checked": len(slice_titles),
                                  "changed": len(changed_titles), "fetched": art_fetched,
                                  "failed": art_failed, "revisions_failed": revisions_failed}

            # 5. GitHub metadata, takedown enforcement, and export back to masters/data/.
            sources: dict = {}
            for key, (repo, ref) in (("libretro-database", DATABASE), ("retool", RETOOL)):
                prev = prev_sources.get(key)
                prev_sha = prev.get("commit") if isinstance(prev, dict) else None
                sha = _commit(gate, fetch, repo, ref) or prev_sha
                if sha:
                    sources[key] = {"commit": sha}
            if read_blobs:
                sources.setdefault("libretro-database", {})["blobs"] = read_blobs
            retool_licence: str | None = None
            try:
                retool_licence = gate.get(fetch, RETOOL_LICENCE).decode("utf-8", "replace")
            except boxart.NotNow:
                raise
            except Exception as e:
                report["errors"].append(f"Retool's licence: {e}")
            removed_late = withdraw(store, withdrawn)
            refused = [0]

            def refuse(table: str, row: dict, system: str | None) -> bool:
                if gone.row(table, row, system):
                    refused[0] += 1
                    return True
                return False

            say("Writing masters data")
            stamp_slice = slice_ok and set(system_ids) >= set(every_system())
            pressing.export(store, root, system_ids, text=True, sources=sources,
                            retool_licence=retool_licence, shared_systems=all_systems,
                            refuse=refuse, slices={str(slice_): time.time()} if stamp_slice else None)
            report["slice_stamped"] = stamp_slice
            report["withdrawn"] = removed_early + removed_late + refused[0]
            report["seconds"] = round(time.time() - start, 1)
            report["requests"] = {"wikimedia": getattr(client_, "requests", 0),
                                  "github": getattr(fetch, "requests", 0),
                                  "github_bytes": getattr(fetch, "bytes", 0)}
            return report
        finally:
            if store._memory is not None:
                store._memory.close()
    finally:
        if tmp is not None:
            tmp.cleanup()


# -- credit and licence ----------------------------------------------------------------------------

def _day(t) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%d") if t else "not read"


def _read_days(index: dict, source: str) -> str:
    at = [f["read_at"][source] for f in index["files"] if isinstance((f.get("read_at") or {}).get(source), (int, float))]
    if not at:
        return "not read"
    first, last = _day(min(at)), _day(max(at))
    return first if first == last else f"between {first} and {last}"


# What CREDITS.md says the frames are for (docs/design/masters.md section 8, the owner's fair-use
# ruling): the purposes, that no rights are claimed, not for commercial use, how to have one taken down.
FAIR_USE = (
    "- Fair use: the frames are here only to identify each game and show its history beside its "
    "article, for criticism, review, news reporting and teaching. Every frame was chosen by a person. "
    "No rights are claimed in them, and they are not for commercial use.",
    f"- Takedown: ask in an issue at {pressing.HOME}, or as {pressing.TAKEDOWN} says, and it is left out "
    "of every pressing after.",
)


def write_credits(out: Path, index: dict, retool_licence: str = "") -> None:
    """CREDITS.md: every source, what was taken, from where, which version, and its licence."""
    src = index["sources"]
    db, retool, mame = src.get("libretro-database", {}), src.get("retool", {}), src.get("mame", {})
    lines = [
        f"# Credits for the {index['tag']} pressing", "",
        f"Built {index['built']} by Liner Notes ({index['app']}). Every source below, what was taken from it, "
        "which version was read, and its licence. The pressing as a whole is CC BY-SA 4.0 (LICENCE.md).", "",
        "## Wikidata", "",
        "- From: https://www.wikidata.org",
        "- Taken: game labels, other names, release dates and places, platforms, credits (developers, "
        "publishers, designers, composers and others), external IDs, the machines' and studios' items, "
        "and the labels of what they name.",
        f"- Read: {_read_days(index, 'wikidata')}.",
        "- Licence: CC0 1.0 (https://creativecommons.org/publicdomain/zero/1.0/).", "",
        "## Wikipedia", "",
        "- From: https://en.wikipedia.org",
        "- Taken: the text of game, machine, engineer and year articles, reduced to paragraphs, lists and "
        "links; the input-device categories; the hidden-gem search's snippets.",
        f"- Read: {_read_days(index, 'wikipedia')}. Each article carries its title and revision, which "
        "lead to its history and authors.",
        "- Licence: CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/).", "",
        "## libretro-database", "",
        "- From: https://github.com/libretro/libretro-database",
        "- Taken: game names, years, makers, genres and languages from its rdb files, and the No-Intro "
        "and Redump dump lists from its metadat folder.",
        f"- Version: commit {db.get('commit', 'not read')}.",
        "- Licence: CC BY-SA 4.0.", "",
        "## No-Intro", "",
        "- From: https://datomatic.no-intro.org, through libretro-database's copy.",
        "- Taken: dump names, hashes, sizes, serials, regions and languages.",
        f"- Read: {_read_days(index, pressing.DUMPS)}.",
        "- Terms: https://datomatic.no-intro.org/terms.html", "",
        "## Redump", "",
        "- From: https://redump.info, through libretro-database's copy. Never read from redump.info itself.",
        "- Taken: disc dump names, hashes, sizes, serials, regions and languages.",
        "- Terms: \"This information is considered public domain to be used however people see fit\" "
        "(https://redump.info/about).", "",
        "## Retool clone lists", "",
        "- From: https://github.com/unexpectedpanda/retool-clonelists-metadata",
        "- Taken: which dumps are one game, and the games on each compilation, as the groups they gave.",
        f"- Version: commit {retool.get('commit', 'not read')}.",
        "- Licence: BSD 3-Clause, reproduced in full below.", "",
        "## MAME", "",
        "- From: https://www.mamedev.org (the -listxml of its latest release on GitHub).",
        "- Taken: facts about machines only: names, years, makers, clones, controls and screens.",
        f"- Version: {mame.get('release', 'not read')}.",
        "- Licence: MAME is GPL-2.0 or later; only facts are kept.", "",
        "## libretro-thumbnails", "",
        "- From: https://github.com/libretro-thumbnails",
        "- Taken: the names of the pictures each repository has, and which file each link leads to. "
        "No picture is in this pressing.",
        f"- Read: {_read_days(index, pressing.PICTURES)}.", "",
    ]
    pd = src.get("picture-disc")
    if any(f["part"] == "frames" for f in index["files"]):
        lines += [
            "## Picture Disc", "",
            f"- From: {FRAMES_HOME}, the frames release {pd.get('tag') or 'read'}." if pd else
            "- From: https://github.com/Deep-Cuts/picture-disc, the takes a person reviewed and chose, as "
            "kept in the pressings' masters.",
            "- Taken: title screens and gameplay frames captured from verified dumps, each title's from its "
            "best dump with any, as `<system>.frames.tar`, and each frame's index line (its dump's sha1, "
            "kind, rank, size, recipe) as the `frames` rows of the system's data file.",
            f"- Read: {_read_days(index, pressing.FRAMES)}.",
            "- Credit: every frame carries Picture Disc's line in its PNG (a `tEXt` chunk): \"Captured by "
            "Picture Disc from a verified dump. The game belongs to its publisher.\"",
            "- Licence: Picture Disc's text (the index lines) is CC0 1.0. The frames get no licence from "
            "Picture Disc or from this pressing: each game and its screens belong to their publisher. "
            f"To report a wrong frame or ask for a takedown, see {pressing.TAKEDOWN}.",
            *FAIR_USE, ""]
    if any(f["part"] == "tosec" for f in index["files"]):
        tsc = (index.get("sources") or {}).get("tosec") or {}
        lines += [
            "## TOSEC", "",
            "- From: https://www.tosecdev.org, The Old School Emulation Center's DAT pack"
            + (f" (TOSEC-v{tsc['release']})" if tsc.get("release") else "") + ".",
            "- Taken: for the home computers, the names TOSEC's lists of games, educational programs, "
            "compilations and collections give each file, the list's category, and the first 16 hex digits "
            "of the file's sha1, as each computer's `<system>.tosec.jsonl.gz`. Liner Notes names a library's "
            "files by them. No file is in this pressing.",
            f"- Read: {_read_days(index, pressing.TOSEC)}.",
            "- Terms: TOSEC states no licence for its DATs. They are carried with this credit, as "
            "libretro-database carries some of them; thanks to everyone at TOSEC who catalogued these "
            "machines.", ""]
    if index.get("withdrawn"):
        lines += ["## Withdrawn", "", f"{len(index['withdrawn'])} rows are left out of this pressing on request; "
                  "index.json lists them.", ""]
    lines += ["## Retool's licence", ""]
    lines += ["```", retool_licence.strip(), "```"] if retool_licence.strip() else \
        ["Not read by this build: see https://github.com/unexpectedpanda/retool-clonelists-metadata"]
    (Path(out) / "CREDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_licence(out: Path, index: dict) -> None:
    """LICENCE.md: the pressing's licence, and the freer terms of its parts."""
    shots = "" if not any(f["part"] == "frames" for f in index["files"]) else """
Picture Disc's frames (each system's `.frames.tar`) are not licensed by this pressing,
and not by Picture Disc: each game and its screens belong to their publisher. They are
carried for identification and history, each with its credit, and taken down on request.
Their index lines (the `frames` rows) are CC0 1.0, as Picture Disc publishes them.
"""
    tosec = "" if not any(f["part"] == "tosec" for f in index["files"]) else \
        "- TOSEC's file names (each computer's `.tosec.jsonl.gz`) carry no licence from TOSEC; see CREDITS.md.\n"
    text = f"""# Licence of the {index['tag']} pressing

The files of this pressing are licensed as a whole under the Creative Commons
Attribution-ShareAlike 4.0 International licence (CC BY-SA 4.0,
https://creativecommons.org/licenses/by-sa/4.0/), because they carry Wikipedia's
text and libretro-database's names under it.

Some parts carry freer terms of their own, kept as their sources give them:

- Wikidata's data is CC0 1.0.
- No-Intro's dump lists are under No-Intro's terms (https://datomatic.no-intro.org/terms.html).
- Redump's dump lists are in the public domain by Redump's statement (https://redump.info/about).
- Retool's clone lists are under the BSD 3-Clause licence, reproduced in CREDITS.md.
- MAME's facts are from MAME, which is GPL-2.0 or later.
{tosec}{shots}
CREDITS.md names every source, what was taken and which version. Each article keeps
its title and revision, which lead to its history and authors.

Liner Notes, the code that builds and reads this pressing, is MIT licensed.
"""
    (Path(out) / "LICENCE.md").write_text(text, encoding="utf-8")


# -- release notes ---------------------------------------------------------------------------------

NOTE_ERRORS = 40  # the release notes list this many failures, then count the rest
NOTE_LINE = 240  # and cut each one to this many characters


def _took(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    if minutes < 60:
        return f"{max(minutes, 1)} min"
    return f"{minutes // 60} h {minutes % 60:02d} min"


def release_notes(index: dict, report: dict, legs: dict[str, dict] | None = None) -> str:
    """The release's notes, from the join's index and report and each leg's report (by system):
    which month, what was read and what carried over, what the build asked of Wikimedia and GitHub,
    its size, what couldn't be read, and links to CREDITS.md, LICENCE.md and TAKEDOWN.md."""
    legs = legs or {}
    tag = index["tag"]
    home = pressing.HOME
    month = pressing.month(tag) or tag
    ids = sorted({f["system"] for f in index["files"] if f.get("system")})
    carried = list(report.get("carried") or [])
    fresh = [s for s in ids if s not in carried]
    wiki = sum(int((r.get("requests") or {}).get("wikimedia") or 0) for r in [report, *legs.values()])
    hub = sum(int((r.get("requests") or {}).get("github") or 0) for r in [report, *legs.values()])
    seconds = sum(float(r.get("seconds") or 0) for r in [report, *legs.values()])
    size = sum(int(f.get("bytes") or 0) for f in index["files"])
    lines = [f"Liner Notes' data for {month}: Wikidata's catalogues and credits, Wikipedia's articles, the "
             "dump lists, libretro-database's names and the picture-name index"
             + (", with Picture Disc's frames" if any(f["part"] == "frames" for f in index["files"]) else "")
             + f", for {len(ids)} systems. Liner Notes fetches it by itself; the README of {home} says how to "
             "use it by hand.", ""]
    read = f"- Read this month: {len(fresh)} of {len(ids)} systems."
    if carried:
        read += (f" Carried over as they were from the {report.get('from') or 'previous'} pressing: "
                 + ", ".join(systems.display(s) for s in carried) + ".")
    lines.append(read)
    lines.append(f"- Asked of Wikimedia: {wiki:,} requests, one at a time. Of GitHub: {hub:,}. "
                 f"Reading took {_took(seconds)} in all.")
    lines.append(f"- {size / 1e6:.1f} MB in {len(index['files']) + 3} files.")
    if index.get("withdrawn"):
        lines.append(f"- {len(index['withdrawn'])} rows left out on request ([TAKEDOWN.md]({pressing.TAKEDOWN})).")
    lines += ["", f"Where it comes from: [CREDITS.md]({home}/releases/download/{tag}/CREDITS.md) names every "
              "source, what was taken, which version and its licence. The pressing as a whole is CC BY-SA 4.0 "
              f"([LICENCE.md]({home}/releases/download/{tag}/LICENCE.md)). To ask for something to be taken "
              f"out, see [TAKEDOWN.md]({pressing.TAKEDOWN})."]
    failed: list[str] = []
    left_out = list(report.get("left_out") or [])
    for sid in sorted(set(carried) | set(left_out) | set(legs)):
        leg = legs.get(sid)
        if sid in left_out:
            failed.append(f"{systems.display(sid)}: not in this pressing, " + (leg or {}).get("error", "no reading finished"))
            continue
        if leg is None and sid in carried:
            failed.append(f"{systems.display(sid)}: no reading finished")
        elif leg and leg.get("error"):
            failed.append(f"{systems.display(sid)}: {leg['error']}")
        for e in (leg or {}).get("errors") or []:
            failed.append(f"{systems.display(sid)}: {e}")
    failed += [str(e) for e in report.get("errors") or []]
    if failed:
        lines += ["", "## What couldn't be read", "",
                  "Each of these keeps what the previous pressing had, with its older read time, so an "
                  "install reads it again itself when it is due.", ""]
        cut = [f"- {e if len(e) <= NOTE_LINE else e[:NOTE_LINE - 3] + '...'}" for e in failed[:NOTE_ERRORS]]
        lines += [c.replace("\n", " ") for c in cut]
        if len(failed) > NOTE_ERRORS:
            lines.append(f"- and {len(failed) - NOTE_ERRORS} more, in the run's log.")
    return "\n".join(lines) + "\n"
