import datetime
import json
import tempfile
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import library, techniques
from linernotes.app import Service
from linernotes.config import Config, Library
from test_library import make_library

COMET = "lib/gb/Comet Garden (World).gb"
ORBIT = "lib/gb/Orbit, The (USA).gb"
MODE7 = '<p>It uses <a data-wiki="Mode 7">Mode 7</a> and <a data-wiki="Parallax scrolling">layers</a>.</p>'


class TechniquesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")
        self.n = 0

    def game(self, title, year, html, key=None):
        """A game on your shelf with its article."""
        self.n += 1
        qid = f"Q{self.n}"
        if key is None:
            key = f"lib/gb/G{self.n}.gb"
            self.st.run("""INSERT INTO games(key, library, folder, system, path, name, sort_name, year, added_at, seen_at)
                           VALUES(?, 'lib', 'gb', 'gb', ?, ?, ?, ?, 0, 0)""", (key, f"G{self.n}.gb", title, title.lower(), year))
        self.st.run("INSERT INTO catalog(system, qid, label, year, links, enwiki) VALUES('gb', ?, ?, ?, 10, ?)", (qid, title, year, title))
        self.st.run("INSERT INTO items(qid, label, description, enwiki, facts, fetched_at) VALUES(?, ?, '', ?, '{}', 0)", (qid, title, title))
        self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, ?, 'title', 0)", (key, qid))
        self.st.run("INSERT OR REPLACE INTO articles(title, lead, sections, fetched_at, checked_at) VALUES(?, '', ?, ?, ?)",
                    (title, json.dumps([{"title": "Development", "level": 2, "html": html}]), time.time() + self.n, time.time()))
        return qid

    def test_the_index_finds_links_and_keeps_up_with_new_articles(self):
        self.game("Comet Garden", 1993, MODE7, key=COMET)
        self.game("Orbit", 1991, "<p>Flat.</p>", key=ORBIT)
        self.assertEqual(techniques.index(self.st), 2)
        self.assertEqual(techniques.of_article(self.st, "Comet Garden"),
                         [{"id": "mode7", "name": "Mode 7"}, {"id": "parallax", "name": "Parallax scrolling"}])
        self.assertEqual(techniques.index(self.st), 0)  # nothing new
        # An article read again is indexed again, its old tags gone.
        self.st.run("UPDATE articles SET sections = ?, fetched_at = ? WHERE title = 'Comet Garden'",
                    (json.dumps([{"title": "x", "level": 2, "html": '<a data-wiki="Rotoscoping">r</a>'}]), time.time() + 100))
        self.assertEqual(techniques.index(self.st), 1)
        self.assertEqual([t["id"] for t in techniques.of_article(self.st, "Comet Garden")], ["rotoscoping"])

    def test_a_technique_with_enough_games_tells_a_band_and_a_search_card(self):
        for title, year in (("Comet Garden", 1993), ("Orbit", 1991), ("Third", 1992)):
            self.game(title, year, MODE7, key={"Comet Garden": COMET, "Orbit": ORBIT}.get(title))
        self.game("Lonely", 1990, '<a data-wiki="Rotoscoping">r</a>')  # one game: under MIN_GAMES
        techniques.index(self.st)
        t = techniques.told(self.st, "mode7")
        self.assertEqual((t["count"], t["first"], t["last"]), (3, 1991, 1993))
        self.assertIsNone(techniques.told(self.st, "rotoscoping"))
        band = techniques.band(self.st, datetime.date(2026, 12, 14))
        self.assertEqual(sorted(b["id"] for b in band), ["mode7", "parallax"])
        self.assertEqual(techniques.find("mode 7"), "mode7")
        self.assertEqual(techniques.find("Parallax-Scrolling"), "parallax")
        self.assertIsNone(techniques.find("koji kondo"))
        p = self.svc.person("Mode 7")
        self.assertEqual((p["kind"], p["count"]), ("technique", 3))
        self.assertEqual([(g["name"], g["year"]) for g in p["games"]], [("The Orbit", 1991), ("Third", 1992), ("Comet Garden", 1993)])
        self.assertEqual(self.svc.behind(COMET)["making"]["techniques"][0]["name"], "Mode 7")
        self.assertIn("techniques", [b["id"] for b in self.svc.bands()["bands"]])


if __name__ == "__main__":
    unittest.main()
