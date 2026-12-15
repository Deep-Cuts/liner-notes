"""Headers are built here byte by byte; no ROM images are used."""

import struct
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from linernotes import cartridge, dat


def facts(rows):
    return dict(rows)


def gb_rom(title=b"COMETGARDEN", cgb=0x80, ctype=0x1B, rom=0x02, ram=0x03, code=b"ACGE"):
    rom_ = bytearray(0x8000)
    rom_[0x104:0x10C] = cartridge.GB_LOGO_START
    rom_[0x134:0x134 + len(title)] = title
    if code:
        rom_[0x13F:0x143] = code
    rom_[0x143] = cgb
    rom_[0x144:0x146] = b"01"
    rom_[0x146] = 0x03
    rom_[0x147] = ctype
    rom_[0x148] = rom
    rom_[0x149] = ram
    rom_[0x14A] = 1
    rom_[0x14B] = 0x33
    x = 0
    for b in rom_[0x134:0x14D]:
        x = (x - b - 1) & 0xFF
    rom_[0x14D] = x
    return bytes(rom_)


class HeaderTest(unittest.TestCase):
    def test_nes(self):
        head = b"NES\x1a" + bytes([16, 16, 0x43, 0x00]) + bytes(8)
        f = facts(cartridge.nes(head, 16 + 16 * 16384 + 16 * 8192))
        self.assertEqual(f["Board"], "Mapper 4: MMC3 (TxROM)")
        self.assertEqual(f["Program ROM"], "256 KB")
        self.assertEqual(f["Mirroring"], "Vertical")
        self.assertEqual(f["Save"], "Battery-backed RAM")
        self.assertEqual(cartridge.nes(b"NOPE" + bytes(12), 16), [])

    def test_game_boy(self):
        f = facts(cartridge.gameboy(gb_rom(), 0x80000))
        self.assertEqual(f["Internal title"], "COMETGARDEN")
        self.assertEqual(f["Game code"], "ACGE")
        self.assertEqual(f["Hardware"], "Game Boy, with Game Boy Color enhancements")
        self.assertEqual(f["Cartridge"], "MBC5 + RAM + battery")
        self.assertEqual(f["ROM"], "128 KB (1 Mbit)")
        self.assertEqual(f["Save RAM"], "32 KB")
        self.assertEqual(f["Licensee"], "Nintendo")
        self.assertEqual(f["Super Game Boy"], "Supported")
        self.assertEqual(f["Header checksum"], "OK")
        bad = bytearray(gb_rom())
        bad[0x14D] ^= 0xFF
        self.assertEqual(facts(cartridge.gameboy(bytes(bad), 0x8000))["Header checksum"], "Does not match")

    def test_gba(self):
        rom = bytearray(0x1000)
        rom[0xA0:0xAC] = b"COMETGARDEN "
        rom[0xAC:0xB0] = b"BCGE"
        rom[0xB0:0xB2] = b"01"
        rom[0xB2] = 0x96
        chk = 0
        for b in rom[0xA0:0xBD]:
            chk = (chk - b) & 0xFF
        rom[0xBD] = (chk - 0x19) & 0xFF
        rom[0x800:0x80C] = b"FLASH1M_V103"
        f = facts(cartridge.gba(bytes(rom[:0x200]), 0x400000, bytes(rom)))
        self.assertEqual(f["Game code"], "BCGE")
        self.assertEqual(f["Region"], "North America")
        self.assertEqual(f["Maker"], "Nintendo")
        self.assertEqual(f["Save"], "Flash, 1 Mbit (Nintendo library FLASH1M_V103)")
        self.assertEqual(f["Header checksum"], "OK")

    def snes_rom(self, rtype=0x15, mode=0x30):
        rom = bytearray(0x80000)
        h = 0x7FC0
        rom[h:h + 21] = b"COMET GARDEN         "
        rom[h + 0x15] = mode
        rom[h + 0x16] = rtype
        rom[h + 0x17] = 0x09
        rom[h + 0x18] = 0x05
        rom[h + 0x19] = 0x01
        rom[h + 0x1B] = 0x01
        struct.pack_into("<HH", rom, h + 0x1C, 0x1234 ^ 0xFFFF, 0x1234)
        struct.pack_into("<H", rom, h + 0x3C, 0x8000)
        return bytes(rom)

    def test_snes(self):
        f = facts(cartridge.snes(self.snes_rom(), 0x80000))
        self.assertEqual(f["Memory map"], "LoROM")
        self.assertEqual(f["ROM speed"], "FastROM (120 ns)")
        self.assertEqual(f["Coprocessor"], "Super FX (GSU)")
        self.assertEqual(f["Save"], "Battery-backed RAM")
        self.assertEqual(f["Save RAM"], "32 KB")
        self.assertEqual(f["Region"], "North America")
        self.assertEqual(f["Checksum"], "Consistent")

    def test_snes_copier_header(self):
        rom = bytes(512) + self.snes_rom(rtype=0x02, mode=0x20)
        f = facts(cartridge.snes(rom, len(rom)))
        self.assertEqual(f["Dump"], "Has a 512-byte copier header")
        self.assertNotIn("Coprocessor", f)

    def test_megadrive(self):
        rom = bytearray(0x400)
        rom[0x100:0x110] = b"SEGA MEGA DRIVE "
        rom[0x110:0x120] = b"(C)T-00 1991.JAN"
        rom[0x150:0x160] = b"COMET GARDEN    "
        rom[0x180:0x18E] = b"GM 00000000-00"
        rom[0x190:0x192] = b"J6"
        rom[0x1B0:0x1B2] = b"RA"
        rom[0x1F0:0x1F3] = b"JUE"
        f = facts(cartridge.megadrive(bytes(rom), 0x100000))
        self.assertEqual(f["Overseas title"], "COMET GARDEN")
        self.assertEqual(f["Controllers"], "3-button pad, 6-button pad")
        self.assertEqual(f["Regions"], "Japan, Americas, Europe")
        self.assertIn("Save", f)

    def test_sms(self):
        rom = bytearray(0x8000)
        rom[0x7FF0:0x7FF8] = b"TMR SEGA"
        rom[0x7FFC] = 0x67
        rom[0x7FFD] = 0x50
        rom[0x7FFE] = 0x01
        rom[0x7FFF] = 0x4C
        f = facts(cartridge.sms(bytes(rom), 0x20000))
        self.assertEqual(f["Product code"], "5067")
        self.assertEqual(f["Region"], "Master System, export")

    def test_n64_byte_orders(self):
        z = bytearray(0x40)
        z[0:4] = b"\x80\x37\x12\x40"
        z[0x20:0x2C] = b"COMET GARDEN"
        z[0x3B:0x3F] = b"NCGE"
        z = bytes(z)
        v = bytes(b for pair in zip(z[1::2], z[0::2]) for b in pair)
        n = bytes(b for quad in zip(z[3::4], z[2::4], z[1::4], z[0::4]) for b in quad)
        for data, order in ((z, "Big-endian"), (v, "Byte-swapped"), (n, "Little-endian")):
            f = facts(cartridge.n64(data, 0x800000))
            self.assertEqual(f["Internal title"], "COMET GARDEN")
            self.assertEqual(f["Game code"], "NCGE")
            self.assertTrue(f["Byte order"].startswith(order))

    def test_lynx_and_7800(self):
        lnx = bytearray(64)
        lnx[0:4] = b"LYNX"
        struct.pack_into("<H", lnx, 4, 256)
        lnx[10:22] = b"COMET GARDEN"
        lnx[58] = 1
        self.assertEqual(facts(cartridge.lynx(bytes(lnx), 64 + 131072))["Screen rotation"], "Left")
        a78 = bytearray(128)
        a78[1:10] = b"ATARI7800"
        a78[17:29] = b"COMET GARDEN"
        struct.pack_into(">H", a78, 53, 0x0001)
        a78[55] = a78[56] = 1
        f = facts(cartridge.a78(bytes(a78), 128 + 49152))
        self.assertEqual(f["Sound chip"], "POKEY")
        self.assertEqual(f["Controllers"], "Joystick, Joystick")


