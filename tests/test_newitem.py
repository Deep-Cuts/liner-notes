import json
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import library, newitem
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store
from test_library import make_library

READ = time.mktime((2026, 12, 12, 12, 0, 0, 0, 0, -1))
RDB_DOS = "https://github.com/libretro/libretro-database/blob/master/rdb/DOS.rdb"


def unlink(url: str) -> str:
    """The commands a QuickStatements link carries, tabs and new lines as they were."""
    assert url.startswith(newitem.TOOL)
    return urllib.parse.unquote(url[len(newitem.TOOL):]).replace("||", "\n").replace("|", "\t")


class DraftTest(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.store.run("INSERT INTO known_names(system, key, title, search, year, developer, publisher, genre, source) "
                       "VALUES('dos', ?, 'Canyon Capers', 'canyon capers', 1993, 'Villa Crespo Software', '', "
                       "'Action', 'libretro')", (newitem.names.name_key("Canyon Capers"),))
        self.store.run("INSERT INTO known_state(system, fetched_at, count) VALUES('dos', ?, 1)", (READ,))

    def credit(self, qid: str, label: str, prop: str = "P123", game: str = "Q1"):
        self.store.run("INSERT OR REPLACE INTO labels(qid, label, fetched_at) VALUES(?,?,0)", (qid, label))
        self.store.run("INSERT OR REPLACE INTO items(qid, label, facts, fetched_at) VALUES(?, 'A game', ?, 0)",
                       (game, json.dumps({"facts": {prop: [{"id": qid}]}})))

    def test_a_libretro_name_becomes_an_item_with_its_references(self):
        d = newitem.draft(self.store, "dos", "Canyon Capers")
        ref = f'\tS854\t"{RDB_DOS}"\tS813\t+2026-12-12T00:00:00Z/11'
        self.assertEqual(d["commands"].split("\n"), [
            "CREATE",
            'LAST\tLen\t"Canyon Capers"',
            'LAST\tDen\t"1993 video game"',
            "LAST\tP31\tQ7889",
            "LAST\tP400\tQ170434" + ref,
            "LAST\tP577\t+1993-00-00T00:00:00Z/9" + ref,
        ])
        self.assertEqual(unlink(d["url"]), d["commands"])
        self.assertNotIn(" ", d["url"])
        # No item for the developer: it is left for the owner, with a search.
        self.assertEqual([(t["prop"], t["name"]) for t in d["todo"]], [("P178", "Villa Crespo Software")])
        self.assertIn("search=Villa%20Crespo%20Software", d["todo"][0]["search"])
        self.assertEqual(d["source"]["file"], RDB_DOS)
        self.assertFalse(any(s["gamelist"] for s in d["statements"]))

    def test_a_company_games_credit_is_used_by_its_name(self):
        self.credit("Q99", "Villa Crespo Software", "P123")
        d = newitem.draft(self.store, "dos", "canyon capers")
        self.assertIn("LAST\tP178\tQ99\tS854", d["commands"])
        self.assertEqual(d["todo"], [])

    def test_a_name_two_companies_share_or_no_company_has_is_left_alone(self):
        self.credit("Q7", "Villa Crespo Software", "P287")  # a designer, not a company
        self.assertIsNone(newitem.company(self.store, "Villa Crespo Software"))
        self.credit("Q98", "Villa Crespo Software", "P178", game="Q2")
        self.credit("Q99", "villa crespo software", "P123", game="Q3")
        self.assertIsNone(newitem.company(self.store, "Villa Crespo Software"))
        self.assertNotIn("P178", newitem.draft(self.store, "dos", "Canyon Capers")["commands"])

    def test_a_name_wikidata_has_wants_matching_instead(self):
        self.store.run("UPDATE known_names SET qid = 'Q5' WHERE title = 'Canyon Capers'")
        self.assertEqual(newitem.draft(self.store, "dos", "Canyon Capers"), {"exists": "Q5"})

    def test_a_gamelist_fact_goes_in_without_a_reference(self):
        game = {"name": 'The "Long" | Way', "released": "1994-05-12", "year": 1994,
                "developer": "", "publisher": "Northlight"}
        d = newitem.draft(self.store, "gbc", 'The "Long" | Way', game)
        lines = d["commands"].split("\n")
        self.assertIn("LAST\tLen\t\"The 'Long' Way\"", lines)
        self.assertIn("LAST\tP400\tQ203992", lines)  # the platform the system's catalogue is read by
        self.assertIn("LAST\tP577\t+1994-05-12T00:00:00Z/11", lines)
        self.assertNotIn("S854", d["commands"])
        self.assertIsNone(d["source"])
        self.assertEqual([s["prop"] for s in d["statements"] if s["gamelist"]], ["P577"])
        self.assertEqual([(t["prop"], t["source"]) for t in d["todo"]], [("P123", newitem.GAMELIST)])

    def test_dates_keep_the_precision_they_have(self):
        self.assertEqual(newitem._date("1991-07", None), ("+1991-07-00T00:00:00Z/10", "1991-07"))
        self.assertEqual(newitem._date("", 1989), ("+1989-00-00T00:00:00Z/9", "1989"))
        self.assertEqual(newitem._date("1991-13-40", None), ("+1991-00-00T00:00:00Z/9", "1991"))
        self.assertIsNone(newitem._date("", None))

    def test_an_unknown_game_or_system_is_refused(self):
        with self.assertRaises(KeyError):
            newitem.draft(self.store, "dos", "Nothing Like It")
        with self.assertRaises(ValueError):
            newitem.draft(self.store, "nosuch", "Canyon Capers")


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        library.save(self.svc.store, "lib", root / "lib")

    def tearDown(self):
        self.tmp.cleanup()

    def test_an_unmatched_game_of_yours_is_drafted_and_a_matched_one_is_not(self):
        key = "lib/gb/Hidden Thing (World).gb"
        d = self.svc.new_item(key=key)
        self.assertIn("LAST\tP400\tQ186437", d["commands"])
        self.svc.store.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, 'Q100', 'title', 0)", (key,))
        self.assertEqual(self.svc.new_item(key=key), {"exists": "Q100"})
        with self.assertRaises(KeyError):
            self.svc.new_item(key="lib/gb/none.gb")
        with self.assertRaises(KeyError):
            self.svc.new_item(system="gb", title=" ")


if __name__ == "__main__":
    unittest.main()
