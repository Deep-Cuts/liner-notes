import io
import socket
import struct
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import offline  # noqa: F401
from linernotes import downloads, screen


def program(sig: bytes = b"", message: bool = True, stub: int = 0x80) -> bytes:
    """An MZ program; with `sig` ("PE\\0\\0", "NE", "LE"), a new header after a DOS part `stub` long."""
    b = bytearray(stub + 0x40)
    b[0:2] = b"MZ"
    if sig:
        struct.pack_into("<H", b, 0x18, 0x40)
        struct.pack_into("<I", b, 0x3C, stub)
        if message:
            b[0x4E:0x4E + 39] = b"This program cannot be run in DOS mode."
        b[stub:stub + len(sig)] = sig
    return bytes(b)


DOS = program()
WINDOWS = program(b"PE\0\0")


def kind(data: bytes) -> str:
    return screen.kind(io.BytesIO(data), len(data))


class KindTest(unittest.TestCase):
    def test_programs_by_their_header(self):
        self.assertEqual(kind(DOS), "dos")
        self.assertEqual(kind(program(b"LE")), "dos")  # DOS/4GW
        self.assertEqual(kind(WINDOWS), "windows")
        self.assertEqual(kind(program(b"NE")), "windows")  # Windows 3.x
        self.assertEqual(kind(program(b"PE\0\0", message=False, stub=0x2000)), "dos")  # a DOS extender's
        self.assertEqual(kind(b"\x7fELF" + b"\0" * 60), "linux")
        self.assertEqual(kind(b"\xcf\xfa\xed\xfe" + b"\0" * 60), "mac")
        self.assertEqual(kind(b"LEVEL DATA"), "")
        self.assertEqual(kind(b"MZ" + b"\0" * 10), "dos")  # too short for more

    def test_what_is_refused(self):
        def judge(name, data=b"x"):
            return screen.judge(name, io.BytesIO(data), len(data))[0]
        self.assertEqual(judge("README.LNK"), "refuse")
        self.assertEqual(judge("crack.vbs"), "refuse")
        self.assertEqual(judge("GAME.PIF", DOS), "refuse")  # a program in a shortcut's name
        self.assertEqual(judge("GAME.PIF", b"\0" * 545), "keep")  # Windows 3's own kind
        self.assertEqual(judge("SETUP.EXE", WINDOWS), "drop")
        self.assertEqual(screen.judge("GAME.COM", io.BytesIO(b"\xb4\x09"), 2), ("keep", "dos"))


