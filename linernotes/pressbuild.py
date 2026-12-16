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
  its rdb files and Retool's lists (``names.refresh``), MAME's latest release, read only when it is
  a new one (``needs.read_mame``), and each libretro-thumbnails repository's three trees, a link
  known from its blob's sha (``read_pictures``). Never redump.info.
- The machines, their engineers' and the years' articles, the studios the credits name, Wikipedia's
  input-device categories and the hidden-gem search, when last read a month ago or more.

Wikimedia is asked through ``wiki/client.Polite`` with a gate of its own: one request at a time,
the 0.5 s floor, the pause after a slow request, ``maxlag``, Retry-After, a stop on 403, and the
build's own daily ceiling. Its User-Agent names the pressings build, this repository and the
contact of whoever runs it. GitHub is asked through a ``boxart.Gate``, with ``GITHUB_TOKEN`` on
api.github.com when it is set (Actions).

The rows ``withdrawn.tsv`` lists are left out, and the release gets ``CREDITS.md`` and
``LICENCE.md`` (section 7). Nothing is published: that is the owner's, and later the workflow's.
"""

from __future__ import annotations

import datetime
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import art, bands, boxart, dumps, gems, history, machines, names, needs, pressing, studios
from . import systems, years
from .store import Store
from .wiki import client as wclient
from .wiki import wikidata

NAME = "LinerNotes-pressings"  # the build's name in its User-Agent
HOME = "https://github.com/Deep-Cuts/liner-notes"
CEILING = 40_000  # Wikimedia requests a day the build may send (an install's is wclient.DAILY_CEILING)
MONTH = 20 * 86400  # a reading older than this when a build starts is read again
FETCH_MAX = 64 * 1024 * 1024  # MAME's zipped list, the largest file read, is about 20 MB
FETCH_TIMEOUT = 300
TREE = "https://api.github.com/repos/libretro-thumbnails/{repo}/git/trees/master:{folder}"
COMMIT = "https://api.github.com/repos/{repo}/commits/{ref}"
DATABASE = ("libretro/libretro-database", "master")
RETOOL = ("unexpectedpanda/retool-clonelists-metadata", "main")
RETOOL_LICENCE = "https://raw.githubusercontent.com/unexpectedpanda/retool-clonelists-metadata/main/LICENSE"
LINK = "120000"  # a git tree entry's mode for a symlink
WITHDRAWN_KINDS = ("article", "item", "dump", "picture", "frame")


# -- clients ---------------------------------------------------------------------------------------

def client(contact: str, interval: float = wclient.MIN_INTERVAL_FLOOR) -> wclient.Polite:
    """The build's Wikimedia client: a gate of its own with the build's ceiling, and a User-Agent
    naming the pressings build, this repository and `contact`."""
    gate = wclient.Gate()
    gate.ceiling = CEILING
    return wclient.Polite(contact, min_interval=interval, gate=gate, name=NAME, home=HOME)


class GitHub:
    """GitHub, as a fetch for ``boxart.Gate.get``: the app's User-Agent, ``token`` on
    api.github.com only, and a count of the requests and bytes."""

    def __init__(self, token: str | None = None, opener=None):
        self.token = token
        self._open = opener or urllib.request.urlopen
        self.requests = 0
        self.bytes = 0

    def __call__(self, url: str, timeout: float | None = None) -> bytes:
        headers = {"User-Agent": boxart.AGENT}
        if urllib.parse.urlsplit(url).hostname == "api.github.com":
            headers["Accept"] = "application/vnd.github+json"
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
        self.requests += 1
        with self._open(urllib.request.Request(url, headers=headers), timeout=timeout or FETCH_TIMEOUT) as r:
            data = r.read(FETCH_MAX + 1)
            length = r.headers.get("Content-Length")
        if len(data) > FETCH_MAX:
            raise ValueError(f"{url}: larger than {FETCH_MAX} bytes")
        if length and length.isdigit() and len(data) < int(length):
            raise boxart.Incomplete(f"got {len(data)} of {length} bytes")
        self.bytes += len(data)
        return data


# -- withdrawn rows --------------------------------------------------------------------------------

def read_withdrawn(path: Path | None) -> list[dict]:
    """``withdrawn.tsv``: one withdrawal a line, ``kind, system, key, day, ref`` separated by tabs,
    an empty system for every system; blank lines and ``#`` comments skipped. A line that doesn't
    parse stops the build: a takedown must never be missed quietly."""
    if path is None:
        return []
    out = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 5:
            raise ValueError(f"{path}:{n}: a withdrawal is kind, system, key, day and ref, separated by tabs")
        kind, system, key, day, ref = (p.strip() for p in parts)
        if kind not in WITHDRAWN_KINDS or not key or (system and not systems.get(system)) \
                or not pressing._DAY.fullmatch(day):
            raise ValueError(f"{path}:{n}: not a withdrawal this build knows: {line!r}")
        out.append({"kind": kind, "system": system, "key": key, "day": day, "ref": ref})
    return out


def withdraw(store, withdrawn: list[dict]) -> int:
    """Delete the withdrawn rows from the build's store, so the pressing written from it leaves them
    out. A picture's key is its repository and file name, ``repo/name``. Frames (phase 8) are not
    in a pressing yet. How many rows went."""
    gone = 0
    for w in withdrawn:
        only, key = w["system"], w["key"]
        if w["kind"] == "article":
            gone += store.run("DELETE FROM articles WHERE title = ?", (key,))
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


def read_pictures(store, sid: str, fetch, gate: boxart.Gate, now: float | None = None) -> dict:
    """The picture-name index for the system's libretro-thumbnails repositories: each one's
    Named_Boxarts, Named_Titles and Named_Snaps trees (one request each), every link resolved to
    the file it leads to in the same folder. A git link's blob is the path it holds, so a link to a
    name in its folder is known from its sha; only one that holds anything else is asked for
    (raw.githubusercontent.com). A link that leads out of its folder or to nothing is left out.
    {repo: {names, links_asked}} of those read."""
    now = time.time() if now is None else now
    out = {}
    for repo in boxart.REPOS.get(sid, ()):
        rows, links_asked = [], 0
        for kind, folder in art.KINDS.items():
            try:
                doc = json.loads(gate.get(fetch, TREE.format(repo=repo, folder=folder)))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    continue  # a repository with no such folder yet
                raise
            if doc.get("truncated"):
                raise ValueError(f"GitHub cut {repo}'s {folder} tree short")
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


def _commit(gate: boxart.Gate, fetch, repo: str, ref: str) -> str | None:
    try:
        doc = json.loads(gate.get(fetch, COMMIT.format(repo=repo, ref=ref)))
    except boxart.NotNow:
        raise
    except Exception:
        return None
    sha = doc.get("sha") if isinstance(doc, dict) else None
    return sha if isinstance(sha, str) and pressing._SHA1.fullmatch(sha) else None


# -- the build -------------------------------------------------------------------------------------

def every_system() -> list[str]:
    """Every system with a source the pressing carries: a catalogue, an rdb, dump lists, MAME's
    list or pictures."""
    return [s.id for s in systems.SYSTEMS
            if s.platforms or names.databases(s.id) or s.id in dumps.FROM_MAME or boxart.REPOS.get(s.id)]


def build(out: Path, system_ids: list[str], client_, fetch=None, gate: boxart.Gate | None = None,
          previous: Path | None = None, work: Path | None = None, tag: str | None = None,
          withdrawn: list[dict] | None = None, progress=None) -> dict:
    """Read the sources for `system_ids` and write a pressing to `out`, starting from `previous`
    (a pressing's folder) when given. `work` keeps the build's own store and Retool's lists (a
    temporary folder, removed after, when not given). A system whose reading fails keeps what the
    previous pressing had of it, with its older read time, and the failure is in the report; a
    closed Wikimedia gate (Unavailable) stops the build. Returns a report: the index, the time,
    the requests and the errors."""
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
        if previous is not None:
            say(f"Starting from the pressing in {previous}")
            merged = pressing.merge(store, Path(previous), system_ids, progress=say)
            report["from"] = merged["tag"]
        gone = {w["key"] for w in withdrawn if w["kind"] in ("item", "article")}
        clonelists = Path(work) / "clonelists"
        for sid in system_ids:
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
                say(f"{sysdef.name}: libretro-database's names and dump lists")
                step("names", lambda: names.refresh(store, sid, fetch, gate, since=start, clonelists=clonelists,
                                                    dumps_fetch=fetch))
            if boxart.REPOS.get(sid):
                say(f"{sysdef.name}: libretro-thumbnails' picture names")
                step("pictures", lambda: read_pictures(store, sid, fetch, gate))
        report["shared"] = shared(store, client_, fetch, system_ids, start, gone, say)
        report["errors"] += report["shared"].pop("errors")
        sources = {}
        for key, (repo, ref) in (("libretro-database", DATABASE), ("retool", RETOOL)):
            sha = _commit(gate, fetch, repo, ref)
            if sha:
                sources[key] = {"commit": sha}
        try:
            retool_licence = gate.get(fetch, RETOOL_LICENCE).decode("utf-8", "replace")
        except boxart.NotNow:
            raise
        except Exception as e:
            retool_licence = ""
            report["errors"].append(f"Retool's licence: {e}")
        report["withdrawn"] = withdraw(store, withdrawn)
        say("Writing the pressing")
        index = pressing.export(store, out, system_ids, tag, withdrawn=withdrawn, sources=sources)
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


# -- credit and licence ----------------------------------------------------------------------------

def _day(t) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%d") if t else "not read"


def _read_days(index: dict, source: str) -> str:
    at = [f["read_at"][source] for f in index["files"] if isinstance((f.get("read_at") or {}).get(source), (int, float))]
    if not at:
        return "not read"
    first, last = _day(min(at)), _day(max(at))
    return first if first == last else f"between {first} and {last}"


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
    if index.get("withdrawn"):
        lines += ["## Withdrawn", "", f"{len(index['withdrawn'])} rows are left out of this pressing on request; "
                  "index.json lists them.", ""]
    lines += ["## Retool's licence", ""]
    lines += ["```", retool_licence.strip(), "```"] if retool_licence.strip() else \
        ["Not read by this build: see https://github.com/unexpectedpanda/retool-clonelists-metadata"]
    (Path(out) / "CREDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_licence(out: Path, index: dict) -> None:
    """LICENCE.md: the pressing's licence, and the freer terms of its parts."""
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

CREDITS.md names every source, what was taken and which version. Each article keeps
its title and revision, which lead to its history and authors.

Liner Notes, the code that builds and reads this pressing, is MIT licensed.
"""
    (Path(out) / "LICENCE.md").write_text(text, encoding="utf-8")
