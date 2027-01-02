import datetime
import json
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest import mock
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import art, boxart, history, library, spotlight
from linernotes.app import DAY_SHELF, Service
from linernotes.config import Config, Library
from test_app import DayNow, wait_for
from test_art import GB, PNG, FakeGitHub
from test_history import local
from test_library import make_library

TODAY = local("2026-12-12")
COMET = "lib/gb/Comet Garden (World).gb"


class SpotlightTest(unittest.TestCase):
    """Discover's spotlight: one ready game released on this day, picked by fame, stable for the day."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0)
        self.svc = Service(self.cfg)
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")
        self.st.set_setting("setup_done", True)

    def tearDown(self):
        # Service.spotlight keeps Discover up whatever goes wrong; none of these may need it to.
        self.assertEqual(self.st.all("SELECT message FROM events WHERE message LIKE 'The spotlight could not%'"), [])

    def game(self, qid, label, released="1992-12-12", links=10, system="gb", lead=True, box=True,
             shots=(), item=True):
        """A catalogue game you don't have: its credits and article read (`item`, `lead`), and its
        cover (`box`) and fetched title screen or snap (`shots`) on disk."""
        st = self.st
        st.run("INSERT OR REPLACE INTO catalog(system, qid, label, aliases, year, released, links, enwiki) "
               "VALUES(?,?,?,'[]',?,?,?,?)", (system, qid, label, int(released[:4]), released, links, label))
        if item:
            st.run("INSERT OR REPLACE INTO items(qid, label, description, enwiki, facts, fetched_at) "
                   "VALUES(?,?,'',?,?,?)", (qid, label, label, json.dumps({"facts": {}}), time.time()))
        if lead:
            st.run("INSERT OR REPLACE INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) "
                   "VALUES(?,1,?,'[]',100,?,?)", (label, f"<p>{label} is a game.</p><p>It sold.</p>",
                                                  time.time(), time.time()))
        st.run("INSERT OR REPLACE INTO boxart(system, qid, repo, name) VALUES(?,?,?,?)",
               (system, qid, GB, f"{label} (USA).png"))
        if box:
            path = boxart.cover_path(st, self.cfg.data / "boxart", system, qid)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(PNG)
        for kind in shots:
            rel = f"{system}/{kind}/{qid}.png"
            (self.cfg.data / "art" / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.cfg.data / "art" / rel).write_bytes(PNG)
            st.run("INSERT INTO art(key, kind, file, via, tried_at) VALUES(?,?,?,?,?)",
                   (art.item_key(system, qid), kind, rel, "", time.time()))

    def spot(self, now=TODAY):
        return self.svc.spotlight(now)

    def qids(self, now=TODAY):
        s = self.spot(now)
        return [g["qid"] for g in s["games"]] if s else []

    # -- picking -------------------------------------------------------------------------

    def test_only_ready_games_are_picked(self):
        self.game("Q1", "No Story", lead=False, links=90)
        self.game("Q2", "No Pictures", box=False, links=80)
        self.game("Q3", "Unread", item=False, lead=False, links=70)
        self.game("Q4", "Shots Only", box=False, shots=("snap",), links=5)
        self.game("Q5", "Box Only", links=1)
        self.game("Q6", "Another Day", released="1992-12-13", links=99)
        self.game("Q7", "Month Only", released="1992-12", links=99)
        self.game("Q8", "Snap Gone", box=False, shots=("snap",), links=99)
        (self.cfg.data / "art" / "gb" / "snap" / "Q8.png").unlink()  # fetched once, gone from disk since
        self.assertEqual(sorted(self.qids()), ["Q4", "Q5"])
        s = self.spot()
        self.assertEqual(s["kind"], "today")
        shots = next(g for g in s["games"] if g["qid"] == "Q4")
        self.assertEqual((shots["cover"], shots["box"], shots["shots"], shots["key"]), (False, "", ["snap"], None))
        box = next(g for g in s["games"] if g["qid"] == "Q5")
        self.assertTrue(box["cover"] and box["box"])
        self.assertEqual(box["lead"], "Box Only is a game. It sold.")  # paragraphs don't run together
        self.assertEqual(box["article"]["url"], "https://en.wikipedia.org/wiki/Box_Only")
        self.assertEqual((box["year"], box["system_name"]), (1992, "Game Boy"))

    def test_nothing_ready_hides_it(self):
        self.game("Q1", "No Story", lead=False)
        self.game("Q2", "No Pictures", box=False)
        self.assertIsNone(self.spot())
        self.assertIsNone(self.svc.home(TODAY)["spotlight"])
        # A picture named but not on disk is not here: nothing waits on GitHub.
        self.st.run("DELETE FROM boxart")
        self.assertIsNone(self.spot())

    def test_the_pick_is_stable_for_the_day(self):
        for i in range(12):
            self.game(f"Q{i + 1}", f"Game {i + 1}", links=10)
        first = self.qids()
        self.assertEqual(self.qids(TODAY + 3600), first)
        self.assertEqual(len(first), spotlight.CANDIDATES)
        self.assertEqual(len(set(first)), len(first))  # "Another" always shows another game
        # A famous game ready later in the day doesn't take the day's place.
        self.game("Q99", "Late Star", links=100000)
        later = self.qids(TODAY + 7200)
        self.assertEqual(later[0], first[0])
        self.assertIn("Q99", later)
        # Another day draws again: the seed is the day.
        games = [{"qid": f"Q{i}", "links": 10} for i in range(12)]
        orders = {tuple(g["qid"] for g in spotlight.draw(games, f"today:2026-12-{d}")) for d in range(10, 20)}
        self.assertEqual(len(orders), 10)

    def test_a_game_with_a_screenshot_leads(self):
        self.game("Q1", "Box Star", links=100000)  # drawn first, but only a cover to show
        self.game("Q2", "Screen", links=1, shots=("snap",))
        self.game("Q3", "Box Too", links=1)
        self.assertEqual(self.qids()[0], "Q2")
        self.assertEqual(sorted(self.qids()), ["Q1", "Q2", "Q3"])  # the cover-only games stay for "Another"
        # Once a game with a screen is the day's pick, it keeps the day.
        self.game("Q4", "Later Screen", links=100000, shots=("title",))
        self.assertEqual(self.qids(TODAY + 3600)[0], "Q2")

    def test_a_cover_only_pick_gives_way_once_a_screen_is_here(self):
        self.game("Q1", "Box Star", links=10)
        self.assertEqual(self.qids()[0], "Q1")
        self.game("Q2", "Screen", links=10, shots=("snap",))
        self.assertEqual(self.qids(TODAY + 3600)[0], "Q2")
        self.assertEqual(self.st.setting("spotlight", {})["qid"], "Q2")
        self.assertEqual(self.qids(TODAY + 7200)[0], "Q2")

    def test_the_pick_favours_the_famous(self):
        games = [{"qid": "Q1", "links": 100}] + [{"qid": f"Q{i}", "links": 1} for i in range(2, 12)]
        wins = sum(spotlight.draw(games, f"today:{d}")[0]["qid"] == "Q1" for d in range(300))
        # Weight 101 against ten of weight 2: about 83% of days.
        self.assertGreater(wins, 200)
        self.assertLess(wins, 290)
        # The same seed, the same order, whatever order the games come in.
        self.assertEqual(spotlight.draw(games, "x"), spotlight.draw(list(reversed(games)), "x"))

    def test_from_the_archive_when_nothing_today_is_ready(self):
        self.game("Q1", "Today Unready", lead=False, links=50)
        self.game("Q2", "Old Famous", released="1985-06-01", links=60)
        self.game("Q3", "Old Obscure", released="1988-03-01", links=2, box=False)
        s = self.spot()
        self.assertEqual((s["kind"], [g["qid"] for g in s["games"]]), ("archive", ["Q2"]))
        self.assertEqual(s["games"][0]["year"], 1985)
        # Today's game, once ready, comes back.
        self.game("Q1", "Today Unready", links=50)
        self.assertEqual((self.spot()["kind"], self.qids()), ("today", ["Q1"]))

    def test_the_archive_keeps_to_discovers_filters(self):
        self.game("Q1", "Passed On", released="1985-06-01", links=50)
        self.game("Q2", "Quiet System", released="1985-06-01", system="nes", links=40)
        self.game("Q3", "Japan Only", released="1985-06-01", links=30)
        self.game("Q5", "No Known Dump", released="1985-06-01", links=45)
        self.st.run("INSERT INTO not_interested(qid, at) VALUES('Q1', 0)")
        self.st.set_setting("quiet_systems", ["nes"])
        self.st.run("UPDATE boxart SET japan = 1 WHERE qid = 'Q3'")
        self.st.run("UPDATE catalog SET dumped = 0 WHERE qid = 'Q5'")  # no dump list has it on the Game Boy
        self.assertIsNone(self.spot())
        self.game("Q4", "Shown", released="1985-06-01", links=1)
        self.assertEqual((self.spot()["kind"], self.qids()), ("archive", ["Q4"]))

    def test_discovers_filters_hold_for_games_you_dont_have(self):
        self.game("Q1", "Passed On", links=50)
        self.game("Q2", "Quiet System", system="nes", links=40)
        self.game("Q3", "Japan Only", links=30)
        self.game("Q4", "Shown", links=1)
        self.game("Q5", "No Known Dump", links=45)
        self.st.run("INSERT INTO not_interested(qid, at) VALUES('Q1', 0)")
        self.st.set_setting("quiet_systems", ["nes"])
        self.st.run("UPDATE boxart SET japan = 1 WHERE qid = 'Q3'")
        self.st.run("UPDATE catalog SET dumped = 0 WHERE qid = 'Q5'")
        self.st.run("INSERT INTO catalog_state(system, fetched_at, count, reread) VALUES('gb', 1, 3, 0)")
        self.assertEqual(self.qids(), ["Q4"])
        self.st.set_setting("other_languages", True)
        self.assertEqual(sorted(self.qids()), ["Q3", "Q4"])
        # The shelf keeps to them too.
        shelf = self.svc.home(TODAY)["shelves"]
        today = next(s for s in shelf if s["id"] == "today")
        self.assertEqual(sorted(g["qid"] for g in today["games"]), ["Q3", "Q4"])

    def test_a_game_you_have_shows_its_own_pictures_gameplay_first(self):
        self.game("Q1", "Comet Garden", links=5, box=False)
        history.pin(self.st, COMET, "Q1")
        self.st.run("INSERT INTO not_interested(qid, at) VALUES('Q1', 0)")  # owned games always count
        g = self.spot()["games"][0]
        self.assertEqual((g["key"], g["cover"], g["shots"]), (COMET, True, ["1", "0"]))
        self.assertTrue(g["art"])
        # A screenshot that isn't on disk is left out, and so is a cover.
        (Path(self.tmp.name) / "lib" / "gb" / "images" / "Comet Garden (World)-image.png").unlink()
        self.assertEqual(self.spot()["games"][0]["shots"], ["1"])
        cover = self.st.one("SELECT cover FROM games WHERE key = ?", (COMET,))["cover"]
        (Path(self.tmp.name) / "lib" / cover).unlink()
        self.assertEqual((self.spot()["games"][0]["cover"], self.spot()["games"][0]["shots"]), (False, ["1"]))

    def test_29_february_shows_on_28_february_in_other_years(self):
        self.game("Q1", "Leap Game", released="1992-02-29")
        self.assertEqual((self.spot(local("2027-02-28"))["kind"], self.qids(local("2027-02-28"))), ("today", ["Q1"]))
        self.assertEqual(self.spot(local("2028-02-28"))["kind"], "archive")  # a leap year has its own day
        self.assertEqual((self.spot(local("2028-02-29"))["kind"], self.qids(local("2028-02-29"))), ("today", ["Q1"]))

    def test_credits_name_the_studio_and_an_earlier_game_remade(self):
        st = self.st
        self.game("Q1", "Link Redux", links=9)
        self.game("Q2", "Link Classic", released="1993-06-06", links=40, box=False, lead=False)
        self.game("Q3", "Link Redux", released="1990-01-01", system="nes", box=False, lead=False)
        facts = {"P178": [{"id": "Q10"}, {"id": "Q11"}, {"id": "Q12"}], "P86": [{"id": "Q13"}],
                 "P179": [{"id": "Q16"}, {"id": "Q14"}], "P144": [{"id": "Q3"}, {"id": "Q2"}], "P136": [{"id": "Q15"}]}
        st.run("UPDATE items SET facts = ? WHERE qid = 'Q1'", (json.dumps({"facts": facts}),))
        st.many("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES(?,?,NULL,0)",
                [("Q10", "Studio One"), ("Q11", "Studio Two"), ("Q12", "Studio Three"), ("Q13", "A Composer"),
                 ("Q14", "Link"), ("Q15", "action"), ("Q16", "Link Redux"), ("Q2", "Link Classic"), ("Q3", "Link Redux")])
        st.run("UPDATE catalog SET released = '1998-12-12', year = 1998 WHERE qid = 'Q1'")
        credits = self.spot()["games"][0]["credits"]
        self.assertEqual(len(credits), 4)
        self.assertEqual(credits, [
            {"label": "Studio", "text": "Studio One", "work": False, "year": None},
            {"label": "Music", "text": "A Composer", "work": False, "year": None},
            {"label": "Series", "text": "Link", "work": False, "year": None},  # Q16, named as the game: left out
            # Q3 has the same name: a port, not a remake.
            {"label": "Remake of", "text": "Link Classic", "work": True, "year": 1993}])

    def test_the_wide_band_gets_the_sleeve_the_dates_and_the_whole_opening(self):
        """The Gatefold's side panel and the Booklet's columns: the makers in sleeve order, the first
        release in each region on this system, the crest, and the lead's paragraphs."""
        st = self.st
        self.game("Q1", "Kart Day", links=9)
        gb, nes = "Q186437", "Q172742"
        facts = {"P178": [{"id": "Q10"}], "P57": [{"id": "Q11"}], "P86": [{"id": "Q12"}], "P179": [{"id": "Q13"}],
                 "P577": [{"date": "1992-12-12", "places": ["Q20"], "platform": gb},
                          {"date": "1993-02-10", "places": ["Q21"], "platform": gb},
                          {"date": "1993-01-01", "places": ["Q22"], "platform": nes},  # another system: left out
                          {"date": "1993-02-10", "places": ["Q24"], "platform": gb},  # the same day: one line
                          {"date": "1993-06-24", "places": ["Q23", "Q21"], "platform": gb}]}
        st.run("UPDATE items SET facts = ? WHERE qid = 'Q1'", (json.dumps({"facts": facts}),))
        st.many("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES(?,?,NULL,0)",
                [("Q10", "Studio One"), ("Q11", "A Director"), ("Q12", "A Composer"), ("Q13", "Kart Day"),
                 ("Q20", "Japan"), ("Q21", "North America"), ("Q22", "Brazil"), ("Q23", "Europe"),
                 ("Q24", "United States")])
        st.run("UPDATE articles SET lead = ? WHERE title = 'Kart Day'",
               ("<p>Kart Day is a <b>game</b>.</p><p>It sold &amp; sold.</p><p></p>",))
        st.run("INSERT INTO ranks(system, qid, rank, score, stamp) VALUES('gb', 'Q1', 4, 1.0, 'import')")
        g = self.spot()["games"][0]
        self.assertEqual(g["story"], ["Kart Day is a game.", "It sold & sold."])
        self.assertEqual(g["sleeve"], [{"label": "Studio", "text": "Studio One"},
                                       {"label": "Director", "text": "A Director"},
                                       {"label": "Music", "text": "A Composer"}])  # the series is the game's name
        self.assertEqual(g["releases"], [{"date": "1992-12-12", "place": "Japan"},
                                         {"date": "1993-02-10", "place": "North America, United States"},
                                         {"date": "1993-06-24", "place": "Europe"}])
        self.assertEqual((g["rank"], g["stamp"]), (4, "import"))
        self.assertTrue(g["rank_label"] and g["stamp_label"])

    # -- the shelf -----------------------------------------------------------------------

    def test_the_shelf_shows_every_game_of_the_day_yours_marked(self):
        self.game("Q1", "Comet Garden", links=5, box=False, lead=False)
        history.pin(self.st, COMET, "Q1")
        self.game("Q2", "Unready Famous", links=90, lead=False, box=False)
        self.game("Q3", "Ready", links=20)
        self.st.run("INSERT INTO catalog_state(system, fetched_at, count, reread) VALUES('gb', 1, 3, 0)")
        home = self.svc.home(TODAY)
        self.assertEqual(home["spotlight"]["games"][0]["qid"], "Q3")
        today = next(s for s in home["shelves"] if s["id"] == "today")
        self.assertEqual(today["title"], "Also released on December 12")
        self.assertEqual(today["sub"], "1 on your shelf")
        # Yours first, then the rest best known first.
        self.assertEqual([(g["qid"], g.get("key")) for g in today["games"]],
                         [("Q1", COMET), ("Q2", None), ("Q3", None)])
        self.assertTrue(today["games"][2]["box"])  # Discover's covers for the games you don't have
        self.assertEqual(today["games"][0]["name"], "Comet Garden")
        # Without a spotlight for today, the shelf isn't "also".
        self.st.run("DELETE FROM articles")
        home = self.svc.home(TODAY)
        self.assertIsNone(home["spotlight"])
        self.assertEqual(next(s for s in home["shelves"] if s["id"] == "today")["title"], "Released on December 12")

    def test_the_shelf_caps_only_the_games_you_dont_have(self):
        self.game("Q1", "Comet Garden", links=0, box=False, lead=False)
        history.pin(self.st, COMET, "Q1")
        for i in range(2, DAY_SHELF + 12):
            self.game(f"Q{i}", f"Famous {i}", links=100 + i, box=False, lead=False)
        self.st.run("INSERT INTO catalog_state(system, fetched_at, count, reread) VALUES('gb', 1, 3, 0)")
        today = next(s for s in self.svc.home(TODAY)["shelves"] if s["id"] == "today")
        self.assertEqual(today["games"][0]["key"], COMET)
        self.assertEqual(sum(1 for g in today["games"] if not g.get("key")), DAY_SHELF)
        self.assertEqual(today["games"][1]["qid"], f"Q{DAY_SHELF + 11}")  # the best known of the rest
        self.assertEqual(today["sub"], "1 on your shelf")

    def test_a_gamelists_first_of_january_is_a_year_not_a_day(self):
        # A gamelist writes 19920101, 19921231 or 19920201 for a game it knows only the year or month
        # of: on New Year's Day of 2027 the shelf would have held 6,229 games.
        for released, day in (("1992-01-01", "2027-01-01"), ("1992-12-31", "2026-12-31"), ("1992-02-01", "2027-02-01")):
            self.st.run("UPDATE games SET released = ? WHERE key = ?", (released, COMET))
            shelf = self.svc._day_shelf(datetime.date.fromisoformat(day), [])
            self.assertEqual(shelf["games"], [], day)
        # The catalogue's date is a day.
        self.game("Q1", "Comet Garden", released="1992-01-01")
        history.pin(self.st, COMET, "Q1")
        new_year = datetime.date(2027, 1, 1)
        shelf = self.svc._day_shelf(new_year, spotlight.day_games(self.st, new_year))
        self.assertEqual([g["key"] for g in shelf["games"]], [COMET])

    def test_the_shelf_caps_the_games_only_the_library_dates(self):
        self.st.many("""INSERT INTO games(key, library, folder, system, path, name, sort_name, year, released, added_at, seen_at)
                        VALUES(?, 'lib', 'gb', 'gb', ?, ?, ?, 1992, '1992-12-12', 0, 0)""",
                     [(f"lib/gb/{n}.gb", f"{n}.gb", f"Moth {n}", f"moth {n}") for n in range(DAY_SHELF + 5)])
        self.assertEqual(len(self.svc._day_shelf(datetime.date(2026, 12, 12), [])["games"]), DAY_SHELF)

    def test_the_librarys_own_dates_count_once_the_catalogues_are_read(self):
        # The gamelist says 1999-12-12 where Wikidata knows only 1999: still on the day's shelf, once.
        self.st.run("UPDATE games SET released = '1999-12-12' WHERE key = ?", (COMET,))
        self.game("Q1", "Comet Garden", released="1999", box=False, lead=False)
        history.pin(self.st, COMET, "Q1")
        self.game("Q2", "Stranger", box=False, lead=False)
        self.st.run("INSERT INTO catalog_state(system, fetched_at, count, reread) VALUES('gb', 1, 3, 0)")
        today = next(s for s in self.svc.home(TODAY)["shelves"] if s["id"] == "today")
        self.assertEqual([(g["qid"], g.get("key")) for g in today["games"]], [("Q1", COMET), ("Q2", None)])
        # The catalogue's date too: one card, not two.
        self.st.run("UPDATE catalog SET released = '1999-12-12' WHERE qid = 'Q1'")
        today = next(s for s in self.svc.home(TODAY)["shelves"] if s["id"] == "today")
        self.assertEqual([(g["qid"], g.get("key")) for g in today["games"]], [("Q1", COMET), ("Q2", None)])

    def test_before_any_catalogue_the_shelf_is_the_librarys_own_dates(self):
        self.st.run("UPDATE games SET released = '1999-12-12' WHERE key = ?", (COMET,))
        today = next(s for s in self.svc.home(TODAY)["shelves"] if s["id"] == "today")
        self.assertEqual([g["key"] for g in today["games"]], [COMET])

    def test_reading_the_spotlight_moves_no_rank(self):
        self.game("Q1", "Comet Garden", links=5)
        history.pin(self.st, COMET, "Q1")
        self.game("Q2", "Stranger", links=50)
        for i in range(3, 30):
            self.game(f"Q{i}", f"Filler {i}", released="1980-01-01", links=i, lead=False, item=False)
        self.svc.rerank()
        ranks = "SELECT system, qid, rank, score, stamp, rank_reason, stamp_reason FROM ranks ORDER BY system, qid"
        before = self.st.all(ranks)
        self.st.run("DELETE FROM items WHERE qid = 'Q2'")
        self.st.run("DELETE FROM articles WHERE title = 'Stranger'")
        self.svc.rerank()
        self.assertEqual(self.st.all(ranks), before)
        self.assertTrue(self.spot())
        self.svc.rerank()
        self.assertEqual(self.st.all(ranks), before)


