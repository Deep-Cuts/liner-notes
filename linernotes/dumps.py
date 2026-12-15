"""Every verified dump of a system's games, from No-Intro's and Redump's lists, grouped into games.

libretro-database (github.com/libretro/libretro-database) carries No-Intro's DATs for cartridges
and Redump's for discs in ``metadat/no-intro/`` and ``metadat/redump/``. Unlike its compiled
``rdb`` (names.py), which merges them with TOSEC's and GoodTools' lists and loses where a dump
came from, these list only verified dumps: a game is in them because someone dumped the real
thing. docs/design/dump-backed-catalogue.md says why, and what is built on them.

Each followed console and handheld's lists are read after its names (names.refresh, which reads
its ``rdb`` the same pass) into ``dumps``, one row per dump, and ``titles``, one game per clone
group (Retool's clone lists, clones.py), with the year and makers the ``rdb`` gives its dumps.
Computers and arcade are not read: their lists are partial or come from elsewhere.

Fetching is polite: every request goes through the GitHub gate the pictures and names use. A
pass first lists the two folders through GitHub's contents API (two requests, kept a day for the
other systems of the pass); a system's files are fetched again only when one of their blob shas
moved since they were read. Otherwise its games are grouped again from the dumps already kept,
which costs no request but the clone lists' own monthly one. The DAT text is not kept.

Nothing on screen reads these tables yet.
"""

from __future__ import annotations

import collections
import hashlib
import json
import re
import time
import urllib.parse
from pathlib import Path

from . import boxart, clones, dat, library, names, systems

LISTING = "https://api.github.com/repos/libretro/libretro-database/contents/metadat/{folder}"
RAW = "https://raw.githubusercontent.com/libretro/libretro-database/master/metadat/{path}"
FOLDERS = ("no-intro", "redump")  # read in this order: a dump both list keeps No-Intro's row
LISTING_HOURS = 24  # a listing serves every system read within this long of it
FAILED = "dump lists"  # the wiki_failures kind; the key is the system, or "" for the listing
KINDS = ("console", "handheld")  # whose lists are trusted
# Files a system has beside the ones named as its rdb (names.databases): the PSP's downloads.
EXTRA = {"psp": ("Sony - PlayStation Portable (PSN)",)}
# Retool's names for a Redump DAT's clone list, where they differ.
REDUMP_LIST = {
    "Sega - Mega-CD - Sega CD": "Sega - Mega CD & Sega CD",
    "NEC - PC Engine CD - TurboGrafx-CD": "NEC - PC Engine CD & TurboGrafx CD",
}
TRACK_RE = re.compile(r"\s\(Track \d+\)$")
# The order a game's name is taken from its dumps: one sold worldwide, then America's, then Europe's.
REGION_ORDER = {"world": 0, "usa": 1, "europe": 2}
# Raised when what is kept from the lists changes, so every system's are read again once.
READING = 1


def flags(name: str) -> set[str]:
    """What a dump's tags say it is beside the game as sold: unl, aftermarket, pirate, proto, beta,
    demo, and addon for a download's DLC, theme or update."""
    out = set()
    for tag in names.TAGS_RE.findall(name):
        t = " ".join(tag.lower().split())
        if t in ("unl", "aftermarket", "pirate"):
            out.add(t)
        elif t.startswith("proto"):
            out.add("proto")
        elif t.startswith("beta"):
            out.add("beta")
        elif t.startswith(("demo", "trade demo")) or t in ("sample", "kiosk", "taikenban"):
            out.add("demo")
        elif t in ("dlc", "theme", "update", "avatar"):
            out.add("addon")
    return out


def region(name: str) -> str:
    """A No-Intro or Redump name's region, its first tag: 'USA, Europe'."""
    tags = names.TAGS_RE.findall(name)
    return tags[0].strip() if tags else ""


def blob_sha(data: bytes) -> str:
    """The sha GitHub lists for a file with these bytes (git's blob id)."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def files(system_id: str, listing: dict[str, str]) -> list[str]:
    """The listed DAT paths ("redump/Sony - PlayStation 2.dat") that hold the system's dumps."""
    want = (*names.databases(system_id), *EXTRA.get(system_id, ()))
    return [p for folder in FOLDERS for n in want if (p := f"{folder}/{n}.dat") in listing]


def trusted(system_id: str) -> bool:
    s = systems.get(system_id)
    return bool(s and s.kind in KINDS and names.databases(system_id))


# -- when ------------------------------------------------------------------------------------------

