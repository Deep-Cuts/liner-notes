"""The pressing's sources credited in the app (docs/design/shared-data.md section 7, phase 7):
Settings' "Where this comes from" names every source a pressing carries with its licence and a
link, and the pressing in use with its credits and takedown page; an article that came in a
pressing says which month's, until the install reads it again itself."""

import shutil
import tempfile
import unittest
from pathlib import Path

import offline  # noqa: F401  (no downloads)
from test_pressing_fetch import built
from test_pressing_fetch import tearDownModule  # noqa: F401  (the built pressing goes with this module too)
from linernotes import pressing
from linernotes.app import Service
from linernotes.config import Config, Library


class CreditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "lib").mkdir()
        self.folder = root / "pressing"
        shutil.copytree(built(), self.folder)
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], host="127.0.0.1",
                                  port=0, pressings=str(self.folder)))

    def merge(self):
        pressing.fetch(self.svc.store, str(self.folder), ["gb"], self.svc.config.data / "pressing")

    def test_the_month_of_a_tag(self):
        self.assertEqual(pressing.month("2026-12"), "December 2026")
        self.assertEqual(pressing.month("2027-01.1"), "January 2027")
        self.assertIsNone(pressing.month("2027-13"))
        self.assertIsNone(pressing.month(None))

    def test_every_source_a_pressing_carries_is_credited(self):
        self.assertEqual({c[0].lower() for c in pressing.CREDITS}, set(pressing.SOURCES))
        for name, url, gives, licence, licence_url in pressing.CREDITS:
            self.assertTrue(url.startswith("https://") and licence_url.startswith("https://"), name)
            self.assertTrue(gives and licence, name)
        self.assertNotIn("igdb", {c[0].lower() for c in pressing.CREDITS})

    def test_settings_say_where_this_comes_from(self):
        src = self.svc.settings()["sources"]
        self.assertEqual(src["pressing"], {})
        self.assertIsNone(src["credits"])
        self.assertFalse(src["off"])
        self.assertEqual(len(src["list"]), len(pressing.CREDITS))
        self.merge()
        src = self.svc.settings()["sources"]
        self.assertEqual((src["pressing"]["tag"], src["pressing"]["month"]), ("2027-01", "January 2027"))
        self.assertEqual(src["credits"], "https://github.com/Deep-Cuts/pressings/releases/download/2027-01/CREDITS.md")
        self.assertEqual(src["takedown"], pressing.TAKEDOWN)
        self.svc.config.pressings = "https://mirror.example/pressings"
        self.assertEqual(self.svc.settings()["sources"]["credits"], "https://mirror.example/pressings/CREDITS.md")
        self.svc.config.pressings = "off"
        self.assertTrue(self.svc.settings()["sources"]["off"])

    def test_an_article_from_a_pressing_says_its_month_until_read_again(self):
        self.merge()
        row = self.svc.store.one("SELECT * FROM articles ORDER BY title LIMIT 1")
        self.assertIsNotNone(row)
        self.assertEqual(self.svc._article_view(row)["pressing"], "January 2027")
        self.svc.store.run("UPDATE articles SET revid = revid + 1 WHERE title = ?", (row["title"],))
        row = self.svc.store.one("SELECT * FROM articles WHERE title = ?", (row["title"],))
        self.assertIsNone(self.svc._article_view(row)["pressing"])


if __name__ == "__main__":
    unittest.main()
