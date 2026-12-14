import datetime
import json
import tempfile
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import engines, library
from linernotes.app import Service
from linernotes.config import Config, Library
from test_library import make_library

COMET = "lib/gb/Comet Garden (World).gb"
ORBIT = "lib/gb/Orbit, The (USA).gb"


class FakeClient:
    """Wikipedia's categories, paged two members at a time."""

    def __init__(self, cats, fail=()):
        self.cats, self.fail, self.calls = cats, set(fail), []

    def json(self, url, params):
        cat = params["cmtitle"].split(":", 1)[1]
        self.calls.append(cat)
        if cat in self.fail:
            raise RuntimeError("no such category today")
        members = self.cats.get(cat, [])
        at = int(params.get("cmcontinue", 0))
        out = {"query": {"categorymembers": [{"title": t} for t in members[at:at + 2]]}}
        if at + 2 < len(members):
            out["continue"] = {"cmcontinue": str(at + 2)}
        return out


class EnginesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")
        self.n = 0

    def game(self, title, year, key=None, engine=None, system="dos"):
        """A game on your shelf on `system`, its Wikidata item naming `engine` (a qid) when given."""
        self.n += 1
        qid = f"Q{self.n}"
        if key is None:
            key = f"lib/{system}/G{self.n}"
            self.st.run("""INSERT INTO games(key, library, folder, system, path, name, sort_name, year, added_at, seen_at)
                           VALUES(?, 'lib', ?, ?, ?, ?, ?, ?, 0, 0)""", (key, system, system, f"G{self.n}", title, title.lower(), year))
        else:
            self.st.run("UPDATE games SET system = ? WHERE key = ?", (system, key))
        facts = {"facts": {"P408": [{"id": engine}]}} if engine else {}
        self.st.run("INSERT INTO catalog(system, qid, label, year, links, enwiki) VALUES(?, ?, ?, ?, 10, ?)", (system, qid, title, year, title))
        self.st.run("INSERT INTO items(qid, label, description, enwiki, facts, fetched_at) VALUES(?, ?, '', ?, ?, 0)",
                    (qid, title, title, json.dumps(facts)))
        self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, ?, 'title', 0)", (key, qid))
        return qid

    def test_reading_the_categories_pages_through_them_and_keeps_a_failed_engine(self):
        self.assertTrue(engines.due(self.st))
        client = FakeClient({"SCUMM games": ["Comet Garden", "Orbit", "Third", "Elsewhere"],
                             "Doom engine games": ["Doom"]}, fail={"RenderWare games"})
        out = engines.read(self.st, client)
        self.assertEqual(client.calls.count("SCUMM games"), 2)  # two pages
        self.assertEqual(out["engines"], len([e for e in engines.ENGINES if e["cats"]]) - 1)
        self.assertFalse(engines.due(self.st))
        self.assertTrue(engines.due(self.st, time.time() + engines.REFRESH + 1))
        self.assertEqual(self.st.setting(engines.STATE)["known"]["scumm"], 4)
        self.assertNotIn("renderware", self.st.setting(engines.STATE)["known"])
        # Read again with fewer members: the engine's old tags go.
        engines.read(self.st, FakeClient({"SCUMM games": ["Orbit"]}))
        self.assertEqual([r["title"] for r in self.st.all("SELECT title FROM article_tags WHERE tag = 'engine:scumm'")], ["Orbit"])

    def test_an_engine_with_enough_games_tells_a_band_a_search_card_and_a_chip(self):
        self.game("Comet Garden", 1990, key=COMET)
        self.game("Orbit", 1988, key=ORBIT)
        self.game("Third", 1989, engine="Q836102")  # Wikidata names SCUMM; no category lists it
        self.game("Lonely", 1993)
        self.game("Pocket Port", 2002, system="gba")  # a port the engine never ran on
        self.game("Too Early", 1980)  # before the engine was made
        engines.read(self.st, FakeClient({"SCUMM games": ["Comet Garden", "Orbit", "Other", "More", "Most", "Pocket Port", "Too Early"],
                                          "Doom engine games": ["Lonely"]}))
        t = engines.told(self.st, "scumm")
        self.assertEqual((t["count"], t["first"], t["last"], t["known"]), (3, 1988, 1990, 7))
        self.assertIsNone(engines.told(self.st, "doom"))  # one game: under MIN_GAMES
        self.assertEqual([b["id"] for b in engines.band(self.st, datetime.date(2026, 12, 14))], ["scumm"])
        for q in ("SCUMM", "scumm engine", "Script Creation Utility for Maniac Mansion"):
            self.assertEqual(engines.find(q), "scumm", q)
        self.assertEqual(engines.find("Build engine"), "build")
        self.assertEqual(engines.find("id tech 1"), "doom")
        self.assertIsNone(engines.find("doom"))  # the game, not its engine
        self.assertIsNone(engines.find("koji kondo"))
        p = self.svc.person("SCUMM")
        self.assertEqual((p["kind"], p["count"], p["maker"]), ("engine", 3, "Lucasfilm Games"))
        self.assertEqual([(g["name"], g["year"]) for g in p["games"]], [("The Orbit", 1988), ("Third", 1989), ("Comet Garden", 1990)])
        self.assertEqual(self.svc.behind(COMET)["making"]["engines"], [{"id": "scumm", "name": "SCUMM"}])
        self.assertEqual(engines.of_game(self.st, "lib/gba/G5"), [])
        self.assertIn("engines", [b["id"] for b in self.svc.bands()["bands"]])


if __name__ == "__main__":
    unittest.main()