def settle(store) -> None:
    """Read every system's lists again at the next pass when they were read by an older READING."""
    if int(store.setting("dumps_reading", 1) or 1) < READING:
        store.run("UPDATE dump_state SET fetched_at = 0")
        store.set_setting("dumps_reading", READING)


def due(store, system_id: str, since: float | None = None, now: float | None = None) -> bool:
    """Whether the system's lists are to be read: a trusted system whose Wikidata catalogue is read
    (and not waiting to be read again), never read, read a month ago or before a refresh began
    (`since`), and not waiting after a failure: its own, the listing's, or its rdb's, whose
    records they need (names.refresh reads it with them)."""
    if not trusted(system_id):
        return False
    cat = store.one("SELECT reread FROM catalog_state WHERE system=?", (system_id,))
    if not cat or cat["reread"]:
        return False
    if since is None and (_failed(store, system_id) or _failed(store, "") or names._failed(store, system_id)):
        return False
    state = store.one("SELECT fetched_at FROM dump_state WHERE system=?", (system_id,))
    return names._due(state, since, now)


def _failed(store, key: str) -> bool:
    return names._failed(store, key, FAILED)


def failure(store, key: str, e: Exception) -> None:
    """As a system's names failing (names._failure): a wait that grows."""
    names._failure(store, key, e, FAILED)


# -- the listing -----------------------------------------------------------------------------------

def listing(store, fetch, gate: boxart.Gate | None = None, since: float | None = None,
            now: float | None = None) -> dict[str, str]:
    """{path: blob sha} of every DAT in the two folders: the one kept, when it is less than a day
    old and newer than a refresh (`since`); else listed again, two requests through the gate."""
    now = time.time() if now is None else now
    kept = store.setting("dump_listing") or {}
    at = kept.get("at", 0) if isinstance(kept, dict) else 0
    if kept.get("files") and at > now - LISTING_HOURS * 3600 and (since is None or at >= since):
        return dict(kept["files"])
    out: dict[str, str] = {}
    try:
        for folder in FOLDERS:
            data = json.loads((gate or boxart.GATE).get(fetch, LISTING.format(folder=folder)))
            if not isinstance(data, list):
                raise ValueError(f"GitHub's listing of {folder} is not a list")
            for e in data:
                if isinstance(e, dict) and e.get("type") == "file" and str(e.get("name", "")).endswith(".dat") \
                        and isinstance(e.get("sha"), str):
                    out[f"{folder}/{e['name']}"] = e["sha"]
        if not out:
            raise ValueError("GitHub listed no dump lists")
    except boxart.NotNow:
        raise
    except Exception as e:
        failure(store, "", e)
        raise
    store.run("DELETE FROM wiki_failures WHERE kind = ? AND key = ''", (FAILED,))
    store.set_setting("dump_listing", {"at": now, "files": out})
    return out


# -- reading ---------------------------------------------------------------------------------------

def parse(text: str, source: str) -> list[dict]:
    """One row per dump of a DAT: {sha1, name, crc32, size, serial, region, langs, flags, source}.
    The name is the DAT's game name; its flags come from it and from its file's name, which
    libretro-database leaves some tags on ("(Aftermarket) (Unl)"). A disc's hash is its first
    track's."""
    out = []
    for g in dat.games(text):
        rom = next((r for r in g["roms"] if re.fullmatch(r"[0-9A-Fa-f]{40}", r.get("sha1", ""))), None)
        if rom is None:
            continue
        name = g["name"]
        stem = TRACK_RE.sub("", rom.get("name", "").rsplit(".", 1)[0])
        size = rom.get("size", "")
        crc = rom.get("crc", "")
        out.append({
            "sha1": rom["sha1"].lower(), "name": name,
            "crc32": crc.lower() if re.fullmatch(r"[0-9A-Fa-f]{8}", crc) else None,
            "size": int(size) if size.isdigit() else None,
            "serial": rom.get("serial") or g.get("serial") or "",
            "region": region(name) or g.get("region", ""),
            "langs": ",".join(sorted(names.languages(name)[0])),
            "flags": " ".join(sorted(flags(name) | flags(stem))),
            "source": source})
    return out


def _facts(recs: list[dict]) -> tuple[dict, dict]:
    """The rdb's records by sha1 and by crc32, both as lower-case hex."""
    by_sha, by_crc = {}, {}
    for r in recs:
        for field, into in (("sha1", by_sha), ("crc", by_crc)):
            v = r.get(field)
            if isinstance(v, bytes) and v:
                into.setdefault(v.hex(), r)
    return by_sha, by_crc


