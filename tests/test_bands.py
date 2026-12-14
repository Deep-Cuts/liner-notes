import json
import tempfile
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import bands, library
from linernotes.app import Service
from linernotes.config import Config, Library
from test_history import local
from test_library import make_library

TODAY = local("2026-12-12")
COMET = "lib/gb/Comet Garden (World).gb"


class BandsTest(unittest.TestCase):
    """Discover's story bands: one subject at a time from what is stored, games as Discover's cards."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0)
        self.svc = Service(self.cfg)
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")

    def tearDown(self):
        self.assertEqual(self.st.all("SELECT message FROM events WHERE message LIKE 'The % band could not%'"), [])

    def item(self, qid, label, facts=None, system="gb", year=1992, links=10, catalog=True):
        if catalog:
            self.st.run("INSERT OR REPLACE INTO catalog(system, qid, label, aliases, year, links, enwiki) "
                        "VALUES(?,?,?,'[]',?,?,?)", (system, qid, label, year, links, label))
        if facts is not None:
            self.st.run("INSERT OR REPLACE INTO items(qid, label, description, enwiki, facts, fetched_at) "
                        "VALUES(?,?,'',?,?,?)", (qid, label, label, json.dumps({"facts": facts}), time.time()))

    def own(self, key, qid):
        self.st.run("INSERT OR REPLACE INTO matches(key, qid, method, matched_at) VALUES(?,?,'title',0)", (key, qid))

    def band(self, bid):
        return next((b for b in self.svc.bands(TODAY)["bands"] if b["id"] == bid), None)

    # -- Lineage ------------------------------------------------------------------------------

    def test_lineage_walks_the_series_both_ways_and_marks_yours(self):
        self.item("Q1", "Comet One", {"P156": [{"id": "Q2"}]}, year=1990)
        self.item("Q2", "Comet Garden", {"P155": [{"id": "Q1"}], "P156": [{"id": "Q3"}], "P179": [{"id": "Q9"}]})
        self.item("Q3", "Comet Three", {"P155": [{"id": "Q2"}], "P156": [{"id": "Q4"}]}, year=1995)
        self.item("Q4", "Comet Four", catalog=False)  # read, but on no system of yours
        self.st.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES('Q9', 'Comet', NULL, 0), "
                    "('Q4', 'Comet Four', NULL, 0)")
        self.own(COMET, "Q2")
        b = self.band("lineage")
        it = b["items"][0]
        self.assertEqual((it["focus"], it["position"], it["count"], it["owned"], it["series"]), ("Q2", 2, 4, 1, "Comet"))
        cards = it["games"]
        self.assertEqual([c["qid"] for c in cards], ["Q1", "Q2", "Q3", "Q4"])
        self.assertEqual(cards[1]["key"], COMET)  # your copy: a library card
        self.assertNotIn("key", cards[0])  # one you don't have: a want card, with its request
        self.assertIn("request", cards[0])
        self.assertTrue(cards[3]["bare"])  # no catalogue of yours lists it: its name alone
        self.assertEqual(cards[3]["name"], "Comet Four")

    def test_lineage_needs_three_games_and_stays_put_for_the_day(self):
        self.item("Q1", "Comet One", {"P156": [{"id": "Q2"}]})
        self.item("Q2", "Comet Garden", {"P155": [{"id": "Q1"}]})
        self.own(COMET, "Q2")
        self.assertIsNone(self.band("lineage"))  # two games is not a line
        self.item("Q3", "Comet Three", {"P155": [{"id": "Q2"}]})
        self.item("Q2", "Comet Garden", {"P155": [{"id": "Q1"}], "P156": [{"id": "Q3"}]})
        first = self.band("lineage")["items"]
        self.assertEqual(self.band("lineage")["items"], first)

    # -- The people behind ----------------------------------------------------------------------

    def test_people_need_three_of_their_games_on_your_shelf(self):
        keys = [r["key"] for r in self.st.all("SELECT key FROM games WHERE hidden = 0 ORDER BY key")]
        self.assertGreaterEqual(len(keys), 3)
        for n, key in enumerate(keys[:3]):
            self.item(f"Q{n + 1}", f"Game {n + 1}", {"P86": [{"id": "Q50"}], "P57": [{"id": "Q51"}] if n else []},
                      year=1990 + n)
            self.own(key, f"Q{n + 1}")
        self.item("Q4", "Not Yours", {"P86": [{"id": "Q50"}]}, year=1980)
        self.st.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES('Q50', 'A Composer', NULL, 0)")
        items = self.band("people")["items"]
        self.assertEqual(len(items), 1)  # the director has two of yours: not enough
        it = items[0]
        self.assertEqual((it["name"], it["role"], it["owned"], it["total"], it["first"], it["last"]),
                         ("A Composer", "Composer", 3, 4, 1980, 1992))
        self.assertEqual([c["qid"] for c in it["games"]], ["Q1", "Q2", "Q3", "Q4"])  # yours first, by year
        self.assertTrue(all("key" in c for c in it["games"][:3]))

    def test_a_band_that_fails_is_left_out_and_logged(self):
        def broken(store, day):
            raise RuntimeError("boom")
        saved = dict(bands.BANDS)
        self.addCleanup(lambda: (bands.BANDS.clear(), bands.BANDS.update(saved)))
        bands.BANDS.clear()
        bands.BANDS["broken"] = broken
        self.assertEqual(self.svc.bands(TODAY), {"bands": []})
        self.assertEqual(len(self.st.all("SELECT 1 FROM events WHERE message LIKE 'The broken band could not%'")), 1)
        self.st.run("DELETE FROM events")


if __name__ == "__main__":
    unittest.main()
