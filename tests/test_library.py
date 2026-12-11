import tempfile
import unittest
from pathlib import Path

from linernotes import library, match
from linernotes.store import Store

GAMELIST = """<?xml version="1.0"?>
<gameList>
  <game>
    <path>./Comet Garden (World).gb</path>
    <name>Comet Garden</name>
    <desc>A homebrew about tending comets.</desc>
    <releasedate>20190412T000000</releasedate>
    <developer>Example Homebrew</developer>
    <genre>Puzzle</genre>
    <image>./images/Comet Garden (World)-image.png</image>
    <thumbnail>./images/Comet Garden (World)-thumb.png</thumbnail>
  </game>
  <game>
    <path>./../../etc/passwd</path>
    <name>Escape</name>
  </game>
  <game>
    <path>./Hidden Thing (World).gb</path>
    <name>Hidden Thing</name>
    <hidden>true</hidden>
    <image>/etc/hostname</image>
  </game>
</gameList>
"""


def make_library(root: Path):
    gb = root / "gb"
    (gb / "images").mkdir(parents=True)
    (gb / "gamelist.xml").write_text(GAMELIST)
    for name in ("Comet Garden (World).gb", "Hidden Thing (World).gb", "Orbit, The (USA).gb",
                 "Orbit, The (USA).srm", "notes.txt"):
        (gb / name).write_bytes(b"\0" * 64)
    for name in ("Comet Garden (World)-image.png", "Comet Garden (World)-thumb.png",
                 "Comet Garden (World)-screenshot2.png", "Orbit, The (USA)-boxart.jpg",
                 "Orbit, The (USA)-screenshot.jpg"):
        (gb / "images" / name).write_bytes(b"img")
    cd = root / "segacd"
    cd.mkdir()
    (cd / "Disc Game (USA).cue").write_text("FILE x")
    (cd / "Disc Game (USA).bin").write_bytes(b"\0")
    multi = root / "psx" / "Two Discs (USA)"
    multi.mkdir(parents=True)
    (multi / "Two Discs (USA).m3u").write_text("a\nb")
    (root / "bios").mkdir()
    (root / "bios" / "scph1001.bin").write_bytes(b"\0")


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        make_library(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def games(self):
        out = {}
        for folder, games in library.scan_library("lib", self.root):
            for g in games:
                out[g.path] = g
        return out

    def test_gamelist_fields(self):
        g = self.games()["Comet Garden (World).gb"]
        self.assertEqual(g.name, "Comet Garden")
        self.assertEqual(g.released, "2019-04-12")
        self.assertEqual(g.year, 2019)
        self.assertEqual(g.cover, "gb/images/Comet Garden (World)-thumb.png")
        self.assertEqual(g.screenshots, ["gb/images/Comet Garden (World)-image.png",
                                         "gb/images/Comet Garden (World)-screenshot2.png"])
        self.assertEqual(g.key, "lib/gb/Comet Garden (World).gb")

    def test_unsafe_paths_are_ignored(self):
        games = self.games()
        self.assertFalse(any(".." in p for p in games))
        hidden = games["Hidden Thing (World).gb"]
        self.assertTrue(hidden.hidden)
        self.assertEqual(hidden.cover, "")

    def test_files_without_gamelist_entries(self):
        g = self.games()["Orbit, The (USA).gb"]
        self.assertEqual(g.name, "The Orbit")
        self.assertEqual(g.cover, "gb/images/Orbit, The (USA)-boxart.jpg")
        self.assertEqual(g.screenshots, ["gb/images/Orbit, The (USA)-screenshot.jpg"])
        self.assertNotIn("Orbit, The (USA).srm", self.games())
        self.assertNotIn("notes.txt", self.games())

    def test_cue_bin_and_folders(self):
        games = self.games()
        self.assertIn("Disc Game (USA).cue", games)
        self.assertNotIn("Disc Game (USA).bin", games)
        self.assertEqual(games["Two Discs (USA)"].system, "psx")
        self.assertFalse(any(g.folder == "bios" for g in games.values()))

    def test_save_and_rescan(self):
        store = Store(":memory:")
        r = library.save(store, "lib", self.root)
        self.assertEqual(r["added"], 5)
        (self.root / "gb" / "Orbit, The (USA).gb").unlink()
        r = library.save(store, "lib", self.root)
        self.assertEqual(r["removed"], 1)
        self.assertEqual(r["added"], 0)

    def test_dates(self):
        self.assertEqual(library.parse_date("19700101T000000"), ("", None))
        self.assertEqual(library.parse_date("199300"), ("1993", 1993))
        self.assertEqual(library.parse_date("19930600T000000"), ("1993-06", 1993))
        self.assertEqual(library.parse_date("nonsense"), ("", None))

    def test_name_from_file(self):
        self.assertEqual(library.name_from_file("Legend of Zelda, The - Link's Awakening (USA) (Rev 2)"),
                         "The Legend of Zelda - Link's Awakening")


class MatchTest(unittest.TestCase):
    CAT = [
        {"qid": "Q1", "names": ["The Legend of Zelda: Link's Awakening"], "year": 1993, "enwiki": "A"},
        {"qid": "Q2", "names": ["Mega Man II", "Mega Man 2"], "year": 1991, "enwiki": "B"},
        {"qid": "Q3", "names": ["Mega Man III"], "year": 1992, "enwiki": "C"},
        {"qid": "Q4", "names": ["The Addams Family"], "year": 1992, "enwiki": "D"},
        {"qid": "Q5", "names": ["Tetris"], "year": 1989, "enwiki": "Tetris (Game Boy video game)"},
        {"qid": "Q6", "names": ["Tetris"], "year": 1985, "enwiki": "Tetris"},
        {"qid": "Q7", "names": ["Pokémon Red and Blue", "Pokemon Red"], "year": 1996, "enwiki": "E"},
        {"qid": "Q8", "names": ["Same Name"], "year": 1990, "enwiki": None},
        {"qid": "Q9", "names": ["Same Name"], "year": 1990, "enwiki": None},
        {"qid": "Q10", "names": ["Metal Gear"], "year": 1987, "enwiki": "Metal Gear (video game)"},
    ]

    def setUp(self):
        self.ix = match.Index(self.CAT)

    def m(self, **game):
        best, _ = self.ix.match(game)
        return best and best["qid"]

    def test_subtitle_and_article(self):
        self.assertEqual(self.m(name="Legend of Zelda: Link's Awakening",
                                path="Legend of Zelda, The - Link's Awakening (USA).gb", year=1993), "Q1")
        self.assertEqual(self.m(name="Addams Family, The", path="x.gb"), "Q4")

    def test_a_short_title_is_not_a_prefix_of_every_sequel(self):
        self.assertIsNone(self.m(name="Metal Gear Solid: The Twin Snakes", path="x.iso"))

    def test_numbers_must_agree(self):
        self.assertEqual(self.m(name="Mega Man II", path="x.gb"), "Q2")
        self.assertEqual(self.m(name="Mega Man 3", path="x.gb"), "Q3")
        self.assertIsNone(self.m(name="Mega Man 4", path="x.gb"))

    def test_year_breaks_ties(self):
        self.assertEqual(self.m(name="Tetris", path="Tetris (World).gb", year=1989), "Q5")

    def test_accents(self):
        self.assertEqual(self.m(name="Pokemon Red", path="x.gb", year=1998), "Q7")

    def test_true_ties_are_left_alone(self):
        self.assertIsNone(self.m(name="Same Name", path="x.gb", year=1990))

    def test_unrelated_is_unmatched(self):
        self.assertIsNone(self.m(name="Tetris DX", path="x.gbc"))


if __name__ == "__main__":
    unittest.main()