class Clamd:
    """Just enough clamd: INSTREAM, finding "EICAR" anywhere in a stream."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.where = f"127.0.0.1:{self.sock.getsockname()[1]}"
        self.streams = 0
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            with c:
                f = c.makefile("rb")
                if f.read(6) == b"zPING\0":
                    c.sendall(b"PONG\0")
                    continue
                f.read(len(b"EAM\0"))
                data = b""
                while (n := struct.unpack(">I", f.read(4))[0]):
                    data += f.read(n)
                self.streams += 1
                c.sendall(b"stream: Eicar-Signature FOUND\0" if b"EICAR" in data else b"stream: OK\0")

    def close(self):
        self.sock.close()


class PackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dest = self.root / "lib" / "dos"

    def tearDown(self):
        self.tmp.cleanup()

    def job(self, files: dict) -> Path:
        job = self.root / "dl" / "job"
        for name, data in files.items():
            (job / name).parent.mkdir(parents=True, exist_ok=True)
            (job / name).write_bytes(data)
        return job

    def packed(self, name="Game.zip"):
        with zipfile.ZipFile(self.dest / name) as z:
            return sorted(z.namelist())

    def test_programs_for_other_systems_are_left_out(self):
        job = self.job({"GAME/GAME.EXE": DOS, "GAME/DOS4GW.EXE": program(b"LE"),
                        "GAME/DOSBOX/DOSBox.exe": WINDOWS, "GAME/DOSBOX/SDL.dll": WINDOWS,
                        "GAME/unins000.exe": WINDOWS, "GAME/LEVEL.DAT": b"L"})
        about = downloads.pack_into(job, self.dest, "Game")
        self.assertEqual(self.packed(), ["DOS4GW.EXE", "DOSBOX/", "GAME.EXE", "LEVEL.DAT"])
        self.assertEqual(sorted(a for a, _ in about["left_out"]),
                         ["DOSBOX/DOSBox.exe", "DOSBOX/SDL.dll", "unins000.exe"])
        self.assertEqual((about["files"], about["scanned"], about["installer"]), (3, 0, False))

    def test_a_fake_post_is_refused(self):
        for files in ({"Game/Game.exe": WINDOWS, "Game/readme.txt": b"r"},  # a lone Windows program
                      {"GAME.EXE": DOS, "Password.lnk": b"l"},
                      {"GAME.EXE": DOS, "GAME.PIF": WINDOWS}):
            with self.subTest(files=sorted(files)):
                with self.assertRaises(screen.Refused) as e:
                    downloads.pack_into(self.job(files), self.dest, "Game")
                self.assertTrue(e.exception.delete)
                self.assertFalse(self.dest.exists() and any(self.dest.iterdir()))
                import shutil
                shutil.rmtree(self.root / "dl")
        with self.assertRaises(screen.Refused) as e:  # data alone: not a DOS game, but nothing bad either
            downloads.pack_into(self.job({"GAME.DAT": b"d"}), self.dest, "Game")
        self.assertFalse(e.exception.delete)

    def test_a_zip_is_read_from_inside(self):
        job = self.root / "dl" / "one"
        job.mkdir(parents=True)
        with zipfile.ZipFile(job / "game.zip", "w") as z:
            z.writestr("GAME/", b"")
            z.writestr("GAME/GAME.EXE", DOS)
            z.writestr("GAME/DOSBox.exe", WINDOWS)
            z.writestr("../evil.bat", b"del")
            z.writestr("__MACOSX/._GAME.EXE", b"x")
        (job / "game.nfo").write_text("greets")
        about = downloads.pack_into(job, self.dest, "Zipped")
        self.assertEqual(self.packed("Zipped.zip"), ["GAME/", "GAME/GAME.EXE"])
        self.assertEqual((about["unsafe"], about["left_out"]), (1, [("GAME/DOSBox.exe", "windows")]))
        with zipfile.ZipFile(self.dest / "Zipped.zip") as z:
            self.assertEqual(z.read("GAME/GAME.EXE"), DOS)
        locked = self.root / "dl" / "locked"
        locked.mkdir()
        with zipfile.ZipFile(locked / "game.zip", "w") as z:
            z.writestr("GAME.EXE", DOS)
        raw = bytearray((locked / "game.zip").read_bytes())  # marked encrypted, as zipfile can't write
        raw[6] |= 1
        raw[raw.index(b"PK\x01\x02") + 8] |= 1
        (locked / "game.zip").write_bytes(bytes(raw))
        with self.assertRaises(screen.Refused):
            downloads.pack_into(locked, self.dest, "Locked")

    def test_the_virus_scanner_reads_every_file(self):
        clamd = Clamd()
        self.addCleanup(clamd.close)
        scanner = screen.Scanner(clamd.where)
        self.assertTrue(scanner.ping())
        about = downloads.pack_into(self.job({"GAME.EXE": DOS, "DATA.DAT": b"d", "SETUP.EXE": WINDOWS}),
                                    self.dest, "Game", scanner)
        self.assertEqual((about["scanned"], clamd.streams), (3, 3))
        bad = self.root / "dl" / "bad"
        bad.mkdir()
        (bad / "GAME.EXE").write_bytes(DOS + b"EICAR")
        with self.assertRaises(screen.Refused) as e:
            downloads.pack_into(bad, self.dest, "Bad", scanner)
        self.assertIn("Eicar-Signature", str(e.exception))
        self.assertTrue(e.exception.delete)
        down = screen.Scanner("127.0.0.1:9")  # nobody there
        with self.assertRaises(screen.Refused) as e:  # down: nothing filed unscanned, nothing deleted
            downloads.pack_into(bad, self.dest, "Bad", down)
        self.assertFalse(e.exception.delete)
        self.assertFalse((self.dest / "Bad.zip").exists())

    def test_a_windows_installer_is_unpacked_without_running_it(self):
        job = self.job({"setup_game_1.0.exe": WINDOWS + b"\0" * 300_000, "setup_game_1.0-1.bin": b"b"})

        def unpack(path, dest):
            for name, data in (("app/GAME.EXE", DOS), ("app/DOSBOX/DOSBox.exe", WINDOWS),
                               ("app/goggame.ico", b"i")):
                (dest / name).parent.mkdir(parents=True, exist_ok=True)
                (dest / name).write_bytes(data)
        with mock.patch.object(screen, "installer", return_value=True), \
                mock.patch.object(screen, "unpack_installer", side_effect=unpack):
            about = downloads.pack_into(job, self.dest, "Game")
        self.assertTrue(about["installer"])
        self.assertEqual(self.packed(), ["DOSBOX/", "GAME.EXE", "goggame.ico"])
        self.assertEqual([p.name for p in job.iterdir() if p.name.startswith(".")], [])  # tidied


if __name__ == "__main__":
    unittest.main()
