"""What a cartridge's own header says about it.

Most cartridge ROMs carry a header their console or its developers needed:
the NES's iNES header (added by dumpers, but describing the board), the
Game Boy's cartridge header, the SNES's internal header, the Mega Drive's
"SEGA" block, the GBA's and N64's game codes. This module reads them and
returns plain facts: the board or mapper, the chips, ROM and save sizes,
the region, the code the publisher gave the game.

Every parser gets the first bytes of the ROM (and its total size) and
returns a list of (label, value) pairs, or [] when the header is not there.
Nothing here trusts the header: sizes are checked against the file, and a
header that fails its own checksum is reported as such.
"""

from __future__ import annotations

import hashlib
import os
import struct
import zipfile
import zlib
from pathlib import Path

READ_LIMIT = 96 * 1024 * 1024  # files above this are not parsed ...
ZIP_MEMBER_LIMIT = 64 * 1024 * 1024
HASH_LIMIT = 1024 * 1024 * 1024  # ... but hashed a piece at a time up to this (a Nintendo DS card is 512 MB)
PIECE = 1024 * 1024


def _ascii(b: bytes) -> str:
    return "".join(chr(c) if 32 <= c < 127 else " " for c in b).strip()


def _kb(n: int) -> str:
    if n >= 1024 * 1024 and n % (1024 * 1024) == 0:
        return f"{n // (1024 * 1024)} MB"
    if n >= 1024:
        return f"{n / 1024:g} KB"
    return f"{n} bytes"


def _mbit(n: int) -> str:
    bits = n * 8
    if bits >= 1024 * 1024:
        return f"{_kb(n)} ({bits / (1024 * 1024):g} Mbit)"
    return _kb(n)


# -- NES ---------------------------------------------------------------------

NES_MAPPERS = {
    0: "NROM", 1: "MMC1 (SxROM)", 2: "UxROM", 3: "CNROM", 4: "MMC3 (TxROM)", 5: "MMC5 (ExROM)",
    7: "AxROM", 9: "MMC2 (PxROM)", 10: "MMC4 (FxROM)", 11: "Color Dreams", 13: "CPROM",
    16: "Bandai FCG", 18: "Jaleco SS88006", 19: "Namco 163", 21: "Konami VRC4", 22: "Konami VRC2",
    23: "Konami VRC2/VRC4", 24: "Konami VRC6", 25: "Konami VRC4", 26: "Konami VRC6",
    33: "Taito TC0190", 34: "BNROM / NINA-001", 64: "Tengen RAMBO-1", 66: "GxROM",
    68: "Sunsoft-4", 69: "Sunsoft FME-7", 71: "Camerica / Codemasters", 75: "Konami VRC1",
    79: "AVE NINA-03/06", 85: "Konami VRC7", 105: "NES-EVENT", 118: "TxSROM (MMC3)",
    119: "TQROM (MMC3)", 206: "DxROM / Namco 118", 232: "Camerica Quattro",
}


def nes(head: bytes, size: int) -> list[tuple[str, str]]:
    if len(head) < 16 or head[:4] != b"NES\x1a":
        return []
    prg, chr_, f6, f7 = head[4], head[5], head[6], head[7]
    nes2 = (f7 & 0x0C) == 0x08
    mapper = (f6 >> 4) | (f7 & 0xF0)
    if nes2:
        mapper |= (head[8] & 0x0F) << 8
        prg |= (head[9] & 0x0F) << 8
        chr_ |= (head[9] & 0xF0) << 4
    out = [("Header", "NES 2.0" if nes2 else "iNES"),
           ("Board", f"Mapper {mapper}" + (f": {NES_MAPPERS[mapper]}" if mapper in NES_MAPPERS else "")),
           ("Program ROM", _kb(prg * 16384)),
           ("Character memory", _kb(chr_ * 8192) + " ROM" if chr_ else "RAM (none on the cartridge ROM)")]
    if f6 & 0x08:
        out.append(("Nametables", "Four-screen"))
    else:
        out.append(("Mirroring", "Vertical" if f6 & 0x01 else "Horizontal"))
    if f6 & 0x02:
        out.append(("Save", "Battery-backed RAM"))
    if f6 & 0x04:
        out.append(("Trainer", "512-byte trainer present"))
    if f7 & 0x01:
        out.append(("Hardware", "VS. System arcade"))
    elif f7 & 0x02:
        out.append(("Hardware", "PlayChoice-10 arcade"))
    return out


