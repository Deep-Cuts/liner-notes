import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import bands, cartridge, gems, library
from linernotes.app import Service
from linernotes.config import Config, Library
from test_history import local
from test_library import make_library

TODAY = local("2026-12-12")
COMET = "lib/gb/Comet Garden (World).gb"


def local_date(s):
    return __import__("datetime").date.fromisoformat(s)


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

    def test_the_page_gets_the_bands_last_told_while_new_ones_are_told(self):
        # Telling them all took 4.5 s on rime after each sync or write into the library (2026-12-15).
        self.item("Q1", "Comet One", {"P156": [{"id": "Q2"}]})
        self.item("Q2", "Comet Garden", {"P155": [{"id": "Q1"}], "P156": [{"id": "Q3"}]})
        self.item("Q3", "Comet Three", {"P155": [{"id": "Q2"}]})
        self.own(COMET, "Q2")

        def lineage():
            got = self.svc.bands(TODAY, stale=True)["bands"]
            return next(b for b in got if b["id"] == "lineage")["items"][0]
        self.assertEqual(lineage()["count"], 3)  # none told yet: this one waits
        self.assertIsNone(lineage()["games"][0]["request"])
        self.st.run("INSERT INTO requests(system, title, qid, state, created_at, updated_at) "
                    "VALUES('gb', 'Comet One', 'Q1', 'wanted', 0, 0)")
        self.assertEqual(lineage()["games"][0]["requested"], "wanted")  # a request shows at once
        self.item("Q3", "Comet Three", {"P155": [{"id": "Q2"}], "P156": [{"id": "Q4"}]})
        self.item("Q4", "Comet Four", {"P155": [{"id": "Q3"}]})
        self.assertEqual(lineage()["count"], 3)  # the last told, at once
        self.svc._bands_thread.join(10)
        self.assertEqual(lineage()["count"], 4)  # told again in the background
        self.assertEqual(lineage()["games"][0]["requested"], "wanted")
        self.item("Q5", "Comet Five", {"P155": [{"id": "Q4"}]})
        self.item("Q4", "Comet Four", {"P155": [{"id": "Q3"}], "P156": [{"id": "Q5"}]})
        self.own("lib/gb/Orbit, The (USA).gb", "Q9")
        self.svc.set_stamp("lib/gb/Orbit, The (USA).gb", "cult")
        self.assertEqual(lineage()["count"], 4)  # a stamp on a game no band tells of keeps nobody waiting
        self.svc._bands_thread.join(10)
        self.assertEqual(lineage()["count"], 5)
        self.item("Q5", "Comet Five", {})
        self.item("Q4", "Comet Four", {"P155": [{"id": "Q3"}]})
        self.svc.set_stamp(COMET, "cult")
        self.assertEqual(lineage()["count"], 4)  # one on a game that Discover shows is there at once

    def test_a_stamp_chosen_while_the_bands_are_told_is_not_lost(self):
        self.item("Q1", "Comet One", {"P156": [{"id": "Q2"}]})
        self.item("Q2", "Comet Garden", {"P155": [{"id": "Q1"}], "P156": [{"id": "Q3"}]})
        self.item("Q3", "Comet Three", {"P155": [{"id": "Q2"}]})
        self.own(COMET, "Q2")
        real, carded, stamped = self.svc._band_cards, threading.Event(), threading.Event()

        def cards(pairs):
            out = real(pairs)
            carded.set()
            stamped.wait(10)
            return out
        self.svc._band_cards = cards
        telling = threading.Thread(target=lambda: self.svc.bands(TODAY, stale=True))
        telling.start()
        carded.wait(10)
        self.svc.set_stamp(COMET, "cult")
        stamped.set()
        telling.join()
        self.assertEqual({g.get("stamp") for b in self.svc.bands(TODAY, stale=True)["bands"] for it in b["items"]
                          for g in it["games"] if g.get("key") == COMET}, {"cult"})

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

    # -- Launch day -----------------------------------------------------------------------------

    def test_launch_day_shows_the_first_days_games_nearest_anniversary_first(self):
        cat = "INSERT INTO catalog(system, qid, label, aliases, year, released, links) VALUES(?,?,?,'[]',?,?,?)"
        self.st.many(cat, [("gb", "Q1", "Day One", 1989, "1989-04-21", 50), ("gb", "Q2", "Day One Too", 1989, "1989-04-21", 90),
                           ("gb", "Q3", "Later That Year", 1989, "1989-08-01", 5), ("gb", "Q4", "Next Year", 1990, "1990-06-01", 5),
                           ("gb", "Q5", "Not Yours", 1989, "1989-09-01", 5)])
        self.own(COMET, "Q1")
        self.own("lib/gb/Orbit, The (USA).gb", "Q3")
        it = self.band("launch")["items"][0]
        self.assertEqual((it["system"], it["date"], it["place"], it["launch"], it["owned"]), ("gb", "1989-04-21", "Japan", 2, 1))
        self.assertEqual((it["years"], it["days"]), (37, 130))  # from 12 December, April 21st is 130 days away
        self.assertEqual([c["qid"] for c in it["games"]], ["Q2", "Q1", "Q3"])  # launch games best known first, then yours
        self.assertEqual(bands._anniversary(local_date("2000-01-01"), local_date("2026-12-30")), 2)

    # -- Around the world -------------------------------------------------------------------------

    def test_around_the_world_takes_games_whose_regions_are_far_apart(self):
        jp, na, eu = {"places": ["Q17"]}, {"places": ["Q49"]}, {"places": ["Q46"]}
        self.st.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES('Q17', 'Japan', NULL, 0), "
                    "('Q49', 'North America', NULL, 0), ('Q46', 'Europe', NULL, 0)")
        gb = "Q186437"
        self.item("Q1", "Comet Garden", {"P577": [  # its Game Boy dates count; the later port's don't
            {"date": "1990-03-01", "platform": gb, **jp}, {"date": "1990-08-01", "platform": gb, **na},
            {"date": "1990-08-01", "platform": gb, **eu}, {"date": "1999-01-01", "platform": "Q8", **eu}]})
        self.item("Q2", "The Orbit", {"P577": [{"date": "1991-01-10", **jp}, {"date": "1991-02-01", **na}]})
        self.item("Q3", "Unknown Lands", {"P577": [{"date": "1992-01-01", **jp},
                                                    {"date": "1994-01-01", "places": ["Q999"]},  # no name for it
                                                    {"date": "1992", **eu}]})  # known only to the year
        others = [r["key"] for r in self.st.all("SELECT key FROM games WHERE hidden = 0 AND key != ? ORDER BY key", (COMET,))]
        self.own(COMET, "Q1")
        self.own(others[0], "Q2")
        self.own(others[1], "Q3")
        self.assertEqual(len(self.svc.store.all("SELECT DISTINCT qid FROM matches WHERE qid IN ('Q1','Q2','Q3')")), 3)
        b = self.band("world")
        self.assertEqual([it["qid"] for it in b["items"]], ["Q1"])
        it = b["items"][0]
        self.assertEqual(it["lanes"], [{"date": "1990-03-01", "place": "Japan"},
                                       {"date": "1990-08-01", "place": "Europe, North America"}])
        self.assertEqual(it["gap"], 153)
        self.assertEqual(it["games"][0]["name"], "Comet Garden")

    # -- Inside the cartridge ---------------------------------------------------------------------

    def test_the_board_reads_each_systems_header_words(self):
        b = bands.board([["Internal title", "STUNT RACE FX"], ["Coprocessor", "Super FX (GSU)"],
                         ["Save", "Battery-backed RAM"], ["ROM (declared)", "8 Mbit (1 MiB)"], ["Save RAM", "32 KB"]])
        self.assertEqual((b["title"], b["chip"], b["rom"], b["save"], b["battery"]),
                         ("STUNT RACE FX", "Super FX (GSU)", "8 Mbit (1 MiB)", "32 KB", True))
        b = bands.board([["Board", "Mapper 4: MMC3"], ["Program ROM", "256 KiB"]])
        self.assertEqual((b["mapper"], b["rom"], b["battery"]), ("MMC3", "256 KiB", False))
        b = bands.board([["Cartridge", "MBC3 + timer + RAM + battery"], ["Save RAM", "32 KB"]])
        self.assertEqual((b["mapper"], b["battery"], b["extras"]), ("MBC3", True, ["Real-time clock"]))
        b = bands.board([["Save", "Flash 128 KiB (Nintendo library FLASH1M_V103)"]])
        self.assertEqual((b["save"], b["battery"]), ("Flash 128 KiB", False))
        self.assertFalse(bands.board([["Cartridge", "ROM only"], ["ROM", "256 Kbit (32 KiB)"]])["mapper"])

    def test_inside_the_cartridge_takes_boards_that_carry_more_than_the_program(self):
        head = bytearray(0x8000)
        head[0x104:0x104 + len(cartridge.GB_LOGO_START)] = cartridge.GB_LOGO_START
        head[0x134:0x13A] = b"COMET!"
        head[0x147], head[0x149] = 0x03, 0x02  # MBC1 + RAM + battery, 8 KiB
        (Path(self.tmp.name) / COMET).write_bytes(bytes(head))
        self.item("Q1", "Comet Garden")
        self.item("Q2", "The Orbit")
        self.own(COMET, "Q1")
        self.own("lib/gb/Orbit, The (USA).gb", "Q2")  # 64 zero bytes: no header, nothing to tell
        self.assertIsNone(self.band("cartridge"))  # nothing read yet: the band waits for the headers
        job = self.svc.read_cartridges()
        for _ in range(200):
            if job.state not in ("queued", "running"):
                break
            time.sleep(0.02)
        self.assertEqual(job.result, {"read": 2})  # the two Game Boy games shown; not the hidden one or the discs
        it = self.band("cartridge")["items"]
        self.assertEqual([x["key"] for x in it], [COMET])
        self.assertEqual((it[0]["board"]["mapper"], it[0]["board"]["battery"], it[0]["board"]["save"]), ("MBC1", True, "8 KB"))
        self.assertEqual(it[0]["games"][0]["name"], "Comet Garden")

    # -- Famous flops -----------------------------------------------------------------------------

    def test_the_flop_sentence_is_the_one_that_says_why(self):
        lead = ("<p>Comet Garden is a 1990 puzzle game. It was not one of the worst games ever made, its maker said.</p>"
                "<p>The Game Boy version is considered one of the worst games of all time.</p>")
        sections = [{"title": "Development", "html": "<p>A sequel to it was named the worst game ever made by one magazine.</p>"},
                    {"title": "Reception", "html": "<p>Critics panned it. It is widely regarded as one of the worst video games ever made.</p>"}]
        self.assertEqual(gems.flop_sentence(lead, sections), "It is widely regarded as one of the worst video games ever made.")
        self.assertEqual(gems.flop_sentence("<p>It was a critical and commercial failure, selling 30,000 copies.</p>", "[]"),
                         "It was a critical and commercial failure, selling 30,000 copies.")
        self.assertEqual(gems.flop_sentence("<p>It sold well and was praised.</p>", []), "")
        self.assertFalse(gems.flops("It was not a critical failure."))

    def test_famous_flops_take_infamous_games_whose_article_says_why(self):
        self.item("Q1", "Comet Garden")
        self.item("Q2", "The Orbit")
        self.item("Q3", "Quiet Game")
        rank = "INSERT INTO ranks(system, qid, score, rank, stamp, stamp_reason) VALUES('gb', ?, 1, 1, ?, ?)"
        self.st.many(rank, [("Q1", "infamous", "named among the worst games ever made"), ("Q2", "infamous", "notorious"),
                            ("Q3", None, "")])
        art = "INSERT INTO articles(title, revid, lead, sections, fetched_at, checked_at) VALUES(?, 1, ?, '[]', 0, 0)"
        self.st.many(art, [("Comet Garden", "<p>Comet Garden is a 1990 puzzle game. It is considered one of the worst games ever made.</p>"),
                           ("The Orbit", "<p>The Orbit is a game. Its maker went on to great things.</p>"),
                           ("Quiet Game", "<p>Quiet Game is one of the worst games ever made.</p>")])
        it = self.band("flops")["items"]
        self.assertEqual([x["qid"] for x in it], ["Q1"])  # The Orbit's article never says why; Quiet Game has no stamp
        self.assertEqual((it[0]["quote"], it[0]["opening"]),
                         ("It is considered one of the worst games ever made.", "Comet Garden is a 1990 puzzle game."))

    # -- Canon you're missing ---------------------------------------------------------------------

    def test_canon_youre_missing_takes_rank_v_games_on_your_systems_you_have_nowhere(self):
        for q, label, links in (("Q1", "Comet Garden", 90), ("Q2", "Big One", 80), ("Q3", "Big Two", 70),
                                ("Q4", "Passed On", 60), ("Q5", "Small One", 5)):
            self.item(q, label, links=links)
        self.item("Q6", "Not Your System", system="nes", links=99)
        self.own(COMET, "Q1")
        rank = "INSERT INTO ranks(system, qid, score, rank) VALUES(?, ?, ?, ?)"
        self.st.many(rank, [("gb", "Q1", 0.99, 5), ("gb", "Q2", 0.9, 5), ("gb", "Q3", 0.95, 5), ("gb", "Q4", 0.97, 5),
                            ("gb", "Q5", 0.1, 1), ("nes", "Q6", 0.99, 5)])
        self.st.run("INSERT INTO not_interested(qid, at) VALUES('Q4', 0)")
        it = self.band("canon")["items"]
        self.assertEqual([x["system"] for x in it], ["gb"])
        self.assertEqual([g["qid"] for g in it[0]["games"]], ["Q3", "Q2"])  # best first; yours and passed on left out
        self.assertEqual((it[0]["missing"], it[0]["canon"]), (2, 4))
        self.assertTrue(all(not g.get("key") for g in it[0]["games"]))

    def test_canon_leaves_out_games_no_dump_backs(self):
        for q, label, links in (("Q1", "Comet Garden", 90), ("Q2", "Big One", 80), ("Q3", "Wrong Platform", 99)):
            self.item(q, label, links=links)
        self.own(COMET, "Q1")
        self.st.many("INSERT INTO ranks(system, qid, score, rank) VALUES(?, ?, ?, 5)",
                     [("gb", "Q1", 0.9), ("gb", "Q2", 0.8), ("gb", "Q3", 0.99)])
        self.st.run("UPDATE catalog SET dumped = CASE qid WHEN 'Q3' THEN 0 ELSE 1 END")
        it = self.band("canon")["items"]
        self.assertEqual([g["qid"] for g in it[0]["games"]], ["Q2"])
        self.assertEqual((it[0]["missing"], it[0]["canon"]), (1, 2))  # nor is it counted as canon you have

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
