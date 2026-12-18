"""Which files are copies of one game, and what the shelves do with them (linernotes/copies.py)."""

import hashlib
import tempfile
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import copies, frames, library
from linernotes.app import Service
from linernotes.config import Config, Library


def png(n: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + bytes([n]) * 32


class CopiesTest(unittest.TestCase):
    """A small C64 shelf: a game three times, its second side, and games that only share a name."""

    GAMES = [  # path, name, released, publisher, qid, has a box, screenshots
        ("Tin Crown.t64", "Tin Crown", "1985", "Acme", "Q1", True, 1),
        ("tc!cr1.prg", "Tin Crown", "1985", "Acme", "Q1", False, 1),
        ("tcrown2.d64", "Tin Crown", "", "", "Q1", False, 0),
        ("Tin Crown b.d64", "The Tin Crown (Side B)", "", "", "Q1", False, 0),
        ("Tin Crown II.d64", "Tin Crown II", "1987", "Acme", "Q1", False, 0),  # one item, another title
        ("Maze.prg", "Maze", "1983", "Bolt", None, False, 0),
        ("Maze 2nd.prg", "Maze", "1984", "Bolt Software Ltd", None, False, 0),
        ("Maze other.prg", "Maze", "1983", "Crane", None, False, 0),
        ("Maze late.prg", "Maze", "1991", "Bolt", None, False, 0),
        ("Maze unsaid.prg", "Maze", "", "", None, False, 0),
        ("Moth [1]", "Moth", "1985", "Acme", "Q2", False, 0),
        ("Moth [2]", "Moth", "1985", "Acme", "Q2", False, 0),
    ]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        c64 = root / "lib" / "c64"
        (c64 / "images").mkdir(parents=True)
        entries = ""
        for n, (path, name, released, who, _qid, box, shots) in enumerate(self.GAMES):
            p = c64 / path
            if "." in path:
                p.write_bytes(path.encode())
            else:
                p.mkdir()
                (p / "tape.tap").write_bytes(path.encode())
            stem = p.stem
            if box:
                (c64 / "images" / f"{stem}-boxart.png").write_bytes(png(n))
            for i in range(shots):
                (c64 / "images" / f"{stem}-screenshot.png").write_bytes(png(100 + n))
            entries += (f"<game><path>./{path}</path><name>{name}</name><publisher>{who}</publisher>"
                        f"<releasedate>{released + '0101T000000' if released else ''}</releasedate></game>")
        (c64 / "gamelist.xml").write_text(f"<gameList>{entries}</gameList>")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        self.addCleanup(self.svc.close)
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")
        self.st.many("INSERT INTO matches(key, qid, method, matched_at) VALUES(?,?,'title',0)",
                     [(f"lib/c64/{g[0]}", g[4]) for g in self.GAMES])
        self.svc.rerank()

    def groups(self):
        out = {}
        for r in self.st.all("SELECT grp, key FROM copies ORDER BY grp, rank"):
            out.setdefault(r["grp"], []).append(r["key"].split("/")[-1])
        return sorted(out.values())

    def cards(self, **q):
        return {g["key"].split("/")[-1]: g for g in self.svc.games(system="c64", **q)["games"]}

    def test_what_is_a_copy(self):
        self.assertEqual(self.groups(), [["Maze.prg", "Maze 2nd.prg"],
                                         ["Tin Crown.t64", "tc!cr1.prg", "tcrown2.d64", "Tin Crown b.d64"]])

    def test_a_shelf_shows_one_and_the_best(self):
        cards = self.cards()
        self.assertNotIn("tc!cr1.prg", cards)
        self.assertEqual(cards["Tin Crown.t64"]["copies"], 4)
        self.assertEqual(len(cards), 8)
        self.assertEqual(self.svc.games(system="c64")["total"], 8)
        self.assertEqual(self.svc.systems_list()[0]["games"], 8)
        self.assertEqual(self.svc.home()["counts"]["games"], 8)
        self.assertEqual(sum(y["games"] for y in self.svc.timeline()["years"]), 7)
        # Its page still leads to the ones left off.
        also = {a["key"].split("/")[-1] for a in self.svc.game("lib/c64/Tin Crown.t64")["also"]}
        self.assertLessEqual({"tc!cr1.prg", "tcrown2.d64", "Tin Crown b.d64"}, also)

    def test_a_filter_shows_the_copy_that_passes_it(self):
        self.assertEqual(list(self.cards(q="Side B")), ["Tin Crown b.d64"])
        self.st.run("INSERT INTO devices(id, name, host, added_at) VALUES(1, 'Pocket', 'x', 0)")
        self.st.run("INSERT INTO device_files(device_id, system, path, game_key) VALUES(1, 'c64', 'tcrown2.d64', 'lib/c64/tcrown2.d64')")
        self.assertEqual(list(self.cards(device="all")), ["tcrown2.d64"])
        self.assertEqual(self.cards()["Tin Crown.t64"]["on_names"], "Pocket")  # the card stands for every copy

    def test_shown_apart_each_has_the_box_one_of_them_has(self):
        self.svc.update_settings({"hide_copies": False})
        cards = self.cards()
        self.assertEqual(len(cards), len(self.GAMES))
        box = self.svc.media("lib/c64/Tin Crown.t64", "cover")
        for n in ("tc!cr1.prg", "tcrown2.d64", "Tin Crown b.d64"):
            self.assertTrue(cards[n]["cover"], n)
            self.assertEqual(cards[n]["copies"], 0)
            self.assertEqual(self.svc.media(f"lib/c64/{n}", "cover"), box)
            page = self.svc.game(f"lib/c64/{n}")
            self.assertTrue(page["cover"])
            self.assertNotIn("box", page["fill"])
        self.assertFalse(cards["Tin Crown II.d64"]["cover"])
        with self.assertRaises(ValueError):
            self.svc.update_settings({"hide_copies": "no"})

    def test_a_screenshot_is_no_box(self):
        self.st.run("DELETE FROM copies")
        g = self.cards()["tc!cr1.prg"]
        self.assertFalse(g["cover"])
        self.assertTrue(g["fill"])  # so a box is looked for
        self.assertTrue(g["shot"])  # and the screenshot stands in until one comes

    def test_a_scraper_s_wrong_cover_does_not_stand_for_the_game(self):
        a, b = (self.st.one("SELECT * FROM games WHERE path = ?", (p,)) for p in ("Tin Crown.t64", "tc!cr1.prg"))
        self.st.many("INSERT OR REPLACE INTO cartridge(key, size, mtime, sha1) VALUES(?,?,?,?)",
                     [(g["key"], g["size"], g["mtime"], s * 40) for g, s in ((a, "a"), (b, "b"))])
        self.st.many("INSERT INTO file_names(system, sha1, name, listed, year, publisher) VALUES('c64',?,'Tin Crown','x',1985,'Crane')",
                     [("a" * 40,), ("b" * 40,)])
        self.st.run("UPDATE games SET cover = 'c64/images/x.png', publisher = 'Crane' WHERE key = ?", (b["key"],))
        copies.refresh(self.st)
        self.assertEqual(self.st.one("SELECT grp FROM copies WHERE key = ?", (a["key"],))["grp"], b["key"])

    def test_two_games_a_list_tells_apart_are_not_copies(self):
        for p, s, name in (("Maze.prg", "a", "Maze"), ("Maze 2nd.prg", "b", "Maze Construction Kit")):
            g = self.st.one("SELECT * FROM games WHERE path = ?", (p,))
            self.st.run("INSERT OR REPLACE INTO cartridge(key, size, mtime, sha1) VALUES(?,?,?,?)", (g["key"], g["size"], g["mtime"], s * 40))
            self.st.run("INSERT INTO file_names(system, sha1, name, listed, year, publisher) VALUES('c64',?,?,'x',1983,'Bolt')", (s * 40, name))
        copies.refresh(self.st)
        self.assertEqual(len(self.groups()), 1)

    def test_a_copy_s_gameplay_is_shown_where_the_best_has_only_a_title(self):
        sha = {}
        for p in ("Tin Crown.t64", "tc!cr1.prg"):
            self.svc._cartridge_facts(self.st.one("SELECT * FROM games WHERE path = ?", (p,)))
            sha[p] = hashlib.sha1(p.encode()).hexdigest()
        folder = self.svc.config.data / "frames"
        rows = [(sha["Tin Crown.t64"], "title", "a" * 16), (sha["tc!cr1.prg"], "title", "b" * 16), (sha["tc!cr1.prg"], "snap", "c" * 16)]
        for s, _kind, take in rows:
            (folder / "c64" / s).mkdir(parents=True, exist_ok=True)
            (folder / "c64" / s / f"{take}.png").write_bytes(png(1))
        (folder / "index.tsv").write_text("".join("\t".join(["c64", s, "unlisted", k, "1", t, "384", "272", "9", "1", "r", "o", "d"]) + "\n"
                                                  for s, k, t in rows))
        self.assertEqual([f["take"] for f in self.svc.game("lib/c64/Tin Crown.t64")["frames"]], ["b" * 16, "c" * 16])
        self.assertTrue(self.svc.media("lib/c64/Tin Crown.t64", "pd-" + "c" * 16))
        self.assertEqual(frames.of_game(self.st, folder, "lib/c64/Maze.prg"), [])


if __name__ == "__main__":
    unittest.main()
