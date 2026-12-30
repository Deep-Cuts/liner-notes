"""Every verified dump of a system's games, from No-Intro's and Redump's lists, grouped into games.

libretro-database (github.com/libretro/libretro-database) carries No-Intro's DATs for cartridges
and Redump's for discs in ``metadat/no-intro/`` and ``metadat/redump/``. Unlike its compiled
``rdb`` (names.py), which merges them with TOSEC's and GoodTools' lists and loses where a dump
came from, these list only verified dumps: a game is in them because someone dumped the real
thing. docs/design/dump-backed-catalogue.md says why, and what is built on them.

Each followed console and handheld's lists are read after its names (names.refresh, which reads
its ``rdb`` the same pass) into ``dumps``, one row per dump, and ``titles``, one game per clone
group (Retool's clone lists, clones.py), with the year and makers the ``rdb`` gives its dumps, and
the games the lists say a compilation carries into ``title_parts``. Computers are not read: their
lists are partial (systems.trusted). The Arcade's and the Neo Geo's games come from MAME's list of
machines instead (mame.py), read with what games need (needs.py), and are joined the same way.

``link`` then joins the games to the system's Wikidata catalogue, by the names of every dump in
their clone group (names.join), and marks each catalogue game ``catalog.dumped``: dumped, only on
a compilation, or with no known dump. The games' names are then what search finds on the system
(``search_names``, kept by names.refresh in ``known_names``).

Fetching is polite: every request goes through the GitHub gate the pictures and names use. A
pass first lists the two folders through GitHub's contents API (two requests, kept a day for the
other systems of the pass); a system's files are fetched again only when one of their blob shas
moved since they were read. Otherwise its games are grouped again from the dumps already kept,
which costs no request but the clone lists' own monthly one. The DAT text is not kept.

The per-system count of games with no known dump is logged for review. A library cartridge whose
hashes (the cartridge table, cartridge.describe) are a verified dump's is that dump's game
(``identify``): history.match_system takes its Wikidata game from there before it guesses from the
file's name (``chosen``).
"""

from __future__ import annotations

import collections
import hashlib
import json
import re
import time
import urllib.parse
from pathlib import Path, PurePosixPath

from . import adult, boxart, clones, corrections, dat, library, match, names, systems

LISTING = "https://api.github.com/repos/libretro/libretro-database/contents/metadat/{folder}"
RAW = "https://raw.githubusercontent.com/libretro/libretro-database/master/metadat/{path}"
FOLDERS = ("no-intro", "redump")  # read in this order: a dump both list keeps No-Intro's row
LISTING_HOURS = 24  # a listing serves every system read within this long of it
FAILED = "dump lists"  # the wiki_failures kind; the key is the system, or "" for the listing
# Files a system has beside the ones named as its rdb (names.databases): its downloads, so a game
# sold only as one still has a dump. The Wii U's list is only its downloads, so it has none here:
# read alone, it would leave every disc game undumped. The Vita's downloads have no list yet.
EXTRA = {"psp": ("Sony - PlayStation Portable (PSN)",),
         "wii": ("Nintendo - Wii (Digital)",),
         "3ds": ("Nintendo - Nintendo 3DS (Digital)", "Nintendo - New Nintendo 3DS",
                 "Nintendo - New Nintendo 3DS (Digital)"),
         "ps3": ("Sony - PlayStation 3 (PSN)",),
         "xbox360": ("Microsoft - Xbox 360 (Digital)",)}
# Retool's names for a Redump DAT's clone list, where they differ.
REDUMP_LIST = {
    "Sega - Mega-CD - Sega CD": "Sega - Mega CD & Sega CD",
    "NEC - PC Engine CD - TurboGrafx-CD": "NEC - PC Engine CD & TurboGrafx CD",
}
TRACK_RE = re.compile(r"\s\(Track \d+\)$")
# The order a game's name is taken from its dumps: one sold worldwide, then America's, then Europe's.
REGION_ORDER = {"world": 0, "usa": 1, "europe": 2}
# The systems whose dumps are MAME's machines (mame.py), read with its list (needs.read_mame), not here.
FROM_MAME = ("arcade", "neogeo")
# Raised when what is kept from the lists changes, so every system's are read again once.
READING = 1
# Raised when how games are joined to the catalogue changes (link), so every system's are joined
# again once, without reading them again. 2: their names for search are made from them then
# (search_names), with no download. 3: a main title with another English subtitle joins no game
# (names.join). 4: promotional and cheat discs are demos and no game (``named``), their games kept
# before made so first (``_rekind``). 5: a pirate cart joins the item that is its own game (BOOTLEG).
# 6: promotional and utility discs are known by their serials too, and by more names (``named``).
# 7: Japan's magazine discs (Dengeki PlayStation D, Hyper PlayStation Re-mix), PlayStation Picks,
# and development and boot discs (DTL serials) are known too (``named``).
LINKING = 7


# Discs the lists keep as sold that are no game: a magazine's or a shop's demo disc, a kiosk's, a
# preview or trial disc. Their dumps carry no (Demo) tag; on 2026-12-15 they were about 850 of the
# 12,000 sold games no Wikidata game joined, most on the PlayStations and GameCube. ``_kind`` makes
# them demos. A magazine's furoku (its free disc), a shop's otameshi (trial) disc and a tentou (in-store)
# one are too, and so are Sony America's PlayStation Underground and Jampack discs, a promotion disc
# and the 32X's Mars Sample Programs. So are Japan's magazine discs, which carry a publisher's retail
# serial (SLPM-80071): Dengeki PlayStation D and Dengeki PS2's, Hyper PlayStation Re-mix, Tech
# PlayStation, Famitsu Wave, Weekly the PlayStation and Derby Stallion Magazine's; and Sony America's
# launch sampler PlayStation Picks (SCUS-94960). Dengeki PlayStation is held to the disc's own name
# ("Dengeki PlayStation D21"), since the Vita's add-ons carry it after a game's ("Freedom Wars - Decal
# Dengeki PlayStation Pack"). Case matters: "Doko Demo Issho" and "Ohitorisama demo Utemasu!" are
# games, and "Tony Hawk's Underground" is one.
PROMO_RE = re.compile(r"(?<!Doko )\b(Demo|Demos|DemoDemo|Taikenban|Sampler|Kiosk|Furoku|Otameshi|Jampack)\b"
                      r"|\bPreviews?\b|\bTrial (Disc|Edition)\b|\b(Demonstration|Sample) (Disc|Program)\b"
                      r"|\bTentou (Shiyuu|Houei)|\bOfficial\b.*\bMagazine\b|\bMagazine Ufficiale\b"
                      r"|\bPlayStation Underground\b|\bPromotion Dis[ck]\b"
                      r"|^Dengeki (PS2|PlayStation D\d*)\b|\bHyper PlayStation Re-?mix\b|\bTech PlayStation\b"
                      r"|\bFamitsu Wave\b|\bWeekly the PlayStation\b|\bDerby Stallion Magazine\b"
                      r"|\bPlayStation Picks\b")
