"""A collection's disks: its sides are one, its numbers one card, and a disk of one game that game's
(copies.py, pieces.twins, series.py)."""

import json
import tempfile
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import copies, library, pieces, series
from linernotes.app import Service
from linernotes.config import Config, Library
from test_pieces import d64, prg


class SeriesNameTest(unittest.TestCase):
    def test_a_number_names_a_disk_of_a_collection(self):
        for name, want in {"C64CD'96 Disk 0575": ("C64CD'96", 575), "Rik's Collection - Games Disk 083": ("Rik's Collection", 83),
                           "Blast from the Past - Volume 057": ("Blast from the Past", 57), "VJA Collection #034": ("VJA Collection", 34),
                           "Miscellaneous Collection - Disk 001a": ("Miscellaneous Collection", 1),
                           "20 Games": None, "Arcade Classics 7": None, "Disk 5": None, "Compilation 1942, 1943, 1944": None}.items():
            self.assertEqual(series.of(name), want, name)


class SeriesTest(unittest.TestCase):
    TAXI = [(f"MOD/{c}", prg(0x7530, f"mod {c}", 3000)) for c in "ABCDE"]
    LISTED = {  # file: (TOSEC's name, its name here, kind, year, maker, part)
        "taxi.d64": ("Cab Fare (1984)(Muse).d64", "Cab Fare", "", 1984, "Muse", ""),
        **{f"s{n}.d64": (f"Swap Box Disk {n:04} (1996)(Whiz-zards).d64", f"Swap Box Disk {n:04}", "collections", 1996, "Whiz-zards", "")
           for n in range(1, 6)},
        "p1.d64": ("Pal - Disk 001 (19xx)(-)(Side A).d64", "Pal - Disk 001", "compilations", None, "", ""),
        "p1b.d64": ("Pal - Disk 001 (19xx)(-)(Side B).d64", "Pal - Disk 001", "compilations", None, "", "Side B"),
        "p2.d64": ("Pal - Disk 002 (19xx)(-).d64", "Pal - Disk 002", "compilations", None, "", ""),
        "p2x.d64": ("Pal - Disk 002 (19xx)(-)[a].d64", "Pal - Disk 002", "compilations", None, "", ""),
        "t1.d64": ("20 Games (19xx)(-)(Disk 1 of 2 Side A).d64", "20 Games", "compilations", None, "", ""),
        "t2.d64": ("20 Games (19xx)(-)(Disk 1 of 2 Side B).d64", "20 Games", "compilations", None, "", "Disk 1, Side B"),
        "t3.d64": ("20 Games (19xx)(-)(Disk 2 of 2 Side A).d64", "20 Games", "compilations", None, "", "Disk 2, Side A"),
        "c1.d64": ("Compilation (19xx)(-).d64", "Compilation", "compilations", None, "", ""),
        "c2.d64": ("Compilation (19xx)(-)[a].d64", "Compilation", "compilations", None, "", ""),
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        c64 = root / "lib" / "c64"
        c64.mkdir(parents=True)
        own = lambda n: [(f"OWN {n}", prg(0x0801, f"own {n}", 4000)), (f"OTHER {n}", prg(0x0801, f"other {n}", 4000))]  # noqa: E731
        for name in self.LISTED:
            inside = own(name)
            if name == "taxi.d64":
                inside = self.TAXI
            elif name in ("s3.d64", "t3.d64"):  # nothing on them but the game, less its scores
                inside = [*self.TAXI, ("SCORES", prg(0xC000, name, 90))]
            elif name == "s4.d64":  # the game, and another
                inside = [*self.TAXI, *own(name)]
            (c64 / name).write_bytes(d64(inside))
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        self.addCleanup(self.svc.close)
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")
        for i, (name, (listed, title, kind, year, who, part)) in enumerate(self.LISTED.items()):
            self.st.run("INSERT INTO cartridge(key, size, mtime, sha1, facts) SELECT key, size, mtime, ?, '{}' FROM games "
                        "WHERE key = ?", (f"{i:040}", f"lib/c64/{name}"))
            self.st.run("INSERT INTO file_names(system, sha1, name, kind, listed, year, publisher, part) VALUES('c64',?,?,?,?,?,?,?)",
                        (f"{i:040}", title, kind, listed, year, who, part))
            shown = f"{title} ({part})" if part else title
            self.st.run("UPDATE games SET name = ?, sort_name = ?, year = ?, released = ? WHERE key = ?",
                        (shown, library.sort_key(shown), year, str(year or ""), f"lib/c64/{name}"))
        pieces.read(self.st, self.svc.config)
        self.svc.rerank()

    def cards(self, **q):
        return {g["key"].split("/")[-1]: g for g in self.svc.games(system="c64", **q)["games"]}

    def groups(self):
        out = {}
        for r in self.st.all("SELECT grp, key FROM copies ORDER BY grp, rank"):
            out.setdefault(r["grp"], []).append(r["key"].split("/")[-1])
        return sorted(out.values())

    def test_sides_and_a_disk_of_one_game(self):
        self.assertEqual(self.groups(), [["p1.d64", "p1b.d64"],  # p2x is listed with no side, so nothing says it is p2 again
                                         ["t1.d64", "t2.d64", "t3.d64"],  # t3 stays with its set, whatever it holds
                                         ["taxi.d64", "s3.d64"]])  # not s4, which holds another game too

    def test_a_shelf_shows_a_collection_once(self):
        cards = self.cards()
        self.assertEqual(sorted(cards), ["c1.d64", "c2.d64", "p1.d64", "p2.d64", "p2x.d64", "s1.d64", "t1.d64", "taxi.d64"])
        self.assertEqual((cards["s1.d64"]["name"], cards["s1.d64"]["collection"]), ("Swap Box", {"name": "Swap Box", "disks": 5}))
        self.assertNotIn("collection", cards["p1.d64"])  # two numbers are no collection
        self.assertEqual(self.svc.systems_list()[0]["games"], 8)
        self.assertEqual(self.svc.games(system="c64")["total"], 8)
        self.assertEqual({g["name"] for g in self.svc.year(1996)["games"]}, {"Swap Box"})
        self.assertIn("Swap Box", {g["name"] for s in self.svc.home()["shelves"] for g in s["games"]})
        self.st.set_setting("hide_copies", False)
        cards = self.cards()
        self.assertEqual(len(cards), len(self.LISTED))
        self.assertEqual(cards["s1.d64"]["name"], "Swap Box Disk 0001")

    def test_a_disk_named_for_a_game_is_not_lost(self):
        """Its file is named for a game, so it is matched to it: that game's only card, or one of its copies."""
        self.st.many("INSERT OR REPLACE INTO matches(key, qid, method, matched_at) VALUES(?,?,'title',0)",
                     [("lib/c64/taxi.d64", "Q1"), ("lib/c64/s2.d64", "Q1"), ("lib/c64/s5.d64", "Q5")])
        self.st.run("UPDATE games SET name = 'Cab' WHERE key = 'lib/c64/s2.d64'")
        self.st.run("UPDATE games SET name = 'Rampage' WHERE key = 'lib/c64/s5.d64'")
        self.svc.rerank()
        cards = self.cards()
        self.assertEqual(cards["s5.d64"]["name"], "Rampage")
        self.assertNotIn("collection", cards["s5.d64"])
        self.assertNotIn("s2.d64", cards)
        self.assertEqual(cards["taxi.d64"]["copies"], 3)
        self.assertEqual(len(self.svc.games(system="c64", collection="Swap Box")["games"]), 4)  # s2 and s3 are one game

    def test_its_list_has_every_disk(self):
        got = self.svc.games(system="c64", collection="Swap Box")
        self.assertEqual([g["name"] for g in got["games"]], [f"Swap Box Disk {n:04}" for n in range(1, 6)])
        self.assertEqual(got["total"], 5)

    def test_a_search_finds_the_disk(self):
        self.assertEqual([g["name"] for g in self.cards(q="swap box").values()], ["Swap Box"])
        self.assertEqual([g["name"] for g in self.cards(q="swap 0004").values()], ["Swap Box Disk 0004"])
        self.assertEqual([g["name"] for g in self.cards(q="s5").values()], ["Swap Box Disk 0005"])  # by its file's name

    def test_the_pages_lead_to_each_other(self):
        self.assertEqual([a["key"] for a in self.svc.game("lib/c64/taxi.d64")["also"]], ["lib/c64/s3.d64"])
        page = self.svc.game("lib/c64/s3.d64")
        self.assertEqual([a["key"] for a in page["also"]], ["lib/c64/taxi.d64"])
        self.assertEqual(page["collection"], {"name": "Swap Box", "disks": 5})
        self.assertIsNone(self.svc.game("lib/c64/taxi.d64")["collection"])
        self.assertEqual(len(self.svc.game("lib/c64/t1.d64")["also"]), 2)

    def test_it_is_settled(self):
        before = json.dumps([self.groups(), self.st.all("SELECT * FROM series ORDER BY key")])
        copies.refresh(self.st)
        self.assertEqual(series.refresh(self.st), series.hidden(self.st))
        self.assertEqual(before, json.dumps([self.groups(), self.st.all("SELECT * FROM series ORDER BY key")]))
        self.assertEqual(series.hidden(self.st), 3)  # 2, 4 and 5: 3 is hidden as a copy


if __name__ == "__main__":
    unittest.main()
