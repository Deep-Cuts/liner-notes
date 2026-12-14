"""Whole-system ROM sets: for the cartridge systems Usenet carries only as one archive of every
game, fetch the set once, merge it into the library, and delete it.

The merge leaves nothing behind but the games the library lacked, one copy each, as the library
was curated (2026-12-10 and 11):

- Every ROM is checked against the system's No-Intro DAT by CRC: one the DAT doesn't know (a bad
  dump, an overdump, a GoodTools hack or trainer) is left out.
- Prototypes, betas, demos, samples, pirates, homebrew, aftermarket games, hacks, BIOS files and
  Sachen's unlicensed games are left out.
- Of a game's versions, one is kept: one in a language you read; an original over a re-release
  (Virtual Console, collections); USA, then World, then Europe, then others, then Japan; the
  latest revision.
- A game whose versions are in no language you read (Settings) is left out.
- A game the library has is left alone: by its title, by any region's title for it (Retool's
  clone lists, clones.py), or by the same Wikidata item. A verified dump is never replaced, and a
  save beside a ROM is never orphaned. The set's own versions of one game are one game the same way, and a
  compilation of games the library has is had.
- A dump no name list or catalogue knows anything of (no year, maker or Wikidata item) is taken
  for homebrew or a utility and left out, as is one Wikidata calls homebrew, a hack, a bootleg,
  unreleased or an accessory, or Retool files under applications, demos or BIOS.
- The kept ROM takes its No-Intro name and the extension the library's folder uses.
- A game the library has only as a dump no DAT knows (GoodTools' names, a cracktro, a bad dump)
  gets the set's verified dump in its place, with its save, its art and its gamelist entry.

What the set brought is then deleted: the extracted archives, the download, its leftovers.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import cartridge, clones, names, systems


@dataclass(frozen=True)
class RomSet:
    id: str
    systems: tuple[str, ...]
    # Releases to fetch, best first; each is one or more parts (Usenet titles) fetched together.
    releases: tuple[tuple[str, ...], ...]
    note: str = ""


SETS: tuple[RomSet, ...] = (
    RomSet("nes", ("nes",), (("Roms.GoodNES.Nintendo.Entertainment.System.V3.14.Complete.GoodMerged.Roms-OneUp",),),
           "GoodNES 3.14"),
    RomSet("snes", ("snes",), ((
        "Roms.Goodsnes.Nintendo.Super.NES.Famicom.V2.04.Roms.0.to.F-oNePiEcE",
        "Roms.Goodsnes.Nintendo.Super.NES.Famicom.V2.04.Roms.G.to.R-oNePiEcE",
        "Roms.Goodsnes.Nintendo.Super.NES.Famicom.V2.04.Roms.S.to.Z-oNePiEcE"),), "GoodSNES 2.04, in three parts"),
    RomSet("gbx", ("gb", "gbc"), (("Roms.GoodGBx.Nintendo.Gameboy.Mono.Color.V3.14.3.miss.GoodMerged.Roms-OneUp",),),
           "GoodGBx 3.14: Game Boy and Game Boy Color"),
    RomSet("gba", ("gba",), (("Roms.GoodGBA.Nintendo.Game.Boy.Advance.V3.14.Complete.GoodMerged.Roms-OneUp",),),
           "GoodGBA 3.14"),
    RomSet("megadrive", ("megadrive",), (("Sega Megadrive NoIntro Set.SlipperyJim",),
                                         ("SEGA.Mega.Drive.1041.Roms.US&EU-STELLAN",)), "No-Intro"),
    RomSet("mastersystem", ("mastersystem",), (
        ("Roms.GoodSMS.Sega.Master.System.V3.13.Complete.GoodMerged.Roms-OneUp",),
        ("Sega.Master.System.Full.Set.790.Roms-mV",)), "GoodSMS 3.13"),
    RomSet("gamegear", ("gamegear",), (("SEGA.Game.Gear.393.Roms.ALL-STELLAN",),
                                       ("Roms.GoodGG.Sega.Game.Gear.V3.13.1.miss.GoodMerged.Roms-OneUp",)), ""),
    RomSet("pcengine", ("pcengine",), (("NEC PCEngine TurboGFX16 NoIntro Set.SlipperyJim",),), "No-Intro"),
    RomSet("sega32x", ("sega32x",), (("Sega 32X Roms",),), ""),
    RomSet("colecovision", ("colecovision",), (("Coleco.ColecoVision.Full.Set.303.Roms-mV",),), ""),
    RomSet("n64", ("n64",), (("Nintendo 64 NoIntro Set.SlipperyJim",),
                             ("Roms.GoodN64.Nintendo.64.V3.14.Complete.GoodMerged.Roms-OneUp",)), "No-Intro"),
)
BY_ID = {s.id: s for s in SETS}
BIG = 2 * 1024 ** 3  # a set over this asks before it is fetched


def for_system(sid: str) -> RomSet | None:
    return next((s for s in SETS if sid in s.systems), None)


def title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", title.lower().replace("&amp;", "&"))


def pick(results: list[dict], wanted: str) -> dict | None:
    """The search result that is this release: the same title, any punctuation; the most grabbed."""
    key = title_key(wanted)
    hits = [r for r in results if title_key(str(r.get("title", ""))) in (key, key + "userimport")]
    return max(hits, key=lambda r: (r.get("grabs") or 0), default=None)


# -- judging a ROM --------------------------------------------------------------------------------

EXTRA = re.compile(r"\((?:[^)]*\b(?:Pirate|Aftermarket|Homebrew|Hack|Program|Sample|Kiosk|Debug|Demo|Beta|"
                   r"Proto|Prototype|Test)\b[^)]*)\)|\[BIOS\]|\bBIOS\b", re.I)
RERELEASE = re.compile(r"\((?:[^)]*\b(?:Virtual Console|Switch Online|Classic Mini|Mini|Collection|Evercade|"
                       r"Retro-Bit|Limited Run|Arcade Archives|GameCube|Wii|Steam|iam8bit|Sega Channel|"
                       r"Sega Ages|Genesis Mini|Mega Drive Mini|e-Reader|Capcom Town|Namco Museum|NP)\b[^)]*)\)",
                       re.I)
SACHEN = re.compile(r"sachen|thin chen|joy van|commin|hacker international", re.I)
REGION_RANK = (("usa", 0), ("world", 1), ("europe", 2), ("uk", 2), ("australia", 2), ("canada", 2))


def extra(name: str, publisher: str = "") -> str:
    """Why a No-Intro name is no game for the library, or ''."""
    if names.parse_name(name) is None or EXTRA.search(name):
        return "prototype, demo, hack or the like"
    if "(Unl)" in name and SACHEN.search(publisher or ""):
        return "Sachen"
    return ""


def rank(name: str, yours: list[str]) -> tuple:
    """Lower is better: the version of a game the library keeps."""
    tags = " ".join(t.lower() for t in names.TAGS_RE.findall(name))
    region = next((r for word, r in REGION_RANK if re.search(rf"\b{word}\b", tags)), None)
    official, _ = names.languages(name)
    if region is None:
        region = 3 if official & set(yours) else 7 if "japan" in tags else 6
    rev = re.search(r"\((?:Rev|v)\s*([0-9A-Z.]+)\)", name)
    revision = 0.0
    if rev:
        r = rev.group(1)
        revision = float(r) if re.fullmatch(r"\d+(\.\d+)?", r) else float(ord(r[0]) - 64) if r[0].isalpha() else 0.0
    english = 0 if official & set(yours) or region <= 2 and "en" in yours else 1
    return (english, 1 if RERELEASE.search(name) else 0, region, -revision, len(name), name)


# -- reading a set --------------------------------------------------------------------------------

SKIP_EXT = {".nfo", ".sfv", ".par2", ".txt", ".dat", ".xml", ".jpg", ".png", ".db", ".nzb", ".url", ".md5",
            ".sha1", ".htm", ".html", ".diz", ".srr", ".srs", ".exe", ".pdf", ".doc", ".ini"}


def seven_zip() -> str | None:
    return shutil.which("7z") or shutil.which("7zz") or shutil.which("7za")


def roms(folders: list[Path], scratch: Path):
    """Every file in the set that may be a ROM, each a path on disk (archives unpacked one at a
    time into `scratch` and cleared after), with where it came from."""
    for folder in folders:
        for dirpath, dirs, files in os.walk(folder, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for n in sorted(files):
                p = Path(dirpath) / n
                ext = p.suffix.lower()
                if p.is_symlink() or n.startswith(".") or ext in SKIP_EXT or re.search(r"\.(r\d\d|part\d+\.rar)$", n.lower()):
                    continue
                if ext in (".7z", ".zip", ".rar"):
                    yield from _unpacked(p, scratch)
                else:
                    yield p, p.name


def _unpacked(archive: Path, scratch: Path):
    out = Path(tempfile.mkdtemp(prefix="set-", dir=scratch))
    try:
        if archive.suffix.lower() == ".zip":
            try:
                with zipfile.ZipFile(archive) as z:
                    for info in z.infolist():
                        name = info.filename.replace("\\", "/")
                        if info.is_dir() or info.flag_bits & 0x1 or ".." in name.split("/") or name.startswith("/"):
                            continue
                        target = out / Path(name).name
                        with z.open(info) as src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst, 1 << 20)
            except (zipfile.BadZipFile, OSError, NotImplementedError, EOFError):
                return
        else:
            tool = seven_zip()
            if not tool:
                raise RuntimeError("7-Zip is not here to unpack the set's archives")
            # e: every member flat in one folder (no paths to follow); a password-locked archive
            # fails on the dummy password rather than asking for one.
            done = subprocess.run([tool, "e", "-y", "-bd", "-pnone", f"-o{out}", str(archive)],
                                  capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
            if done.returncode not in (0, 1):  # 1: warnings, some members still out
                return
        for p in sorted(out.iterdir()):
            if p.is_file() and not p.is_symlink() and p.suffix.lower() not in SKIP_EXT:
                yield p, f"{archive.name}/{p.name}"
    finally:
        shutil.rmtree(out, ignore_errors=True)


# -- the merge ------------------------------------------------------------------------------------

DEFAULT_EXT = {"nes": ".nes", "snes": ".sfc", "gb": ".gb", "gbc": ".gbc", "gba": ".gba", "megadrive": ".md",
               "mastersystem": ".sms", "gamegear": ".gg", "pcengine": ".pce", "sega32x": ".32x",
               "colecovision": ".col", "n64": ".z64"}


@dataclass
class Target:
    """One system the set fills: where its games go and what the library has of it."""
    sid: str
    dest: Path
    ext: str
    have_keys: set        # library_keys() of every game in the library's folder
    have_qids: set
    qid_of: dict          # names.name_key -> Wikidata item, from the name lists
    publisher_of: dict    # names.name_key -> publisher
    groups: clones.Groups = field(default_factory=clones.Groups)
    described: set | None = None  # name_keys the name lists know a year or maker of; None: unknown
    qid_for: object = None  # No-Intro name -> (Wikidata item or None, its kind, matched exactly)
    holders: dict = field(default_factory=dict)  # a library_keys() key -> the library files known by it
    weak: set = field(default_factory=set)  # library files no DAT knows: a verified dump may replace one


def library_keys(groups: clones.Groups, file_name: str, shown: str = "") -> set[str]:
    """The keys a library game is known by: its file's title, the game it is a version of, and
    the name the library shows (a scraper's, "ESWAT: City Under Siege")."""
    stem = file_name.rsplit("/", 1)[-1]
    if "." in stem and not stem.startswith("."):
        stem = stem.rsplit(".", 1)[0]
    keys = {clones.title_key(stem), groups.group(stem)}
    if shown:
        keys |= {names.name_key(shown), groups.group(shown)}
    keys.discard("")
    return keys


SAVE_EXT = (".srm", ".sav", ".eep", ".rtc", ".sra", ".fla", ".mpk")


def _xml(text: str, apos: bool = False) -> str:
    out = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return out.replace("'", "&apos;") if apos else out


def carry_over(folder: Path, old: str, new: str) -> None:
    """What belongs to the library's file `old` (its saves, its art in images/, its gamelist
    entry) moves to `new`, in the system folder `folder`. Nothing already there is overwritten."""
    so, sn = Path(old).stem, Path(new).stem
    where = folder / Path(old).parent
    for ext in SAVE_EXT:
        src, dst = where / f"{so}{ext}", where / f"{sn}{ext}"
        if src.is_file() and not dst.exists():
            src.rename(dst)
    images = folder / "images"
    if images.is_dir():
        for img in images.iterdir():
            if img.name.startswith(so + "-") and not (images / (sn + img.name[len(so):])).exists():
                img.rename(images / (sn + img.name[len(so):]))
    gl = folder / "gamelist.xml"
    from .gamelists import LOCK  # the writer of pictures and history may be at this gamelist too
    with LOCK:
        if gl.is_file():
            text = gl.read_text(encoding="utf-8")
            was = text
            for apos in (False, True):
                text = text.replace(f"<path>./{_xml(old, apos)}</path>", f"<path>./{_xml(new)}</path>")
                text = text.replace(f"./images/{_xml(so, apos)}-", f"./images/{_xml(sn)}-")
            if text != was:
                tmp = gl.with_name(gl.name + ".part")
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, gl)


