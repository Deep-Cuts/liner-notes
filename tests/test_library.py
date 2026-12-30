import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from linernotes import gamelists, library, match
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


class DiscAndFolderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_playlist_is_one_game(self):
        psx = self.root / "psx"
        psx.mkdir()
        (psx / "Saga.m3u").write_text("Saga (Disc 1).cue\nSaga (Disc 2).cue\n")
        for n in (1, 2):
            (psx / f"Saga (Disc {n}).cue").write_text(f'FILE "Saga (Disc {n}).bin" BINARY\n')
            (psx / f"Saga (Disc {n}).bin").write_bytes(b"x" * 10)
        games = library.scan_system("lib", self.root, "psx")
        self.assertEqual([g.path for g in games], ["Saga.m3u"])
        self.assertEqual(games[0].size, len("Saga (Disc 1).cue\nSaga (Disc 2).cue\n") +
                         2 * len('FILE "Saga (Disc 1).bin" BINARY\n') + 20)

    def test_a_playlist_cannot_reach_outside_the_system_folder(self):
        import os
        secret = self.root / "outside"
        secret.mkdir()
        (secret / "id_ed25519").write_text("key")
        psx = self.root / "psx"
        psx.mkdir()
        os.symlink(secret, psx / "discs")
        (psx / "Game.m3u").write_text("discs/id_ed25519\ngamelist.xml\nimages/x.bin\n")
        (psx / "gamelist.xml").write_text("<gameList/>")
        self.assertEqual(library.referenced(psx, "Game.m3u"), [])

    def test_folders_the_gamelist_reaches_into_are_not_games(self):
        snes = self.root / "snes"
        (snes / "USA").mkdir(parents=True)
        (snes / "USA" / "Foo.sfc").write_bytes(b"x")
        (snes / "gamelist.xml").write_text("<gameList><game><path>./USA/Foo.sfc</path>"
                                           "<name>Foo</name></game></gameList>")
        (snes / "Empty Category" / "Inner").mkdir(parents=True)
        self.assertEqual([g.path for g in library.scan_system("lib", self.root, "snes")],
                         ["USA/Foo.sfc"])

    def test_games_that_are_folders_of_folders_stay_whole(self):
        for sysdir, game in (("wiiu", "Moon Racer [ABCD]"), ("dos", "Cave Crawler.pc")):
            (self.root / sysdir / game / "code").mkdir(parents=True)
            (self.root / sysdir / game / "code" / "main.rpx").write_bytes(b"x")
            (self.root / sysdir / game / "content").mkdir()
            self.assertEqual([g.path for g in library.scan_system("lib", self.root, sysdir)], [game])
        # In a category, a folder of folders is still one game.
        (self.root / "amiga500" / "Hacks" / "Big Game" / "disks").mkdir(parents=True)
        (self.root / "amiga500" / "Hacks" / "Big Game" / "disks" / "a.adf").write_bytes(b"x")
        self.assertEqual([g.path for g in library.scan_system("lib", self.root, "amiga500")],
                         ["Hacks/Big Game"])

    def test_unscraped_games_beside_scraped_ones_in_a_subfolder(self):
        snes = self.root / "snes"
        (snes / "USA").mkdir(parents=True)
        (snes / "USA" / "Alpha Quest (USA).sfc").write_bytes(b"x")
        (snes / "USA" / "Beta Run (USA).sfc").write_bytes(b"x")
        (snes / "gamelist.xml").write_text("<gameList><game><path>./USA/Alpha Quest (USA).sfc</path>"
                                           "<name>Alpha Quest</name></game></gameList>")
        self.assertEqual(sorted(g.path for g in library.scan_system("lib", self.root, "snes")),
                         ["USA/Alpha Quest (USA).sfc", "USA/Beta Run (USA).sfc"])

    def test_a_category_folder_holds_games(self):
        amiga = self.root / "amiga500"
        (amiga / "Hacks" / "Comet Garden AGA").mkdir(parents=True)
        (amiga / "Hacks" / "Comet Garden AGA" / "disk1.adf").write_bytes(b"x")
        (amiga / "Hacks" / "Lantern Moth").mkdir()
        (amiga / "Hacks" / "Lantern Moth" / "Lantern Moth.adf").write_bytes(b"y")
        games = {g.path: g.name for g in library.scan_system("lib", self.root, "amiga500")}
        self.assertEqual(games, {"Hacks/Comet Garden AGA": "Comet Garden AGA",
                                 "Hacks/Lantern Moth": "Lantern Moth"})

    def test_a_folder_of_unrelated_games_is_a_category(self):
        disks = self.root / "apple2" / "Disk Images"
        (disks / "waste").mkdir(parents=True)
        for n in ("001.dsk", "002.dsk", "Frogger.dsk", "Lode Runner.dsk", "Choplifter.do",
                  "Karateka.do", "Taxman.dsk", "Sabotage.dsk", "waste/master1.nib",
                  "waste/master2.nib"):
            (disks / n).write_bytes(b"x")
        paths = sorted(g.path for g in library.scan_system("lib", self.root, "apple2"))
        self.assertEqual(len(paths), 9)
        self.assertIn("Disk Images/Frogger.dsk", paths)
        self.assertIn("Disk Images/waste", paths)

    def test_letter_folders_in_a_shelf_are_shelves_too(self):
        c64 = self.root / "c64"
        for letter, names in (("A", ["ALIENS.D64", "AZTEC.D64", "ARKANOID.D64", "AIRWOLF.D64",
                                     "ARCHON.D64", "ANTICS.D64", "AXIS.D64", "ASTRO.D64"]),
                              ("B", ["BC.D64", "BOULDER.D64"])):
            (c64 / "D64" / letter).mkdir(parents=True)
            for n in names:
                (c64 / "D64" / letter / n).write_bytes(b"x")
        paths = sorted(g.path for g in library.scan_system("lib", self.root, "c64"))
        self.assertIn("D64/A/ARKANOID.D64", paths)
        self.assertNotIn("D64/A", paths)
        # Too few to tell apart from a game's disks: "B" stays one game.
        self.assertIn("D64/B", paths)

    def test_the_disks_of_one_game_stay_one_game(self):
        a2 = self.root / "apple2"
        for folder, names in (
                ("Wizardry V", [f"wiz5_{c}.dsk" for c in "abcdefghi"]),
                ("Deathlord", ["boot.nib", "masterA.nib", "masterB.nib", "scenarioA.nib",
                               "scenarioB.nib", "death.doc"]),
                ("Wasteland", [f"Wasteland (Disk {n} of 4 Side {s}).nib" for n in "1234" for s in "AB"]),
                ("Eamon", [f"Eamon {n:03} - Adventure {n}.dsk" for n in range(1, 30)])):
            (a2 / folder).mkdir(parents=True)
            for n in names:
                (a2 / folder / n).write_bytes(b"x")
        self.assertEqual(sorted(g.path for g in library.scan_system("lib", self.root, "apple2")),
                         ["Deathlord", "Eamon", "Wasteland", "Wizardry V"])

    def test_discs_the_gamelist_reaches_into_belong_to_their_playlist(self):
        psx = self.root / "psx"
        (psx / "Saga").mkdir(parents=True)
        (psx / "Saga" / "Saga.m3u").write_text("Saga (Disc 1).chd\nSaga (Disc 2).chd\n")
        for n in (1, 2):
            (psx / "Saga" / f"Saga (Disc {n}).chd").write_bytes(b"x")
        (psx / "Other").mkdir()
        (psx / "Other" / "Iron Owl.cue").write_text(
            'FILE "Iron Owl (Track 1).bin" BINARY\nFILE "Iron Owl (Track 2).bin" BINARY\n')
        for n in (1, 2):
            (psx / "Other" / f"Iron Owl (Track {n}).bin").write_bytes(b"x")
        (psx / "gamelist.xml").write_text(
            "<gameList><game><path>./Saga/Saga (Disc 2).chd</path><name>Disc 2</name></game>"
            "<game><path>./Saga/Saga.m3u</path><name>Saga</name></game>"
            "<game><path>./Other/Iron Owl.cue</path><name>Iron Owl</name></game></gameList>")
        self.assertEqual(sorted(g.path for g in library.scan_system("lib", self.root, "psx")),
                         ["Other/Iron Owl.cue", "Saga/Saga.m3u"])

    def test_a_cue_sheet_keeps_its_audio_tracks(self):
        pce = self.root / "pcenginecd"
        pce.mkdir()
        (pce / "Comet.cue").write_text('FILE "Comet 01.iso" BINARY\nFILE "Comet 02.wav" WAVE\n'
                                       'FILE "Comet 03.ogg" OGG\n')
        for n in ("Comet 01.iso", "Comet 02.wav", "Comet 03.ogg"):
            (pce / n).write_bytes(b"x")
        self.assertEqual(library.referenced(pce, "Comet.cue"),
                         ["Comet 01.iso", "Comet 02.wav", "Comet 03.ogg"])

    def test_a_dot_in_a_category_name_is_still_a_category(self):
        snes = self.root / "snes"
        (snes / "Hacks v1.2" / "Tin Knight DX").mkdir(parents=True)
        (snes / "Hacks v1.2" / "Tin Knight DX" / "Tin Knight DX.sfc").write_bytes(b"x")
        self.assertEqual([g.path for g in library.scan_system("lib", self.root, "snes")],
                         ["Hacks v1.2/Tin Knight DX"])

    def test_an_empty_or_unmounted_library_removes_nothing(self):
        from linernotes.store import Store
        store = Store(":memory:")
        make_library(self.root)
        first = library.save(store, "lib", self.root)
        self.assertGreater(first["added"], 0)
        empty = Path(self.tmp.name) / "gone"
        empty.mkdir()
        report = library.save(store, "lib", empty)
        self.assertEqual(report["removed"], 0)
        self.assertEqual(store.one("SELECT COUNT(*) n FROM games")["n"], first["added"])

        # A system on a drive of its own that drops while its files are read: an empty mount point is left.
        games = lambda: store.all("SELECT key, size, name FROM games WHERE folder = 'gb' ORDER BY key")
        before, text = games(), library._text

        def drop(*a):
            for p in (self.root / "gb").glob("*.*"):
                p.unlink()
            shutil.rmtree(self.root / "gb")
            (self.root / "gb").mkdir()
            return text(*a)
        with mock.patch.object(library, "_text", side_effect=drop):
            library.save(store, "lib", self.root)
        self.assertEqual(games(), before)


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

    def test_a_scan_that_finds_nothing_new_writes_nothing(self):
        store = Store(":memory:")
        library.save(store, "lib", self.root)
        rows = store.all("SELECT * FROM games ORDER BY key")
        r = library.save(store, "lib", self.root)
        self.assertEqual((r["added"], r["updated"], r["removed"]), (0, 5, 0))
        self.assertEqual(store.all("SELECT * FROM games ORDER BY key"), rows)  # seen_at too: what is kept from it stays
        (self.root / "gb" / "Orbit, The (USA).gb").write_bytes(b"\0" * 65)
        library.save(store, "lib", self.root)
        changed = [g["path"] for g, old in zip(store.all("SELECT * FROM games ORDER BY key"), rows) if g != old]
        self.assertEqual(changed, ["Orbit, The (USA).gb"])

    def test_two_scans_at_once_remove_no_game(self):
        store = Store(self.root / "db.sqlite")
        self.addCleanup(store.close)
        n = library.save(store, "lib", self.root)["added"]
        short, stop = [], threading.Event()

        def scan(folders):
            while not stop.is_set():
                library.save(store, "lib", self.root, folders=folders)
        threads = [threading.Thread(target=scan, args=(f,)) for f in (None, ["gb"])]
        for t in threads:
            t.start()
        for _ in range(200):
            short += [c for r in store.all("SELECT COUNT(*) AS n FROM games") if (c := r["n"]) != n]
        stop.set()
        for t in threads:
            t.join()
        self.assertEqual(short, [])

    def test_a_name_that_is_not_utf8_stops_no_scan(self):
        store = Store(":memory:")
        try:
            (self.root / "gb" / os.fsdecode(b"Pok\xe9mon.gb")).write_bytes(b"x")
            (self.root / "gb" / "images" / os.fsdecode(b"Orbit, The (USA)-screenshot\xe9.png")).write_bytes(b"x")
        except OSError:
            self.skipTest("this file system takes only UTF-8 names")
        self.assertEqual(library.save(store, "lib", self.root)["added"], 5)

    def test_a_drive_that_is_away_keeps_its_games(self):
        store = Store(":memory:")
        drive = self.root.parent / f"{self.root.name}-drive"
        drive.mkdir()
        self.addCleanup(shutil.rmtree, drive, True)
        (drive / "Far.nes").write_bytes(b"x")
        (self.root / "nes").symlink_to(drive)
        (self.root / "snes").mkdir()
        (self.root / "snes" / "Near.sfc").write_bytes(b"x")
        self.assertEqual(library.save(store, "lib", self.root)["added"], 7)
        shutil.rmtree(drive)  # a link to nowhere
        (self.root / "snes" / "Near.sfc").unlink()  # an empty mount point
        self.assertEqual(library.save(store, "lib", self.root)["removed"], 0)
        (self.root / "nes").unlink()
        (self.root / "snes").rmdir()
        self.assertEqual(library.save(store, "lib", self.root)["removed"], 2)

    def test_a_gamelist_cut_short_wipes_nothing(self):
        store = Store(":memory:")
        library.save(store, "lib", self.root)
        rows = store.all("SELECT * FROM games ORDER BY key")
        gl = self.root / "gb" / "gamelist.xml"
        gl.write_text(gl.read_text()[:-20])
        library.save(store, "lib", self.root)
        self.assertEqual(store.all("SELECT * FROM games ORDER BY key"), rows)
        self.assertTrue(store.one("SELECT 1 AS x FROM events WHERE message LIKE '%kept what it said%'"))

    def test_a_list_cut_short_or_in_an_unknown_encoding_loses_no_folder(self):
        store = Store(":memory:")
        (self.root / "nes" / "Hacks").mkdir(parents=True)
        (self.root / "nes" / "Hacks" / "Moth.nes").write_bytes(b"x")
        (self.root / "nes" / "Near.nes").write_bytes(b"x")
        gl = self.root / "nes" / "gamelist.xml"
        gl.write_text("<gameList><game><path>./Hacks/Moth.nes</path></game><game><path>./Near.nes</path></game></gameList>")
        library.save(store, "lib", self.root)
        rows = store.all("SELECT * FROM games ORDER BY key")
        self.assertIn("lib/nes/Hacks/Moth.nes", [r["key"] for r in rows])
        for broken in ("<gameList><game><path>./Near", '<?xml version="1.0" encoding="Shift_JIS"?><gameList/>',
                       '<?xml version="1.0" encoding="x-unknown"?><gameList/>'):
            gl.write_text(broken)
            library.save(store, "lib", self.root)
            self.assertEqual(store.all("SELECT * FROM games ORDER BY key"), rows, broken)
            with self.assertRaises(gamelists.Unreadable):
                gamelists.apply(gl.parent, [gamelists.Fill(path="Near.nes", name="Near", fields={"desc": "d"})])

    def test_a_share_that_drops_during_a_scan_keeps_what_was_not_read(self):
        store = Store(":memory:")
        for folder in ("nes", "psx", "snes"):
            (self.root / folder).mkdir(exist_ok=True)
            (self.root / folder / "Near.zip").write_bytes(b"x")
        library.save(store, "lib", self.root)
        rows = store.all("SELECT * FROM games ORDER BY key")
        away, real, listdir = self.root.parent / f"{self.root.name}-away", library.scan_system, os.listdir

        def gone():
            os.rename(self.root, away)
            self.root.mkdir()

        def between(lib, root, folder):
            out = real(lib, root, folder)
            if folder == "nes":
                gone()
            return out

        def inside(path):
            out = listdir(path)
            if str(path).endswith("nes") and not away.exists():
                gone()
            return out
        for patch in (mock.patch.object(library, "scan_system", between), mock.patch.object(library.os, "listdir", inside)):
            with patch:
                library.save(store, "lib", self.root)
            self.root.rmdir()
            os.rename(away, self.root)
            self.assertEqual(store.all("SELECT * FROM games ORDER BY key"), rows)

    def test_a_full_path_names_the_file_it_ends_in(self):
        gl = self.root / "gb" / "gamelist.xml"
        gl.write_text(gl.read_text().replace("./Comet", "/home/pi/RetroPie/roms/gb/Comet", 1)
                      .replace("./Hidden", "~/RetroPie/roms/gb/Hidden", 1))
        games = self.games()
        self.assertEqual(games["Comet Garden (World).gb"].name, "Comet Garden")
        self.assertTrue(games["Hidden Thing (World).gb"].hidden)
        self.assertIsNone(library.entry_path("/home/pi/roms/gb/../../etc/passwd", self.root / "gb"))

    def test_dates(self):
        self.assertEqual(library.parse_date("19700101T000000"), ("", None))
        self.assertEqual(library.parse_date("199300"), ("1993", 1993))
        self.assertEqual(library.parse_date("19930600T000000"), ("1993-06", 1993))
        self.assertEqual(library.parse_date("nonsense"), ("", None))

    def test_name_from_file(self):
        self.assertEqual(library.name_from_file("Saga of Wren, The - Lantern's Wake (USA) (Rev 2)"),
                         "The Saga of Wren - Lantern's Wake")