# Cheat discs and cartridges, which the lists keep as sold or unlicensed: "Action Replay Ultimate
# Codes for Use with The Legend of Zelda - Twilight Princess". ``_kind`` makes them no game.
CHEATS_RE = re.compile(r"\b(Action Replay|Game ?Shark|Code ?Breaker|Xploder|Ultimate (Cheats|Codes))\b")
# Discs that set up or test the machine, kept as sold too: the PlayStation 2's Online Start-Up Disc,
# the Analog Controller Service Disc, factory inspection (kensa) discs, and the boot discs of a
# development kit or a mod (PSY-Q Debugging Station Boot Disk, Net Yaroze Boot Disc). No game either.
UTILITY_RE = re.compile(r"\bStart-Up Disc\b|\bService Disc\b|\bKensa\b|\bBoot Dis[ck]\b")
# What a Redump serial says when the name doesn't ("Compilation 01 (Australia)", SLED-02310). Sony
# numbered the discs it never sold apart from its games: SCED and SLED are Europe's demo discs (its
# own and its licensees'), PAPX, PCPX, PCPD and SCPM Japan's trial, promotional and in-store ones.
# Its pack-ins (PBPX) are left out: some are the game itself (Gran Turismo 3, Final Fantasy XII).
PROMO_SERIAL_RE = re.compile(r"(SCED|SLED|PAPX|PCPX|PCPD|SCPM)\b")
# And its service and factory test discs (PUPX, PEPX, PTPX) and its development tools (DTL: the
# PlayStation Programmer Tool's runtime libraries, the Net Yaroze's boot discs), no game.
UTILITY_SERIAL_RE = re.compile(r"(PUPX|PEPX|PTPX|DTL)\b")


def _serial(dump: dict, pattern: re.Pattern) -> bool:
    """Whether every serial the dump's DAT gives it ("SLUS-00067, SLUS-00068") is of `pattern`."""
    serials = [x.strip() for x in (dump.get("serial") or "").split(",") if x.strip()]
    return bool(serials) and all(pattern.match(x) for x in serials)


def named(ds: list[dict]) -> str:
    """What every one of a game's dumps says it is, by its name (its tags cut) or else its Redump
    serial: not_game for a cheat disc (CHEATS_RE) or one that sets up or tests the machine
    (UTILITY_RE, UTILITY_SERIAL_RE), demo for a promotional disc (PROMO_RE, PROMO_SERIAL_RE; a group
    of these and the others too), else ''. Each dump is ``{name, serial}``."""
    if not ds:
        return ""
    cut = [names.CUT_RE.split(d["name"], maxsplit=1)[0] for d in ds]
    unsold = [CHEATS_RE.search(t) or UTILITY_RE.search(t) or _serial(d, UTILITY_SERIAL_RE) for t, d in zip(cut, ds)]
    if all(unsold):
        return "not_game"
    if all(u or PROMO_RE.search(t) or _serial(d, PROMO_SERIAL_RE) for u, t, d in zip(unsold, cut, ds)):
        return "demo"
    return ""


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
    """Whether the system's dumps are read: trusted (systems.trusted) and named in libretro-database,
    or MAME's (FROM_MAME)."""
    return systems.trusted(system_id) and (system_id in FROM_MAME or bool(names.databases(system_id)))


def listed(system_id: str) -> bool:
    """Whether the system's dumps come from No-Intro's and Redump's lists, which the names pass reads
    (``read``); the Arcade's come with MAME's list (mame.py)."""
    return trusted(system_id) and system_id not in FROM_MAME


def machine(path: str) -> str:
    """The MAME machine a library file is: its name without folders or extension ('sf2')."""
    return PurePosixPath(path).name.rsplit(".", 1)[0].lower()


def machine_sha(name: str) -> str:
    """The sha1 a MAME machine's dump is kept under: of 'mame/<name>', the same on every install."""
    return hashlib.sha1(f"mame/{name}".encode()).hexdigest()


# -- when ------------------------------------------------------------------------------------------

def settle(store) -> None:
    """Read every system's lists again at the next pass when they were read by an older READING,
    and join their games again when they were joined by an older LINKING."""
    if int(store.setting("dumps_reading", 1) or 1) < READING:
        store.run("UPDATE dump_state SET fetched_at = 0")
        store.set_setting("dumps_reading", READING)
    linking = int(store.setting("dumps_linking", 1) or 1)
    if linking < LINKING:
        if linking < 7:
            _rekind(store)
        store.run("UPDATE dump_state SET linked_at = 0")
        store.set_setting("dumps_linking", LINKING)


def _rekind(store) -> None:
    """Make the games kept before ``_kind`` read their dumps' names and serials (``named``) what a
    reading would make them now, without reading the lists again: of the kinds it gives after the
    name, only.
    A game whose kind a correction set keeps it, as the next reading leaves it."""
    held: dict[int, list[dict]] = collections.defaultdict(list)
    for d in store.all("SELECT title, name, serial FROM dumps"):
        held[d["title"]].append(d)
    rows = store.all("SELECT id, kind FROM titles WHERE gone_at IS NULL AND fixed NOT LIKE '%\"kind\"%' "
                     "AND kind IN ('', 'compilation', 'pirate', 'aftermarket', 'unlicensed')")
    store.many("UPDATE titles SET kind = ? WHERE id = ?",
               [(k, r["id"]) for r in rows if (k := named(held[r["id"]]))])


def due(store, system_id: str, since: float | None = None, now: float | None = None) -> bool:
    """Whether the system's lists are to be read: a trusted system whose Wikidata catalogue is read
    (and not waiting to be read again), never read, read a month ago or before a refresh began
    (`since`), and not waiting after a failure: its own, the listing's, or its rdb's, whose
    records they need (names.refresh reads it with them). Never MAME's (``listed``)."""
    if not listed(system_id):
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
    """'' for a game sold; proto, demo (a promotional disc too, by its name: ``named``), not_game
    (Retool's utilities, BIOS, demos and add-ons, and cheat discs), compilation, pirate, aftermarket
    or unlicensed."""
    each = [set(d["flags"].split()) for d in ds]
    if all(f & {"proto", "beta", "demo"} for f in each):
        return "demo" if any("demo" in f for f in each) else "proto"
    if all("addon" in f for f in each) or any(g.not_a_game(best["name"]) for g in lists):
        return "not_game"
    if by_name := named(ds):
        return by_name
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
    developer, publisher, genre, kind, dumps, parts}: parts are the names of the games on a
    compilation, as its clone list has them. `lists` are the system's clone lists with the source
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
                       "kind": _kind(ds, best, every), "dumps": ds,
                       "parts": sorted({p for g in every for d in ds for p in g.part_names(d["name"])})})
    return titles


