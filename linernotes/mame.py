"""The arcade's dump list: MAME's list of machines, read as the games that came out in arcades.

No-Intro and Redump list no arcade boards; MAME does. Each release's ``-listxml`` (the
``mame0NNNlx.zip`` needs.py downloads for the controls) names every machine MAME knows, the
romsets it dumped: parents and their clones, with a year, a maker and flags for BIOS, devices and
mechanical machines. needs.read_mame reads it in one pass for both, only when MAME published a
new release, and hands the machines kept here (``machine``) to ``keep``, which writes them as the
Arcade's and Neo Geo's ``dumps`` and ``titles`` (dumps.py): a parent is a game, its clones are
more dumps of it (a region's set, a revision, a licensee's). dumps.link then joins them to the
Wikidata catalogue as it does a console's.

Most of MAME is no arcade game. What counts, from the list alone (it has no genres), with the
counts of the 0.289 list of 50,368 machines:

- **Runnable, not a BIOS or a device** (7,398 are not).
- **Not mechanical**: pinball tables, slot and fruit machines with reels, medal pushers (15,851).
- **A screen it draws on** (``display`` raster or vector): LCD and VFD handhelds, chess
  computers and other screenless machines are left out (5,644).
- **A coin slot** (``input coins``): consoles, computers, calculators, TV plug-and-plays and
  terminals take none (5,349). Boards whose games MAME runs too little of to know their coin slot
  are named in ``BOARDS``: Namco's System 246 and 256, Triforce, Lindbergh, Konami's Python 2,
  where Tekken 4, Time Crisis 3 and Mario Kart Arcade GP are.
- **No gambling** (4,148): a gambling control (poker and slot panels, betting buttons), a maker
  of nothing else (``GAMBLING_MAKERS``, MAME's folders for fruit machine and casino makers), or a
  name that says so (``GAMBLING_RE``: slots, poker, keno, bingo, pachinko, Japan's token-paying
  medal games).
- **No utility** (``NOT_GAME_RE``): firmware updaters, test ROMs, multigame kits, the Neo Geo's
  cabinets (64).
- **No bootleg or hack** (``BOOTLEG_RE``, the name or maker): 1,605, among them console games
  bootlegged onto arcade boards ("Bare Knuckle II (bootleg of Mega Drive version)"). A clone of a
  game left out is left out with it.

That leaves 4,698 games and 5,604 clones on the Arcade, 155 of the games the Neo Geo's. A Neo
Geo game is one whose romset runs on the ``neogeo`` BIOS; the Arcade has those too, since they
were sold to arcades first.

A machine is a dump with no hash of its own: its romset has many files. Its ``sha1`` is the
sha1 of ``mame/<its name>``: the same on every install, so a dump-only game's page
(#/item/arcade/d-...) names it everywhere, and a library file named for its machine
(``sf2.zip``) is that dump (dumps.identify).
"""

from __future__ import annotations

import collections
import re

from . import dumps, library, names

SYSTEMS = dumps.FROM_MAME
NEO_GEO_BIOS = "neogeo"
# Arcade boards whose games MAME doesn't yet run well enough to know their coin slot.
BOARDS = frozenset({"sys246", "sys256", "triforce", "lindbios", "kpython", "systemy2"})
# MAME's source folders for makers of fruit machines, slots and video poker only.
GAMBLING_MAKERS = frozenset({"aristocrat", "barcrest", "bfm", "igt", "jpm", "maygay"})
GAMBLING_RE = re.compile(r"\b(slots?|poker|keno|black ?jack|roulette|bingo|pull tabs|casino|jackpot|gambling"
                         r"|pachinko|pachislot|pachi-slot|fruit machine|lottery|cherry master|reels?|medal)\b", re.I)
NOT_GAME_RE = re.compile(r"\b(updater|firmware|diagnostics?|set chip|clear eeprom|test rom|test program|v?bios"
                         r"|multigame|multi-game|\d+ ?in ?1|development board)\b|^Neo-Geo MV-", re.I)
# "(bootleg?)" is MAME unsure, and its clones are the real thing (Empire City: 1931); a maker's
# "Official Hack" is a release.
BOOTLEG_RE = re.compile(r"\b(bootleg|hack)\b(?!\?)", re.I)
OFFICIAL_RE = re.compile(r"\bofficial hack\b", re.I)
# How MAME names a region in a set's tags ("(World 910522)", "(US set 1)", "(Japan, prototype)").
REGIONS = {"world": "World", "us": "USA", "usa": "USA", "america": "USA", "japan": "Japan", "europe": "Europe",
           "euro": "Europe", "asia": "Asia", "korea": "Korea", "taiwan": "Taiwan", "hong kong": "Hong Kong",
           "china": "China", "brazil": "Brazil", "spain": "Spain", "italy": "Italy", "germany": "Germany",
           "france": "France", "uk": "UK", "oceania": "Oceania", "australia": "Australia",
           "argentina": "Argentina", "mexico": "Mexico", "canada": "Canada", "russia": "Russia"}
UNSOLD_TAGS = (("prototype", "proto"), ("proto", "proto"), ("location test", "proto"), ("beta", "beta"),
               ("demo", "demo"))