# -- Game Boy / Game Boy Color -----------------------------------------------

GB_TYPES = {
    0x00: "ROM only", 0x01: "MBC1", 0x02: "MBC1 + RAM", 0x03: "MBC1 + RAM + battery",
    0x05: "MBC2", 0x06: "MBC2 + battery", 0x08: "ROM + RAM", 0x09: "ROM + RAM + battery",
    0x0B: "MMM01", 0x0C: "MMM01 + RAM", 0x0D: "MMM01 + RAM + battery",
    0x0F: "MBC3 + timer + battery", 0x10: "MBC3 + timer + RAM + battery", 0x11: "MBC3",
    0x12: "MBC3 + RAM", 0x13: "MBC3 + RAM + battery", 0x19: "MBC5", 0x1A: "MBC5 + RAM",
    0x1B: "MBC5 + RAM + battery", 0x1C: "MBC5 + rumble", 0x1D: "MBC5 + rumble + RAM",
    0x1E: "MBC5 + rumble + RAM + battery", 0x20: "MBC6",
    0x22: "MBC7 + tilt sensor + rumble + RAM + battery", 0xFC: "Pocket Camera",
    0xFD: "Bandai TAMA5", 0xFE: "HuC3", 0xFF: "HuC1 + RAM + battery",
}
GB_RAM = {0: 0, 1: 2048, 2: 8192, 3: 32768, 4: 131072, 5: 65536}
GB_LOGO_START = bytes.fromhex("CEED6666CC0D000B")
LICENSEES = {
    "01": "Nintendo", "08": "Capcom", "13": "Electronic Arts", "18": "Hudson Soft",
    "28": "Kemco", "30": "Viacom", "31": "Nintendo", "32": "Bandai", "34": "Konami",
    "37": "Taito", "38": "Hudson Soft", "41": "Ubisoft", "42": "Atlus", "49": "Irem",
    "51": "Acclaim", "52": "Activision", "56": "LJN", "58": "Mattel", "60": "Titus",
    "61": "Virgin", "64": "LucasArts", "67": "Ocean", "69": "Electronic Arts",
    "70": "Infogrames", "71": "Interplay", "78": "THQ", "79": "Accolade", "A4": "Konami",
}
GB_OLD_LICENSEES = {0x01: "Nintendo", 0x08: "Capcom", 0x13: "Electronic Arts",
                    0x18: "Hudson Soft", 0x34: "Konami", 0x41: "Ubisoft", 0x51: "Acclaim",
                    0x52: "Activision", 0x56: "LJN", 0x67: "Ocean", 0x69: "Electronic Arts",
                    0x70: "Infogrames", 0x78: "THQ", 0x79: "Accolade", 0xA4: "Konami",
                    0xAF: "Namco", 0xB4: "Enix", 0xC0: "Taito", 0xC3: "Squaresoft"}


def gameboy(head: bytes, size: int) -> list[tuple[str, str]]:
    if len(head) < 0x150 or head[0x104:0x10C] != GB_LOGO_START:
        return []
    cgb = head[0x143]
    title = _ascii(head[0x134:0x143 if cgb & 0x80 else 0x144])
    code = ""
    if cgb & 0x80:
        # Later cartridges keep a 4-letter game code in the title's last bytes.
        maybe = head[0x13F:0x143]
        if all(0x30 <= c <= 0x39 or 0x41 <= c <= 0x5A for c in maybe) and chr(maybe[3]) in REGIONS_LETTER:
            code = maybe.decode()
            title = _ascii(head[0x134:0x13F])
    out = [("Internal title", title or "(blank)")]
    if code:
        out.append(("Game code", code))
    if cgb == 0xC0:
        out.append(("Hardware", "Game Boy Color only"))
    elif cgb == 0x80:
        out.append(("Hardware", "Game Boy, with Game Boy Color enhancements"))
    else:
        out.append(("Hardware", "Game Boy"))
    if head[0x146] == 0x03:
        out.append(("Super Game Boy", "Supported"))
    ctype = head[0x147]
    out.append(("Cartridge", GB_TYPES.get(ctype, f"Unknown type 0x{ctype:02X}")))
    if head[0x148] <= 8:
        out.append(("ROM", _mbit(32768 << head[0x148])))
    ram = GB_RAM.get(head[0x149])
    if ram:
        out.append(("Save RAM", _kb(ram)))
    out.append(("Destination", "Japan" if head[0x14A] == 0 else "Overseas"))
    old = head[0x14B]
    if old == 0x33:
        code = _ascii(head[0x144:0x146])
        if code in LICENSEES:
            out.append(("Licensee", LICENSEES[code]))
    elif old in GB_OLD_LICENSEES:
        out.append(("Licensee", GB_OLD_LICENSEES[old]))
    out.append(("Version", str(head[0x14C])))
    x = 0
    for b in head[0x134:0x14D]:
        x = (x - b - 1) & 0xFF
    out.append(("Header checksum", "OK" if x == head[0x14D] else "Does not match"))
    return out