def _list_for(path: str) -> tuple[str, str]:
    """The clone list a DAT's dumps are grouped by: (its name, Retool's source)."""
    folder, file = path.split("/", 1)
    name = file[:-4]
    if folder == "redump":
        return REDUMP_LIST.get(name, name), "Redump"
    return name, "No-Intro"


def clone_files(system_id: str, listed: dict[str, str]) -> list[str]:
    """The Retool files the system's clone lists come from, one for each of its listed DATs."""
    return [clones.file_name(*_list_for(p)) for p in files(system_id, listed)]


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
    """Write the system's games, their dumps and the games on its compilations. A game keeps its
    id while its clone group does, or, under a new group, while it holds most of the dumps it had;
    a game no longer in the lists keeps its row, marked gone, so what names it does not dangle. A
    game on a compilation keeps the Wikidata game it was joined to until it is joined again. Each
    dump keeps the group its lists give it (``dumps.grp``), and the corrections are applied after
    (corrections.apply): a game one made apart (corrections.APART) is never another's to take."""
    with store._write_lock, store.connect() as db:
        keep_into(db, system_id, titles, shas)


def keep_into(db, system_id: str, titles: list[dict], shas: dict[str, str], read: float | None = None) -> None:
    """``_keep`` inside the caller's write (`db`): a pressing's merge (pressing.py) writes the games
    it carries this way, `read` the time its lists were read (else now)."""
    now = time.time()
    old = {r["grp"]: dict(r) for r in db.execute("SELECT * FROM titles WHERE system=?", (system_id,))}
    was = {r["sha1"]: r["title"] for r in db.execute("SELECT title, sha1 FROM dumps WHERE system=?",
                                                     (system_id,))}
    had = collections.Counter(was.values())  # title id -> how many dumps it had
    by_id = {r["id"]: r for r in old.values()}
    new_grps = {t["grp"] for t in titles}
    gone = {r["id"] for g, r in old.items() if g not in new_grps}
    free = {r["id"] for g, r in old.items() if g not in new_grps  # ids a regrouped game may take
            and not g.startswith(corrections.APART)}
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
                   [(now, i) for i in gone - {t["id"] for t in titles}])
    for t in titles:
        vals = (system_id, t["grp"], t["name"], t["sort_name"], t["year"], t["month"], t["developer"],
                t["publisher"], t["genre"], t["kind"], t["seen_at"])
        if t["id"] is None:
            t["id"] = db.execute("INSERT INTO titles(system, grp, name, sort_name, year, month, developer, "
                                 "publisher, genre, kind, seen_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                 vals).lastrowid
        else:
            db.execute("UPDATE titles SET system=?, grp=?, name=?, sort_name=?, year=?, month=?, developer=?, "
                       "publisher=?, genre=?, kind=?, seen_at=?, gone_at=NULL, fixed='{}' WHERE id=?",
                       (*vals, t["id"]))
    joined = {(r["title"], r["name"]): r["qid"] for r in db.execute(
        "SELECT p.title, p.name, p.qid FROM title_parts p JOIN titles t ON t.id = p.title WHERE t.system = ?",
        (system_id,))}
    db.execute("DELETE FROM title_parts WHERE title IN (SELECT id FROM titles WHERE system = ?)", (system_id,))
    db.executemany("INSERT INTO title_parts(title, name, qid) VALUES(?,?,?)",
                   [(t["id"], n, joined.get((t["id"], n))) for t in titles for n in t.get("parts", ())])
    db.executemany("INSERT INTO dumps(system, sha1, name, crc32, size, serial, region, langs, flags, source, "
                   "title, grp) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   [(system_id, d["sha1"], d["name"], d["crc32"], d["size"], d["serial"], d["region"],
                     d["langs"], d["flags"], d["source"], t["id"], t["grp"])
                    for t in titles for d in t["dumps"]])
    db.execute("INSERT OR REPLACE INTO dump_state(system, fetched_at, files, count, linked_at) "
               "VALUES(?,?,?,?,COALESCE((SELECT linked_at FROM dump_state WHERE system=?), 0))",
               (system_id, now if read is None else read, json.dumps(shas, sort_keys=True),
                sum(len(t["dumps"]) for t in titles), system_id))
    corrections.apply(db, system_id)


# -- joining to the catalogue ----------------------------------------------------------------------

def link_due(store, system_id: str) -> bool:
    """Whether the system's games are to be joined to its catalogue again: its lists were read, or
    its catalogue was, since they were last joined (and the catalogue isn't waiting to be read)."""
    if not trusted(system_id):
        return False
    state = store.one("SELECT fetched_at, linked_at FROM dump_state WHERE system=?", (system_id,))
    cat = store.one("SELECT fetched_at, reread FROM catalog_state WHERE system=?", (system_id,))
    return bool(state and cat) and not cat["reread"] \
        and (state["linked_at"] or 0) < max(cat["fetched_at"] or 0, state["fetched_at"] or 0, 1)


def _names(dumps: list[dict], unsold: bool = False) -> list[tuple[str, str]]:
    """A game's names to join by, as (key, title): each of its dumps' titles that is the game as
    sold (names.parse_name), or, `unsold`, every dump's title, its tags cut. A MAME set's name may
    name it several ways ("Space Invaders / Space Invaders M", "Gran Trak 10/Trak 10/Formula K"):
    each is a name too, when it is more than a numeral ("Mushiking IV / V / VI")."""
    out = {}
    for d in dumps:
        title = names.display(names.CUT_RE.split(d["name"], maxsplit=1)[0].strip()) if unsold \
            else names.parse_name(d["name"])
        if not title:
            continue
        out.setdefault((names.name_key(title), title), None)
        if d.get("source") == "mame" and "/" in title:
            for t in (x.strip() for x in title.split("/")):
                if len(names.name_key(t)) >= 4:
                    out.setdefault((names.name_key(t), names.display(t)), None)
    return list(out)


# Kinds of game whose dumps may all carry a tag names.parse_name drops, "(Pirate)", and that may still
# be a game of their own: Somari, Kart Fighter (``link``).
BOOTLEG = ("pirate", "unlicensed")