class MatchTest(unittest.TestCase):
    CAT = [
        {"qid": "Q1", "names": ["The Saga of Wren: Lantern's Wake"], "year": 1993, "enwiki": "A"},
        {"qid": "Q2", "names": ["Tin Knight II", "Tin Knight 2"], "year": 1991, "enwiki": "B"},
        {"qid": "Q3", "names": ["Tin Knight III"], "year": 1992, "enwiki": "C"},
        {"qid": "Q4", "names": ["The Hollow Family"], "year": 1992, "enwiki": "D"},
        {"qid": "Q5", "names": ["Blockfall"], "year": 1989, "enwiki": "Blockfall (Game Boy video game)"},
        {"qid": "Q6", "names": ["Blockfall"], "year": 1985, "enwiki": "Blockfall"},
        {"qid": "Q7", "names": ["Étoile Red and Blue", "Etoile Red"], "year": 1996, "enwiki": "E"},
        {"qid": "Q8", "names": ["Same Name"], "year": 1990, "enwiki": None},
        {"qid": "Q9", "names": ["Same Name"], "year": 1990, "enwiki": None},
        {"qid": "Q10", "names": ["Iron Owl"], "year": 1987, "enwiki": "Iron Owl (video game)"},
        {"qid": "Q11", "names": ["Moth Bros."], "year": 1983, "enwiki": "Moth Bros."},
        {"qid": "Q12", "names": ["Super Moth Bros."], "year": 1985, "enwiki": "Super Moth Bros."},
        {"qid": "Q13", "names": ["Rooftop Fighter II: The Night Shift"], "year": 1991, "enwiki": "SF2"},
        {"qid": "Q14", "names": ["Rooftop Fighter II Turbo"], "year": 1992, "enwiki": "SF2T"},
        {"qid": "Q15", "names": ["Lamplighter"], "year": 1993, "enwiki": "Acme's Lamplighter (video game)"},
        {"qid": "Q16", "names": ["Acme's Harbor Lights: Return to the Bay"], "year": 2002, "enwiki": "HL"},
        {"qid": "Q17", "names": ["Acme's Harbor Lights"], "year": 1994, "enwiki": "Acme's Harbor Lights"},
        {"qid": "Q18", "names": ["Moss's Long Voyage"], "year": 1993, "enwiki": "Moss's Long Voyage"},
        {"qid": "Q19", "names": ["Long Voyage"], "year": 1993, "enwiki": "Long Voyage"},
        {"qid": "Q20", "names": ["Pip's Long Voyage"], "year": 1993, "enwiki": "Pip's Long Voyage"},
    ]

    def setUp(self):
        self.ix = match.Index(self.CAT)

    def m(self, **game):
        best, _ = self.ix.match(game)
        return best and best["qid"]

    def test_subtitle_and_article(self):
        self.assertEqual(self.m(name="Saga of Wren: Lantern's Wake",
                                path="Saga of Wren, The - Lantern's Wake (USA).gb", year=1993), "Q1")
        self.assertEqual(self.m(name="Hollow Family, The", path="x.gb"), "Q4")

    def test_an_exact_name_beats_a_closer_year(self):
        self.assertEqual(self.m(name="Moth Bros.", path="x.nes", year=1986), "Q11")

    def test_edition_words_make_another_game(self):
        self.assertEqual(self.m(name="Rooftop Fighter II", path="x.sfc", year=1992), "Q13")

    def test_possessive_publisher_prefix(self):
        self.assertEqual(self.m(name="Harbor Lights", path="x.md", year=1994), "Q17")

    def test_a_maker_is_cut_only_when_two_words_are_left(self):
        # "Acme's Lamplighter" left as one word would be "Konami's Tennis" for every Tennis.
        self.assertIsNone(self.m(name="Acme's Lamplighter", path="x.md", year=1993))

    def test_two_names_cut_of_their_makers_are_not_one_game(self):
        # Bonk's Adventure is not Kirby's Adventure, though both are an Adventure.
        best, cands = self.ix.match({"name": "Fen's Long Voyage", "path": "x.nes", "year": 1993})
        self.assertEqual(best["qid"], "Q19")
        self.assertTrue(best.get("cut"))
        self.assertFalse([c for c in cands if c["qid"] == "Q18" and c["exact"]])

    def test_a_name_in_full_beats_one_with_its_maker_cut(self):
        self.assertEqual(self.m(name="Pip's Long Voyage", path="x.nes", year=1993), "Q20")
        self.assertEqual(self.m(name="Long Voyage", path="x.nes", year=1993), "Q19")

    def test_same_name_keys(self):
        self.assertIn(match.key("Harbor Lights"), match.keys("Acme's Harbor Lights"))
        self.assertNotIn(match.key("Kirby's Long Voyage"), match.keys("Bonk's Long Voyage"))
        self.assertNotIn(match.key("Bonk's Long Voyage"), match.keys("Kirby's Long Voyage"))
        self.assertNotIn(match.key("Lamplighter"), match.keys("Acme's Lamplighter"))

    def test_a_catalogue_name_with_its_maker_matches_a_dump_without_it(self):
        best, _ = self.ix.match({"name": "Harbor Lights - Return to the Bay",
                                 "path": "Harbor Lights - Return to the Bay (USA).gba"})
        self.assertEqual((best["qid"], best["exact"]), ("Q16", True))

    def test_a_short_title_is_not_a_prefix_of_every_sequel(self):
        self.assertIsNone(self.m(name="Iron Owl Solid: The Twin Moons", path="x.iso"))

    def test_super_and_junior_are_other_games(self):
        ix = match.Index([{"qid": "Q1", "names": ["Night Moth"], "year": 1980, "enwiki": None}])
        for name in ("Super Night Moth", "Jr. Night Moth", "Night Moth Junior"):
            self.assertIsNone(ix.match({"name": name, "path": "x.a52", "year": 1980})[0], name)

    def test_numbers_must_agree(self):
        self.assertEqual(self.m(name="Tin Knight II", path="x.gb"), "Q2")
        self.assertEqual(self.m(name="Tin Knight 3", path="x.gb"), "Q3")
        self.assertIsNone(self.m(name="Tin Knight 4", path="x.gb"))

    def test_year_breaks_ties(self):
        self.assertEqual(self.m(name="Blockfall", path="Blockfall (World).gb", year=1989), "Q5")

    def test_accents(self):
        self.assertEqual(self.m(name="Etoile Red", path="x.gb", year=1998), "Q7")

    def test_true_ties_are_left_alone(self):
        self.assertIsNone(self.m(name="Same Name", path="x.gb", year=1990))

    def test_unrelated_is_unmatched(self):
        self.assertIsNone(self.m(name="Blockfall DX", path="x.gbc"))


class JobsTest(unittest.TestCase):
    def test_a_cancelled_job_does_not_swallow_the_next_request(self):
        import threading
        from linernotes.jobs import Runner
        from linernotes.store import Store
        r = Runner(Store(":memory:"))
        gate = threading.Event()
        r.submit("lane", "blocker", "Blocker", lambda job: gate.wait(5))
        queued = r.submit("lane", "sync", "Sync", lambda job: "first")
        r.cancel(queued.id)
        again = r.submit("lane", "sync", "Sync", lambda job: "second")
        self.assertIsNot(again, queued)
        gate.set()


if __name__ == "__main__":
    unittest.main()
