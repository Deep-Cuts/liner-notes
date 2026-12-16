"""One game's names across regions, from Retool's clone lists.

No-Intro files a game under each region's title: Secret Command (Europe), Rambo - First Blood
Part II (USA) and Ashura (Japan) are one game. Retool's clone lists
(github.com/unexpectedpanda/retool-clonelists-metadata, BSD 3-Clause) group such titles, which a
set merge needs so that it adds no second copy of a game the library has under another name.

A list is fetched the first time a merge or a system's dump lists (dumps.py) need it and kept in
the data folder; it is fetched again when it is a month old, and the kept copy serves when the
fetch fails. No-Intro's DATs have lists of their own, and so do Redump's.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
from pathlib import Path

from . import boxart, names

URL = "https://raw.githubusercontent.com/unexpectedpanda/retool-clonelists-metadata/main/clonelists/{name}"
SOURCE = {"name": "Retool clone lists", "url": "https://github.com/unexpectedpanda/retool-clonelists-metadata",
          "license": "BSD 3-Clause"}
STALE = 30 * 86400
# The DAT names (systems.System.dat) the clone lists spell otherwise.
LIST_NAME = {
    "NEC - PC Engine - TurboGrafx 16": "NEC - PC Engine - TurboGrafx-16",
    "Atari - 2600": "Atari - Atari 2600",
    "Atari - 5200": "Atari - Atari 5200",
    "Atari - 7800": "Atari - Atari 7800",
    "Atari - Jaguar": "Atari - Atari Jaguar",
    "Atari - Lynx": "Atari - Atari Lynx",
    "SNK - Neo Geo Pocket Color": "SNK - NeoGeo Pocket Color",
    "Magnavox - Odyssey2": "Magnavox - Odyssey 2",
}


def title_key(name: str) -> str:
    """The key a dump's or a list's title is compared by."""
    return names.name_key(names.parse_name(name) or name.split(" (")[0])


def short(name: str) -> str:
    """A name's title as Retool compares it: what comes before its tags, case and spacing aside.
    Exact, since "Adventures of Lolo II" (Japan) is not "Adventures of Lolo 2" (USA)."""
    return " ".join(re.split(r"\s[\(\[]", name, maxsplit=1)[0].lower().split())


def _tags(name: str) -> list[str]:
    return [" ".join(t.lower().split()) for t in names.TAGS_RE.findall(name)]


def _regions(name: str) -> set[str]:
    return {r.strip() for t in _tags(name)[:1] for r in t.split(",")}


# Retool's categories for what is no game to play.
NOT_GAMES = {"Applications", "BIOS", "Demos", "Multimedia", "Preproduction"}


def _group_key(group: str) -> str:
    return "group:" + " ".join(group.lower().split())


class Groups:
    """The clone groups of one system. A list's title matches a dump of that exact title; one
    with tags of its own ("Centipede (Majesco)", "Poker (1991)") only a dump carrying them."""

    def __init__(self, data: dict | None = None):
        # short title -> [(tags the dump must carry, group, filters, not a game)]
        self._titles: dict[str, list[tuple[set, str, list, bool]]] = {}
        self._parts: dict[str, list[tuple[set, str]]] = {}  # a compilation's -> [(tags, a game's group)]
        for g in (data or {}).get("variants", []):
            group = g.get("group")
            if not isinstance(group, str) or not group:
                continue
            not_game = bool(set(g.get("categories") or ()) & NOT_GAMES)
            for t in g.get("titles", []):
                term = t.get("searchTerm")
                if isinstance(term, str) and term:
                    self._titles.setdefault(short(term), []).append(
                        (set(_tags(term)), group, t.get("filters") or [], not_game))
            for t in g.get("compilations", []):
                term = t.get("searchTerm")
                if isinstance(term, str) and term:
                    self._parts.setdefault(short(term), []).append((set(_tags(term)), group))

    def __len__(self) -> int:
        return len(self._titles)

    @staticmethod
    def _fits(entries: list, name: str) -> list:
        tags = set(_tags(name))
        fit = [e for e in entries if e[0] <= tags]
        most = max((len(e[0]) for e in fit), default=0)
        return [e for e in fit if len(e[0]) == most]

    def knows(self, name: str) -> bool:
        """Whether the list has the dump's title."""
        return self._entry(name) is not None

    def _entry(self, name: str):
        fit = self._fits(self._titles.get(short(name), []), name)
        return fit[0] if fit else None

    def group(self, name: str) -> str:
        """The key of the game a dump's name belongs to: its clone group's, or its own title's in
        the same form, so that the USA's Lolo 2 meets Japan's Lolo, whose group is named for it."""
        hit = self._entry(name)
        if not hit:
            return _group_key(short(name))
        _req, group, filters, _ = hit
        regions = _regions(name)
        for f in filters:
            cond, res = f.get("conditions") or {}, f.get("results") or {}
            if not res.get("group"):
                continue
            want = {r.lower() for r in cond.get("matchRegions") or []}
            text = cond.get("matchString")
            if (not want or want & regions) and (not text or text in name):
                group = res["group"]
        return _group_key(group)

    def not_a_game(self, name: str) -> bool:
        """A utility, BIOS, demo or test cartridge, by Retool's categories."""
        hit = self._entry(name)
        return bool(hit and hit[3])

    def part_names(self, name: str) -> list[str]:
        """For a compilation, the names of the games on it, as the list's groups have them
        ("King of Fighters 2000, The"); [] for a single game."""
        return sorted({g for _req, g in self._fits(self._parts.get(short(name), []), name)})

    def parts(self, name: str) -> list[set[str]]:
        """For a compilation, the keys each of its games is known by; [] for a single game."""
        return [{_group_key(g), names.name_key(g)} for g in self.part_names(name)]


def file_name(dat: str, source: str = "No-Intro") -> str:
    """The file Retool keeps a DAT's clone list in: "Nintendo - Game Boy (No-Intro).json"."""
    return f"{LIST_NAME.get(dat, dat) if source == 'No-Intro' else dat} ({source}).json"


def load(dat: str, folder: Path, fetch=None, now: float | None = None, source: str = "No-Intro") -> Groups:
    """The clone groups for a DAT's name, No-Intro's or ("Redump") Redump's. Raises OSError when
    the list can be neither fetched nor read from the kept copy; a DAT Retool has no list for has
    no groups. The gate's NotNow (a fetch through it, closed after a 429) passes through when
    nothing is kept."""
    fetch = fetch or names.fetch_bytes
    now = time.time() if now is None else now
    name = LIST_NAME.get(dat, dat) if source == "No-Intro" else dat
    kept = Path(folder) / (f"{name}.json" if source == "No-Intro" else f"{name} ({source}).json")
    file = file_name(dat, source)
    if kept.is_file() and now - kept.stat().st_mtime < STALE:
        try:
            return Groups(json.loads(kept.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    try:
        raw = fetch(URL.format(name=urllib.parse.quote(file)))
        data = json.loads(raw)
    except boxart.NotNow:
        if kept.is_file():
            return Groups(json.loads(kept.read_text(encoding="utf-8")))
        raise
    except Exception as e:
        if getattr(e, "code", None) == 404:
            data = {}  # no list: kept as one with no groups, and asked for again in a month
        elif kept.is_file():
            return Groups(json.loads(kept.read_text(encoding="utf-8")))
        else:
            raise OSError(f"couldn't read the clone list for {dat}: {e}") from e
    kept.parent.mkdir(parents=True, exist_ok=True)
    tmp = kept.with_suffix(".part")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(kept)
    return Groups(data)