# -- Game Boy Advance ----------------------------------------------------------

REGIONS_LETTER = {"J": "Japan", "E": "North America", "P": "Europe", "D": "Germany",
                  "F": "France", "I": "Italy", "S": "Spain", "U": "Australia", "K": "Korea",
                  "C": "China", "X": "Europe", "Y": "Europe", "A": "Asia", "H": "Netherlands"}
GBA_SAVE = {b"EEPROM_V": "EEPROM", b"SRAM_F_V": "SRAM (FRAM)", b"SRAM_V": "SRAM",
            b"FLASH1M_V": "Flash, 1 Mbit", b"FLASH512_V": "Flash, 512 Kbit", b"FLASH_V": "Flash"}


def gba(head: bytes, size: int, body: bytes | None = None) -> list[tuple[str, str]]:
    if len(head) < 0xC0 or head[0xB2] != 0x96:
        return []
    chk = 0
    for b in head[0xA0:0xBD]:
        chk = (chk - b) & 0xFF
    chk = (chk - 0x19) & 0xFF
    code = _ascii(head[0xAC:0xB0])
    out = [("Internal title", _ascii(head[0xA0:0xAC]) or "(blank)"), ("Game code", code)]
    if len(code) == 4 and code[3] in REGIONS_LETTER:
        out.append(("Region", REGIONS_LETTER[code[3]]))
    maker = _ascii(head[0xB0:0xB2])
    if maker in LICENSEES:
        out.append(("Maker", LICENSEES[maker]))
    elif maker:
        out.append(("Maker code", maker))
    out.append(("ROM", _mbit(size)))
    out.append(("Version", str(head[0xBC])))
    if body:
        for marker, kind in GBA_SAVE.items():
            i = body.find(marker)
            if i >= 0:
                lib = _ascii(body[i:i + len(marker) + 3])
                out.append(("Save", f"{kind} (Nintendo library {lib})"))
                break
    out.append(("Header checksum", "OK" if chk == head[0xBD] else "Does not match"))
    return out


# -- Super NES -------------------------------------------------------------------

SNES_COPROCESSOR = {0x0: "DSP", 0x1: "Super FX (GSU)", 0x2: "OBC1", 0x3: "SA-1", 0x4: "S-DD1",
                    0x5: "S-RTC", 0xE: "Super Game Boy / Satellaview", 0xF: "Custom chip"}
SNES_CUSTOM = {0x00: "SPC7110", 0x01: "ST010/ST011", 0x02: "ST018", 0x10: "Cx4"}
SNES_REGION = {0: "Japan", 1: "North America", 2: "Europe", 3: "Sweden", 4: "Finland",
               5: "Denmark", 6: "France", 7: "Netherlands", 8: "Spain", 9: "Germany",
               10: "Italy", 11: "China", 12: "Indonesia", 13: "South Korea", 15: "Canada",
               16: "Brazil", 17: "Australia"}


def _snes_score(rom: bytes, base: int, hi: bool) -> int:
    if len(rom) < base + 0x40:
        return -100
    h = rom[base:base + 0x40]
    score = 0
    comp, chk = struct.unpack_from("<HH", h, 0x1C)
    if comp + chk == 0xFFFF:
        score += 4
    mode = h[0x15] & 0xEF
    if hi and mode in (0x21, 0x25, 0x31, 0x35):
        score += 2
    if not hi and mode in (0x20, 0x22, 0x23, 0x30, 0x32):
        score += 2
    if all(32 <= c < 127 for c in h[:21]):
        score += 1
    reset = struct.unpack_from("<H", h, 0x3C)[0]
    if reset >= 0x8000:
        score += 1
    return score