class DescribeTest(unittest.TestCase):
    def test_file_zip_and_hashes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Comet Garden (World).gb"
            rom = gb_rom()
            p.write_bytes(rom)
            out = cartridge.describe(p, "gb")
            self.assertEqual(facts(out["facts"])["Internal title"], "COMETGARDEN")
            self.assertEqual(len(out["sha1"]), 40)
            z = Path(d) / "Comet Garden (World).zip"
            with zipfile.ZipFile(z, "w") as zf:
                zf.writestr("Comet Garden (World).gb", rom)
            self.assertEqual(cartridge.describe(z, "gb")["crc32"], out["crc32"])

    def test_nes_headerless_hash(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.nes"
            body = bytes(range(256)) * 64
            p.write_bytes(b"NES\x1a" + bytes([1, 0, 0, 0]) + bytes(8) + body)
            out = cartridge.describe(p, "nes")
            import zlib
            self.assertEqual(out["headerless_crc32"], f"{zlib.crc32(body) & 0xFFFFFFFF:08x}")


    def test_a_famicom_disk_without_its_fwnes_header(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.fds"
            body = bytes(range(256)) * 256
            p.write_bytes(b"FDS\x1a\x01" + bytes(11) + body)
            out = cartridge.describe(p, "")
            self.assertEqual((out["headerless_crc32"], out["headerless_size"]),
                             (f"{zlib.crc32(body) & 0xFFFFFFFF:08x}", len(body)))

    def test_too_large_to_read_is_hashed_in_pieces(self):
        with tempfile.TemporaryDirectory() as d:
            rom = gb_rom() * 3
            p = Path(d) / "Big (World).nds"
            p.write_bytes(rom)
            z = Path(d) / "Big (World).zip"
            with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("Big (World).nds", rom)
            whole = cartridge.describe(p, "gb")
            with mock.patch.object(cartridge, "READ_LIMIT", 1024), mock.patch.object(cartridge, "ZIP_MEMBER_LIMIT", 1024), \
                    mock.patch.object(cartridge, "PIECE", 4096):
                for f in (p, z):
                    out = cartridge.describe(f, "gb")
                    self.assertEqual((out["facts"], out["size"], out["crc32"], out["sha1"]),
                                     ([], len(rom), whole["crc32"], whole["sha1"]))
                with mock.patch.object(cartridge, "HASH_LIMIT", 1024):
                    self.assertIn("note", cartridge.describe(p, "gb"))


class DatTest(unittest.TestCase):
    def test_xml_and_clrmamepro(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "Nintendo - Game Boy (20250101).dat").write_text(
                '<?xml version="1.0"?><datafile><game name="Comet Garden (World)">'
                '<rom name="Comet Garden (World).gb" size="32768" crc="ABCDEF01"/></game></datafile>')
            Path(d, "Nintendo - Game Boy Color (20250101).dat").write_text(
                'clrmamepro (\n\tname "x"\n)\n\ngame (\n\tname "Orbit (USA)"\n'
                '\trom ( name "Orbit (USA).gbc" size 65536 crc 12345678 md5 00 sha1 00 )\n)\n')
            ix = dat.Index(Path(d))
            self.assertEqual(ix.lookup("Nintendo - Game Boy", {"size": 32768, "crc32": "abcdef01"}),
                             "Comet Garden (World)")
            self.assertIsNone(ix.lookup("Nintendo - Game Boy", {"size": 65536, "crc32": "12345678"}))
            self.assertEqual(ix.lookup("Nintendo - Game Boy Color", {"size": 65536, "crc32": "12345678"}),
                             "Orbit (USA)")

    def test_a_dat_named_with_a_space_for_a_hyphen(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "NEC - PC Engine - TurboGrafx 16.dat").write_text(
                'clrmamepro (\n\tname "x"\n)\n\ngame (\n\tname "Comet (USA)"\n'
                '\trom ( name "Comet (USA).pce" size 4096 crc 0BADF00D )\n)\n')
            ix = dat.Index(Path(d))
            self.assertEqual(ix.lookup("NEC - PC Engine - TurboGrafx-16", {"size": 4096, "crc32": "0badf00d"}),
                             "Comet (USA)")


if __name__ == "__main__":
    unittest.main()