def _own_game(row: dict, game: dict) -> bool:
    """Whether a bootleg's dumps (a row for names.join) are the catalogue game names.join found
    for them as its own game, not a bootleg of it: one of their names, or their main title, is
    one of the game's as written (not loosely: "Legend of Zelda, The (NES Conversion) (Pirate)"
    is no "BS The Legend of Zelda"), and they were sold where it came out ("Super Mario Bros. 2
    (Asia) (En) (Pirate)" is a cart of The Lost Levels, Japan's)."""
    theirs = {k for k, _ in row["names"]} | {m[0] for _, title in row["names"] if (m := names._main(title))}
    every = (*game["names"], *names._strings(game["others"]))
    its = {names.name_key(n) for n in every} | {"".join(names.romanized(names.match.tokens(n))) for n in every}
    return bool(theirs & its) and names._fits(row["langs"], game["langs"])


def link(store, system_id: str) -> dict | None:
    """Join the system's games to its Wikidata catalogue and mark what the dumps say of each
    catalogue game (``catalog.dumped``). A game joins by any of its clone group's names (names.join),
    so the Japanese release's name brings in the American game; an unreleased item comes after one
    sold, so a prototype's item takes no retail game's dumps. A game only ever dumped as a prototype
    or demo joins only an item Wikidata marks unreleased (NES SimCity) or names as a demo disc
    (PROMO_RE: "Nintendo GameCube Preview Disc"). A pirate or unlicensed cart whose every dump is
    tagged so (BOOTLEG: Somari, Kart Fighter) joins by its names, tags cut, only an item no game
    here took and no other system's dumps back, when it is that item's own game (``_own_game``),
    so a pirate cart of another game ("Tekken 2 (Taiwan) (Pirate)") joins nothing. Then:

    - a game on a compilation joins as its own game does when it has dumps of its own here, else by
      its name;
    - a catalogue game no dump joined, not unreleased, whose label is a joined game's name here is
      that game's broader item (``work_qid``: Tetris, Q71910, beside Tetris for the NES, Q67387683);
    - every catalogue game is marked 1 dumped (joined, or a joined game's broader item), 2 only on a
      compilation, or 0 no known dump. A Game Boy game in the Game Boy Color's catalogue (systems.py
      reads both platforms there) counts only when a Game Boy Color dump joins it.

    Corrections come before the marks (corrections.apply_joins): a dump said to be a Wikidata game
    joins it (``how = 'correction'``), and two items said to be one game here are each other's
    broader item.

    A system not trusted, or whose lists hold no dumps, is marked NULL: as before. Logs how many of
    the system's catalogue games have no known dump, for review. Returns the counts, or None."""
    now = time.time()
    state = store.one("SELECT count FROM dump_state WHERE system=?", (system_id,))
    if not trusted(system_id) or not state or not state["count"]:
        with store._write_lock, store.connect() as db:
            db.execute("UPDATE catalog SET dumped = NULL WHERE system = ? AND dumped IS NOT NULL", (system_id,))
            db.execute("UPDATE dump_state SET linked_at = ? WHERE system = ?", (now, system_id))
            corrections.apply(db, system_id)
            corrections.write_states(db, corrections.apply_joins(db, system_id, {}, {}))
        return None
    cat = store.all("SELECT qid, label, aliases, others, places, year, kind, links, dumped FROM catalog "
                    "WHERE system=?", (system_id,))
    titles = {t["id"]: t for t in store.all("SELECT id, grp, year, kind, qid, work_qid, how FROM titles "
                                            "WHERE system=? AND gone_at IS NULL", (system_id,))}
    held: dict[int, list[dict]] = collections.defaultdict(list)
    for d in store.all("SELECT title, name, langs, source FROM dumps WHERE system=?", (system_id,)):
        if d["title"] in titles:
            held[d["title"]].append(d)
    parts = store.all("SELECT p.title, p.name, p.qid FROM title_parts p JOIN titles t ON t.id = p.title "
                      "WHERE t.system = ? AND t.gone_at IS NULL", (system_id,))

    rows, unsold, bootleg, by_grp = [], [], [], {t["grp"]: i for i, t in titles.items()}
    for i, t in titles.items():
        if t["kind"] in ("proto", "demo"):  # some demos' tags names.parse_name keeps: "(Taikenban)"
            t["names"] = []
            t["langs"] = ",".join(sorted({x for d in held[i] for x in d["langs"].split(",") if x}))
            unsold.append({"id": i, "names": _names(held[i], unsold=True), "langs": t["langs"], "year": t["year"]})
            continue
        kept = [d for d in held[i] if names.parse_name(d["name"])]
        t["names"] = _names(kept)
        t["langs"] = ",".join(sorted({x for d in kept for x in d["langs"].split(",") if x}))
        if not kept and t["kind"] in BOOTLEG:  # every dump "(Pirate)", a name names.parse_name drops
            langs = ",".join(sorted({x for d in held[i] for x in d["langs"].split(",") if x}))
            bootleg.append({"id": i, "names": _names(held[i], unsold=True), "langs": langs, "year": t["year"]})
            continue
        rows.append({"id": i, "names": t["names"], "langs": t["langs"], "year": t["year"]})
    for p in parts:
        if p["name"] and clones._group_key(p["name"]) not in by_grp:  # no dumps of its own here
            title = names.display(p["name"])
            rows.append({"id": ("part", p["title"], p["name"]), "names": [(names.name_key(title), title)],
                         "langs": titles[p["title"]]["langs"], "year": None})
    games, joined = names.join(cat, rows)
    found = {i: (games[gi]["qid"], how) for i, (gi, how) in joined.items()}
    if unsold:  # an item Wikidata names as a demo disc too: "Football Kingdom: Trial Edition"
        cut, early = names.join([c for c in cat if c["kind"] == "unreleased" or PROMO_RE.search(c["label"] or "")],
                                unsold)
        found.update({i: (cut[gi]["qid"], how) for i, (gi, how) in early.items()})
    elsewhere = {r["qid"] for r in store.all("SELECT DISTINCT qid FROM catalog WHERE system != ? AND dumped IN (1, 2)",
                                             (system_id,))}
    if bootleg:
        taken = {q for q, _ in found.values()}
        own, hits = names.join([c for c in cat if c["qid"] not in taken and c["qid"] not in elsewhere], bootleg)
        by_id = {r["id"]: r for r in bootleg}
        found.update({i: (own[gi]["qid"], how) for i, (gi, how) in hits.items() if _own_game(by_id[i], own[gi])})

    qid = {i: found.get(i, (None, "")) for i in titles}
    work_qid: dict[int, str] = {}  # the best known, when two are
    with store.connect() as db:
        said = corrections.apply_joins(db, system_id, qid, work_qid)
    # A catalogue game no dump joined whose label is a joined game's name is its broader item. Its
    # aliases are not: "Super Mario Bros. 2" is one of The Lost Levels', which the NES never had.
    keys: dict[str, set[int]] = collections.defaultdict(set)  # a joined game's name key -> its ids
    for i, t in titles.items():
        if qid[i][0] and qid[i][1] != "correction":  # a correction says which item it is, and no more
            for k, _ in t["names"]:  # a prototype's: none
                keys[k].add(i)
    has = {q for q, _ in qid.values() if q}
    for g in sorted(games, key=lambda g: (-(g["links"] or 0), g["qid"])):
        if g["qid"] not in has and g["kind"] != "unreleased":
            for i in keys.get(names.name_key(g["label"]), ()):
                work_qid.setdefault(i, g["qid"])

    part_qid = {}
    for p in parts:
        own = by_grp.get(clones._group_key(p["name"])) if p["name"] else None
        if own is not None:
            part_qid[(p["title"], p["name"])] = qid[own][0]
        else:
            hit = joined.get(("part", p["title"], p["name"]))
            part_qid[(p["title"], p["name"])] = games[hit[0]]["qid"] if hit else None
    one = has | set(work_qid.values())
    two = {q for q in part_qid.values() if q} - one
    marks = {c["qid"]: 1 if c["qid"] in one else 2 if c["qid"] in two else 0 for c in cat}

    with store._write_lock, store.connect() as db:
        db.executemany("UPDATE titles SET qid=?, work_qid=?, how=? WHERE id=?",
                       [(qid[i][0], work_qid.get(i), qid[i][1], i) for i, t in titles.items()
                        if (t["qid"], t["work_qid"], t["how"]) != (qid[i][0], work_qid.get(i), qid[i][1])])
        db.executemany("UPDATE title_parts SET qid=? WHERE title=? AND name=?",
                       [(q, t, n) for (t, n), q in part_qid.items()])
        db.executemany("UPDATE catalog SET dumped=? WHERE system=? AND qid=?",
                       [(marks[c["qid"]], system_id, c["qid"]) for c in cat if c["dumped"] != marks[c["qid"]]])
        db.execute("UPDATE dump_state SET linked_at = ? WHERE system = ?", (now, system_id))
        corrections.apply(db, system_id)
        corrections.write_states(db, said)

    # For review: the games Wikidata files here that no dump backs, and how many of them are dumped
    # on another system (filed under a platform they didn't come out on, or a sibling's: the Game Boy's).
    none = {c["qid"] for c in cat if marks[c["qid"]] == 0 and (c["kind"] or "") not in names.CATALOG_SKIP}
    elsewhere &= none
    counts = {"titles": len(titles), "joined": sum(1 for q, _ in qid.values() if q), "dumped": len(one),
              "compilation": len(two), "none": len(none), "elsewhere": len(elsewhere), "catalog": len(cat)}
    store.log("history", f"Dump lists for {systems.display(system_id)}: no known dump for {len(none):,} of its "
              f"{len(cat):,} Wikidata games ({len(elsewhere):,} of them dumped on another system); "
              f"{counts['joined']:,} of its {len(titles):,} dumped games joined Wikidata")
    return counts