def snes(rom: bytes, size: int) -> list[tuple[str, str]]:
    if size % 1024 == 512:
        rom = rom[512:]
        size -= 512
        copier = True
    else:
        copier = False
    candidates = [(0x7FC0, False, "LoROM"), (0xFFC0, True, "HiROM"), (0x40FFC0, True, "ExHiROM")]
    best = max(candidates, key=lambda c: _snes_score(rom, c[0], c[1]))
    if _snes_score(rom, best[0], best[1]) < 4:
        return []
    base, _hi, layout = best
    h = rom[base:base + 0x40]
    mode, rtype = h[0x15], h[0x16]
    out = [("Internal title", _ascii(h[:21]) or "(blank)"), ("Memory map", layout),
           ("ROM speed", "FastROM (120 ns)" if mode & 0x10 else "SlowROM (200 ns)")]
    low, high = rtype & 0x0F, rtype >> 4
    if low >= 3:
        chip = SNES_COPROCESSOR.get(high)
        if high == 0xF and base >= 1:
            chip = SNES_CUSTOM.get(rom[base - 1], "Custom chip")
        if chip:
            out.append(("Coprocessor", chip))
    if low in (2, 5, 6, 9, 0xA):
        out.append(("Save", "Battery-backed RAM"))
    elif low in (1, 4):
        out.append(("Work RAM", "On the cartridge"))
    if h[0x17] and h[0x17] < 16:
        out.append(("ROM (declared)", _mbit(1024 << h[0x17])))
    if h[0x18] and h[0x18] < 10:
        out.append(("Save RAM", _kb(1024 << h[0x18])))
    out.append(("Region", SNES_REGION.get(h[0x19], f"Code {h[0x19]}")))
    if h[0x1A] == 0x33 and base >= 0x10:
        ext = rom[base - 0x10:base]
        gc = _ascii(ext[2:6])
        if gc:
            out.append(("Game code", gc))
    out.append(("Version", f"1.{h[0x1B]}"))
    comp, chk = struct.unpack_from("<HH", h, 0x1C)
    out.append(("Checksum", "Consistent" if comp + chk == 0xFFFF else "Inconsistent"))
    if copier:
        out.append(("Dump", "Has a 512-byte copier header"))
    return out


# -- Mega Drive / 32X -------------------------------------------------------------

MD_IO = {"J": "3-button pad", "6": "6-button pad", "0": "Master System pad", "A": "Analog stick",
         "4": "Multitap", "G": "Light gun", "L": "Activator", "M": "Mouse", "B": "Trackball",
         "T": "Tablet", "V": "Paddle", "K": "Keyboard", "R": "Serial (RS-232)",
         "P": "Printer", "C": "CD-ROM", "F": "Floppy drive"}


def megadrive(head: bytes, size: int) -> list[tuple[str, str]]:
    if len(head) < 0x200 or head[0x100:0x104] not in (b"SEGA", b" SEG"):
        return []
    out = [("Console field", _ascii(head[0x100:0x110])),
           ("Copyright", _ascii(head[0x110:0x120])),
           ("Japanese title", _ascii(head[0x120:0x150])),
           ("Overseas title", _ascii(head[0x150:0x180])),
           ("Serial", _ascii(head[0x180:0x18E]))]
    io = [MD_IO[c] for c in _ascii(head[0x190:0x1A0]) if c in MD_IO]
    if io:
        out.append(("Controllers", ", ".join(dict.fromkeys(io))))
    if head[0x1B0:0x1B2] == b"RA":
        out.append(("Save", "Backup RAM on the cartridge"))
    region = _ascii(head[0x1F0:0x1F3])
    names = {"J": "Japan", "U": "Americas", "E": "Europe"}
    if region and all(c in names for c in region):
        out.append(("Regions", ", ".join(names[c] for c in region)))
    out.append(("ROM", _mbit(size)))
    return [(k, v) for k, v in out if v]


# -- Master System / Game Gear ---------------------------------------------------

SMS_REGION = {3: "Master System, Japan", 4: "Master System, export", 5: "Game Gear, Japan",
              6: "Game Gear, export", 7: "Game Gear, international"}