def merge(rs: RomSet, folders: list[Path], targets: dict[str, Target], dats, yours: list[str],
          scratch: Path, put, replace=None) -> dict:
    """Merge a downloaded set into the library. `put(src, dest)` files one ROM, never
    overwriting. `replace(system, old, src, new)` puts the verified dump of a game in place of the
    library's one unverified copy of it (Target.weak), its save and art carried over. Returns
    {system: Counter of added, upgraded, had, language, extras}, unverified, the names added and
    upgraded ([old, new]), and the calls worth checking (skipped)."""
    defs = {sid: systems.get(sid) for sid in rs.systems}
    best: dict[tuple[str, str], tuple] = {}  # (system, game) -> (rank, name, staged path)
    langs: dict[tuple[str, str], set] = {}
    count = {sid: Counter() for sid in rs.systems}
    staging = Path(tempfile.mkdtemp(prefix="staged-", dir=scratch))
    unverified = 0
    unknown: list[str] = []  # some of the files no DAT knows, to see why
    try:
        for path, _where in roms(folders, scratch):
            hit = None
            for sid, sd in defs.items():
                facts = cartridge.describe(path, sd.header)
                name = dats.lookup(sd.dat, facts) if facts.get("crc32") else None
                if name:
                    hit = (sid, name)
                    break
            if not hit:
                unverified += 1
                if len(unknown) < 200:
                    unknown.append(path.name)
                continue
            sid, name = hit
            t = targets[sid]
            title = names.parse_name(name)
            key = names.name_key(title) if title else ""
            game = t.groups.group(name) if key else ""
            if not game or extra(name, t.publisher_of.get(key, "")) or t.groups.not_a_game(name):
                count[sid]["extras"] += 1
                continue
            official, _ = names.languages(name)
            langs.setdefault((sid, game), set()).update(official)
            r = rank(name, yours)
            old = best.get((sid, game))
            if old and old[0] <= r:
                count[sid]["extras"] += 1  # another version of a game kept
                continue
            staged = staging / f"{len(best)}-{sid}{t.ext}"
            if old:
                count[sid]["extras"] += 1
                staged = old[2]
            data = path.read_bytes()
            if sid == "n64":  # the library's N64 games are big-endian (.z64)
                order = cartridge.n64_order(data[:4])
                if order and order != "z64":
                    data = cartridge.n64_big_endian(data, order)
            staged.write_bytes(data)
            best[(sid, game)] = (r, name, staged)
        added: list[str] = []
        kin: list[list[str]] = []  # the calls a person may want to check: [name, why]
        upgraded: list[list[str]] = []
        # Best version first, so that of two picks that prove one game the better is kept.
        for (sid, game), (_r, name, staged) in sorted(best.items(), key=lambda kv: kv[1][0]):
            t = targets[sid]
            if not (names.languages(name)[0] & set(yours)):
                count[sid]["language"] += 1
                continue
            key = names.name_key(names.parse_name(name) or name)
            qid, kind, exact = t.qid_for(name) if t.qid_for else (None, "", False)
            if not qid and t.qid_of.get(key):
                qid, exact = t.qid_of[key], True  # the name list's own link
            parts = t.groups.parts(name)  # a compilation of games the library has is had
            # The same Wikidata item proves the same game only when the title matched it exactly
            # and the dump is no compilation (whose item may be one of its games').
            why = ("" if key in t.have_keys else "another region's title" if game in t.have_keys
                   else "its Wikidata item" if qid and exact and not parts and qid in t.have_qids
                   else "its games" if parts and all(p & t.have_keys for p in parts) else None)
            if why is not None:
                # The library's copy is an unverified dump (GoodTools, a cracktro, a bad dump):
                # the set's verified one takes its place.
                olds = set().union(*(t.holders.get(k, set()) for k in (key, game))) \
                    if replace and why in ("", "another region's title") else set()
                if len(olds) == 1 and olds <= t.weak:
                    old = next(iter(olds))
                    try:
                        replace(sid, old, staged, f"{name}{t.ext}")
                    except FileExistsError:
                        pass
                    else:
                        t.weak.discard(old)
                        count[sid]["upgraded"] += 1
                        upgraded.append([old, f"{name}{t.ext}"])
                        continue
                count[sid]["had"] += 1
                if why:
                    kin.append([f"{name}{t.ext}", f"had by {why}"])
                continue
            if kind or (t.described is not None and key not in t.described and not qid):
                count[sid]["extras"] += 1  # homebrew, a utility, a bootleg
                kin.append([f"{name}{t.ext}", kind or "known to no list"])
                continue
            try:
                put(staged, t.dest / f"{name}{t.ext}")
            except FileExistsError:
                count[sid]["had"] += 1
                continue
            t.have_keys.update({game, key})
            if qid and exact and not parts:
                t.have_qids.add(qid)
            count[sid]["added"] += 1
            added.append(f"{name}{t.ext}")
        added.sort(key=str.lower)
        return {"systems": {sid: dict(c) for sid, c in count.items()}, "unverified": unverified, "added": added,
                "skipped": kin, "unknown": unknown, "upgraded": upgraded}
    finally:
        shutil.rmtree(staging, ignore_errors=True)
