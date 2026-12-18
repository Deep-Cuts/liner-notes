"""The library game by game, for Picture Disc (linernotes/captures.py)."""

import tempfile
import unittest
from pathlib import Path

from linernotes import captures
from linernotes.store import Store


class CapturesTest(unittest.TestCase):
    """A C64 shelf by hand: what each file is comes from the tables the shelf is drawn from."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st = Store(Path(tmp.name) / "x.sqlite")

    def file(self, path, sha1, *, qid=None, named=None, kind="", part="", front="", grp=None, rank=0, lead=None,
             piece=False, system="c64"):
        key = f"lib/{system}/{path}"
        self.st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, size, mtime, seen_at, added_at) "
                    "VALUES(?,'lib',?,?,?,?,?,1,1,0,0)", (key, system, system, path, path, path.lower()))
        self.st.run("INSERT INTO cartridge(key, size, mtime, sha1) VALUES(?,1,1,?)", (key, sha1))
        if qid:
            self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?,?,'title',0)", (key, qid))
        if named:
            self.st.run("INSERT INTO file_names(system, sha1, name, kind, listed, part, front) VALUES(?,?,?,?,?,?,?)",
                        (system, sha1, named, kind, named, part, front))
        if grp:
            self.st.run("INSERT INTO copies(key, system, grp, rank) VALUES(?,?,?,?)",
                        (key, system, f"lib/{system}/{grp}", rank))
        if lead is not None:
            self.st.run("INSERT INTO series(key, system, name, place, lead) VALUES(?,?,'CD',1,?)", (key, system, lead))
        if piece:
            self.st.run("INSERT INTO pieces(key, system, home) VALUES(?,?,'lib/c64/hop.d64')", (key, system))

    def lines(self, system="c64"):
        return [(k, g.split("/")[-1], s) for k, g, s, _ in captures.games(self.st, system)]

    def test_a_game_is_its_copies_best_first_with_their_later_disks(self):
        self.file("a hop crack.d64", "a1", qid="Q1", grp="hop.d64", rank=1)
        self.file("hop.d64", "b1", qid="Q1", named="Hop", grp="hop.d64", rank=0)
        self.file("hop 10.d64", "b10", qid="Q1", named="Hop", part="Disk 10", front="b1", grp="hop.d64", rank=3)
        self.file("hop 2.d64", "b2", qid="Q1", named="Hop", part="Disk 2", front="b1", grp="hop.d64", rank=2)
        self.file("moth.prg", "c1", named="Moth")
        self.assertEqual(self.lines(), [("game", "hop.d64", "b1,b2,b10"), ("game", "hop.d64", "a1"), ("game", "moth.prg", "c1")])

    def test_what_may_hold_a_game_comes_last_and_the_rest_stays_out(self):
        self.file("cd 1.d64", "d1", named="CD", kind="collections", lead="lib/c64/cd 1.d64")
        self.file("cd 2.d64", "d2", qid="Q2", named="CD", kind="collections", lead="")  # a game's card has it
        self.file("demo.d64", "e1", named="Demo", kind="demos")
        self.file("mystery.d64", "f1")
        self.file("sprites.prg", "g1", piece=True)
        self.file("zap.d64", "h1", qid="Q3")
        self.assertEqual(self.lines(), [("game", "cd 2.d64", "d2"), ("game", "zap.d64", "h1"),
                                        ("other", "cd 1.d64", "d1"), ("other", "mystery.d64", "f1")])

    def test_a_folder_game_lists_its_files(self):
        self.file("rex", "r2", qid="Q4", system="zx")
        self.st.many("INSERT INTO folder_files(key, place, path, sha1) VALUES('lib/zx/rex',?,?,?)",
                     [(0, "rex.z80", "r2"), (1, "rex.tap", "r1")])
        self.file("tape 4", "t1", named="Tape 4", kind="covertapes", system="zx")
        self.file("my game", "m1", system="zx")  # nothing knows it, but a folder is a game
        self.st.run("INSERT INTO folder_files(key, place, path, sha1) VALUES('lib/zx/my game',0,'a.tap','m1')")
        self.assertEqual(self.lines("zx"), [("game", "my game", "m1"), ("game", "rex", "r2"), ("game", "rex", "r1"),
                                            ("other", "tape 4", "t1")])

    def test_a_line_is_four_cells_whatever_the_names(self):
        self.file("a\todd  name.d64", "a1", qid="Q1")
        self.assertEqual(captures.text(self.st, "c64"), captures.HEADER + "game\tlib/c64/a odd name.d64\ta1\ta odd name.d64\n")


if __name__ == "__main__":
    unittest.main()