def sms(head: bytes, size: int) -> list[tuple[str, str]]:
    for base in (0x7FF0, 0x3FF0, 0x1FF0):
        if len(head) >= base + 16 and head[base:base + 8] == b"TMR SEGA":
            h = head[base:base + 16]
            code = (h[0xC] & 0x0F) + ((h[0xC] >> 4) * 10) + (h[0xD] & 0x0F) * 100 + \
                (h[0xD] >> 4) * 1000 + (h[0xE] >> 4) * 10000
            out = [("Header", f"TMR SEGA at 0x{base:04X}"), ("Product code", str(code)),
                   ("Version", str(h[0xE] & 0x0F))]
            region = SMS_REGION.get(h[0xF] >> 4)
            if region:
                out.append(("Region", region))
            out.append(("ROM", _mbit(size)))
            return out
    return []


# -- Nintendo 64 -------------------------------------------------------------------

N64_KIND = {"N": "Cartridge", "D": "64DD disk", "C": "Cartridge with 64DD expansion",
            "E": "64DD expansion", "Z": "Aleck64 arcade"}


def n64_order(head: bytes) -> str | None:
    magic = head[:4]
    if magic == b"\x80\x37\x12\x40":
        return "z64"
    if magic == b"\x37\x80\x40\x12":
        return "v64"
    if magic == b"\x40\x12\x37\x80":
        return "n64"
    return None