def _best(d: dict) -> tuple:
    """How a dump ranks to give its game a name: sold before not, then World, USA, Europe, the rest;
    then the fewest tags (no "Rev 1"), then by name."""
    f = set(d["flags"].split())
    first = min((REGION_ORDER.get(r.strip().lower(), 3) for r in d["region"].split(",")), default=3)
    return (bool(f & {"proto", "beta", "demo", "pirate", "addon"}), first, len(names.TAGS_RE.findall(d["name"])),
            d["name"])


def _kind(ds: list[dict], best: dict, lists: list[clones.Groups]) -> str:
    """'' for a game sold; proto, demo, not_game (Retool's utilities, BIOS, demos and add-ons),
    compilation, pirate, aftermarket or unlicensed."""
    each = [set(d["flags"].split()) for d in ds]
    if all(f & {"proto", "beta", "demo"} for f in each):
        return "demo" if any("demo" in f for f in each) else "proto"
    if all("addon" in f for f in each) or any(g.not_a_game(best["name"]) for g in lists):
        return "not_game"
    if any(g.parts(d["name"]) for g in lists for d in ds):
        return "compilation"
    if all("pirate" in f for f in each):
        return "pirate"
    if all("aftermarket" in f for f in each):
        return "aftermarket"
    if all("unl" in f for f in each):
        return "unlicensed"
    return ""


def group(rows: list[dict], lists: list[tuple[str, clones.Groups]], recs: list[dict]) -> list[dict]:
    """The games a system's dumps are: one per clone group, {grp, name, sort_name, year, month,
    developer, publisher, genre, kind, dumps}. `lists` are the system's clone lists with the source
    of the DAT each is for. A dump goes to the group a list of its own source puts it in, else
    another of the system's (the PSP's downloads go by its discs'), else its own title's.
    Year and makers come from the rdb's record of the same dump (by sha1, else crc32): the
    earliest year, the maker most of them give."""
    by_sha, by_crc = _facts(recs)
    every = [g for _, g in lists]
    out: dict[str, dict] = {}
    for d in rows:
        order = [g for s, g in lists if s == d["source"]] + every
        which = next((g for g in order if g.knows(d["name"])), clones.Groups())
        key = which.group(d["name"])
        out.setdefault(key, {"grp": key, "dumps": []})["dumps"].append(d)
    titles = []
    for key, t in out.items():
        ds = t["dumps"]
        best = min(ds, key=_best)
        title = names.CUT_RE.split(best["name"], maxsplit=1)[0].strip() or best["name"]
        name = names.display(title)
        dated, makers = [], {f: collections.Counter() for f in ("developer", "publisher", "genre")}
        for d in ds:
            r = by_sha.get(d["sha1"]) or (by_crc.get(d["crc32"]) if d["crc32"] else None)
            if not r:
                continue
            y, m = r.get("releaseyear"), r.get("releasemonth")
            if isinstance(y, int) and 1940 <= y <= 2100:
                dated.append((y, m if isinstance(m, int) and 1 <= m <= 12 else 13))
            for f in makers:
                v = r.get(f)
                if isinstance(v, str) and v.strip():
                    makers[f][v.strip()] += 1
        year, month = min(dated) if dated else (None, None)
        titles.append({"grp": key, "name": name, "sort_name": library.sort_key(name), "year": year,
                       "month": None if month == 13 else month,
                       **{f: (c.most_common(1)[0][0] if c else "") for f, c in makers.items()},
                       "kind": _kind(ds, best, every), "dumps": ds})
    return titles


def _list_for(path: str) -> tuple[str, str]:
    """The clone list a DAT's dumps are grouped by: (its name, Retool's source)."""
    folder, file = path.split("/", 1)
    name = file[:-4]
    if folder == "redump":
        return REDUMP_LIST.get(name, name), "Redump"
    return name, "No-Intro"