def machine(el) -> dict | None:
    """What is kept of one ``machine`` element of the list: {name, parent, bios, desc, year,
    maker, why}, ``why`` empty for a game and else the reason it is none (``why``); None for a
    machine with no name."""
    name = (el.get("name") or "").lower()
    if not name:
        return None
    inp = el.find("input")
    m = {"name": name, "parent": (el.get("cloneof") or "").lower(), "bios": (el.get("romof") or "").lower(),
         "desc": " ".join((el.findtext("description") or name).split()), "year": el.findtext("year") or "",
         "maker": " ".join((el.findtext("manufacturer") or "").split())}
    m["why"] = why(el.attrib, m, folder=(el.get("sourcefile") or "").split("/")[0],
                   screens={d.get("type") for d in el.findall("display")},
                   coins=inp.get("coins") if inp is not None else None,
                   controls={c.get("type") for c in inp.findall("control")} if inp is not None else set())
    return m


def why(attrs: dict, m: dict, folder: str, screens: set, coins: str | None, controls: set) -> str:
    """'' for an arcade game; else system, mechanical, screen, coins, gambling, utility or bootleg."""
    if attrs.get("isbios") == "yes" or attrs.get("isdevice") == "yes" or attrs.get("runnable") == "no":
        return "system"
    if attrs.get("ismechanical") == "yes":
        return "mechanical"
    if not screens & {"raster", "vector"}:
        return "screen"
    if not (coins or "").isdigit() or int(coins) < 1:
        if m["bios"] not in BOARDS:
            return "coins"
    if "gambling" in controls or folder in GAMBLING_MAKERS or GAMBLING_RE.search(m["desc"]):
        return "gambling"
    if NOT_GAME_RE.search(m["desc"]):
        return "utility"
    if (BOOTLEG_RE.search(m["desc"]) and not OFFICIAL_RE.search(m["desc"])) or BOOTLEG_RE.search(m["maker"]):
        return "bootleg"
    return ""


def region(desc: str) -> str:
    """The regions a set's tags name, as the dump lists write them: 'Japan', 'World', 'USA, Japan'."""
    out: list[str] = []
    for tag in names.TAGS_RE.findall(desc):
        for part in tag.split(","):
            words = part.strip().lower().replace("/", " ").split()
            for n in (2, 1):
                r = REGIONS.get(" ".join(words[:n]))
                if r and len(words) >= n:
                    if r not in out:
                        out.append(r)
                    break
    return ", ".join(out)


def flags(desc: str) -> str:
    """What a set's tags say it is beside the game as sold: proto (a prototype, a location test),
    beta or demo; space-separated, as a DAT dump's (dumps.flags)."""
    out = set()
    for tag in names.TAGS_RE.findall(desc):
        for part in tag.split(","):
            p = part.strip().lower()
            for start, flag in UNSOLD_TAGS:
                if p.startswith(start):
                    out.add(flag)
                    break
    return " ".join(sorted(out))


def _year(y: str) -> int | None:
    return int(y) if re.fullmatch(r"(19|20)\d\d", y or "") else None


def _maker(maker: str) -> str:
    """'Namco (Midway license)' as 'Namco'; MAME's '<unknown>' as nothing."""
    out = re.sub(r"\s*\([^)]*\)", "", maker).strip()
    return "" if out.startswith("<") else out


def titles(machines: list[dict], system_id: str) -> list[dict]:
    """The games MAME's machines are on a system (the Arcade, or the Neo Geo's share of it), as
    dumps.group gives a console's: one per parent kept, its clones kept as more of its dumps (the
    parent first), its name a set's sold worldwide, in America or in Europe, else the parent's, its
    year the earliest of its sets'."""
    kept = {m["name"]: m for m in machines if not m["why"]}
    family: dict[str, list[dict]] = collections.defaultdict(list)
    for m in kept.values():
        top = m["parent"] or m["name"]
        if top in kept and not kept[top]["parent"]:  # a clone of a machine left out goes with it
            family[top].append(m)
    out = []
    for top, ms in family.items():
        head = kept[top]
        if system_id == "neogeo" and head["bios"] != NEO_GEO_BIOS:
            continue
        ds = []
        for m in sorted(ms, key=lambda m: (m["name"] != top, m["name"])):
            reg = region(m["desc"])
            ds.append({"sha1": dumps.machine_sha(m["name"]), "name": m["desc"], "crc32": None, "size": None,
                       "serial": "", "region": reg,
                       "langs": ",".join(sorted(names.languages(f"x ({reg})")[0])) if reg else "",
                       "flags": flags(m["desc"]), "source": "mame"})
        # MAME's parent is the set it takes for the original: it names the game unless a set sold
        # worldwide, in America or in Europe does (Puck Man's clones are Pac-Man, but also Abscam).
        best = min(ds, key=lambda d: (*dumps._best(d)[:2], d is not ds[0], d["name"]))
        name = names.display(names.CUT_RE.split(best["name"], maxsplit=1)[0].strip() or best["name"])
        years = [y for m in ms if (y := _year(m["year"]))]
        out.append({"grp": top, "name": name, "sort_name": library.sort_key(name),
                    "year": min(years) if years else None, "month": None, "developer": _maker(head["maker"]),
                    "publisher": "", "genre": "", "kind": dumps._kind(ds, best, []), "dumps": ds, "parts": []})
    return out


def keep(store, machines: list[dict], release: str) -> dict[str, int]:
    """Write the machines as the Arcade's and the Neo Geo's games (dumps._keep), each system's
    marked read from `release`; dumps.link joins them at the next names pass. {system: games}."""
    out = {}
    for sid in SYSTEMS:
        ts = titles(machines, sid)
        dumps._keep(store, sid, ts, {"mame": release})
        out[sid] = len(ts)
    return out
