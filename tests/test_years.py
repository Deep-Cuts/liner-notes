import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import follow, library, years
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.wiki import wikipedia
from test_library import make_library

COMET = "lib/gb/Comet Garden (World).gb"
EVENTS = """<ul><li>January - The first two THQ releases came out in stores.</li>
<li>February 14 \u2013 <a data-wiki="DMA Design">DMA Design</a> releases <i><a data-wiki="Comet Garden">Comet Garden</a></i>, a puzzle game.</li>
<li>March 3\u20135 \u2013 <a data-wiki="Orbit (video game)">Orbit</a> is shown at a fair in Tokyo.</li>
<li>August 23 \u2013 The Super Famicom released in North America as the <a data-wiki="Super Nintendo Entertainment System">Super Nintendo Entertainment System</a>.</li>
<li>June \u2013 <a data-wiki="Sega">Sega</a> releases <a data-wiki="Unknown Game">Unknown Game</a> for the <a data-wiki="Game Boy">Game Boy</a>.</li>
<li>Not dated, so not an event at all.</li></ul>"""


class YearsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0)
        self.svc = Service(self.cfg)
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")
        self.st.run("UPDATE games SET year = 1991")
        self.n = 0

    def tearDown(self):
        self.assertEqual(self.st.all("SELECT message FROM events WHERE message LIKE '%could not be told%'"), [])

    def add(self, system, count, year=1991):
        for _ in range(count):
            self.n += 1
            self.st.run("""INSERT INTO games(key, library, folder, system, path, name, sort_name, year, added_at, seen_at)
                           VALUES(?, 'lib', ?, ?, ?, ?, ?, ?, 0, 0)""",
                        (f"lib/{system}/G{self.n}", system, system, f"G{self.n}", f"Game {self.n}", f"game {self.n}", year))

    def cat(self, system, qid, label, year=1991, links=10, enwiki=None):
        self.st.run("INSERT OR REPLACE INTO catalog(system, qid, label, year, links, enwiki) VALUES(?,?,?,?,?,?)",
                    (system, qid, label, year, links, enwiki or label))

    def article(self, year=1991, sections=EVENTS):
        self.st.run("INSERT OR REPLACE INTO articles(title, lead, sections, fetched_at, checked_at) VALUES(?,?,?,?,?)",
                    (years.title(year), f"<p>{year} saw many sequels. It was a big year. And more.</p>",
                     json.dumps([{"title": "Notable releases", "level": 3, "html": sections},
                                 {"title": "Deaths", "level": 2, "html": "<ul><li>May 1 \u2013 Someone dies, sadly, aged 90.</li></ul>"}]),
                     time.time(), time.time()))

    def test_events_are_dated_list_items_in_date_order_with_their_links(self):
        self.article()
        evs = years.events(self.st, 1991)
        self.assertEqual([(e["month"], e["day"]) for e in evs], [(1, None), (2, 14), (3, 3), (6, None), (8, 23)])
        self.assertEqual(evs[1]["links"], ["DMA Design", "Comet Garden"])
        self.assertTrue(evs[1]["text"].startswith("DMA Design releases Comet Garden"))

    def test_read_takes_the_years_with_enough_games_and_backs_off_a_failure(self):
        self.add("gb", years.YEAR_MIN)
        self.add("nes", years.YEAR_MIN - 5, year=1992)
        got = []

        def fetch(client, title, with_infobox=False):
            got.append(title)
            return {"lead": "<p>x</p>", "sections": [], "words": 1, "revid": 1}
        with mock.patch.object(wikipedia, "fetch", fetch):
            self.assertEqual(years.read(self.st, None), {"years": 1})
        self.assertEqual(got, ["1991 in video games"])
        self.assertEqual(years.due(self.st), [])

    def test_the_timeline_tells_each_year_from_its_best_games_and_events(self):
        self.add("gb", years.YEAR_MIN)
        self.cat("gb", "Q1", "Comet Garden", links=40)
        self.cat("gb", "Q2", "Orbit", links=30, enwiki="Orbit (video game)")
        self.cat("gb", "Q3", "Third Thing", links=5)
        self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, 'Q1', 'title', 0)", (COMET,))
        self.article()
        t = self.svc.timeline()
        story = t["stories"][1991]
        self.assertEqual(story["headline"], "Comet Garden, Orbit and Third Thing")
        self.assertEqual(story["story"], "February 14: DMA Design releases Comet Garden, a puzzle game. "
                                         "March 3: Orbit is shown at a fair in Tokyo.")
        self.assertIn("gb", [m["system"] for m in t["machines"]])

    def test_a_big_machine_launch_makes_the_headline(self):
        self.add("gb", years.YEAR_MIN, year=1989)
        self.st.run("INSERT INTO machines(system, qid, facts, infobox, fetched_at) VALUES('gb', 'Q0', ?, '[]', 0)",
                    (json.dumps({"sold": 118690000}),))
        self.assertEqual(self.svc.timeline()["stories"][1989]["headline"], "The Game Boy arrives")
        self.assertEqual(self.svc.timeline()["stories"][1989]["story"], "The Game Boy launched in Japan on April 21.")

    def test_a_years_page_has_its_calendar_machines_and_best_games_as_cards(self):
        self.add("gb", years.YEAR_MIN)
        self.add("snes", 3)
        self.cat("gb", "Q1", "Comet Garden", links=40)
        self.cat("snes", "Q9", "Missing Classic", links=90)
        self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, 'Q1', 'title', 0)", (COMET,))
        self.st.run("INSERT INTO machines(system, qid, enwiki, facts, infobox, fetched_at) "
                    "VALUES('snes', 'Q0', 'Super Nintendo Entertainment System', ?, '[]', 0)", (json.dumps({"sold": 49100000}),))
        self.article()
        r = self.svc.year_review(1991)
        self.assertEqual(r["lead"], "1991 saw many sequels. It was a big year.")
        self.assertEqual([c["name"] for c in r["best"]], ["Missing Classic", "Comet Garden"])
        self.assertNotIn("key", r["best"][0])  # not yours: a want card
        self.assertEqual(r["best"][1]["key"], COMET)
        cal = r["calendar"]
        self.assertEqual([e["when"] for e in cal], ["February 14", "August 23"])
        self.assertEqual(cal[0]["card"]["key"], COMET)
        self.assertEqual((cal[1]["card"], cal[1]["machine"]), (None, "snes"))  # an event about a machine
        self.assertIn("snes", r["alive"])
        self.assertEqual(r["machines"]["snes"]["short"], "SNES")

    def test_games_on_many_systems_dont_use_up_the_years_best(self):
        for system in ("gb", "gbc", "gba", "nes", "snes", "n64", "megadrive", "gamegear", "mastersystem", "psx"):
            self.add(system, 3)
            for n in range(4):
                self.cat(system, f"Q{n}", f"Everywhere {n}", links=90 - n)
        for n in range(10, 20):
            self.cat("gb", f"Q{n}", f"Once {n}", links=20 - n)
        self.assertEqual([q for _, q in years.best(self.st, 1991, 6)], ["Q0", "Q1", "Q2", "Q3", "Q10", "Q11"])

    def test_with_no_library_a_year_counts_every_game(self):
        self.st.run("DELETE FROM games")
        follow.set_picked(self.st, ["gb"])
        for n in range(1, 206):
            self.cat("gb", f"Q{n}", f"Game {n}")
            self.st.run("INSERT INTO items(qid, label, facts, fetched_at) VALUES(?,?,'{}',0)", (f"Q{n}", f"Game {n}"))
        self.assertEqual(self.svc.year(1991, best=6)["total"], 205)

    def test_a_story_is_about_games_first_and_one_machine_at_most(self):
        self.add("snes", years.YEAR_MIN)
        self.add("megadrive", 3)
        for sid, title, sold in (("snes", "Super Nintendo Entertainment System", 49100000), ("megadrive", "Sega Genesis", 39800000)):
            self.st.run("INSERT INTO machines(system, qid, enwiki, facts, infobox, fetched_at) VALUES(?, ?, ?, ?, '[]', 0)",
                        (sid, "Q" + sid, title, json.dumps({"sold": sold})))
        self.cat("snes", "Q1", "Comet Garden", links=20)
        self.article(sections="""<ul>
<li>April 2 \u2013 <a data-wiki="Comet Garden">Comet Garden</a> comes out.</li>
<li>August 23 \u2013 The <a data-wiki="Super Nintendo Entertainment System">Super NES</a> is released in North America.</li>
<li>September \u2013 EA releases <i><a data-wiki="Road Rash">Road Rash</a></i> for the <a data-wiki="Sega Genesis">Sega Genesis</a>.</li>
<li>October 1 \u2013 The <a data-wiki="Sega Genesis">Genesis</a> gets a new colour.</li></ul>""")
        told = years._told(self.st, 1991, set(), {"snes": 49100000, "megadrive": 39800000})
        self.assertEqual([e["machine"] for e in told], [None, "snes", "megadrive"])  # Road Rash is a game's
        self.assertEqual(self.svc.timeline()["stories"][1991]["story"],
                         "April 2: Comet Garden comes out. August 23: The Super NES is released in North America.")

    def test_an_event_tells_its_first_sentence_and_shows_your_copy_with_a_cover(self):
        self.add("gb", years.YEAR_MIN)
        self.add("amiga", 1)
        self.cat("gb", "Q1", "Comet Garden", links=40)
        self.cat("amiga", "Q1", "Comet Garden", links=40)  # the same game on a system you have no copy of it on
        self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, 'Q1', 'title', 0)", (COMET,))
        self.st.run("UPDATE games SET cover = 'box.png' WHERE key = ?", (COMET,))
        self.article(sections="""<ul><li>May 5 \u2013 <i><a data-wiki="Comet Garden">Comet Garden</a></i> comes out. It sells well.</li></ul>""")
        self.assertEqual(self.svc.timeline()["stories"][1991]["story"], "May 5: Comet Garden comes out.")
        self.assertEqual(self.svc.year_review(1991)["calendar"][0]["card"]["key"], COMET)

    def test_a_year_with_nothing_read_still_has_a_page(self):
        r = self.svc.year_review(1991)
        self.assertEqual((r["calendar"], r["best"], r["lead"]), ([], [], ""))


if __name__ == "__main__":
    unittest.main()