# -- names for search ------------------------------------------------------------------------------

def kept(store, system_id: str) -> bool:
    """Whether the system's games come from its dump lists: trusted, and its lists read with dumps."""
    if not trusted(system_id):
        return False
    state = store.one("SELECT count FROM dump_state WHERE system=?", (system_id,))
    return bool(state and state["count"])


# Games of these kinds are no game to search for: every dump a prototype, a demo, or no game at all,
# or a hack (as only a correction says: the lists keep none).
UNSEARCHED = ("proto", "demo", "not_game", "hack")


def search_names(store, system_id: str, recs: list[dict] | None = None) -> list[dict]:
    """The system's names for search (known_names, names.refresh) from its games in the dump lists:
    one row per name a game was sold under, as names.collapse gives the rdb's, with ``qid`` the
    Wikidata game it joined (``link``) and ``title_id`` the game. A game still in the lists, of a
    kind sold (not ``UNSEARCHED``: no promotional or cheat disc, ``named``); its names are its
    dumps' (``_names``), each with the languages and size of the dumps that carry it.

    The rdb's records `recs`, collapsed by name, give what the lists don't: the languages fans
    translated a name into and its board's enhancement chip, and the year and makers when the game
    has none of its own. Without them those come from the names kept now, by name. Where two games
    share a name, the one Wikidata knows, then the one sold as is (not aftermarket or unlicensed),
    then the one with more dumps, then the one whose own name it is ("Bomberman GB" over "Wario
    Blast featuring Bomberman!", whose Japanese dump is named so), then by clone group keeps it: never
    by the order an install first read them in, so an install that merged a pressing gives it to the
    same game as one that read the lists itself."""
    if recs is not None:
        extra = {r["key"]: r for r in names.collapse(recs)}
    else:
        extra = {r["key"]: r for r in store.all(
            "SELECT key, year, developer, publisher, genre, fan_langs, chip, size FROM known_names "
            "WHERE system = ? AND source = 'libretro'", (system_id,))}
    marks = ",".join("?" * len(UNSEARCHED))
    titles = store.all(f"SELECT id, grp, name, year, developer, publisher, genre, kind, qid, fixed FROM titles "
                       f"WHERE system = ? AND gone_at IS NULL AND kind NOT IN ({marks})", (system_id, *UNSEARCHED))
    held: dict[int, list[dict]] = collections.defaultdict(list)
    for d in store.all("SELECT title, name, langs, size, source FROM dumps WHERE system = ?", (system_id,)):
        held[d["title"]].append(d)
    titles.sort(key=lambda t: (t["qid"] is None, t["kind"] != "", -len(held[t["id"]]), t["grp"]))
    found = []
    for t in titles:
        by_key: dict[str, dict] = {}
        if t["fixed"] != "{}" and "name" in corrections._json(t["fixed"]):  # a name a correction gave it
            by_key[names.name_key(t["name"])] = {"title": t["name"], "langs": set(), "size": collections.Counter()}
        for d in held[t["id"]]:
            if not names.parse_name(d["name"]):
                continue
            for key, title in _names([d]):
                n = by_key.setdefault(key, {"title": title, "langs": set(), "size": collections.Counter()})
                n["langs"] |= {x for x in (d["langs"] or "").split(",") if x}
                if d["size"]:
                    n["size"][d["size"]] += 1
        found.append((t, by_key))
    owner: dict[str, tuple] = {}  # a name -> how the game that keeps it ranks
    for t, by_key in found:
        own = names.name_key(t["name"])
        for key in by_key:
            r = (t["qid"] is None, t["kind"] != "", -len(held[t["id"]]), own != key, t["grp"])
            if key not in owner or r < owner[key]:
                owner[key] = r
    out = []
    for t, by_key in found:
        for key, n in by_key.items():
            if owner[key][-1] != t["grp"]:
                continue
            e = extra.get(key) or {}
            langs = ",".join(sorted(n["langs"]))
            fan = sorted({x for x in (e.get("fan_langs") or "").split(",") if x} - n["langs"])
            out.append({"key": key, "title": n["title"], "year": t["year"] or e.get("year"),
                        **{f: t[f] or e.get(f) or "" for f in ("developer", "publisher", "genre")},
                        "langs": langs, "fan_langs": ",".join(fan), "chip": e.get("chip") or "",
                        "size": n["size"].most_common(1)[0][0] if n["size"] else e.get("size"),
                        "qid": t["qid"], "title_id": t["id"]})
    return out