def n64_big_endian(data: bytes, order: str) -> bytes:
    if order == "v64":
        b = bytearray(data[: len(data) // 2 * 2])
        b[0::2], b[1::2] = b[1::2], b[0::2]
        return bytes(b)
    if order == "n64":
        b = bytearray(data[: len(data) // 4 * 4])
        out = bytearray(len(b))
        out[0::4], out[1::4], out[2::4], out[3::4] = b[3::4], b[2::4], b[1::4], b[0::4]
        return bytes(out)
    return data


def n64(head: bytes, size: int) -> list[tuple[str, str]]:
    order = n64_order(head)
    if not order or len(head) < 0x40:
        return []
    h = n64_big_endian(head[:0x40], order)
    code = _ascii(h[0x3B:0x3F])
    out = [("Internal title", _ascii(h[0x20:0x34]) or "(blank)"),
           ("Byte order", {"z64": "Big-endian (.z64)", "v64": "Byte-swapped (.v64)",
                           "n64": "Little-endian (.n64)"}[order])]
    if len(code) == 4:
        out.append(("Game code", code))
        if code[0] in N64_KIND:
            out.append(("Media", N64_KIND[code[0]]))
        if code[3] in REGIONS_LETTER:
            out.append(("Region", REGIONS_LETTER[code[3]]))
    out.append(("Version", f"1.{h[0x3F]}"))
    out.append(("ROM", _mbit(size)))
    return out


# -- Atari ------------------------------------------------------------------------------

def lynx(head: bytes, size: int) -> list[tuple[str, str]]:
    if len(head) < 64 or head[:4] != b"LYNX":
        return []
    bank0 = struct.unpack_from("<H", head, 4)[0]
    rot = {0: "None", 1: "Left", 2: "Right"}.get(head[58], "Unknown")
    return [("Cartridge name", _ascii(head[10:42])), ("Manufacturer", _ascii(head[42:58])),
            ("Bank 0", f"{bank0} bytes per page"), ("Screen rotation", rot), ("ROM", _mbit(size - 64))]


def a78(head: bytes, size: int) -> list[tuple[str, str]]:
    if len(head) < 128 or head[1:10] != b"ATARI7800":
        return []
    ctype = struct.unpack_from(">H", head, 53)[0]
    pads = {0: "None", 1: "Joystick", 2: "Light gun", 3: "Paddle", 4: "Trak-Ball"}
    out = [("Title", _ascii(head[17:49])),
           ("Controllers", f"{pads.get(head[55], 'Other')}, {pads.get(head[56], 'Other')}"),
           ("Video", "PAL" if head[57] & 1 else "NTSC")]
    if ctype & 0x01:
        out.append(("Sound chip", "POKEY"))
    if ctype & 0x02:
        out.append(("Banking", "SuperGame"))
    out.append(("ROM", _mbit(size - 128)))
    return out


PARSERS = {"nes": nes, "gb": gameboy, "gba": gba, "snes": snes, "megadrive": megadrive,
           "sms": sms, "n64": n64, "lynx": lynx, "a78": a78}
HEADER_BYTES = {"nes": 16, "lynx": 64, "a78": 128}


# -- reading a file -------------------------------------------------------------------

def _load(path: Path) -> tuple[bytes, str] | None:
    """The ROM's bytes and its name; reads a .zip's single ROM member."""
    try:
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as z:
                members = [i for i in z.infolist() if not i.is_dir()]
                if len(members) != 1 or members[0].file_size > ZIP_MEMBER_LIMIT:
                    return None
                with z.open(members[0]) as f:
                    return f.read(ZIP_MEMBER_LIMIT + 1), members[0].filename
        if path.stat().st_size > READ_LIMIT:
            return None
        return path.read_bytes(), path.name
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError, NotImplementedError,
            zlib.error, EOFError):
        return None


def _hashes(path: Path) -> dict | None:
    """{size, file, crc32, sha1} of a file too large to read at once, or of a .zip's single ROM
    member, read a piece at a time: no header is read. None past HASH_LIMIT, or for an archive with
    more than one file."""
    try:
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as z:
                members = [i for i in z.infolist() if not i.is_dir()]
                if len(members) != 1 or members[0].file_size > HASH_LIMIT:
                    return None
                with z.open(members[0]) as f:
                    return _hash_pieces(f, members[0].filename)
        if path.stat().st_size > HASH_LIMIT:
            return None
        with open(path, "rb") as f:
            return _hash_pieces(f, path.name)
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError, NotImplementedError,
            zlib.error, EOFError):
        return None


def _hash_pieces(f, name: str) -> dict:
    crc, sha, size = 0, hashlib.sha1(), 0
    while piece := f.read(PIECE):
        crc = zlib.crc32(piece, crc)
        sha.update(piece)
        size += len(piece)
    return {"facts": [], "size": size, "file": name, "crc32": f"{crc & 0xFFFFFFFF:08x}", "sha1": sha.hexdigest()}


def describe(path: Path, parser: str) -> dict:
    """{facts: [[label, value]], crc32, sha1, size, headerless_crc32, headerless_size}: the header
    read and the file hashed, or only hashed when it is too large to read at once. A file holding
    a header the dump lists leave out (iNES, a copier's, the Lynx's, the 7800's, fwNES's for the
    Famicom Disk System) has its body's crc32 too, and a byte-swapped N64 file its big-endian one."""
    if not path.is_file():
        return {}
    loaded = _load(path)
    if loaded is None:
        return _hashes(path) or {"facts": [], "note": "Too large to read, or an archive with more than one file."}
    data, name = loaded
    size = len(data)
    facts: list[tuple[str, str]] = []
    fn = PARSERS.get(parser)
    if fn is not None:
        try:
            if parser == "gba":
                facts = fn(data[:0x200], size, data)
            elif parser == "snes":
                facts = fn(data[:0x410000], size)
            else:
                facts = fn(data[:0x8000], size)
        except (IndexError, struct.error, ValueError):
            facts = []
    out = {"facts": [list(f) for f in facts], "size": size, "file": name,
           "crc32": f"{zlib.crc32(data) & 0xFFFFFFFF:08x}",
           "sha1": hashlib.sha1(data).hexdigest()}
    skip = HEADER_BYTES.get(parser)
    if parser == "snes" and size % 1024 == 512:
        skip = 512
    elif data[:4] == b"FDS\x1a":  # fwNES: No-Intro lists the Famicom Disk System's disks without it
        skip = 16
    if skip and size > skip:
        body = data[skip:]
        out["headerless_crc32"] = f"{zlib.crc32(body) & 0xFFFFFFFF:08x}"
        out["headerless_size"] = len(body)
    if parser == "n64":
        order = n64_order(data[:4])
        if order and order != "z64":
            body = n64_big_endian(data, order)
            out["headerless_crc32"] = f"{zlib.crc32(body) & 0xFFFFFFFF:08x}"
            out["headerless_size"] = len(body)
    return out


def file_for(root: Path, folder: str, rel: str) -> Path | None:
    """The single file a library game lives in, or None for folders."""
    p = (root / folder / rel)
    try:
        p.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    return p if p.is_file() else None


def stat_key(p: Path) -> tuple[int, float]:
    st = os.stat(p)
    return st.st_size, st.st_mtime
