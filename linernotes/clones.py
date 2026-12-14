"""One game's names across regions, from Retool's clone lists.

No-Intro files a game under each region's title: Secret Command (Europe), Rambo - First Blood
Part II (USA) and Ashura (Japan) are one game. Retool's clone lists
(github.com/unexpectedpanda/retool-clonelists-metadata, BSD 3-Clause) group such titles, which a
set merge needs so that it adds no second copy of a game the library has under another name.

A list is fetched the first time a merge needs it and kept in the data folder; it is fetched
again when it is a month old, and the kept copy serves when the fetch fails.
"""

from __future__ import annotations

import json
import time
import urllib.parse
from pathlib import Path

from . import names

URL = ("https://raw.githubusercontent.com/unexpectedpanda/retool-clonelists-metadata/main/clonelists/"
       "{name}%20(No-Intro).json")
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
}


def title_key(name: str) -> str:
    """The key a dump's or a list's title is compared by."""
    return names.name_key(names.parse_name(name) or name.split(" (")[0])


def _regions(name: str) -> set[str]:
    tags = names.TAGS_RE.findall(name)
    return {r.strip().lower() for t in tags[:1] for r in t.split(",")}


# Retool's categories for what is no game to play.
NOT_GAMES = {"Applications", "BIOS", "Demos", "Multimedia", "Preproduction"}


def _group_key(group: str) -> str:
    return "group:" + " ".join(group.lower().split())


class Groups:
    """The clone groups of one system."""

    def __init__(self, data: dict | None = None):
        self._by_key: dict[str, tuple[str, list]] = {}
        self._not_games: set[str] = set()
        self._parts: dict[str, set[str]] = {}  # a compilation's title_key -> its games' groups
        for g in (data or {}).get("variants", []):
            group = g.get("group")
            if not isinstance(group, str) or not group:
                continue
            for t in g.get("titles", []):
                term = t.get("searchTerm")
                if isinstance(term, str) and term:
                    self._by_key.setdefault(title_key(term), (group, t.get("filters") or []))
                    if set(g.get("categories") or ()) & NOT_GAMES:
                        self._not_games.add(title_key(term))
            for t in g.get("compilations", []):
                term = t.get("searchTerm")
                if isinstance(term, str) and term:
                    self._parts.setdefault(title_key(term), set()).add(group)

    def __len__(self) -> int:
        return len(self._by_key)

    def group(self, name: str) -> str:
        """The key of the game a dump's name belongs to: its clone group's, or its own title's."""
        key = title_key(name)
        hit = self._by_key.get(key)
        if not hit:
            return key
        group, filters = hit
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
        return title_key(name) in self._not_games

    def parts(self, name: str) -> list[set[str]]:
        """For a compilation, the keys each of its games is known by; [] for a single game."""
        return [{_group_key(g), names.name_key(g)} for g in sorted(self._parts.get(title_key(name), ()))]


def load(dat: str, folder: Path, fetch=None, now: float | None = None) -> Groups:
    """The clone groups for a system's DAT name. Raises OSError when the list can be neither
    fetched nor read from the kept copy; a system Retool has no list for has no groups."""
    fetch = fetch or names.fetch_bytes
    now = time.time() if now is None else now
    name = LIST_NAME.get(dat, dat)
    kept = Path(folder) / f"{name}.json"
    if kept.is_file() and now - kept.stat().st_mtime < STALE:
        try:
            return Groups(json.loads(kept.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    try:
        raw = fetch(URL.format(name=urllib.parse.quote(name)))
        data = json.loads(raw)
    except Exception as e:
        if getattr(e, "code", None) == 404:
            return Groups()
        if kept.is_file():
            return Groups(json.loads(kept.read_text(encoding="utf-8")))
        raise OSError(f"couldn't read the clone list for {dat}: {e}") from e
    kept.parent.mkdir(parents=True, exist_ok=True)
    tmp = kept.with_suffix(".part")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(kept)
    return Groups(data)