def read(store, system_id: str, recs: list[dict], listed: dict[str, str], fetch, folder: Path,
         gate: boxart.Gate | None = None, force: bool = False) -> int:
    """Read the system's dumps into ``dumps`` and its games into ``titles``: fetching its DATs when
    one changed since they were read (or `force`), else from the dumps kept. `recs` are its rdb's
    records, for years and makers. The number of dumps kept."""
    gate = gate or boxart.GATE
    paths = files(system_id, listed)
    state = store.one("SELECT files FROM dump_state WHERE system=?", (system_id,))
    try:
        old = json.loads(state["files"]) if state else {}
    except ValueError:
        old = {}
    changed = force or not state or sorted(paths) != sorted(old) or any(listed[p] != old.get(p) for p in paths)
    try:
        gated = lambda url: gate.get(fetch, url)  # noqa: E731
        if changed:
            rows, shas, seen = [], {}, set()
            for p in paths:
                data = gated(RAW.format(path=urllib.parse.quote(p)))
                shas[p] = blob_sha(data)
                for d in parse(data.decode("utf-8", "replace"), p.split("/")[0]):
                    if d["sha1"] not in seen:  # Redump lists one disc under each of its serials
                        seen.add(d["sha1"])
                        rows.append(d)
        else:
            shas = {p: old[p] for p in paths}
            rows = store.all("SELECT sha1, name, crc32, size, serial, region, langs, flags, source "
                             "FROM dumps WHERE system=?", (system_id,))
        lists = []
        for p in paths:
            name, retool = _list_for(p)
            lists.append((p.split("/")[0], clones.load(name, Path(folder), gated, source=retool)))
    except boxart.NotNow:
        raise
    except Exception as e:
        failure(store, system_id, e)
        raise
    titles = group(rows, lists, recs)
    _keep(store, system_id, titles, shas)
    store.run("DELETE FROM wiki_failures WHERE kind = ? AND key = ?", (FAILED, system_id))
    return len(rows)


def _keep(store, system_id: str, titles: list[dict], shas: dict[str, str]) -> None:
    """Write the system's games and dumps. A game keeps its id while its clone group does, or,
    under a new group, while it holds most of the dumps it had; a game no longer in the lists
    keeps its row, marked gone, so what names it does not dangle."""
    now = time.time()
    with store._write_lock, store.connect() as db:
        old = {r["grp"]: dict(r) for r in db.execute("SELECT * FROM titles WHERE system=?", (system_id,))}
        was = {r["sha1"]: r["title"] for r in db.execute("SELECT title, sha1 FROM dumps WHERE system=?",
                                                         (system_id,))}
        had = collections.Counter(was.values())  # title id -> how many dumps it had
        by_id = {r["id"]: r for r in old.values()}
        new_grps = {t["grp"] for t in titles}
        free = {r["id"] for g, r in old.items() if g not in new_grps}  # ids a regrouped game may take
        for t in titles:
            if t["grp"] in old:
                t["id"], t["seen_at"] = old[t["grp"]]["id"], old[t["grp"]]["seen_at"]
                continue
            holds = collections.Counter(was[d["sha1"]] for d in t["dumps"] if was.get(d["sha1"]) in free)
            took = [(n, i) for i, n in holds.items() if n * 2 > had[i]]
            if took:
                i = max(took)[1]
                free.discard(i)
                t["id"], t["seen_at"] = i, by_id[i]["seen_at"]
            else:
                t["id"], t["seen_at"] = None, now
        db.execute("DELETE FROM dumps WHERE system=?", (system_id,))
        db.executemany("UPDATE titles SET gone_at = COALESCE(gone_at, ?) WHERE id = ?",
                       [(now, i) for i in free])
        for t in titles:
            vals = (system_id, t["grp"], t["name"], t["sort_name"], t["year"], t["month"], t["developer"],
                    t["publisher"], t["genre"], t["kind"], t["seen_at"])
            if t["id"] is None:
                t["id"] = db.execute("INSERT INTO titles(system, grp, name, sort_name, year, month, developer, "
                                     "publisher, genre, kind, seen_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                     vals).lastrowid
            else:
                db.execute("UPDATE titles SET system=?, grp=?, name=?, sort_name=?, year=?, month=?, developer=?, "
                           "publisher=?, genre=?, kind=?, seen_at=?, gone_at=NULL WHERE id=?", (*vals, t["id"]))
        db.executemany("INSERT INTO dumps(system, sha1, name, crc32, size, serial, region, langs, flags, source, "
                       "title) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       [(system_id, d["sha1"], d["name"], d["crc32"], d["size"], d["serial"], d["region"],
                         d["langs"], d["flags"], d["source"], t["id"])
                        for t in titles for d in t["dumps"]])
        db.execute("INSERT OR REPLACE INTO dump_state(system, fetched_at, files, count, linked_at) "
                   "VALUES(?,?,?,?,COALESCE((SELECT linked_at FROM dump_state WHERE system=?), 0))",
                   (system_id, now, json.dumps(shas, sort_keys=True), sum(len(t["dumps"]) for t in titles),
                    system_id))