def unlisted(store, system_id: str, q: str = "") -> list[dict]:
    """The games the dump lists say came out on the system that joined no Wikidata game: sold
    (no ``titles.kind``: no promotional or cheat disc, ``named``), still in the lists, by name. Each
    is ``{name, sort_name, year, developer, publisher, genre, langs, sha1, ref}``, ``langs`` every
    language its dumps were sold in ("en,ja"), ``sha1`` the least of its dumps' and ``ref`` its page's
    key (``ref``). `q` keeps the games whose name holds it; games you passed on (not_interested) and
    games you have (a library file is one of their dumps: ``owned_titles``) are left out. A system
    page lists them under the Wikidata games (app.dump_only)."""
    args: list = [system_id]
    where = ""
    if q.strip():
        where = " AND t.name LIKE ? ESCAPE '\\'"
        args.append(f"%{match.literal(q.strip())}%")
    # Subqueries, not a join grouped by title, which SQLite plans over every system's titles (12 ms, not 3, on the NES).
    rows = store.all(f"""SELECT t.id, t.name, t.sort_name, t.year, t.developer, t.publisher, t.genre,
                                (SELECT GROUP_CONCAT(d.langs) FROM dumps d WHERE d.title = t.id) AS langs,
                                (SELECT MIN(d.sha1) FROM dumps d WHERE d.title = t.id) AS sha1
                         FROM titles t WHERE t.system = ? AND t.kind = '' AND t.gone_at IS NULL
                         AND (t.qid IS NULL OR (t.how = 'correction' AND NOT EXISTS (
                              SELECT 1 FROM catalog c WHERE c.system = t.system AND c.qid = t.qid))){where}
                         AND t.id NOT IN (SELECT d.title FROM not_interested n
                                          JOIN dumps d ON d.system = n.system AND d.sha1 = n.sha1
                                          WHERE n.system = ?){adult.title_sql(store, "t")}
                         ORDER BY t.sort_name, t.id""", [*args, system_id])
    have = owned_titles(store, system_id)
    rows = [r for r in rows if r["id"] not in have]
    for r in rows:
        del r["id"]
        r["name"] = names.display(r["name"])
        r["langs"] = ",".join(sorted({x for x in (r["langs"] or "").split(",") if x}))
        r["ref"] = ref(r["sha1"])
    return rows


# -- a game's page ---------------------------------------------------------------------------------

# A dump-only game's page is #/item/<system>/d-<the first 12 or more of any of its dumps' sha1>: every
# dump of a game names it, on every install, whatever the clone lists did since. Liner Notes links
# by the least sha1 of the game's dumps (``ref``).
REF_RE = re.compile(r"d-([0-9a-f]{12,40})")
# A page tells these apart from the game as sold: "plus 2 prototypes and a demo".
UNSOLD = {"proto": "proto", "beta": "proto", "demo": "demo", "addon": "addon"}
# The regions a page lists first, then the rest by name.
PAGE_REGIONS = {"world": 0, "usa": 1, "europe": 2, "japan": 3}
SOURCE_NAMES = {"no-intro": "No-Intro", "redump": "Redump", "mame": "MAME"}


def ref(sha1: str) -> str:
    """A dump-only game's page key from one of its dumps' sha1: 'd-0f3a91c2b7de'."""
    return "d-" + sha1[:12]


def resolve(store, system_id: str, key: str) -> dict | None:
    """The game (its ``titles`` row) one of whose dumps on the system a page key names, or None.
    Dumps that left the lists are not kept, so neither is their key."""
    m = REF_RE.fullmatch((key or "").strip().lower())
    if not m:
        return None
    p = m.group(1)
    return store.one("SELECT t.* FROM dumps d JOIN titles t ON t.id = d.title "
                     "WHERE d.system = ? AND d.sha1 >= ? AND d.sha1 < ? ORDER BY d.sha1 LIMIT 1",
                     (system_id, p, p + "g"))  # 'g' sorts after every hex digit


def sha1s(store, title_id: int) -> list[str]:
    """Every sha1 of a game's dumps, least first (the first names its page)."""
    return [r["sha1"] for r in store.all("SELECT sha1 FROM dumps WHERE title = ? ORDER BY sha1", (title_id,))]


def _title(name: str) -> str:
    """A dump's name as a game's: tags cut, "Legend of Zelda, The" turned round."""
    return names.display(names.CUT_RE.split(name, maxsplit=1)[0].strip()) or name


def releases(ds: list[dict], name: str, also: tuple[str, ...] = ()) -> dict:
    """What a game's dumps say of where it came out, for its page: ``regions`` (World, USA, Europe,
    Japan, then by name), ``releases`` one row per region with the names it went by there other
    than `name` and `also` (its games' own) and the serials of its discs, ``unsold`` how many dumps are prototypes, demos
    and add-ons, ``count`` the dumps and ``sources`` the lists they come from."""
    own = {names.name_key(n) for n in (name, *also)}
    rows: dict[str, dict] = {}
    unsold: collections.Counter = collections.Counter()
    for d in ds:
        f = set((d["flags"] or "").split())
        other = sorted({UNSOLD[x] for x in f if x in UNSOLD})
        if other:
            unsold[other[0]] += 1
            continue
        title = _title(d["name"])
        for r in (x.strip() for x in (d["region"] or "").split(",")):
            if not r:
                continue
            row = rows.setdefault(r, {"region": r, "names": [], "serials": []})
            if names.name_key(title) not in own and title not in row["names"]:
                row["names"].append(title)
            for s in (x.strip() for x in (d["serial"] or "").split(",")):
                if s and s not in row["serials"]:
                    row["serials"].append(s)
    out = sorted(rows.values(), key=lambda r: (PAGE_REGIONS.get(r["region"].lower(), 9), r["region"]))
    return {"regions": [r["region"] for r in out], "releases": out, "unsold": dict(unsold), "count": len(ds),
            "sources": sorted({SOURCE_NAMES.get(d["source"], d["source"]) for d in ds})}


