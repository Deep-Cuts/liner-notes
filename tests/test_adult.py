"""Adult-game classification, hide/blur/show filtering, corrections, and masters/pressing checks."""

import datetime as dt
import hashlib
import json
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

import offline  # noqa: F401
from linernotes import (adult, bands, boxart, corrections, dumps, follow, gems, igdb, library, masters, names,
                        pressbuild, pressing, spotlight)
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store

NOW = 1_790_000_000.0
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40
SHA_D = "d" * 40
SHA_E = "e" * 40


class AdultTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = Config(libraries=[], data=self.root / "data", dats=None)
        self.store = Store(self.cfg.db)

    def _add_game(self, key: str, system: str, name: str, path: str, *, year: int = 1990,
                  genre: str = "", qid: str | None = None, sha1: str | None = None,
                  folder_sha1: str | None = None, cover: str = ""):
        self.store.run(
            """INSERT INTO games(key, library, folder, system, path, name, sort_name, year, genre,
                                 cover, added_at, seen_at)
               VALUES(?, 'lib', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (key, system, system, path, name, name.lower(), year, genre, cover, NOW, NOW),
        )
        if qid:
            self.store.run(
                "INSERT INTO matches(key, qid, method, score, matched_at) VALUES(?, ?, 'title', 1.0, ?)",
                (key, qid, NOW),
            )
        if sha1:
            self.store.run(
                "INSERT INTO cartridge(key, size, mtime, crc32, sha1) VALUES(?, 1024, 1.0, '00000000', ?)",
                (key, sha1),
            )
        if folder_sha1:
            self.store.run(
                "INSERT INTO folder_files(key, place, path, sha1) VALUES(?, 0, 'disk1.dsk', ?)",
                (key, folder_sha1),
            )

    def _add_catalog(self, system: str, qid: str, label: str, *, year: int = 1990,
                     enwiki: str | None = None, links: int = 5, released: str = "", dumped: int = 1):
        self.store.run(
            """INSERT INTO catalog(system, qid, label, aliases, year, enwiki, links, kind, released, dumped)
               VALUES(?, ?, ?, '[]', ?, ?, ?, '', ?, ?)""",
            (system, qid, label, year, enwiki, links, released, dumped),
        )
        self.store.run(
            "INSERT OR IGNORE INTO catalog_state(system, fetched_at, count) VALUES(?, ?, 1)",
            (system, NOW),
        )

    def _add_title(self, tid: int, system: str, grp: str, name: str, sha1: str, dump_name: str, *,
                   year: int = 1991, genre: str = "", qid: str | None = None):
        self.store.run(
            """INSERT INTO titles(id, system, grp, name, sort_name, year, genre, kind, qid, seen_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, '', ?, ?)""",
            (tid, system, grp, name, name.lower(), year, genre, qid, NOW),
        )
        self.store.run(
            """INSERT INTO dumps(system, sha1, name, source, title, grp)
               VALUES(?, ?, ?, 'no-intro', ?, ?)""",
            (system, sha1, dump_name, tid, grp),
        )

    def test_wikidata_genres_and_no_false_positives(self):
        self.store.many(
            "INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES(?, ?, NULL, ?)",
            [
                ("Q5001", "Erotic video game", NOW),
                ("Q5002", "Strip Poker", NOW),
                ("Q5003", "Action game", NOW),
                ("Q5004", "Adult", NOW),
            ],
        )
        self.store.many(
            "INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES(?, ?, NULL, ?, ?)",
            [
                ("Q10", "Velvet Nights", json.dumps({"facts": {"P136": [{"id": "Q5001"}]}}), NOW),
                ("Q11", "Essex Voyage", json.dumps({"facts": {"P136": [{"id": "Q5003"}]}}), NOW),
                ("Q12", "Sextant", json.dumps({"facts": {"P136": [{"id": "Q5003"}]}}), NOW),
            ],
        )
        self._add_catalog("nes", "Q10", "Velvet Nights")
        self._add_catalog("nes", "Q11", "Essex Voyage")
        self._add_catalog("nes", "Q12", "Sextant")
        self._add_game("lib/nes/g1.nes", "nes", "Velvet Nights", "g1.nes", qid="Q10")
        self._add_game("lib/nes/g2.nes", "nes", "Essex Voyage", "g2.nes", qid="Q11")
        self._add_game("lib/nes/g3.nes", "nes", "Sextant", "g3.nes", qid="Q12")
        self._add_game("lib/nes/g4.nes", "nes", "Card Night", "g4.nes", genre="Action, Eroge")
        self._add_game("lib/nes/g5.nes", "nes", "Adult Swim", "g5.nes", genre="Adult-oriented comedy")
        self._add_title(1, "nes", "t1", "Late Quiz", SHA_A, "Late Quiz (Japan)", genre="Hentai")
        self.store.run(
            """INSERT INTO known_names(system, key, title, search, genre, source, qid, title_id)
               VALUES('nes', 'k1', 'Harbor Poker', 'harbor poker', 'Strip poker', 'libretro', 'Q13', NULL)"""
        )

        adult.rebuild(self.store)
        self.assertTrue(adult.is_adult_item(self.store, "nes", "Q10"))
        self.assertTrue(adult.is_adult_game(self.store, "lib/nes/g1.nes"))
        self.assertFalse(adult.is_adult_item(self.store, "nes", "Q11"))
        self.assertFalse(adult.is_adult_item(self.store, "nes", "Q12"))
        self.assertTrue(adult.is_adult_game(self.store, "lib/nes/g4.nes"))
        self.assertFalse(adult.is_adult_game(self.store, "lib/nes/g5.nes"))
        self.assertEqual(adult.adult_titles(self.store, "nes", [1]), {1})
        self.assertTrue(adult.is_adult_dump(self.store, "nes", SHA_A))
        self.assertTrue(adult.is_adult_item(self.store, "nes", "Q13"))

    def test_igdb_themes_and_fields(self):
        self.assertIn("themes.name", igdb.FIELDS.split(","))
        self._add_game("lib/snes/a.sfc", "snes", "Midnight Club", "a.sfc", qid="Q20")
        self._add_game("lib/snes/b.sfc", "snes", "Moon Pinball", "b.sfc", qid="Q21")
        self._add_game("lib/snes/c.sfc", "snes", "Sunny Quest", "c.sfc", qid="Q22")
        self.store.many(
            "INSERT INTO igdb(key, game, how, score, data, tried_at) VALUES(?, ?, 'name', 1.0, ?, ?)",
            [
                ("lib/snes/a.sfc", 101, json.dumps({"id": 101, "themes": [{"id": 42, "name": "Romance"}]}), NOW),
                ("lib/snes/b.sfc", 102, json.dumps({"id": 102, "themes": [{"id": 99, "name": "Erotic"}]}), NOW),
                ("lib/snes/c.sfc", 103, json.dumps({"id": 103, "themes": [{"id": 1, "name": "Action"}]}), NOW),
            ],
        )
        adult.rebuild(self.store)
        self.assertTrue(adult.is_adult_game(self.store, "lib/snes/a.sfc"))
        self.assertTrue(adult.is_adult_item(self.store, "snes", "Q20"))
        self.assertTrue(adult.is_adult_game(self.store, "lib/snes/b.sfc"))
        self.assertFalse(adult.is_adult_game(self.store, "lib/snes/c.sfc"))

    def test_dump_and_tosec_tags_without_title_guessing(self):
        self._add_title(1, "nes", "g1", "Game One", SHA_A, "Game One (Japan) (Adult)")
        self._add_title(2, "nes", "g2", "Game Two", SHA_B, "Game Two (Erotic)")
        self._add_title(3, "nes", "g3", "Game Three", SHA_C, "Game Three (XXX)")
        self._add_title(4, "nes", "g4", "Essex", SHA_D, "Essex (USA)")
        self._add_game("lib/c64/f1", "c64", "Sextant", "Games/Sextant [Adult]/disk1.d64", folder_sha1=SHA_E)
        self.store.run(
            """INSERT INTO file_names(system, sha1, name, kind, listed)
               VALUES('c64', ?, 'Disk Five', 'adult', 'Disk Five (1985)(Pub).d64')""",
            ("f" * 40,),
        )
        self._add_game("lib/c64/f2", "c64", "Disk Five", "Games/Disk Five.d64", sha1="f" * 40)

        adult.rebuild(self.store)
        self.assertEqual(adult.adult_titles(self.store, "nes", [1, 2, 3, 4]), {1, 2, 3})
        self.assertTrue(adult.is_adult_game(self.store, "lib/c64/f1"))
        self.assertTrue(adult.is_adult_dump(self.store, "c64", SHA_E))
        self.assertTrue(adult.is_adult_game(self.store, "lib/c64/f2"))
        self.assertTrue(adult.is_adult_dump(self.store, "c64", "f" * 40))

    def test_frames_adult_tsv_loaded_and_preserved_without_frames_dir(self):
        frames_dir = self.cfg.data / "frames"
        frames_dir.mkdir(parents=True)
        (frames_dir / "adult.tsv").write_text(
            adult.ADULT_HEADER + "\n" + f"zx\t{SHA_A}\t2026-12-20\n",
            encoding="utf-8",
        )
        self._add_game("lib/zx/z1", "zxspectrum", "After Hours", "z1.tzx", sha1=SHA_A)
        adult.rebuild(self.store, frames_dir)
        self.assertTrue(adult.is_adult_dump(self.store, "zxspectrum", SHA_A))
        self.assertTrue(adult.is_adult_game(self.store, "lib/zx/z1"))

        # Rebuilding without frames_dir preserves source='frames' rows.
        adult.rebuild(self.store, frames_dir=None)
        self.assertTrue(adult.is_adult_dump(self.store, "zxspectrum", SHA_A))
        self.assertTrue(adult.is_adult_game(self.store, "lib/zx/z1"))

        # A correction that cleared it, taken back: the file's mark is there again.
        self.store.frames = frames_dir
        c = corrections.save(self.store, "zxspectrum", "adult", f"sha1:{SHA_A}", "0")["correction"]
        self.assertFalse(adult.is_adult_game(self.store, "lib/zx/z1"))
        corrections.undo(self.store, c["id"])
        self.assertTrue(adult.is_adult_game(self.store, "lib/zx/z1"))

    def test_corrections_precedence_and_suppression(self):
        self.store.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES('Q5001', 'Eroge', NULL, ?)", (NOW,))
        self.store.run(
            "INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES('Q30', 'Auto Adult', NULL, ?, ?)",
            (json.dumps({"facts": {"P136": [{"id": "Q5001"}]}}), NOW),
        )
        self._add_catalog("nes", "Q30", "Auto Adult")
        self._add_catalog("nes", "Q31", "Plain Game")
        self._add_game("lib/nes/g30.nes", "nes", "Auto Adult", "g30.nes", qid="Q30", sha1=SHA_A)
        self._add_game("lib/nes/g31.nes", "nes", "Plain Game", "g31.nes", qid="Q31", sha1=SHA_B)
        self._add_title(10, "nes", "g30", "Auto Adult", SHA_A, "Auto Adult (Japan)", qid="Q30")
        self.store.run(
            "INSERT INTO igdb(key, game, how, score, data, tried_at) VALUES('lib/nes/g30.nes', 1, 'name', 1.0, ?, ?)",
            (json.dumps({"id": 1, "themes": [{"id": 42, "name": "Erotic"}]}), NOW),
        )

        # Shared marks Q31 as adult.
        corrections.load_shared(
            self.store,
            "nes",
            f"{corrections.LIST_HEADER}\nnes\tadult\tQ31\t1\tManual\t#1\t2026-12-20\n",
        )
        self.assertTrue(adult.is_adult_item(self.store, "nes", "Q31"))
        self.assertTrue(adult.is_adult_game(self.store, "lib/nes/g31.nes"))

        # Yours overrides shared on Q31 to '0', and suppresses automatic flags on Q30.
        saved_31 = corrections.save(self.store, "nes", "adult", "Q31", "0")["correction"]
        self.assertFalse(adult.is_adult_item(self.store, "nes", "Q31"))
        self.assertFalse(adult.is_adult_game(self.store, "lib/nes/g31.nes"))
        self.assertEqual(corrections.says(saved_31), "is not an adult game")

        corrections.save(self.store, "nes", "adult", "Q30", "0")
        self.assertFalse(adult.is_adult_item(self.store, "nes", "Q30"))
        self.assertFalse(adult.is_adult_game(self.store, "lib/nes/g30.nes"))
        self.assertFalse(adult.is_adult_dump(self.store, "nes", SHA_A))
        self.assertEqual(adult.adult_titles(self.store, "nes", [10]), set())

        # Undo restores shared '1' on Q31.
        corrections.undo(self.store, saved_31["id"])
        self.assertTrue(adult.is_adult_item(self.store, "nes", "Q31"))

        # Explicit set-aside drops shared '1' on Q31.
        shared = self.store.one("SELECT id FROM corrections WHERE source='shared' AND system='nes' AND subject='Q31'")
        corrections.set_aside(self.store, shared["id"])
        self.assertFalse(adult.is_adult_item(self.store, "nes", "Q31"))

        # Export/import round-trip preserves kind='adult'.
        corrections.save(self.store, "nes", "adult", f"sha1:{SHA_C}", "1")
        exported = corrections.export(self.store)
        fresh = Store(":memory:")
        self.addCleanup(fresh._memory.close)
        rep = corrections.import_text(fresh, exported)
        self.assertEqual(rep["skipped"], 0)
        self.assertTrue(adult.is_adult_dump(fresh, "nes", SHA_C))

    def test_marking_one_game_and_clearing_another_reaches_what_was_kept(self):
        svc = Service(self.cfg, self.store)
        self.addCleanup(svc.close)
        for n in (30, 31):
            self._add_catalog("nes", f"Q{n}", f"Game {n}")
            self._add_game(f"lib/nes/{n}.nes", "nes", f"Zorblax{n}", f"{n}.nes", qid=f"Q{n}")
        svc.correct({"system": "nes", "kind": "adult", "subject": "Q30", "value": "1"})
        before, n = adult.mark(self.store), adult.count(self.store)
        self.assertIn("Zorblax31", [name for _, name in svc._search_lines()[0]])
        c = self.store.one("SELECT id FROM corrections WHERE subject = 'Q30'")["id"]
        self.store.run("UPDATE corrections SET subject = 'Q31' WHERE id = ?", (c,))
        adult.rebuild(self.store)
        self.assertEqual(adult.count(self.store), n)
        self.assertNotEqual(adult.mark(self.store), before)
        names_now = [name for _, name in svc._search_lines()[0]]
        self.assertIn("Zorblax30", names_now)
        self.assertNotIn("Zorblax31", names_now)

    def test_a_hidden_game_leaves_the_pages_that_told_of_it(self):
        svc = Service(self.cfg, self.store)
        self.addCleanup(svc.close)
        for n in (30, 31, 32, 33):  # a series, each following the one before
            chain = {"P155": [{"id": f"Q{n - 1}"}]} if n > 30 else {}
            chain |= {"P156": [{"id": f"Q{n + 1}"}]} if n < 33 else {}
            self._add_catalog("nes", f"Q{n}", f"Maze {n}", year=1990, links=50 - n)
            self.store.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,?,0)",
                           (f"Q{n}", f"Maze {n}", f"Maze {n}", json.dumps({"facts": chain})))
            self._add_game(f"lib/nes/{n}.nes", "nes", f"Maze {n}", f"{n}.nes", year=1990, qid=f"Q{n}")
        self._add_game("lib/gb/30.gb", "gb", "Maze 30", "30.gb", year=1990)  # an unmatched one of the same name
        self.store.run("INSERT INTO adult(kind, system, id, source) VALUES('game', 'gb', 'lib/gb/30.gb', 'test')")
        self.assertEqual(svc._also({"key": "lib/nes/30.nes", "name": "Maze 30", "year": 1990}, "Q30"), [])

        told = lambda: {g.get("qid") for b in svc.bands(NOW, stale=True)["bands"] for it in b["items"] for g in it["games"]}
        self.assertIn("Q31", told())
        stories = svc._year_stories()
        self.assertIs(svc._year_stories(), stories)

        def linked(key):  # from its facts, and from its article
            art = {"lead": '<a data-wiki="Maze 31">Maze 31</a>', "sections": []}
            return ({v["key"] for f in svc.game(key)["facts"] for v in f["values"] if v.get("key")},
                    set(svc._local_links(art, key).values()))
        self.assertEqual(linked("lib/nes/30.nes"), ({"lib/nes/31.nes"}, {"lib/nes/31.nes"}))
        svc.correct({"system": "nes", "kind": "adult", "subject": "Q31", "value": "1"})
        self.assertNotIn("Q31", told())  # the first answer already, not only the next
        self.assertEqual(linked("lib/nes/30.nes"), (set(), set()))
        # The page of the same game on a system you don't have it on, unless it is an adult game there too.
        self._add_catalog("snes", "Q31", "Maze 31", year=1990)
        elsewhere = lambda: [g["key"] for g in svc.item("snes", "Q31")["elsewhere"]]
        self.assertEqual(elsewhere(), [])
        svc.correct({"system": "snes", "kind": "adult", "subject": "Q31", "value": "1"})
        self.assertEqual(elsewhere(), ["lib/nes/31.nes"])
        self.assertIsNot(svc._year_stories(), stories)
        self.assertNotIn("Q31", {r["qid"] for r in self.store.all(follow.games_sql(self.store)[0])})
        self.assertIn("Q31", {r["qid"] for r in self.store.all(follow.games_sql(self.store, every=True)[0])})

    def test_a_new_match_takes_the_mark_of_the_game_it_is_matched_to(self):
        svc = Service(self.cfg, self.store)
        self.addCleanup(svc.close)
        self._add_catalog("nes", "Q30", "Marked")
        self._add_catalog("nes", "Q31", "Plain")
        self._add_catalog("nes", "Q32", "Cleared")
        self._add_game("lib/nes/a.nes", "nes", "Some Game", "a.nes", qid="Q31")
        self._add_game("lib/nes/b (Adult).nes", "nes", "Other", "b (Adult).nes", qid="Q32")
        svc.correct({"system": "nes", "kind": "adult", "subject": "Q30", "value": "1"})
        svc.correct({"system": "nes", "kind": "adult", "subject": "Q32", "value": "0"})
        marked = lambda: {r["id"] for r in self.store.all("SELECT id FROM adult WHERE kind = 'game'")}
        self.assertEqual(marked(), set())
        svc.pin("lib/nes/a.nes", "Q30")
        self.assertEqual(marked(), {"lib/nes/a.nes"})
        svc.pin("lib/nes/a.nes", "Q31")
        self.assertEqual(marked(), set())
        svc.pin("lib/nes/b (Adult).nes", "Q31")  # the correction that cleared it was about Q32
        self.assertEqual(marked(), {"lib/nes/b (Adult).nes", "lib/nes/a.nes"})

    def test_the_jobs_that_read_or_join_files_mark_them_too(self):
        rom = b"moth" * 2048
        sha = hashlib.sha1(rom).hexdigest()
        (self.root / "lib" / "pcengine").mkdir(parents=True)
        (self.root / "lib" / "pcengine" / "Night Moth (Japan).pce").write_bytes(rom)
        frames = self.cfg.data / "frames"
        frames.mkdir(parents=True)
        (frames / "adult.tsv").write_text(adult.ADULT_HEADER + "\n" + f"pcengine\t{sha}\t2026-12-20\n", encoding="utf-8")
        svc = Service(Config(libraries=[Library("lib", self.root / "lib")], data=self.root / "data", dats=None), self.store)
        self.addCleanup(svc.close)
        library.save(self.store, "lib", self.root / "lib")
        svc.settle_ranks()
        key = "lib/pcengine/Night Moth (Japan).pce"
        self.assertFalse(adult.is_adult_game(self.store, key))  # known only by its hash, not read yet

        def done(job):
            until = time.time() + 10
            while job.state in ("queued", "running") and time.time() < until:
                time.sleep(0.02)
            self.assertEqual(job.state, "done", job.error)
        done(svc.read_cartridges())
        self.assertTrue(adult.is_adult_game(self.store, key))

        # Which game a dump is, said by hand: joined again, it takes that game's mark, and loses it.
        self._add_catalog("nes", "Q30", "Marked")
        self._add_catalog("nes", "Q31", "Plain")
        self._add_game("lib/nes/a.nes", "nes", "Plain", "a.nes", sha1=SHA_B)
        d = {"sha1": SHA_B, "name": "Plain (USA)", "crc32": None, "size": None, "serial": "", "region": "USA",
             "langs": "en", "flags": "", "source": "no-intro"}
        dumps._keep(self.store, "nes", [{"grp": "plain", "name": "Plain", "sort_name": "plain", "year": None, "month": None,
                                         "developer": "", "publisher": "", "genre": "", "kind": "", "dumps": [d], "parts": []}], {})
        svc.correct({"system": "nes", "kind": "adult", "subject": "Q30", "value": "1"})
        said = corrections.save(self.store, "nes", "is", f"sha1:{SHA_B}", "Q30")["correction"]
        done(svc.rejoin("nes"))
        self.assertTrue(adult.is_adult_game(self.store, "lib/nes/a.nes"))
        corrections.undo(self.store, said["id"])
        done(svc.rejoin("nes"))
        self.assertFalse(adult.is_adult_game(self.store, "lib/nes/a.nes"))

    def test_masters_check_and_pressing_roundtrip(self):
        tree = self.root / "masters"
        for d in ("data", "frames", "verdicts", "adult"):
            (tree / d).mkdir(parents=True)
        (tree / "withdrawn.tsv").write_text("# kind, system, key, day, ref, why\n", encoding="utf-8")
        (tree / "adult" / "nes.tsv").write_text(
            adult.ADULT_HEADER + "\n" + f"nes\t{SHA_A}\t2026-12-19\nnes\t{SHA_B}\t2026-12-20\n",
            encoding="utf-8",
        )
        problems, held = masters.check(tree)
        self.assertEqual(problems, [])
        self.assertEqual(held["adult"], 2)

        # Bad lines: wrong system, duplicate, out-of-order, bad sha1, bad day.
        (tree / "adult" / "nes.tsv").write_text(
            adult.ADULT_HEADER + "\n"
            + f"snes\t{SHA_A}\t2026-12-20\n"
            + f"nes\t{SHA_B}\t2026-12-20\n"
            + f"nes\t{SHA_A}\t2026-12-20\n"
            + f"nes\t{SHA_A}\t2026-12-20\n"
            + "nes\tNOTHEX\t2026-12-20\n"
            + f"nes\t{SHA_C}\t2026/12/20\n",
            encoding="utf-8",
        )
        problems, _ = masters.check(tree)
        self.assertGreaterEqual(len(problems), 4)

        # Bad header.
        (tree / "adult" / "nes.tsv").write_text(f"nes\t{SHA_A}\t2026-12-20\n", encoding="utf-8")
        problems, _ = masters.check(tree)
        self.assertTrue(any("line 1" in p for p in problems))

        # Pressbuild read_frames carries adult.tsv into output and pressing exports/merges it.
        src = self.root / "frames-src"
        src.mkdir()
        (src / "index.tsv.gz").write_bytes(__import__("gzip").compress(
            b"# Picture Disc index, format 1: system, sha1, list, kind, rank, take, width, height, bytes, frame, recipe, by, day\n"
        ))
        (src / "takedowns.tsv").write_bytes(b"# Picture Disc takedowns, format 1: system, subject, ref, day, note\n")
        (src / "CREDITS.md").write_bytes(b"# Picture Disc frames, frames-2027.01\n")
        adult_data = (adult.ADULT_HEADER + "\n" + f"zx\t{SHA_A}\t2026-12-20\n").encode("utf-8")
        (src / "adult.tsv").write_bytes(adult_data)
        import hashlib
        (src / "SHA256SUMS").write_text("".join(
            f"{hashlib.sha256((src / n).read_bytes()).hexdigest()}  {n}\n"
            for n in sorted(("CREDITS.md", "adult.tsv", "index.tsv.gz", "takedowns.tsv"))
        ))
        out_frames = self.root / "frames-out"
        pressbuild.read_frames(self.store, src, ["zxspectrum"], None, boxart.Gate(), out_frames)
        self.assertTrue((out_frames / "adult.tsv").is_file())
        parsed = adult.parse_adult_tsv((out_frames / "adult.tsv").read_text(encoding="utf-8"))
        self.assertEqual(parsed, [("zxspectrum", SHA_A, "2026-12-20")])

        press_dir = self.root / "pressed"
        index = pressing.export(self.store, press_dir, ["zxspectrum"], tag="2027-01",
                                frames_from=out_frames, frames_read=NOW)
        tar_entry = next(f for f in index["files"] if f["part"] == "frames")
        with tarfile.open(press_dir / tar_entry["name"]) as tf:
            self.assertIn("adult.tsv", tf.getnames())
        dst_frames = self.root / "install-frames"
        pressing.merge_frames(Store(":memory:"), index, tar_entry, press_dir / tar_entry["name"], dst_frames)
        self.assertEqual(
            adult.parse_adult_tsv((dst_frames / "adult" / "zxspectrum.tsv").read_text(encoding="utf-8")),
            [("zxspectrum", SHA_A, "2026-12-20")],
        )
        # What was flagged here by hand stays; a flag the next pressing lifts goes.
        (dst_frames / "adult.tsv").write_text(adult.format_adult_tsv([("zxspectrum", SHA_B, "2026-12-01")]))
        with tarfile.open(self.root / "bare.tar", "w"):
            pass
        pressing._merge_adult_tsv(self.root / "bare.tar", dst_frames, "zxspectrum")
        self.assertEqual({sh for _s, sh in adult._frames_entries(dst_frames)}, {SHA_B})

    def test_modes_filtering_and_direct_pages(self):
        svc = Service(self.cfg, self.store)
        self.assertEqual(svc.settings()["adult_content"], "hide")
        with self.assertRaises(ValueError):
            svc.update_settings({"adult_content": "invalid"})

        today = dt.date.fromtimestamp(NOW)
        rel_day = f"{today.year - 20}-{today.month:02d}-{today.day:02d}"
        self.store.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES('Q5001', 'Erotic video game', NULL, ?)", (NOW,))
        self.store.run(
            "INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES('Q100', 'Adult Star', 'Adult Star', ?, ?)",
            (json.dumps({"facts": {"P136": [{"id": "Q5001"}]}}), NOW),
        )
        self.store.run(
            "INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES('Q200', 'Clean Star', 'Clean Star', '{}', ?)",
            (NOW,),
        )
        self.store.run(
            "INSERT INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) "
            "VALUES('Adult Star', 1, '<p>Adult Star gained a cult following.</p>', '[]', 200, ?, ?)",
            (NOW, NOW),
        )
        self.store.run(
            "INSERT INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) "
            "VALUES('Clean Star', 2, '<p>Clean Star gained a cult following.</p>', '[]', 200, ?, ?)",
            (NOW, NOW),
        )
        self._add_catalog("nes", "Q100", "Adult Star", year=1990, enwiki="Adult Star", links=50, released=rel_day)
        self._add_catalog("nes", "Q200", "Clean Star", year=1990, enwiki="Clean Star", links=40, released=rel_day)
        self._add_catalog("nes", "Q300", "Missing Adult", year=1990, links=30)
        self._add_catalog("nes", "Q400", "Missing Clean", year=1990, links=20)
        self.store.run(
            "INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES('Q300', 'Missing Adult', NULL, ?, ?)",
            (json.dumps({"facts": {"P136": [{"id": "Q5001"}]}}), NOW),
        )
        self.store.run(
            "INSERT INTO ranks(system, qid, score, rank, rank_reason) VALUES('nes', 'Q100', 50, 4, ''), ('nes', 'Q200', 40, 4, '')"
        )
        self.store.run(
            "INSERT INTO gems(title, snippet, fetched) VALUES('Adult Star', 'cult following', ?), ('Clean Star', 'cult following', ?)",
            (NOW, NOW),
        )
        self._add_game("lib/nes/a.nes", "nes", "Adult Star", "a.nes", year=1990, qid="Q100")
        self._add_game("lib/nes/c.nes", "nes", "Clean Star", "c.nes", year=1990, qid="Q200")
        self._add_title(1, "nes", "d1", "Dump Adult", SHA_A, "Dump Adult (Adult)", year=1990)
        self._add_title(2, "nes", "d2", "Dump Clean", SHA_B, "Dump Clean (USA)", year=1990)
        self.store.many(
            "INSERT INTO known_names(system, key, title, search, year, source, qid, title_id) VALUES(?, ?, ?, ?, 1990, 'libretro', ?, ?)",
            [
                ("nes", "adultstar", "Adult Star", "adult star", "Q100", None),
                ("nes", "missingadult", "Missing Adult", "missing adult", "Q300", None),
                ("nes", "missingclean", "Missing Clean", "missing clean", "Q400", None),
                ("nes", "dumpadult", "Dump Adult", "dump adult", None, 1),
                ("nes", "dumpclean", "Dump Clean", "dump clean", None, 2),
            ],
        )

        # Build cover files for spotlight/gems readiness checks.
        for sys_id, qid in (("nes", "Q100"), ("nes", "Q200")):
            p = self.cfg.data / "boxart" / sys_id / qid
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"png")
        self.store.many(
            "INSERT INTO boxart(system, qid, repo, name) VALUES(?, ?, 'Nintendo - Nintendo Entertainment System', ?)",
            [("nes", "Q100", "Adult Star (USA).png"), ("nes", "Q200", "Clean Star (USA).png")],
        )

        adult.rebuild(self.store)
        self.assertEqual(svc.settings()["adult_count"], 3)

        # Hide mode (default).
        self.assertEqual([g["name"] for g in svc.games()["games"]], ["Clean Star"])
        self.assertEqual([g["name"] for g in svc.best_known("nes")["games"]], ["Clean Star"])
        self.assertEqual([g["name"] for g in svc.missing("nes")["games"]], ["Missing Clean"])
        self.assertEqual([g["name"] for g in svc.dump_only("nes")["games"]], ["Dump Clean"])
        self.assertEqual([g["name"] for g in svc.known("missing")["games"]], ["Missing Clean"])
        self.assertEqual([g["name"] for g in svc.known("dump")["games"]], ["Dump Clean"])
        self.assertEqual([g["name"] for g in svc.year(1990)["games"]], ["Clean Star"])
        self.assertEqual([g["qid"] for g in spotlight.day_games(self.store, today)], ["Q200"])
        self.assertEqual([g["qid"] for g in spotlight.archive_games(self.store)], ["Q200"])
        self.assertEqual([r["qid"] for r in gems.candidates(self.store)], ["Q200"])
        self.assertEqual([g["qid"] for b in svc.bands(NOW)["bands"] for it in b["items"] for g in it["games"]
                          if g.get("qid") == "Q100"], [])

        # Direct pages never 404 and include adult / adult_content / adult_subject.
        g_adult = svc.game("lib/nes/a.nes")
        self.assertTrue(g_adult["adult"])
        self.assertEqual(g_adult["adult_content"], "hide")
        self.assertEqual(g_adult["adult_subject"], "Q100")

        i_adult = svc.item("nes", "Q300")
        self.assertTrue(i_adult["adult"])
        self.assertEqual(i_adult["adult_content"], "hide")
        self.assertEqual(i_adult["adult_subject"], "Q300")

        d_adult = svc.dump_item("nes", "d-" + SHA_A[:12])
        self.assertTrue(d_adult["adult"])
        self.assertEqual(d_adult["adult_content"], "hide")
        self.assertEqual(d_adult["adult_subject"], "sha1:" + SHA_A)

        # Blur mode: shelves/search show items flagged adult=True; unprompted heroes still exclude them.
        svc.update_settings({"adult_content": "blur"})
        self.assertEqual(svc.settings()["adult_content"], "blur")
        games = {g["name"]: g["adult"] for g in svc.games()["games"]}
        self.assertEqual(games, {"Adult Star": True, "Clean Star": False})
        self.assertEqual({g["name"]: g["adult"] for g in svc.missing("nes")["games"]},
                         {"Missing Adult": True, "Missing Clean": False})
        self.assertEqual({g["name"]: g["adult"] for g in svc.dump_only("nes")["games"]},
                         {"Dump Adult": True, "Dump Clean": False})
        self.assertEqual({g["name"]: g["adult"] for g in svc.known("dump")["games"]},
                         {"Dump Adult": True, "Dump Clean": False})
        self.assertEqual({g["name"]: g["adult"] for g in svc.year(1990)["games"]},
                         {"Adult Star": True, "Clean Star": False})
        self.assertEqual([g["qid"] for g in spotlight.day_games(self.store, today)], ["Q200"])
        self.assertEqual([g["qid"] for g in spotlight.archive_games(self.store)], ["Q200"])
        self.assertEqual([r["qid"] for r in gems.candidates(self.store)], ["Q200"])

        # Show mode: spotlight, archive, and gems include adult items too.
        svc.update_settings({"adult_content": "show"})
        self.assertIn("Q100", [g["qid"] for g in spotlight.day_games(self.store, today)])
        self.assertIn("Q100", [g["qid"] for g in spotlight.archive_games(self.store)])
        self.assertIn("Q100", [r["qid"] for r in gems.candidates(self.store)])

    def test_outward_publish_blocks_adult_pngs(self):
        import gzip
        import hashlib
        import io
        import shutil
        import struct

        take = "0123456789abcdef"
        png = pressing.PNG_SIGNATURE + struct.pack(">I4sII5sI", 13, b"IHDR", 256, 240, b"\x08\x02\x00\x00\x00", 0)

        def mline(system: str, sha1: str) -> str:
            return "\t".join([system, sha1, "no-intro", "title", "1", take, "256", "240",
                              str(len(png)), "600", "r1", "owner", "2026-12-20", hashlib.sha256(png).hexdigest()])

        # 1. masters.check rejects manifest-listed and unlisted PNGs for adult-flagged dumps.
        tree = self.root / "masters-guard"
        for d in ("data", "frames", "verdicts", "adult"):
            (tree / d).mkdir(parents=True)
        (tree / "withdrawn.tsv").write_text("# kind, system, key, day, ref, why\n", encoding="utf-8")
        (tree / "adult" / "nes.tsv").write_text(
            adult.ADULT_HEADER + "\n" + f"nes\t{SHA_A}\t2026-12-20\n",
            encoding="utf-8",
        )
        (tree / "frames" / "nes" / SHA_A).mkdir(parents=True)
        (tree / "frames" / "nes" / SHA_A / f"{take}.png").write_bytes(png)
        (tree / "frames" / "nes.tsv").write_text(
            masters.MANIFEST_HEADER + "\n" + mline("nes", SHA_A) + "\n",
            encoding="utf-8",
        )
        problems, _ = masters.check(tree)
        self.assertTrue(any("is adult" in p and SHA_A in p for p in problems), problems)

        # Unlisted PNG on disk for an adult dump is also caught.
        (tree / "frames" / "nes.tsv").write_text(masters.MANIFEST_HEADER + "\n", encoding="utf-8")
        problems, _ = masters.check(tree)
        self.assertTrue(any("is adult" in p and SHA_A in p for p in problems), problems)

        # 2. pressing.pack ships non-adult PNGs + adult.tsv, and ships adult.tsv for adult-only systems.
        shutil.rmtree(tree / "frames" / "nes" / SHA_A)
        (tree / "frames" / "nes" / SHA_B).mkdir(parents=True)
        (tree / "frames" / "nes" / SHA_B / f"{take}.png").write_bytes(png)
        (tree / "frames" / "nes.tsv").write_text(
            masters.MANIFEST_HEADER + "\n" + mline("nes", SHA_B) + "\n",
            encoding="utf-8",
        )
        (tree / "adult" / "gb.tsv").write_text(
            adult.ADULT_HEADER + "\n" + f"gb\t{SHA_C}\t2026-12-21\n",
            encoding="utf-8",
        )
        self.assertEqual(masters.check(tree)[0], [])

        packed = self.root / "packed-guard"
        index = pressing.pack(tree, packed, "2027-01")
        by_name = {f["name"]: f for f in index["files"]}
        with tarfile.open(packed / "nes.frames.tar") as tf:
            self.assertEqual(sorted(tf.getnames()), ["adult.tsv", f"nes/{SHA_B}/{take}.png"])
        self.assertEqual(by_name["nes.frames.tar"]["rows"], {"frames": 1})
        with tarfile.open(packed / "gb.frames.tar") as tf:
            self.assertEqual(tf.getnames(), ["adult.tsv"])
        self.assertEqual(by_name["gb.frames.tar"]["rows"], {"frames": 0})

        # 3. pressing.export (_frames_part) filters adult dumps out even if PNGs exist locally.
        local_frames = self.root / "local-frames"
        for sha1 in (SHA_A, SHA_B):
            p = local_frames / "nes" / sha1 / f"{take}.png"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(png)
        idx_header = "# Picture Disc index, format 1: system, sha1, list, kind, rank, take, width, height, bytes, frame, recipe, by, day\n"
        (local_frames / "index.tsv").write_text(
            idx_header
            + "\t".join(["nes", SHA_A, "no-intro", "title", "1", take, "256", "240", str(len(png)), "600", "r1", "owner", "2026-12-20"]) + "\n"
            + "\t".join(["nes", SHA_B, "no-intro", "title", "1", take, "256", "240", str(len(png)), "600", "r1", "owner", "2026-12-20"]) + "\n",
            encoding="utf-8",
        )
        (local_frames / "adult.tsv").write_text(
            adult.ADULT_HEADER + "\n" + f"nes\t{SHA_A}\t2026-12-20\n",
            encoding="utf-8",
        )
        exported = self.root / "exported-guard"
        exp_idx = pressing.export(self.store, exported, ["nes"], tag="2027-01",
                                  frames_from=local_frames, frames_read=NOW)
        exp_tar = next(f for f in exp_idx["files"] if f["part"] == "frames")
        with tarfile.open(exported / exp_tar["name"]) as tf:
            self.assertEqual(sorted(tf.getnames()), ["adult.tsv", f"nes/{SHA_B}/{take}.png"])
        exp_data = next(f for f in exp_idx["files"] if f["name"] == "nes.jsonl.gz")
        exp_frames = [r for r in pressing.rows(exported / "nes.jsonl.gz", exp_data, "2027-01") if r["t"] == "frames"]
        self.assertEqual([r["sha1"] for r in exp_frames], [SHA_B])

        # 4. pressbuild.read_frames drops adult dump takes while keeping non-adult takes and adult.tsv.
        src = self.root / "frames-rel"
        src.mkdir()
        index_bytes = (
            idx_header
            + "\t".join(["nes", SHA_A, "no-intro", "title", "1", take, "256", "240", str(len(png)), "600", "r1", "owner", "2026-12-20"]) + "\n"
            + "\t".join(["nes", SHA_B, "no-intro", "title", "1", take, "256", "240", str(len(png)), "600", "r1", "owner", "2026-12-20"]) + "\n"
        ).encode("utf-8")
        (src / "index.tsv.gz").write_bytes(gzip.compress(index_bytes))
        (src / "takedowns.tsv").write_bytes(b"# Picture Disc takedowns, format 1: system, subject, ref, day, note\n")
        (src / "CREDITS.md").write_bytes(b"# Picture Disc frames, frames-2027.01\n")
        (src / "adult.tsv").write_text(
            adult.ADULT_HEADER + "\n" + f"nes\t{SHA_A}\t2026-12-20\n",
            encoding="utf-8",
        )
        with tarfile.open(src / "nes.tar", "w") as tf:
            for sha1 in (SHA_A, SHA_B):
                info = tarfile.TarInfo(f"nes/{sha1}/{take}.png")
                info.size = len(png)
                tf.addfile(info, io.BytesIO(png))
        (src / "SHA256SUMS").write_text("".join(
            f"{hashlib.sha256((src / n).read_bytes()).hexdigest()}  {n}\n"
            for n in sorted(("CREDITS.md", "adult.tsv", "index.tsv.gz", "nes.tar", "takedowns.tsv"))
        ))
        out_frames = self.root / "read-frames-out"
        got = pressbuild.read_frames(self.store, src, ["nes"], None, boxart.Gate(), out_frames)
        self.assertGreaterEqual(got["left"].get("adult", 0), 1)
        self.assertFalse((out_frames / "nes" / SHA_A / f"{take}.png").exists())
        self.assertTrue((out_frames / "nes" / SHA_B / f"{take}.png").exists())
        self.assertEqual(
            adult.parse_adult_tsv((out_frames / "adult.tsv").read_text(encoding="utf-8")),
            [("nes", SHA_A, "2026-12-20")],
        )

    def test_pressing_pack_and_export_withhold_adult_metadata(self):
        from linernotes import dumps

        tree = self.root / "masters-meta"
        data = tree / "data"
        for d in ("data", "frames", "verdicts", "adult"):
            (tree / d).mkdir(parents=True)
        (tree / "withdrawn.tsv").write_text("# kind, system, key, day, ref, why\n", encoding="utf-8")

        gp_sha = dumps.machine_sha("galpanic")
        pm_sha = dumps.machine_sha("pacman")

        # shared.jsonl
        w = pressing.TextWriter(data, None, "shared")
        w.row("labels", {"qid": "Q5001", "label": "Erotic video game", "enwiki": None, "fetched_at": NOW})
        w.row("labels", {"qid": "Q5003", "label": "Action game", "enwiki": None, "fetched_at": NOW})
        w.row("needs_found", {"source": "mame", "subject": "galpanic", "need": "vertical", "level": "required"})
        w.row("needs_found", {"source": "mame", "subject": "pacman", "need": "vertical", "level": "optional"})
        w.row("needs_found", {"source": "wikipedia", "subject": "Velvet Nights", "need": "mouse", "level": "required"})
        w.row("needs_found", {"source": "wikipedia", "subject": "Sunny Quest", "need": "keypad", "level": "optional"})
        w.row("gems", {"title": "Velvet Nights", "snippet": "cult", "fetched": NOW, "why": None, "why_rev": None})
        w.row("gems", {"title": "Sunny Quest", "snippet": "cult", "fetched": NOW, "why": None, "why_rev": None})
        w.close()

        # nes data + articles
        w = pressing.TextWriter(data, "nes", "data")
        w.row("catalog", {"system": "nes", "qid": "Q10", "label": "Velvet Nights", "aliases": [], "year": 1990,
                          "enwiki": "Velvet Nights", "links": 2, "kind": "", "released": "", "others": [], "places": []})
        w.row("catalog", {"system": "nes", "qid": "Q11", "label": "Sunny Quest", "aliases": [], "year": 1991,
                          "enwiki": "Sunny Quest", "links": 2, "kind": "", "released": "", "others": [], "places": []})
        w.row("catalog", {"system": "nes", "qid": "Q12", "label": "After Hours", "aliases": [], "year": 1992,
                          "enwiki": "After Hours", "links": 1, "kind": "", "released": "", "others": [], "places": []})
        w.row("items", {"qid": "Q10", "label": "Velvet Nights", "description": None, "enwiki": "Velvet Nights",
                        "facts": {"facts": {"P136": [{"id": "Q5001"}]}}, "fetched_at": NOW})
        w.row("items", {"qid": "Q11", "label": "Sunny Quest", "description": None, "enwiki": "Sunny Quest",
                        "facts": {"facts": {"P136": [{"id": "Q5003"}]}}, "fetched_at": NOW})
        w.row("items", {"qid": "Q12", "label": "After Hours", "description": None, "enwiki": "After Hours",
                        "facts": {}, "fetched_at": NOW})
        w.row("dumps", {"system": "nes", "sha1": SHA_A, "name": "After Hours (USA)", "crc32": None, "size": 100,
                        "serial": "", "region": "USA", "langs": "en", "flags": "", "source": "no-intro", "grp": "after"})
        w.row("dumps", {"system": "nes", "sha1": SHA_B, "name": "Sunny Quest (USA)", "crc32": None, "size": 100,
                        "serial": "", "region": "USA", "langs": "en", "flags": "", "source": "no-intro", "grp": "sunny"})
        w.row("dumps", {"system": "nes", "sha1": SHA_C, "name": "Velvet Nights (Japan)", "crc32": None, "size": 100,
                        "serial": "", "region": "Japan", "langs": "ja", "flags": "", "source": "no-intro", "grp": "velvet"})
        w.row("titles", {"system": "nes", "grp": "after", "name": "After Hours", "sort_name": "after hours",
                         "year": 1992, "month": None, "developer": "", "publisher": "", "genre": "", "kind": ""})
        w.row("titles", {"system": "nes", "grp": "sunny", "name": "Sunny Quest", "sort_name": "sunny quest",
                         "year": 1991, "month": None, "developer": "", "publisher": "", "genre": "", "kind": ""})
        w.row("titles", {"system": "nes", "grp": "velvet", "name": "Velvet Nights", "sort_name": "velvet nights",
                         "year": 1990, "month": None, "developer": "", "publisher": "", "genre": "", "kind": ""})
        w.row("title_parts", {"system": "nes", "grp": "after", "name": "After Hours Part 1"})
        w.row("title_parts", {"system": "nes", "grp": "sunny", "name": "Sunny Part 1"})
        w.row("known_names", {"system": "nes", "key": "velvet", "title": "Velvet Nights", "year": 1990,
                              "developer": "", "publisher": "", "genre": "", "langs": "", "fan_langs": "", "chip": "", "size": None})
        w.row("known_names", {"system": "nes", "key": "sunny", "title": "Sunny Quest", "year": 1991,
                              "developer": "", "publisher": "", "genre": "", "langs": "", "fan_langs": "", "chip": "", "size": None})
        w.row("art_repos", {"system": "nes", "repo": "Nintendo - Nintendo Entertainment System"})
        w.row("art_names", {"system": "nes", "repo": "Nintendo - Nintendo Entertainment System", "kind": "box",
                            "name": "Velvet Nights (Japan).png", "target": ""})
        w.row("art_names", {"system": "nes", "repo": "Nintendo - Nintendo Entertainment System", "kind": "box",
                            "name": "After Hours (USA).png", "target": ""})
        w.row("art_names", {"system": "nes", "repo": "Nintendo - Nintendo Entertainment System", "kind": "box",
                            "name": "Sunny Quest (USA).png", "target": ""})
        w.close()
        w = pressing.TextWriter(data, "nes", "articles")
        for title in ("After Hours", "Sunny Quest", "Velvet Nights"):
            w.row("articles", {"title": title, "revid": 1, "lead": "<p>x</p>", "sections": [], "words": 1,
                               "fetched_at": NOW, "checked_at": NOW})
        w.close()

        # arcade data flagged only via adult/arcade.tsv with machine_sha
        w = pressing.TextWriter(data, "arcade", "data")
        w.row("catalog", {"system": "arcade", "qid": "Q50", "label": "Gals Panic", "aliases": [], "year": 1990,
                          "enwiki": "Gals Panic", "links": 2, "kind": "", "released": "", "others": [], "places": []})
        w.row("catalog", {"system": "arcade", "qid": "Q51", "label": "Pac-Man", "aliases": [], "year": 1980,
                          "enwiki": "Pac-Man", "links": 2, "kind": "", "released": "", "others": [], "places": []})
        w.row("items", {"qid": "Q50", "label": "Gals Panic", "description": None, "enwiki": "Gals Panic",
                        "facts": {}, "fetched_at": NOW})
        w.row("items", {"qid": "Q51", "label": "Pac-Man", "description": None, "enwiki": "Pac-Man",
                        "facts": {}, "fetched_at": NOW})
        w.row("dumps", {"system": "arcade", "sha1": gp_sha, "name": "Gals Panic (US)", "crc32": None, "size": None,
                        "serial": "", "region": "", "langs": "", "flags": "", "source": "mame", "grp": "galpanic"})
        w.row("dumps", {"system": "arcade", "sha1": pm_sha, "name": "Pac-Man (Midway)", "crc32": None, "size": None,
                        "serial": "", "region": "", "langs": "", "flags": "", "source": "mame", "grp": "pacman"})
        w.row("titles", {"system": "arcade", "grp": "galpanic", "name": "Gals Panic", "sort_name": "gals panic",
                         "year": 1990, "month": None, "developer": "", "publisher": "", "genre": "", "kind": ""})
        w.row("titles", {"system": "arcade", "grp": "pacman", "name": "Pac-Man", "sort_name": "pac-man",
                         "year": 1980, "month": None, "developer": "", "publisher": "", "genre": "", "kind": ""})
        w.row("art_names", {"system": "arcade", "repo": "MAME", "kind": "box",
                            "name": "Gals Panic (US).png", "target": ""})
        w.row("art_names", {"system": "arcade", "repo": "MAME", "kind": "box",
                            "name": "Pac-Man (Midway).png", "target": ""})
        w.close()

        # amiga.tosec.jsonl: Disk 1 flagged in adult/amiga.tsv drops Disk 2 of same title too
        w = pressing.TextWriter(data, "amiga", "tosec")
        w.row("tosec", {"sha1": SHA_D[:16], "name": "Night Poker (1991)(Pub)(Disk 1 of 2).adf", "category": "games"})
        w.row("tosec", {"sha1": SHA_E[:16], "name": "Night Poker (1991)(Pub)(Disk 2 of 2).adf", "category": "games"})
        w.row("tosec", {"sha1": "1" * 16, "name": "Blue Demo (1991)(Pub)[adult].adf", "category": "games"})
        w.row("tosec", {"sha1": "2" * 16, "name": "Sunny Disk (1991)(Pub).adf", "category": "games"})
        w.close()

        (tree / "adult" / "nes.tsv").write_text(adult.ADULT_HEADER + "\n" + f"nes\t{SHA_A}\t2026-12-27\n")
        (tree / "adult" / "arcade.tsv").write_text(adult.ADULT_HEADER + "\n" + f"arcade\t{gp_sha}\t2026-12-27\n")
        (tree / "adult" / "amiga.tsv").write_text(adult.ADULT_HEADER + "\n" + f"amiga\t{SHA_D}\t2026-12-27\n")
        (data / "state.json").write_text(json.dumps({
            "pressing": 1, "sources": {},
            "files": {
                "nes.jsonl": {"read_at": {"wikidata": NOW}},
                "arcade.jsonl": {"read_at": {"wikidata": NOW}},
            },
        }))

        self.assertEqual(masters.check(tree)[0], [])
        packed = self.root / "packed-meta"
        idx = pressing.pack(tree, packed, "2027-01")
        by_name = {f["name"]: f for f in idx["files"]}
        self.assertEqual({s: set(v.split()) for s, v in idx["withheld"].items()}, {  # said, for the installs that have them
            "nes": set(map(pressing._left, ("Q10", "Q12", "after", "velvet"))),
            "arcade": set(map(pressing._left, ("Q50", "galpanic")))})

        def read_gz(name: str) -> list[dict]:
            return list(pressing.rows(packed / name, by_name[name], "2027-01"))

        shared_rows = read_gz("shared.jsonl.gz")
        self.assertEqual([r["title"] for r in shared_rows if r["t"] == "gems"], ["Sunny Quest"])
        self.assertEqual(
            sorted((r["source"], r["subject"]) for r in shared_rows if r["t"] == "needs_found"),
            [("mame", "pacman"), ("wikipedia", "Sunny Quest")],
        )

        nes_rows = read_gz("nes.jsonl.gz")
        self.assertEqual([r["qid"] for r in nes_rows if r["t"] == "catalog"], ["Q11"])
        self.assertEqual([r["qid"] for r in nes_rows if r["t"] == "items"], ["Q11"])
        self.assertEqual([r["sha1"] for r in nes_rows if r["t"] == "dumps"], [SHA_B])
        self.assertEqual([r["grp"] for r in nes_rows if r["t"] == "titles"], ["sunny"])
        self.assertEqual([r["grp"] for r in nes_rows if r["t"] == "title_parts"], ["sunny"])
        self.assertEqual([r["title"] for r in nes_rows if r["t"] == "known_names"], ["Sunny Quest"])
        self.assertEqual([r["name"] for r in nes_rows if r["t"] == "art_names"], ["Sunny Quest (USA).png"])
        self.assertEqual([r["title"] for r in read_gz("nes.articles.jsonl.gz")], ["Sunny Quest"])

        arc_rows = read_gz("arcade.jsonl.gz")
        self.assertEqual([r["qid"] for r in arc_rows if r["t"] == "catalog"], ["Q51"])
        self.assertEqual([r["grp"] for r in arc_rows if r["t"] == "titles"], ["pacman"])
        self.assertEqual([r["name"] for r in arc_rows if r["t"] == "art_names"], ["Pac-Man (Midway).png"])

        amiga_tosec = read_gz("amiga.tosec.jsonl.gz")
        self.assertEqual([r["name"] for r in amiga_tosec], ["Sunny Disk (1991)(Pub).adf"])

        # adult.tsv still ships in frames tars so installs can flag local files.
        for tar_name, want_sha in (("nes.frames.tar", SHA_A), ("arcade.frames.tar", gp_sha), ("amiga.frames.tar", SHA_D)):
            with tarfile.open(packed / tar_name) as tf:
                self.assertEqual(tf.getnames(), ["adult.tsv"])
                self.assertIn(want_sha, tf.extractfile("adult.tsv").read().decode("utf-8"))

        # export(text=False) strips adult metadata while export(text=True) preserves it for masters/data.
        self.store.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES('Q5001', 'Erotic video game', NULL, ?)", (NOW,))
        self.store.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES('Q10', 'Velvet Nights', 'Velvet Nights', ?, ?)",
                       (json.dumps({"facts": {"P136": [{"id": "Q5001"}]}}), NOW))
        self.store.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES('Q11', 'Sunny Quest', 'Sunny Quest', '{}', ?)", (NOW,))
        self._add_catalog("nes", "Q10", "Velvet Nights", enwiki="Velvet Nights")
        self._add_catalog("nes", "Q11", "Sunny Quest", enwiki="Sunny Quest")
        self.store.run("INSERT INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) VALUES('Velvet Nights', 1, '<p>a</p>', '[]', 1, ?, ?)", (NOW, NOW))
        self.store.run("INSERT INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) VALUES('Sunny Quest', 2, '<p>b</p>', '[]', 1, ?, ?)", (NOW, NOW))

        exp_pub = self.root / "exp-pub"
        pub_idx = pressing.export(self.store, exp_pub, ["nes"], tag="2027-01", text=False)
        pub_by = {f["name"]: f for f in pub_idx["files"]}
        self.assertEqual(
            [r["qid"] for r in pressing.rows(exp_pub / "nes.jsonl.gz", pub_by["nes.jsonl.gz"], "2027-01") if r["t"] == "catalog"],
            ["Q11"],
        )
        self.assertEqual(
            [r["title"] for r in pressing.rows(exp_pub / "nes.articles.jsonl.gz", pub_by["nes.articles.jsonl.gz"], "2027-01")],
            ["Sunny Quest"],
        )

        exp_txt = self.root / "exp-txt"
        pressing.export(self.store, exp_txt, ["nes"], text=True)
        txt_qids = [row["qid"] for row, _ in pressing.text_rows(exp_txt / "data" / "nes.jsonl") if row["t"] == "catalog"]
        self.assertEqual(sorted(txt_qids), ["Q10", "Q11"])

    def test_adult_rebuild_matches_mame_machine_sha_without_dumps_row(self):
        from linernotes import dumps

        frames_dir = self.cfg.data / "frames"
        frames_dir.mkdir(parents=True)
        gp_sha = dumps.machine_sha("galpanic")
        (frames_dir / "adult.tsv").write_text(
            adult.ADULT_HEADER + "\n" + f"arcade\t{gp_sha}\t2026-12-27\n",
            encoding="utf-8",
        )
        self._add_game("lib/arcade/galpanic.zip", "arcade", "Gals Panic", "galpanic.zip")
        adult.rebuild(self.store, frames_dir)
        self.assertTrue(adult.is_adult_game(self.store, "lib/arcade/galpanic.zip"))


if __name__ == "__main__":
    unittest.main()
