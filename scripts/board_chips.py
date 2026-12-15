"""Make linernotes/boardchips.py: the Super NES games whose boards carry a chip libretro-database
does not list.

    python3 scripts/board_chips.py snes.xml "Nintendo - Super Nintendo Entertainment System.rdb"

libretro-database's enhancement_hw lists only the Super FX, Cx4, S-DD1 and OBC-1 boards. MAME's
software list of Super NES carts (hash/snes.xml, CC0) names every board's slot: lorom_sa1,
hirom_dsp and so on, with the DSP's own program as a second ROM (dsp1b.u3). Each cart is joined to
libretro's names by the CRC of its program ROM, else by its title, and keyed as names.collapse
keys a game (names.name_key). The table is printed for boardchips.py; the files are not kept.
"""

from __future__ import annotations

import collections
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from linernotes import names  # noqa: E402

# MAME's slot types, as libretro-database or the boards' own markings name the chip. The DSP's
# program ROM says which of the four it is.
SLOTS = {"lorom_sa1": "SA-1", "lorom_dsp": "DSP", "hirom_dsp": "DSP", "lorom_dsp4": "DSP-4",
         "hirom_spc7110": "SPC7110", "hirom_spcrtc": "SPC7110", "hirom_srtc": "S-RTC",
         "lorom_st010": "ST010", "lorom_st011": "ST011", "lorom_st018": "ST018",
         "lorom_gsu1": "Super FX", "lorom_gsu2": "Super FX2", "lorom_cx4": "Cx4",
         "lorom_sdd1": "S-DD1", "lorom_obc1": "OBC-1"}


def chip(slot: str, roms: list[str]) -> str | None:
    c = SLOTS.get(slot)
    if c == "DSP":
        n = next((m.group(1) for r in roms if (m := re.match(r"dsp(\d)", r))), "1")
        return f"DSP-{n}"
    return c


def main(xml_path: str, rdb_path: str) -> None:
    by_crc: dict[str, set] = collections.defaultdict(set)
    keys = set()
    for r in names.records(Path(rdb_path).read_bytes()):
        title = names.parse_name(r["name"]) if isinstance(r.get("name"), str) else None
        if not title:
            continue
        k = names.name_key(title)
        keys.add(k)
        crc = r.get("crc")
        if isinstance(crc, (bytes, bytearray)):
            by_crc[crc.hex()].add(k)
    table: dict[str, str] = {}
    for sw in ET.parse(xml_path).getroot().iter("software"):
        slot = next((f.get("value") for f in sw.iter("feature") if f.get("name") == "slot"), "")
        areas = list(sw.iter("dataarea"))
        c = chip(slot, [r.get("name") or "" for d in areas if d.get("name") != "rom" for r in d.iter("rom")])
        if not c:
            continue
        found = set().union(*[by_crc.get((r.get("crc") or "").lower(), set())
                              for d in areas if d.get("name") == "rom" for r in d.iter("rom")])
        if not found:
            k = names.name_key(re.sub(r"\s*\(.*$", "", sw.findtext("description") or ""))
            found = {k} & keys
        for k in found:
            if table.get(k, c) != c:
                print(f"# {k}: {table[k]} and {c}", file=sys.stderr)
            table[k] = c
    for k in sorted(table):
        print(f'        "{k}": "{table[k]}",')


if __name__ == "__main__":
    main(*sys.argv[1:3])
