"""No-Intro DAT lookups: is this file a known, verified dump?

A folder of DAT files (Logiqx XML, as datomatic.no-intro.org exports them,
or the clrmamepro text format libretro-database ships) is optional. A DAT
is chosen by its file name starting with the system's No-Intro name, e.g.
"Nintendo - Game Boy (20250101-000000).dat"; it is read the first time a
game of that system is opened, and kept in memory.
"""

from __future__ import annotations

import re
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

CLR_GAME = re.compile(r'game\s*\(\s*name\s+"((?:[^"\\]|\\.)*)"(.*?)\n\)', re.S)
CLR_ROM = re.compile(r'rom\s*\(\s*name\s+"(?:[^"\\]|\\.)*"\s+size\s+(\d+)\s+crc\s+([0-9A-Fa-f]{8})')


def parse(path: Path) -> dict[tuple[int, str], str]:
    """{(size, crc32 lower): game name} from one DAT file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    out: dict[tuple[int, str], str] = {}
    if text.lstrip().startswith("<"):
        # Logiqx XML. No external entities are ever resolved by ElementTree.
        if "<!ENTITY" in text[:4000]:
            return out
        root = ET.fromstring(text)
        for game in root.iter("game"):
            name = game.get("name") or ""
            for rom in game.iter("rom"):
                crc, size = rom.get("crc"), rom.get("size")
                if crc and size and size.isdigit():
                    out[(int(size), crc.lower())] = name
        return out
    for m in CLR_GAME.finditer(text):
        name = m.group(1).replace('\\"', '"')
        for r in CLR_ROM.finditer(m.group(2)):
            out[(int(r.group(1)), r.group(2).lower())] = name
    return out


CLR_FIELD = re.compile(r'(\w+)\s+("(?:[^"\\]|\\.)*"|[^\s()]+)')


def _fields(text: str) -> dict[str, str]:
    """A clrmamepro line's keys and values: 'size 16 crc 865709AB name "A (USA).nes"'."""
    out: dict[str, str] = {}
    for k, v in CLR_FIELD.findall(text):
        if v.startswith('"'):
            v = v[1:-1].replace('\\"', '"')
        out.setdefault(k, v)
    return out


def games(text: str):
    """Each game of a clrmamepro DAT (as libretro-database ships No-Intro's and Redump's) as
    {name, region, serial, roms: [{name, size, crc, md5, sha1, serial}]}, the fields it has."""
    for m in CLR_GAME.finditer(text):
        game: dict = {"name": m.group(1).replace('\\"', '"'), "roms": []}
        for line in m.group(2).splitlines():
            line = line.strip()
            if line.startswith("rom"):
                inner = line[line.find("(") + 1:line.rfind(")")]
                game["roms"].append(_fields(inner))
            elif line:
                for k, v in _fields(line).items():
                    game.setdefault(k, v)
        yield game


def _loose(name: str) -> str:
    """A DAT name with its spaces and hyphens one space, and no case."""
    return re.sub(r"[\s-]+", " ", name).lower()


class Index:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _for(self, prefix: str) -> dict:
        with self._lock:
            if prefix in self._cache:
                return self._cache[prefix]
            table: dict = {}
            if self.folder.is_dir():
                want = _loose(prefix)
                for p in sorted(self.folder.iterdir()):
                    # "TurboGrafx 16" and "TurboGrafx-16" are both seen in DAT names.
                    if p.suffix.lower() in (".dat", ".xml") and _loose(p.name).startswith(want):
                        # "Nintendo - Game Boy" must not take "Nintendo - Game Boy Color".
                        rest = _loose(p.name)[len(want):]
                        if not (rest.startswith(".") or rest.startswith(" (")):
                            continue
                        try:
                            table.update(parse(p))
                        except (OSError, ET.ParseError):
                            continue
            self._cache[prefix] = table
            return table

    def lookup(self, prefix: str, facts: dict) -> str | None:
        table = self._for(prefix)
        if not table:
            return None
        for size_key, crc_key in (("size", "crc32"), ("headerless_size", "headerless_crc32")):
            if facts.get(crc_key) and facts.get(size_key):
                hit = table.get((int(facts[size_key]), facts[crc_key].lower()))
                if hit:
                    return hit
        return None