class WarmUpTest(unittest.TestCase):
    """When setup finishes, the best known of today's games is read at once, pictures and all."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0)
        self.svc = Service(self.cfg)
        st = self.st = self.svc.store
        library.save(st, "lib", root / "lib")
        st.set_setting("setup_done", False)
        st.set_setting("contact", "ops@example.org")
        p = mock.patch.object(history, "_day", return_value="2026-06-10")
        p.start()
        self.addCleanup(p.stop)
        today = "1992-06-10"
        elsewhen = "1990-03-15"
        self.games = [("Q900", "Day Star", today, 90), ("Q901", "Day Game", today, 10),
                      ("Q100", "Comet Garden", elsewhen, 50)]
        self.wiki = DayNow(self.games)
        self.svc.client = lambda: self.wiki
        self.names = []
        self.svc.boxart_fetch = lambda url: self.names.append(url) or {"tree": [
            {"path": f"{label} (USA).png", "type": "blob"} for _, label, _, _ in self.games]}
        self.github = FakeGitHub([(GB, f"Named_{k}/{label} (USA).png", PNG)
                                  for k in ("Boxarts", "Titles", "Snaps") for _, label, _, _ in self.games])
        self.svc.boxart_bytes = self.github
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        self.interactive = []  # each read a person waits on, which Stop for now doesn't end
        self.wiki.interactive = lambda patience=None: self.interactive.append(1) or self.wiki

    def tearDown(self):
        self.assertEqual(self.st.all("SELECT message FROM events WHERE message LIKE 'The spotlight could not%'"), [])

    def catalogue(self):
        self.st.many("INSERT INTO catalog(system, qid, label, aliases, year, released, links, enwiki) "
                     "VALUES('gb', ?, ?, ?, ?, ?, ?, ?)",
                     [(q, l, json.dumps([l]), int(r[:4]), r, k, l) for q, l, r, k in self.games])
        self.st.run("INSERT INTO catalog_state(system, fetched_at, count, reread) VALUES('gb', ?, 3, 0)",
                    (time.time(),))

    def pictures(self):
        return [urllib.parse.unquote(u).rsplit("/", 2)[-2:] for u in self.github.urls]

    def test_finishing_setup_reads_the_best_known_game_of_today(self):
        self.catalogue()
        self.svc.update_settings({"setup_done": True})
        job = wait_for(self.svc, "spotlight")
        self.assertEqual((job["lane"], job["state"]), ("wiki", "done"))
        self.assertEqual(self.wiki.asked, [("credits", ["Q900"]), ("article", "Day Star")])
        self.assertTrue(self.interactive)  # setup is waiting on it
        # The cover and one screen, as a gem's: the snap, so no title screen.
        self.assertEqual(self.pictures(), [["Named_Boxarts", "Day Star (USA).png"],
                                           ["Named_Snaps", "Day Star (USA).png"]])
        spot = self.svc.spotlight()
        self.assertEqual((spot["kind"], [g["qid"] for g in spot["games"]]), ("today", ["Q900"]))
        self.assertEqual(spot["games"][0]["shots"], ["snap"])
        # Once: setup finishing again, or a sync, reads nothing more for it.
        self.svc.update_settings({"setup_done": True})
        self.svc.update_settings({"setup_done": False})
        self.svc.update_settings({"setup_done": True})
        self.assertEqual(len(self.svc.jobs.list()), 1)
        self.assertEqual(len(self.wiki.asked), 2)

    def test_a_ready_game_needs_no_warm_up(self):
        self.catalogue()
        self.st.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES('Q901', 'Day Game', "
                    "'Day Game', '{}', 1)")
        self.st.run("INSERT INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) "
                    "VALUES('Day Game', 1, '<p>A day.</p>', '[]', 3, 1, 1)")
        self.st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('gb', 'Q901', ?, 'Day Game (USA).png')", (GB,))
        path = boxart.cover_path(self.st, self.cfg.data / "boxart", "gb", "Q901")
        path.parent.mkdir(parents=True)
        path.write_bytes(PNG)
        self.svc.update_settings({"setup_done": True})
        self.assertEqual(self.svc.jobs.list(), [])
        self.assertFalse(self.st.setting("spotlight_warm"))
        self.assertEqual((self.wiki.asked, self.github.urls), ([], []))

    def test_before_the_catalogues_the_sync_warms_it_first(self):
        # Setup ends with nothing to choose from: the sync reads the catalogue, then the spotlight's
        # game with its pictures, then the rest of the day's games without asking for it again.
        self.svc.update_settings({"setup_done": True})
        self.assertEqual(self.svc.jobs.list(), [])  # nothing to choose from: no job holds the lane
        self.assertTrue(self.st.setting("spotlight_warm"))
        self.svc.sync_history(["gb"])
        self.assertEqual(wait_for(self.svc, "history", timeout=10)["state"], "done")
        self.assertEqual(self.wiki.asked[:3], [("catalogue",), ("credits", ["Q900"]), ("article", "Day Star")])
        self.assertEqual(self.interactive, [])  # the sync's own client: Stop for now ends it
        self.assertEqual(self.wiki.asked[3:5], [("credits", ["Q901"]), ("article", "Day Game")])
        self.assertEqual(sum(1 for a in self.wiki.asked if a == ("article", "Day Star")), 1)
        self.assertEqual(self.pictures()[0], ["Named_Boxarts", "Day Star (USA).png"])
        self.assertFalse(self.st.setting("spotlight_warm"))
        # The sync hands the day's other pictures to a pictures job of its own (_today_pictures):
        # once that ends the other game is ready too, and the draw picks between them.
        self.assertEqual(wait_for(self.svc, "pictures", timeout=10)["state"], "done")
        self.assertEqual(sorted(g["qid"] for g in self.svc.spotlight()["games"]), ["Q900", "Q901"])

    def test_a_game_read_already_goes_straight_to_its_pictures(self):
        self.catalogue()
        self.st.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES('Q900', 'Day Star', "
                    "'Day Star', '{}', 1)")
        self.st.run("INSERT INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) "
                    "VALUES('Day Star', 1, '<p>A star.</p>', '[]', 3, 1, 1)")
        self.svc.update_settings({"setup_done": True})
        self.assertEqual(wait_for(self.svc, "spotlight")["state"], "done")
        self.assertEqual(self.wiki.asked, [])
        self.assertEqual(self.pictures()[0], ["Named_Boxarts", "Day Star (USA).png"])
        self.assertEqual(self.svc.spotlight()["games"][0]["qid"], "Q900")

    def test_a_game_ready_by_the_time_it_runs_reads_nothing(self):
        # Asked for, but by the time the sync's turn comes, a game is ready: nothing more is read.
        self.catalogue()
        self.st.set_setting("spotlight_warm", True)
        self.st.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES('Q901', 'Day Game', "
                    "'Day Game', '{}', 1)")
        self.st.run("INSERT INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) "
                    "VALUES('Day Game', 1, '<p>A day.</p>', '[]', 3, 1, 1)")
        self.st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('gb', 'Q901', ?, 'Day Game (USA).png')", (GB,))
        path = boxart.cover_path(self.st, self.cfg.data / "boxart", "gb", "Q901")
        path.parent.mkdir(parents=True)
        path.write_bytes(PNG)
        self.assertEqual(self.svc._warm(self.wiki), {"ready": True})
        self.assertEqual((self.wiki.asked, self.github.urls), ([], []))
        self.assertFalse(self.st.setting("spotlight_warm"))

    def test_stopped_for_now_it_waits_for_resume(self):
        self.catalogue()
        self.svc.stop_background()
        self.svc.update_settings({"setup_done": True})
        self.assertEqual(self.svc.jobs.list(), [])
        self.assertTrue(self.st.setting("spotlight_warm"))
        self.assertEqual((self.wiki.asked, self.github.urls), ([], []))
        self.svc.resume_background()
        self.assertEqual(wait_for(self.svc, "spotlight")["state"], "done")
        self.assertEqual(self.wiki.asked, [("credits", ["Q900"]), ("article", "Day Star")])

    def test_stop_for_now_ends_it_and_resume_starts_it_again(self):
        self.catalogue()
        self.st.set_setting("spotlight_warm", True)
        stop = threading.Event()
        stop.set()
        self.assertEqual(self.svc._warm(self.wiki, stop), {"stopped": True})
        self.assertEqual(self.wiki.asked, [])
        self.assertTrue(self.st.setting("spotlight_warm"))  # still to do
        # A running one is Stop's to cancel, and held for Resume.
        self.wiki.go.clear()
        self.svc.update_settings({"setup_done": True})
        deadline = time.monotonic() + 5
        while not any(j["name"] == "spotlight" and j["state"] == "running" for j in self.svc.jobs.list()) \
                and time.monotonic() < deadline:
            time.sleep(0.01)
        self.svc.stop_background()
        self.wiki.go.set()
        self.assertEqual(wait_for(self.svc, "spotlight")["state"], "stopped")
        self.assertTrue(self.st.setting("spotlight_warm"))
        self.svc.resume_background()
        wait_for(self.svc, "spotlight")
        self.assertFalse(self.st.setting("spotlight_warm"))
        self.assertEqual(self.svc.spotlight()["games"][0]["qid"], "Q900")

    def test_trouble_before_the_days_games_never_stops_the_sync(self):
        # The sync's read-ahead fails: logged, the sync reads on, and it is not tried again and again.
        self.st.set_setting("setup_done", True)
        self.st.set_setting("spotlight_warm", True)
        with mock.patch.object(spotlight, "day_games", side_effect=RuntimeError("boom")) as days:
            self.svc.sync_history(["gb"])
            self.assertEqual(wait_for(self.svc, "history", timeout=10)["state"], "done")
            self.assertEqual(days.call_count, 1)
            self.assertIn(("article", "Day Star"), self.wiki.asked)  # the day's games were read all the same
            self.assertFalse(self.st.setting("spotlight_warm"))
            self.assertTrue(self.st.one("SELECT 1 AS x FROM events WHERE message LIKE "
                                        "'Could not read ahead before the games on this day: RuntimeError: boom'"))
            self.svc.sync_history(["gb"])
            wait_for(self.svc, "history", timeout=10)
            self.assertEqual(days.call_count, 1)
        # So does trouble in the round itself.
        self.st.set_setting("spotlight_warm", True)
        self.svc._warm_round = mock.Mock(side_effect=RuntimeError("bang"))
        self.svc.sync_history(["gb"])
        self.assertEqual(wait_for(self.svc, "history", timeout=10)["state"], "done")
        self.assertFalse(self.st.setting("spotlight_warm"))
        self.assertTrue(self.st.one("SELECT 1 AS x FROM events WHERE message LIKE '%RuntimeError: bang'"))

    def test_a_contact_saved_on_settings_ends_setup_and_warms_it(self):
        self.catalogue()
        self.st.set_setting("contact", "")
        self.svc.update_settings({"contact": "ops@example.org"})
        self.assertEqual(wait_for(self.svc, "spotlight")["state"], "done")
        self.assertEqual(self.wiki.asked[:2], [("credits", ["Q900"]), ("article", "Day Star")])

    def test_the_warm_up_moves_no_rank(self):
        self.catalogue()
        self.svc.rerank()
        ranks = "SELECT system, qid, rank, score, stamp, rank_reason, stamp_reason FROM ranks ORDER BY system, qid"
        before = self.st.all(ranks)
        self.svc.update_settings({"setup_done": True})
        wait_for(self.svc, "spotlight")
        self.assertTrue(self.st.one("SELECT 1 AS x FROM articles WHERE title = 'Day Star'"))
        self.svc.rerank()
        self.assertEqual(self.st.all(ranks), before)


if __name__ == "__main__":
    unittest.main()