def facts(store, system_id: str, name: str, qid: str | None = None, title_id: int | None = None) -> dict | None:
    """What the dump lists say of a game on a system, for its page: the Wikidata game `qid` (the
    games joined to it, or whose broader item it is), or one game, `title_id`. ``releases``' rows,
    with ``year`` the earliest the rdb gives for its dumps here (the year on this system, where the
    catalogue's is the first on any), ``on`` the compilations here that carry it ({name, qid, ref})
    and ``parts`` the games a compilation carries ({name, qid, ref}). None when the lists say nothing."""
    if qid:
        ts = store.all("SELECT * FROM titles WHERE system = ? AND qid = ? AND gone_at IS NULL "
                       "UNION SELECT * FROM titles WHERE system = ? AND work_qid = ? AND gone_at IS NULL",
                       (system_id, qid, system_id, qid))
    else:
        ts = store.all("SELECT * FROM titles WHERE id = ? AND system = ?", (title_id, system_id))
    ids = [t["id"] for t in ts]
    marks = ",".join("?" * len(ids))
    ds = store.all(f"SELECT name, region, serial, flags, source FROM dumps WHERE title IN ({marks})", ids) if ids else []
    on = store.all("""SELECT t.name, t.qid, (SELECT MIN(d.sha1) FROM dumps d WHERE d.title = t.id) AS sha1
                      FROM title_parts p JOIN titles t ON t.id = p.title
                      WHERE p.qid = ? AND t.system = ? AND t.gone_at IS NULL ORDER BY t.sort_name""",
                   (qid, system_id)) if qid else []
    parts = store.all(f"SELECT name, qid FROM title_parts WHERE title IN ({marks}) ORDER BY name", ids) if ids else []
    if not ds and not on:
        return None
    for p in parts:  # a game on it with no Wikidata game may have dumps of its own here
        own = None if p["qid"] else store.one(
            "SELECT (SELECT MIN(d.sha1) FROM dumps d WHERE d.title = t.id) AS sha1 FROM titles t "
            "WHERE t.system = ? AND t.grp = ? AND t.gone_at IS NULL", (system_id, clones._group_key(p["name"])))
        p["sha1"] = own["sha1"] if own else None
    sold = [t["year"] for t in ts if t["year"] and t["kind"] not in ("proto", "demo")]
    link = lambda r: {"name": names.display(r["name"]), "qid": r["qid"],  # noqa: E731
                      "ref": ref(r["sha1"]) if r.get("sha1") and not r["qid"] else None}
    return {**releases(ds, name, tuple(t["name"] for t in ts)), "year": min(sold) if sold else None,
            "on": [link(r) for r in on], "parts": [link(p) for p in parts]}


def of_file(store, key: str) -> int | None:
    """The game (``titles.id``) a library file is by its sha1, while the file is as the library last
    read it, or a MAME machine's by its file's name; None when its hashes weren't read or name no
    dump by sha1."""
    g = store.one("SELECT system, path FROM games WHERE key = ?", (key,))
    if g and g["system"] in FROM_MAME:
        r = store.one("SELECT title FROM dumps WHERE system = ? AND sha1 = ?",
                      (g["system"], machine_sha(machine(g["path"]))))
        return r["title"] if r else None
    r = store.one("""SELECT d.title FROM cartridge c JOIN games g ON g.key = c.key
                     JOIN dumps d ON d.system = g.system AND d.sha1 = c.sha1
                     WHERE c.key = ? AND c.size = g.size AND c.mtime = g.mtime""", (key,))
    return r["title"] if r else None


def owned(store, system_id: str, title_id: int) -> str | None:
    """The key of a library file on the system that is one of the game's dumps (``find``'s rule:
    by sha1, else by the crc32 and size of the file or its body; a MAME machine's by the file's
    name), or None."""
    ds = store.all("SELECT sha1, crc32, size, title FROM dumps WHERE title = ?", (title_id,))
    if system_id in FROM_MAME:
        shas = {d["sha1"] for d in ds}
        return next((r["key"] for r in store.all("SELECT key, path FROM games WHERE system = ? AND hidden = 0 "
                                                 "ORDER BY sort_name, key", (system_id,))
                     if machine_sha(machine(r["path"])) in shas), None)
    by_crc: dict[tuple, list[dict]] = collections.defaultdict(list)
    for d in ds:
        if d["crc32"]:
            by_crc[(d["crc32"], d["size"])].append(d)
    index = ({d["sha1"]: d for d in ds}, by_crc)
    rows = store.all("SELECT c.key, c.sha1, c.facts FROM cartridge c JOIN games g ON g.key = c.key "
                     "WHERE g.system = ? AND g.hidden = 0 AND c.sha1 IS NOT NULL AND c.size = g.size "
                     "AND c.mtime = g.mtime ORDER BY g.sort_name, g.key", (system_id,))
    hit = next((r["key"] for r in rows if r["sha1"] in index[0]), None)
    if hit or not by_crc:
        return hit
    crcs = {c for c, _ in by_crc}
    for r in rows:
        if not any(c in (r["facts"] or "") for c in crcs):  # read only the few that might be
            continue
        try:
            got = json.loads(r["facts"] or "{}")
        except ValueError:
            continue
        if isinstance(got, dict) and _match(index, None, got):
            return r["key"]
    return None


def owned_titles(store, system_id: str) -> set[int]:
    """The games (``titles.id``) on the system a library file is one of the dumps of, by ``owned``'s
    rule, for the lists that leave out what you have. Reads the database only."""
    if system_id in FROM_MAME:
        shas = {machine_sha(machine(r["path"])) for r in store.all(
            "SELECT path FROM games WHERE system = ? AND hidden = 0", (system_id,))}
        return {r["title"] for r in store.all("SELECT sha1, title FROM dumps WHERE system = ?", (system_id,))
                if r["sha1"] in shas}
    rows = store.all("""SELECT c.facts, d.title FROM cartridge c JOIN games g ON g.key = c.key
                        LEFT JOIN dumps d ON d.system = g.system AND d.sha1 = c.sha1
                        WHERE g.system = ? AND g.hidden = 0 AND c.sha1 IS NOT NULL AND c.size = g.size
                        AND c.mtime = g.mtime""", (system_id,))
    out = {r["title"] for r in rows if r["title"] is not None}
    wanted: list[dict] = []
    for r in rows:
        if r["title"] is None:  # a header the lists leave out: by the crc32 of its whole or its body
            try:
                got = json.loads(r["facts"] or "{}")
            except ValueError:
                continue
            if isinstance(got, dict):
                wanted.append(got)
    crcs = sorted({f[c] for f in wanted for c in ("crc32", "headerless_crc32") if isinstance(f.get(c), str)})
    by_crc: dict[tuple, list[dict]] = collections.defaultdict(list)
    for i in range(0, len(crcs), 500):
        part = crcs[i:i + 500]
        for d in store.all(f"SELECT crc32, size, title FROM dumps WHERE system = ? AND crc32 IN "
                           f"({','.join('?' * len(part))})", (system_id, *part)):
            by_crc[(d["crc32"], d["size"])].append(d)
    for f in wanted:
        d = _match(({}, by_crc), None, f)
        if d is not None:
            out.add(d["title"])
    return out


