"""Loose files copied off a C64 disk go with the game whose disk is here (cbmdisk.py, pieces.py)."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import cbmdisk, copies, history, library, pieces
from linernotes.app import Service
from linernotes.config import Config, Library

SPT = [21] * 17 + [19] * 7 + [18] * 6 + [17] * 5


def prg(load: int, text: str, size: int = 600) -> bytes:
    return load.to_bytes(2, "little") + (text.encode() * size)[:size]


def p00(name: str, body: bytes) -> bytes:
    return b"C64File\0" + name.encode().ljust(17, b"\0") + b"\0" + body


def d64(files: list[tuple[str, bytes]]) -> bytes:
    """A 1541 disk holding these files: the directory on track 18, the data from track 1 on."""
    disk = bytearray(sum(SPT) * 256)
    free = iter([(t, s) for t in range(1, 36) if t != 18 for s in range(SPT[t - 1])])

    def at(t, s):
        return (sum(SPT[:t - 1]) + s) * 256
    for i, (name, body) in enumerate(files):
        blocks = [body[n:n + 254] for n in range(0, len(body), 254)]
        where = [next(free) for _ in blocks]
        for n, (b, (t, s)) in enumerate(zip(blocks, where)):
            last = n == len(blocks) - 1
            link = (0, len(b) + 1) if last else where[n + 1]
            disk[at(t, s):at(t, s) + 2 + len(b)] = bytes(link) + b
        sector, slot = 1 + i // 8, i % 8
        e = at(18, sector) + slot * 32
        disk[e + 2:e + 5] = bytes([0x82, *where[0]])
        disk[e + 5:e + 21] = name.encode().ljust(16, b"\xa0")
        more = len(files) > (sector * 8)
        disk[at(18, sector):at(18, sector) + 2] = bytes([18, sector + 1] if more else [0, 255])
    return bytes(disk)


def t64(files: list[tuple[str, bytes]], end: int | None = None) -> bytes:
    head = b"C64 tape image file".ljust(32, b"\0") + b"\0\1" + len(files).to_bytes(2, "little") * 2 + b"\0\0" + b"T".ljust(24)
    entries, data, pos = b"", b"", 64 + 32 * len(files)
    for name, body in files:
        start = int.from_bytes(body[:2], "little")
        stop = end or start + len(body) - 2
        entries += (b"\1\x82" + body[:2] + stop.to_bytes(2, "little") + b"\0\0" + pos.to_bytes(4, "little") + b"\0" * 4
                    + name.encode().ljust(16))
        data += body[2:]
        pos += len(body) - 2
    return head + entries + data


class DiskTest(unittest.TestCase):
    FILES = [(f"LEVEL/{i}", prg(0x7530, f"level {i}", 200 * i + 1)) for i in range(1, 11)]

    def test_a_disk_and_a_tape_list_their_files(self):
        for data, ext in ((d64(self.FILES), ".d64"), (d64(self.FILES) + bytes(683), ".d64"), (t64(self.FILES), ".T64")):
            got = cbmdisk.files(data, ext)
            self.assertEqual([f.name for f in got], [n for n, _ in self.FILES])
            self.assertEqual([f.size for f in got], [len(b) for _, b in self.FILES])
            self.assertEqual({f.load for f in got}, {0x7530})

    def test_one_program_has_one_hash_however_it_is_kept(self):
        body = prg(0x0801, "game")
        kept = [cbmdisk.loose(body, "game.prg"), cbmdisk.loose(p00("GAME", body), "game.P00"),
                cbmdisk.loose(t64([("GAME", body)]), "game.t64"), cbmdisk.loose(t64([("GAME", body)], end=0xC3C6), "g.t64"),
                cbmdisk.files(d64([("GAME", body)]), ".d64")[0]]
        self.assertEqual(len({f.sha1 for f in kept}), 1)
        self.assertEqual(kept[1].name, "GAME")

    def test_a_broken_image_gives_what_is_whole(self):
        disk = bytearray(d64(self.FILES))
        disk[0:2] = bytes([1, 0])  # the first file's first sector leads to itself
        self.assertEqual([f.name for f in cbmdisk.files(bytes(disk), ".d64")], [n for n, _ in self.FILES[1:]])
        disk[0:2] = bytes([99, 0])  # ... and off the disk
        self.assertEqual(len(cbmdisk.files(bytes(disk), ".d64")), 9)
        for junk in (b"", b"C64", b"\xff" * 174848, bytes(174848), b"\x01" * 819200):
            for ext in cbmdisk.IMAGES:
                self.assertEqual([f for f in cbmdisk.files(junk, ext) if f.size > 254 * 800], [])
        self.assertIsNone(cbmdisk.loose(b"C64File\0", "x.p00"))
        self.assertIsNone(cbmdisk.loose(b"x" * 99, "x.txt"))


class PiecesTest(unittest.TestCase):
    """A shelf with two games' disks, a collection, and the files someone copied off them."""

    TAXI = [("LOADER", prg(0x0801, "loader")), *((f"MOD/{c}", prg(0x7530, f"mod {c}")) for c in "ABCD"),
            ("FILLER", prg(0x0801, "filler", 2000))]
    LONE = [("LONE", prg(0x0801, "lone")), ("LONE.2", prg(0x7B00, "lone 2")), ("OTHER", prg(0x0801, "other", 2000))]
    MANY = [("SYSGAME", prg(0x8000, "sysgame")), ("ONE", prg(0x0801, "one", 2000))]
    UNNAMED = [(f"HR.{i}", prg(0xA000, f"hr {i}")) for i in range(1, 5)] + [("RACE", prg(0x0801, "race", 2000))]
    NAMES = {"cab.d64": ("Cab Fare", "Q1"), "Cab Fare.p00": ("Cab Fare", "Q1"), "a.p00": ("Nineteen", "Q9"),
             "lone.d64": ("Lone", "Q2"), "other.prg": ("Other", "Q3")}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.c64 = c64 = root / "lib" / "c64"
        (c64 / "images").mkdir(parents=True)
        taxi, lone, many, unnamed = map(dict, (self.TAXI, self.LONE, self.MANY, self.UNNAMED))
        files = {
            "cab.d64": d64(self.TAXI), "lone.d64": d64(self.LONE), "many.d64": d64(self.MANY), "zz81.d64": d64(self.UNNAMED),
            "Cab Fare.p00": p00("LOADER", taxi["LOADER"]), "a.p00": p00("MOD/A", taxi["MOD/A"]), "b.prg": taxi["MOD/B"],
            "c.t64": t64([("MOD/C", taxi["MOD/C"])]),
            "lone2.prg": lone["LONE.2"], "other.prg": lone["OTHER"], "other again.t64": t64([("OTHER", lone["OTHER"])]),
            "sysgame.prg": many["SYSGAME"], "race.prg": unnamed["RACE"],
            **{f"h{i}.prg": unnamed[f"HR.{i}"] for i in range(1, 5)},
            "map1a.prg": prg(0xCC3A, "nowhere"),
        }
        for name, body in files.items():
            (c64 / name).write_bytes(body)
        (c64 / "images" / "Cab Fare-boxart.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(32))
        with zipfile.ZipFile(c64 / "d.zip", "w") as z:
            z.writestr("d.prg", taxi["MOD/D"])
        entries = "".join(f"<game><path>./{p}</path><name>{n}</name></game>" for p, (n, _) in self.NAMES.items())
        (c64 / "gamelist.xml").write_text(f"<gameList>{entries}</gameList>")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        self.addCleanup(self.svc.close)
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")
        self.st.many("INSERT INTO catalog(system, qid, label, aliases, year) VALUES('c64',?,?,?,1984)",
                     [(q, n, json.dumps([n])) for q, n in (("Q1", "Cab Fare"), ("Q2", "Lone"), ("Q3", "Other"), ("Q9", "Nineteen"))])
        history.match_system(self.st, "c64")
        self.assertTrue(pieces.due(self.st))
        pieces.read(self.st, self.svc.config)
        self.svc.rerank()

    def found(self):
        return {r["key"].split("/")[-1]: r["home"].split("/")[-1] for r in self.st.all("SELECT key, home FROM pieces")}

    def cards(self, **q):
        return {g["key"].split("/")[-1]: g for g in self.svc.games(system="c64", **q)["games"]}

    def qid(self, name):
        return self.st.one("SELECT qid FROM matches WHERE key = ?", (f"lib/c64/{name}",))["qid"]

    def test_what_is_a_piece(self):
        self.assertEqual(self.found(), {
            **dict.fromkeys(("Cab Fare.p00", "a.p00", "b.prg", "c.t64", "d.zip"), "cab.d64"),  # whatever holds them
            "lone2.prg": "lone.d64",  # alone, but it can't be started and the disk is a game's
            **dict.fromkeys(("h1.prg", "h2.prg", "h3.prg", "h4.prg"), "zz81.d64")})  # a set, on a disk nothing names
        self.assertFalse(pieces.due(self.st))

    def test_the_disk_is_the_card_with_the_pieces_cover(self):
        cards = self.cards()
        self.assertEqual(set(cards), {"cab.d64", "lone.d64", "many.d64", "zz81.d64", "other.prg", "sysgame.prg", "race.prg",
                                      "map1a.prg"})
        self.assertTrue(cards["cab.d64"]["cover"])
        self.st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('c64', 'Q1', 'Commodore_-_64', 'Cab Fare')")
        self.svc.rerank()
        self.assertTrue(self.cards()["cab.d64"]["cover"])  # the library's own box before libretro's
        self.assertEqual(self.svc.systems_list()[0]["games"], 8)
        self.st.set_setting("hide_copies", False)
        self.assertEqual(len(self.cards()), 19)

    def test_the_pages_say_so(self):
        page = self.svc.game("lib/c64/cab.d64")
        self.assertEqual([p["name"] for p in page["pieces"]], ["LOADER", "MOD/A", "MOD/C", "b", "d"])
        self.assertIsNone(page["piece_of"])
        self.assertNotIn("lib/c64/Cab Fare.p00", [a["key"] for a in page["also"]])
        self.assertEqual(self.svc.game("lib/c64/a.p00")["piece_of"], {"key": "lib/c64/cab.d64", "name": "Cab Fare"})

    def test_a_piece_is_no_other_game(self):
        self.assertIsNone(self.qid("a.p00"))  # its name is a game's
        history.match_system(self.st, "c64")
        self.assertIsNone(self.qid("a.p00"))
        self.assertEqual(self.qid("Cab Fare.p00"), "Q1")

    def test_the_owner_and_the_lists_come_first(self):
        history.pin(self.st, "lib/c64/a.p00", "Q9")
        self.svc.rerank()
        self.assertNotIn("a.p00", self.found())
        self.assertIn("a.p00", self.cards())
        sha = "c" * 40
        self.st.run("INSERT OR REPLACE INTO cartridge(key, size, mtime, sha1, facts) "
                    "SELECT key, size, mtime, ?, '{}' FROM games WHERE key = 'lib/c64/b.prg'", (sha,))
        self.st.run("INSERT INTO file_names(system, sha1, name, listed) VALUES('c64', ?, 'Bee', 'Bee (1984)(-).prg')", (sha,))
        self.svc.rerank()
        self.assertNotIn("b.prg", self.found())

    def test_with_its_disk_gone_a_piece_is_matched_again(self):
        (self.c64 / "cab.d64").unlink()
        library.save(self.st, "lib", self.c64.parent)
        self.svc.rerank()
        self.assertNotIn("a.p00", self.found())
        history.match_system(self.st, "c64", only_new=True)
        self.assertEqual(self.qid("a.p00"), "Q9")

    def test_one_program_twice_is_one_card(self):
        self.assertEqual(self.st.all("SELECT rank FROM copies WHERE key LIKE '%other%' ORDER BY rank"), [{"rank": 0}, {"rank": 1}])
        self.assertEqual(copies.refresh(self.st), copies.refresh(self.st))


if __name__ == "__main__":
    unittest.main()