# -- naming library files by their hashes ----------------------------------------------------------

# How a game joined Wikidata (titles.how) firmly enough that its dumps name the item a library file
# is: by its label or an alias, or as a correction says. A join by a name in another language or by
# its main title alone is looser, and leaves a file to its name when the name finds an item (``chosen``).
FIRM = ("label", "alias", "correction")


def _index(store, system_id: str) -> tuple[dict, dict]:
    """The system's dumps, with their game: by sha1, and by (crc32, size)."""
    rows = store.all("SELECT d.sha1, d.crc32, d.size, d.name, d.source, d.title, t.qid, t.work_qid, t.how "
                     "FROM dumps d JOIN titles t ON t.id = d.title WHERE d.system = ? AND t.gone_at IS NULL",
                     (system_id,))
    by_crc: dict[tuple, list[dict]] = collections.defaultdict(list)
    for r in rows:
        if r["crc32"]:
            by_crc[(r["crc32"], r["size"])].append(r)
    return {r["sha1"]: r for r in rows}, by_crc


def _match(index: tuple[dict, dict], sha1: str | None, facts: dict) -> dict | None:
    """The dump a file is: by its sha1, else by the crc32 and size of the whole file or of its body
    (a header the lists leave out: iNES, a copier's, a byte-swapped N64 file's order), when that
    names one game."""
    by_sha, by_crc = index
    if sha1 and sha1 in by_sha:
        return by_sha[sha1]
    for crc, size in (("crc32", "size"), ("headerless_crc32", "headerless_size")):
        hits = by_crc.get((facts.get(crc), facts.get(size))) if facts.get(crc) else None
        if hits and len({h["title"] for h in hits}) == 1:
            return hits[0]
    return None


def find(store, system_id: str, facts: dict) -> dict | None:
    """The verified dump a file's cartridge.describe names on the system: {sha1, name, source, title,
    qid, work_qid, how}, or None."""
    if not facts.get("crc32"):
        return None
    return _match(_index(store, system_id), facts.get("sha1"), facts)


def identify(store, system_id: str) -> dict[str, dict]:
    """{game key: its dump (as ``find``)} for the system's library files whose hashes were read
    (the cartridge table) while the file is as the library last read it, and are a verified dump's;
    on the Arcade and the Neo Geo, the files named for a MAME machine kept (``machine``). Reads the
    database only: nothing is hashed here."""
    if system_id in FROM_MAME:
        by_sha = _index(store, system_id)[0]
        return {g["key"]: by_sha[s] for g in store.all("SELECT key, path FROM games WHERE system = ?", (system_id,))
                if (s := machine_sha(machine(g["path"]))) in by_sha}
    rows = store.all("SELECT c.key, c.sha1, c.facts FROM cartridge c JOIN games g ON g.key = c.key "
                     "WHERE g.system = ? AND c.sha1 IS NOT NULL AND c.size = g.size AND c.mtime = g.mtime",
                     (system_id,))
    if not rows:
        return {}
    index = _index(store, system_id)
    if not index[0]:
        return {}
    out = {}
    for r in rows:
        d = index[0].get(r["sha1"])
        if d is None:  # only then are its other hashes read
            try:
                facts = json.loads(r["facts"] or "{}")
            except ValueError:
                continue
            d = _match(index, None, facts if isinstance(facts, dict) else {})
        if d is not None:
            out[r["key"]] = d
    return out


def of_key(store, key: str) -> dict | None:
    """The verified dump one library file is, as ``identify`` finds it ({sha1, name, source, title,
    qid, work_qid, how}), or None: by its sha1, else the crc32 and size of its whole or its body,
    while the file is as the library last read it; a MAME machine's by its file's name. Reads only
    the rows that might be it."""
    g = store.one("SELECT system, path, size, mtime FROM games WHERE key = ?", (key,))
    if not g:
        return None
    base = ("SELECT d.sha1, d.crc32, d.size, d.name, d.source, d.title, t.qid, t.work_qid, t.how "
            "FROM dumps d JOIN titles t ON t.id = d.title WHERE d.system = ? AND t.gone_at IS NULL")
    if g["system"] in FROM_MAME:
        return store.one(base + " AND d.sha1 = ?", (g["system"], machine_sha(machine(g["path"]))))
    c = store.one("SELECT sha1, facts FROM cartridge WHERE key = ? AND sha1 IS NOT NULL AND size = ? AND mtime = ?",
                  (key, g["size"], g["mtime"]))
    if not c:
        return None
    hit = store.one(base + " AND d.sha1 = ?", (g["system"], c["sha1"]))
    if hit:
        return hit
    try:
        facts = json.loads(c["facts"] or "{}")
    except ValueError:
        return None
    if not isinstance(facts, dict):
        return None
    crcs = [facts[k] for k in ("crc32", "headerless_crc32") if isinstance(facts.get(k), str)]
    if not crcs:
        return None
    by_crc: dict[tuple, list[dict]] = collections.defaultdict(list)
    for d in store.all(base + f" AND d.crc32 IN ({','.join('?' * len(crcs))})", (g["system"], *crcs)):
        by_crc[(d["crc32"], d["size"])].append(d)
    return _match(({}, by_crc), None, facts)


def chosen(dump: dict | None, best: str | None) -> str | None:
    """The Wikidata game a library file is, by its dump, given the item its name found (`best`, or
    None): the dump's game's item when it joined firmly (FIRM), or when the name found nothing; the
    name's own when it found the dump's game or its broader item. None leaves the file to its name:
    its dump's game joined no item, or joined loosely and the name found one."""
    if not dump or not dump["qid"]:
        return None
    if best and best in (dump["qid"], dump["work_qid"]):
        return best
    if dump["how"] in FIRM or best is None:
        return dump["qid"]
    return None


def settled(dump: dict | None, qid: str | None, method: str) -> bool:
    """Whether a file's match (`qid` and `method`, matches') already says what its dump does
    (``chosen``), so that matching only what is new leaves it."""
    if not dump or not dump["qid"]:
        return method != "dump"
    if qid and qid in (dump["qid"], dump["work_qid"]):
        return method == "dump"
    return method != "dump" and qid is not None and dump["how"] not in FIRM
