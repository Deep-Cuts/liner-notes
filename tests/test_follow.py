import datetime
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import art, bands, config, follow, history, library, machines, names, ranking, sounds, welcome, years
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store
from test_app import wait_for
from test_history import DayWiki, days_from_today
from test_library import make_library


class FollowedSystemsTest(unittest.TestCase):
    """One answer to "which systems are yours": the shelf's, and those picked to explore."""

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)

    def game(self, system, n=1, hidden=0):
        for i in range(n):
            key = f"lib/{system}/{i}"
            self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, "
                           "seen_at, hidden) VALUES(?, 'lib', ?, ?, ?, ?, ?, 1, 1, ?)",
                           (key, system, system, key, key, key, hidden))

    def test_with_no_picks_it_is_the_shelf_oldest_first(self):
        self.game("gba")
        self.game("nes")
        self.game("snes", hidden=1)  # a hidden game is not on the shelf
        self.assertEqual(follow.followed(self.store), ["nes", "gba"])
        self.assertEqual(follow.followed(self.store), follow.shelf(self.store))
        # Every place that used to ask the games table on its own now asks this.
        self.assertEqual(machines.shelf_systems(self.store), ["nes", "gba"])
        self.assertEqual(sorted(years._shelf_systems(self.store)), ["gba", "nes"])

    def test_picked_systems_join_the_shelf(self):
        self.game("gb")
        follow.set_picked(self.store, ["snes", "megadrive", "gb"])
        self.assertEqual(follow.picked(self.store), ["snes", "megadrive", "gb"])
        self.assertEqual(follow.followed(self.store), ["megadrive", "gb", "snes"])  # oldest first
        self.assertEqual(history.followed_systems(self.store), ["gb", "snes", "megadrive"])  # the library first
        self.assertEqual(history.library_systems(self.store), ["gb"])  # what a library read matches

    def test_with_no_library_the_picks_are_everything(self):
        self.assertFalse(follow.has_library(self.store))
        self.assertEqual(follow.followed(self.store), [])
        follow.set_picked(self.store, ["pcengine"])
        self.assertEqual(follow.followed(self.store), ["pcengine"])
        self.assertEqual(machines.shelf_systems(self.store), ["pcengine"])

    def test_only_systems_wikidata_lists_games_for_can_be_followed(self):
        for bad in (None, "snes", ["snes", "nosuch"], [1], ["pdp1x"]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                follow.set_picked(self.store, bad)
        self.store.set_setting(follow.SETTING, ["snes", "nosuch", 3, "snes"])  # a hand-edited setting
        self.assertEqual(follow.picked(self.store), ["snes"])

    def test_follow_and_unfollow_one(self):
        follow.follow(self.store, "snes")
        follow.follow(self.store, "nes")
        follow.follow(self.store, "snes")  # again: still once
        self.assertEqual(follow.picked(self.store), ["nes", "snes"])
        follow.follow(self.store, "nes", on=False)
        self.assertEqual(follow.picked(self.store), ["snes"])

    def test_exploring_is_the_choice_and_until_then_no_games(self):
        self.assertTrue(follow.exploring(self.store))
        self.game("gb")
        self.assertFalse(follow.exploring(self.store))
        self.store.set_setting("explore", True)
        self.assertTrue(follow.exploring(self.store))

    def test_the_bands_tell_the_library_or_else_the_read_games_of_the_followed(self):
        st = self.store
        follow.set_picked(st, ["snes"])
        st.run("INSERT INTO catalog(system, qid, label, links) VALUES('snes', 'Q1', 'Read', 9), "
               "('snes', 'Q2', 'Unread', 8), ('nes', 'Q3', 'Not followed', 7)")
        st.run("INSERT INTO items(qid, label, fetched_at) VALUES('Q1', 'Read', 0), ('Q3', 'Not followed', 0)")
        sql, args = follow.games_sql(st)
        self.assertEqual(st.all(sql, args), [{"system": "snes", "qid": "Q1", "year": None}])
        self.game("gb")
        st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES('lib/gb/0', 'Q9', 'title', 0)")
        sql, args = follow.games_sql(st)
        self.assertEqual(st.all(sql, args), [{"system": "gb", "qid": "Q9", "year": None}])


    def test_the_bands_tell_no_game_no_dump_backs(self):
        st = self.store
        follow.set_picked(st, ["snes"])
        st.run("INSERT INTO catalog(system, qid, label, links, dumped) VALUES('snes', 'Q1', 'Dumped', 9, 1), "
               "('snes', 'Q2', 'Never on it', 8, 0), ('snes', 'Q3', 'Not decided', 7, NULL), "
               "('snes', 'Q4', 'On a compilation', 6, 2)")
        st.run("INSERT INTO items(qid, label, fetched_at) VALUES('Q1', 'a', 0), ('Q2', 'b', 0), ('Q3', 'c', 0), ('Q4', 'd', 0)")
        sql, args = follow.games_sql(st)
        self.assertEqual(sorted(r["qid"] for r in st.all(sql, args)), ["Q1", "Q3", "Q4"])


class ExploreReadingTest(unittest.TestCase):
    """The systems picked to explore are read from their catalogues, best known first."""

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)

    def catalogue(self, system, count, kind=""):
        for i in range(1, count + 1):
            self.store.run("INSERT INTO catalog(system, qid, label, enwiki, links, kind) VALUES(?,?,?,?,?,?)",
                           (system, f"Q{system}{i}", f"{system} {i}", f"{system} {i}", 100 - i, kind))

    def test_headliners_of_every_system_first_and_the_systems_keep_pace(self):
        self.catalogue("snes", 20)
        self.catalogue("megadrive", 10)
        follow.set_picked(self.store, ["snes", "megadrive"])
        order = history.explore_order(self.store)
        self.assertEqual(len(order), 30)
        # The best-known 15% of each (3 of 20, 2 of 10) come before anything else.
        self.assertEqual({r["qid"] for r in order[:5]}, {"Qsnes1", "Qsnes2", "Qsnes3", "Qmegadrive1", "Qmegadrive2"})
        self.assertEqual(order[0]["qid"], "Qsnes1")
        # Then by share of each list: the Mega Drive's 6th of 10 waits behind the SNES's 11th of 20.
        rest = [r["qid"] for r in order[5:]]
        self.assertLess(rest.index("Qsnes11"), rest.index("Qmegadrive7"))

    def test_owned_games_and_what_is_not_a_release_are_left_out(self):
        self.catalogue("snes", 3)
        self.catalogue("snes", 0)
        self.store.run("INSERT INTO catalog(system, qid, label, links, kind) VALUES('snes', 'Qhack', 'Hack', 99, 'hack')")
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                       "VALUES('lib/snes/a', 'lib', 'snes', 'snes', 'a', 'a', 'a', 1, 1)")
        self.store.run("INSERT INTO matches(key, qid, method, matched_at) VALUES('lib/snes/a', 'Qsnes2', 'title', 0)")
        follow.set_picked(self.store, ["snes"])
        self.assertEqual([r["qid"] for r in history.explore_order(self.store)], ["Qsnes1", "Qsnes3"])

    def test_games_no_dump_backs_are_not_read(self):
        self.catalogue("snes", 4)
        self.store.run("UPDATE catalog SET dumped = CASE qid WHEN 'Qsnes2' THEN 0 WHEN 'Qsnes3' THEN 1 END")
        follow.set_picked(self.store, ["snes"])
        order = history.explore_order(self.store)
        self.assertEqual([r["qid"] for r in order], ["Qsnes1", "Qsnes3", "Qsnes4"])  # NULL: not decided, read
        self.assertEqual(history.explore_todo(self.store)[0], ["Qsnes1", "Qsnes3", "Qsnes4"])

    def test_a_game_on_two_followed_systems_is_read_once(self):
        self.catalogue("gb", 2)
        self.store.run("INSERT INTO catalog(system, qid, label, enwiki, links) VALUES('gbc', 'Qgb1', 'gb 1', 'gb 1', 99)")
        follow.set_picked(self.store, ["gb", "gbc"])
        self.assertEqual([r["qid"] for r in history.explore_order(self.store)], ["Qgb1", "Qgb2"])

    def test_nothing_picked_reads_nothing(self):
        self.catalogue("snes", 3)
        self.assertEqual(history.explore_order(self.store), [])
        self.assertEqual(history.explore_todo(self.store), ([], []))

    def test_a_sync_with_no_library_reads_the_catalogue_then_the_games_best_known_first(self):
        elsewhen = f"1992-{days_from_today(10):%m-%d}"
        wiki = DayWiki([("Q1", "Famous", elsewhen, 90), ("Q2", "Known", elsewhen, 50), ("Q3", "Faint", elsewhen, 5)])
        follow.set_picked(self.store, ["nes"])
        report = history.sync(self.store, wiki)
        self.assertEqual(wiki.asked, [
            ("catalogue",),
            ("credits", ["Q1", "Q2", "Q3"]),  # 50 to a request, best known first
            ("article", "Famous"), ("article", "Known"), ("article", "Faint")])
        self.assertEqual(report["explored"]["facts"], 3)
        # What was read is never asked for again.
        wiki.asked.clear()
        history.sync(self.store, wiki)
        self.assertEqual(wiki.asked, [])
        self.assertEqual(history.explore_todo(self.store), ([], []))

    def test_the_library_is_read_before_the_systems_picked_to_explore(self):
        elsewhen = f"1992-{days_from_today(10):%m-%d}"
        wiki = DayWiki([("Q1", "Owned", elsewhen, 10), ("Q2", "Explored", elsewhen, 90)])
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                       "VALUES('lib/nes/0', 'lib', 'nes', 'nes', '0', 'Owned', 'owned', 1, 1)")
        history.pin(self.store, "lib/nes/0", "Q1")
        follow.set_picked(self.store, ["nes"])
        history.sync(self.store, wiki)
        self.assertEqual(wiki.asked, [("catalogue",), ("credits", ["Q1"]), ("article", "Owned"),
                                      ("credits", ["Q2"]), ("article", "Explored")])


class NoLibraryTest(unittest.TestCase):
    """A server with no library mount: it starts, sets up for exploring and shows what it follows."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # As the Docker image without a library mount: LINER_NOTES_LIBRARY points at nothing.
        self.cfg = config.load({"LINER_NOTES_DATA": str(self.root / "data"),
                                "LINER_NOTES_LIBRARY": str(self.root / "library")})
        self.svc = Service(self.cfg)

    def test_the_config_loads_and_a_library_read_finds_nothing(self):
        self.assertEqual([l.name for l in self.cfg.libraries], ["library"])
        self.assertFalse(self.cfg.libraries[0].path.exists())
        self.svc.scan_library()
        self.assertEqual(wait_for(self.svc, "scan")["state"], "done")
        self.svc.scan_library()
        wait_for(self.svc, "scan")
        said = [r["message"] for r in self.svc.store.all("SELECT message FROM events WHERE message LIKE '%not a folder%'")]
        self.assertEqual(len(said), 1)  # said once, not at every scheduled read

    def test_the_pages_answer_with_nothing_on_the_shelf(self):
        svc = self.svc
        home = svc.home()
        self.assertEqual(home["counts"]["games"], 0)
        self.assertFalse(home["setup_done"])
        w = svc.welcome()
        self.assertTrue(w["explore"])
        self.assertEqual(w["counts"]["games"], 0)
        ids = {s["id"] for s in w["follow"]["systems"]}
        self.assertIn("snes", ids)
        self.assertNotIn("pdp1x", ids)
        self.assertTrue(all(s["era"] in {e["id"] for e in w["follow"]["eras"]} for s in w["follow"]["systems"]))
        groups = {g["id"]: g["systems"] for g in w["follow"]["groups"]}
        self.assertIn("snes", groups["16bit"])
        self.assertIn("gba", groups["nintendo"])
        self.assertTrue(all(follow.readable(s) for g in groups.values() for s in g))
        b = svc.badges()
        self.assertEqual((b["library"], b["send"], b["request"], b["exploring"]), (False, False, False, True))
        for page in (svc.timeline, svc.systems_list, svc.machines_view, svc.gems, svc.bands, svc.reading):
            page()  # each answers

    def test_setup_for_exploring_follows_systems_and_estimates_their_reading(self):
        svc = self.svc
        s = svc.update_settings({"explore": True, "followed_systems": ["snes", "megadrive"]})
        self.assertEqual((s["explore"], s["followed_systems"]), (True, ["snes", "megadrive"]))
        e = svc.welcome()["estimate"]
        self.assertEqual(e["explore"]["systems"], ["snes", "megadrive"])
        guess = 2 + sum(-(-welcome.CATALOGUE_GAMES[x] * welcome.REQUESTS_PER_CATALOGUE_GAME // 1)
                        for x in ("snes", "megadrive"))
        self.assertEqual(e["explore"]["requests"], guess)
        self.assertEqual(e["requests"], guess)  # no library: the explore reading is all of it
        self.assertNotEqual(e["explore"]["says"], "no time")
        tiles = {t["id"]: t for t in svc.systems_list()}
        self.assertEqual(set(tiles), {"snes", "megadrive"})
        self.assertEqual((tiles["snes"]["games"], tiles["snes"]["picked"]), (0, True))
        self.assertEqual({l["id"] for l in svc.timeline()["launches"]}, {"snes", "megadrive"})
        b = svc.badges()
        self.assertEqual([f["id"] for f in b["followed"]], ["megadrive", "snes"])

    def test_the_timeline_counts_only_games_a_dump_backs(self):
        svc, st = self.svc, self.svc.store
        svc.update_settings({"followed_systems": ["snes"]})
        st.run("INSERT INTO catalog(system, qid, label, aliases, year, links, dumped) VALUES"
               "('snes', 'Q1', 'Dumped', '[]', 1992, 9, 1), ('snes', 'Q2', 'Pitfall', '[]', 1982, 8, 0), "
               "('snes', 'Q3', 'Undecided', '[]', 1992, 7, NULL)")
        self.assertEqual([(y["year"], y["games"]) for y in svc.timeline()["years"]], [(1992, 2)])
        self.assertEqual([g["qid"] for g in svc.year(1982)["games"]], [])
        self.assertEqual([g["qid"] for g in svc.year(1992)["games"]], ["Q1", "Q3"])

    def test_a_year_lists_every_game_it_counts(self):
        svc = self.svc
        svc.update_settings({"followed_systems": ["snes"]})
        svc.store.many("INSERT INTO catalog(system, qid, label, aliases, year, links, dumped) VALUES('snes', ?, ?, '[]', 1992, ?, 1)",
                       [(f"Q{i}", f"Moth {i}", i) for i in range(1, 251)])
        year = svc.year(1992)
        self.assertEqual((year["total"], len(year["games"])), (250, 250))
        best = svc.year(1992, best=9)
        self.assertEqual((best["total"], [g["qid"] for g in best["games"]][:2], len(best["games"])), (250, ["Q250", "Q249"], 9))

    def test_a_system_page_lists_the_games_only_the_dump_lists_know(self):
        svc, st = self.svc, self.svc.store
        svc.update_settings({"followed_systems": ["nes"]})

        def title(name, kind="", qid=None, langs="en", gone=None, year=None):
            st.run("INSERT INTO titles(system, grp, name, sort_name, year, kind, qid, seen_at, gone_at) "
                         "VALUES('nes', ?, ?, ?, ?, ?, ?, 0, ?)",
                         (name.lower(), name, library.sort_key(names.display(name)), year, kind, qid, gone))
            tid = st.one("SELECT id FROM titles WHERE grp = ?", (name.lower(),))["id"]
            for i, lang in enumerate(langs.split("|")):
                st.run("INSERT INTO dumps(system, sha1, name, langs, source, title) VALUES('nes', ?, ?, ?, 'no-intro', ?)",
                       (f"{name}{i}", f"{name} (X)", lang, tid))

        title("Joined Game", qid="Q1")
        title("Tin Knight", year=1988)
        title("Moth Lantern", langs="ja")
        title("Bell Tower", langs="ja|en,fr")  # one dump in Japanese, one in English and French
        title("Prototype Cart", kind="proto")
        title("Pirate Cart", kind="pirate")
        title("Gone Away", gone=1.0)
        title("Euro Demo 16", kind="demo")  # a magazine's disc: dumps.named
        title("Doko Demo Issho")
        title("Hollow Family, The")
        d = svc.dump_only("nes")
        self.assertEqual([g["name"] for g in d["games"]],
                         ["Bell Tower", "Doko Demo Issho", "The Hollow Family", "Tin Knight", "Moth Lantern"])
        self.assertEqual((d["total"], d["foreign"], d["system"]["id"]), (5, 1, "nes"))
        tin = d["games"][3]
        self.assertEqual((tin["qid"], tin["year"], tin["system"], tin["language"]), (None, 1988, "nes", ""))
        self.assertEqual(d["games"][-1]["language"], "Japanese only")
        self.assertEqual([g["name"] for g in svc.dump_only("nes", "tower")["games"]], ["Bell Tower"])
        self.assertEqual([g["name"] for g in svc.dump_only("nes", offset=3, limit=1)["games"]], ["Tin Knight"])
        st.set_setting("languages", ["ja"])
        self.assertEqual(svc.dump_only("nes")["games"][0]["name"], "Bell Tower")
        self.assertEqual(svc.dump_only("nes")["foreign"], 3)  # Doko Demo Issho, The Hollow Family, Tin Knight: English only
        self.assertEqual(svc.dump_only("snes")["total"], 0)
        with self.assertRaises(KeyError):
            svc.dump_only("nosuch")

    def test_a_refused_body_changes_nothing(self):
        svc = self.svc
        for bad in ({"followed_systems": None}, {"followed_systems": ["nosuch"]}, {"explore": "yes"}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                svc.update_settings({**bad, "interval": 5})
        s = svc.settings()
        self.assertEqual((s["followed_systems"], s["interval"]), ([], 1.0))

    def test_the_bands_tell_the_best_known_games_of_the_followed_systems(self):
        svc, st = self.svc, self.svc.store
        svc.update_settings({"followed_systems": ["snes"]})
        for i in range(1, 5):
            st.run("INSERT INTO catalog(system, qid, label, aliases, year, links, enwiki) VALUES('snes', ?, ?, '[]', ?, ?, ?)",
                   (f"Q{i}", f"Racer {i}", 1990 + i, 50 - i, f"Racer {i}"))
            facts = '{"facts": {"P86": [{"id": "Q99"}]}}'
            st.run("INSERT INTO items(qid, label, description, enwiki, facts, fetched_at) VALUES(?,?,'',?,?,0)",
                   (f"Q{i}", f"Racer {i}", f"Racer {i}", facts))
            st.run("INSERT INTO article_tags(title, tag) VALUES(?, 'technique:mode7')", (f"Racer {i}",))
        st.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES('Q99', 'A Composer', NULL, 0)")
        bands = {b["id"]: b["items"] for b in svc.bands()["bands"]}
        self.assertEqual(bands["techniques"][0]["count"], 4)
        self.assertEqual([g["qid"] for g in bands["techniques"][0]["games"]], ["Q1", "Q2", "Q3", "Q4"])
        self.assertEqual(bands["people"][0]["name"], "A Composer")
        self.assertFalse(any(g.get("key") for g in bands["techniques"][0]["games"]))  # none of them yours
        self.assertEqual(sounds.writers(st, "snes"), [{"qid": "Q99", "games": 4}])  # the system page's composers

    def test_following_from_a_system_page(self):
        v = self.svc.follow_system("nes")
        self.assertEqual(v["picked"], ["nes"])
        self.assertEqual(self.svc.follow_system("nes", False)["picked"], [])
        with self.assertRaises(ValueError):
            self.svc.follow_system("nosuch")


class ExploreStoriesTest(unittest.TestCase):
    """With no library, the machine stories, Inside the cartridge, the ranks and the background
    pictures work from the games read for the systems you follow; a library's stay as they were."""

    DAY = datetime.date(2026, 12, 14)

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)

    def read(self, system, n, lead="", start=1):
        """`n` catalogue games on `system`, read (credits and article), best known first."""
        for i in range(start, start + n):
            qid, title = f"Q{system}{i}", f"{system} game {i}"
            self.store.run("INSERT OR IGNORE INTO catalog(system, qid, label, enwiki, year, links) VALUES(?,?,?,?,?,?)",
                           (system, qid, title, title, 1990, 200 - i))
            self.store.run("INSERT OR IGNORE INTO items(qid, label, enwiki, fetched_at) VALUES(?,?,?,0)", (qid, title, title))
            self.store.run("INSERT OR IGNORE INTO articles(title, lead, words, fetched_at, checked_at) VALUES(?,?,?,0,0)",
                           (title, lead, 800))

    def shelf(self, system):
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                       "VALUES(?, 'lib', ?, ?, 'a.bin', 'a', 'a', 1, 1)", (f"lib/{system}/a.bin", system, system))

    def test_the_engineers_and_chips_count_the_games_read(self):
        st = self.store
        follow.set_picked(st, ["nes", "c64", "snes"])
        self.read("nes", 5)
        self.read("c64", 2)
        self.read("snes", 3)
        st.run("INSERT INTO catalog(system, qid, label, links) VALUES('snes', 'Qunread', 'Unread', 1)")
        self.assertEqual(machines._shelf_counts(st), {"nes": 5, "c64": 2, "snes": 3})  # read ones only
        names_ = {e["name"] for e in machines.engineers(st, self.DAY)}
        self.assertIn("Masayuki Uemura", names_)
        self.assertIn("Bob Yannes", names_)
        chip = next(c for c in machines.chips(st, self.DAY) if c["id"] == "6502")
        self.assertEqual((chip["games"], [m["system"] for m in chip["machines"]]), (10, ["c64", "nes", "snes"]))
        self.assertEqual(machines.tree(st)["games"], 10)

    def test_a_library_counts_its_shelf_as_before(self):
        st = self.store
        self.shelf("gb")
        follow.set_picked(st, ["nes", "c64"])
        self.read("nes", 5)
        self.read("c64", 2)
        self.assertEqual(machines._shelf_counts(st), {"gb": 1})
        self.assertEqual(machines.chips(st, self.DAY), [])

    def test_names_keep_the_chip_and_size_of_the_dumps(self):
        rows = {r["title"]: r for r in names.collapse([
            {"name": "Star Glider (USA)", "enhancement_hw": "Super FX", "size": 1048576},
            {"name": "Star Glider (Europe)", "enhancement_hw": "Super FX", "size": 1048576},
            {"name": "Plain Game (USA)", "size": 524288}])}
        self.assertEqual((rows["Star Glider"]["chip"], rows["Star Glider"]["size"]), ("Super FX", 1048576))
        self.assertEqual((rows["Plain Game"]["chip"], rows["Plain Game"]["size"]), ("", 524288))

    def test_names_take_the_chips_libretro_leaves_out(self):
        # libretro-database lists no DSP or SA-1: Super Mario Kart's and Super Mario RPG's come from
        # boardchips.py, one it does list stays its own, and another system's game of the same name
        # takes nothing.
        st = self.store
        row = {"year": None, "developer": "", "publisher": "", "genre": "", "langs": "", "fan_langs": "", "size": None}
        names._keep(st, "snes", [{**row, "key": "supermariokart", "title": "Super Mario Kart", "chip": ""},
                                 {**row, "key": "supermariorpg", "title": "Super Mario RPG", "chip": ""},
                                 {**row, "key": "starfox", "title": "Star Fox", "chip": "Super FX"},
                                 {**row, "key": "plaingame", "title": "Plain Game", "chip": ""}])
        names._keep(st, "megadrive", [{**row, "key": "pgatourgolf", "title": "PGA Tour Golf", "chip": ""}])
        chips = {(r["system"], r["key"]): r["chip"] for r in st.all("SELECT system, key, chip FROM known_names")}
        self.assertEqual(chips, {("snes", "supermariokart"): "DSP-1", ("snes", "supermariorpg"): "SA-1",
                                 ("snes", "starfox"): "Super FX", ("snes", "plaingame"): "",
                                 ("megadrive", "pgatourgolf"): ""})

    def test_names_kept_before_take_the_chips_once(self):
        st = self.store
        st.set_setting("names_reading", names.READING)
        st.set_setting("names_linking", names.LINKING)
        for system, key, chip in (("snes", "pilotwings", ""), ("snes", "kirbysuperstar", ""),
                                  ("snes", "starfox", "Super FX"), ("megadrive", "pgatourgolf", "")):
            st.run("INSERT INTO known_names(system, key, title, search, source, chip) VALUES(?,?,?,?,'libretro',?)",
                   (system, key, key, key, chip))
        names.settle(st)
        chips = {(r["system"], r["key"]): r["chip"] for r in st.all("SELECT system, key, chip FROM known_names")}
        self.assertEqual(chips, {("snes", "pilotwings"): "DSP-1", ("snes", "kirbysuperstar"): "SA-1",
                                 ("snes", "starfox"): "Super FX", ("megadrive", "pgatourgolf"): ""})
        st.run("UPDATE known_names SET chip = '' WHERE key = 'pilotwings'")
        names.settle(st)  # once: a later settle leaves them be
        self.assertEqual(st.one("SELECT chip FROM known_names WHERE key = 'pilotwings'")["chip"], "")

    def chip(self, system, qid, chip, size=1048576):
        self.store.run("INSERT INTO known_names(system, key, title, search, source, qid, chip, size) "
                       "VALUES(?,?,?,?,'libretro',?,?,?)", (system, qid.lower(), qid, qid.lower(), qid, chip, size))

    def test_inside_the_cartridge_tells_the_chips_libretro_lists(self):
        st = self.store
        follow.set_picked(st, ["snes", "megadrive"])
        self.read("snes", 3)
        self.read("megadrive", 1)
        self.chip("snes", "Qsnes1", "Super FX")
        self.chip("snes", "Qsnes2", "")  # no chip: no story
        self.chip("megadrive", "Qmegadrive1", "Sega SVP", 2097152)
        self.chip("snes", "Qsnes9", "Cx4")  # not read yet
        told = {it["games"][0][1]: it for it in bands.cartridge(st, self.DAY)}
        self.assertEqual(set(told), {"Qsnes1", "Qmegadrive1"})
        it = told["Qsnes1"]
        self.assertEqual((it["source"], it["key"], it["board"]["chip"], it["board"]["rom"]),
                         ("libretro", None, "Super FX (GSU)", "1 MB (8 Mbit)"))
        self.assertEqual(told["Qmegadrive1"]["board"]["chip"], "SVP (Sega Virtua Processor)")
        self.shelf("gb")  # a library reads its own headers: the listed chips are not its story
        self.assertEqual(bands.cartridge(st, self.DAY), [])

    def test_ranks_count_the_explored_reading_with_no_library(self):
        st = self.store
        follow.set_picked(st, ["snes"])
        self.read("snes", 30)
        self.read("snes", 1, lead="It has a cult following.", start=31)
        st.run("INSERT INTO catalog(system, qid, label, enwiki, year, links) VALUES('snes', 'Qunread', 'Unread', 'Unread', 1990, 150)")
        st.run("INSERT INTO articles(title, lead, words, fetched_at, checked_at) "
               "VALUES('Unread', 'It has a cult following.', 800, 0, 0)")  # opened, not read for exploring
        ranking.rerank(st)
        stamp = {r["qid"]: r["stamp"] for r in st.all("SELECT qid, stamp FROM ranks WHERE system = 'snes'")}
        self.assertEqual(stamp["Qsnes31"], "cult")
        self.assertIsNone(stamp["Qunread"])  # no credits read: the catalogue alone
        self.shelf("gb")  # with a library, only its games' reading counts, as before
        ranking.rerank(st)
        self.assertIsNone(st.one("SELECT stamp FROM ranks WHERE qid = 'Qsnes31'")["stamp"])

    def test_pictures_follow_the_explored_reading_best_known_first(self):
        st = self.store
        follow.set_picked(st, ["snes"])
        self.read("snes", 3)
        st.run("INSERT INTO catalog(system, qid, label, links) VALUES('snes', 'Qunread', 'Unread', 999)")
        for qid in ("Qsnes1", "Qsnes2", "Qunread"):
            st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('snes', ?, 'Nintendo_-_Super_Nintendo_Entertainment_System', ?)",
                   (qid, f"{qid}.png"))  # Qsnes3 has no libretro name: nothing to ask
        st.run("INSERT INTO art(key, kind, file, via, tried_at) VALUES(?, 'title', 'x.png', '', 0), (?, 'snap', 'y.png', '', 0)",
               (art.item_key("snes", "Qsnes2"), art.item_key("snes", "Qsnes2")))  # both here already
        todo = art.order(st)
        self.assertEqual([g["key"] for g in todo], [art.item_key("snes", "Qsnes1")])
        self.assertEqual(art.order(st, ["box"]), [])  # boxes wait for a view
        st.set_setting("picture_kinds", ["box"])
        self.assertEqual(art.order(st), [])  # switched off on Settings
        st.set_setting("picture_kinds", ["title", "snap"])
        self.shelf("gb")  # a library fills its own games' pictures only
        self.assertEqual([g["key"] for g in art.order(st)], ["lib/gb/a.bin"])

    def test_a_computer_game_with_no_name_for_its_item_goes_by_its_title(self):
        from linernotes import boxart
        st = self.store
        follow.set_picked(st, ["c64"])
        self.read("c64", 2)
        repo = boxart.REPOS["c64"][0]
        st.run("INSERT INTO art_names(repo, kind, name, target) VALUES(?, 'snap', 'c64 game 1 (1990)(Acme).png', '')",
               (repo,))  # a pressing's TOSEC names: c64 game 2 has none
        st.run("INSERT INTO art_names_state(repo, read_at, count) VALUES(?, 1, 1)", (repo,))
        todo = art.order(st)
        self.assertEqual([(g["key"], g["via"]) for g in todo],
                         [(art.item_key("c64", "Qc641"), f"{repo}/c64 game 1 (1990)(Acme).png")])

    def test_the_fill_fetches_them_as_an_item_page_would_find_them(self):
        from test_art import PNG, FakeGitHub
        from linernotes import boxart
        st, repo = self.store, "Nintendo_-_Super_Nintendo_Entertainment_System"
        follow.set_picked(st, ["snes"])
        self.read("snes", 1)
        st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('snes', 'Qsnes1', ?, 'Star Glider (USA).png')", (repo,))
        github = FakeGitHub([(repo, "Named_Titles/Star Glider (USA).png", PNG)])
        with tempfile.TemporaryDirectory() as tmp:
            report = art.fill(st, Path(tmp), github, boxart.Gate(sleep=lambda s: None), pace=0)
            self.assertEqual((report["fetched"], report["missing"]), (1, 1))  # libretro has no snap
            self.assertEqual(art.item_view(st, "snes", "Qsnes1"), {"fill": ["title"]})  # its page shows it
            self.assertFalse(any("Named_Boxarts" in u for u in github.urls))
            self.assertEqual(art.order(st), [])  # nothing more to ask

    def test_a_systems_life_and_carts_count_the_games_read(self):
        st = self.store
        follow.set_picked(st, ["snes"])
        self.read("snes", 3)
        st.run("INSERT INTO catalog(system, qid, label, year, links) VALUES('snes', 'Qunread', 'Unread', 1990, 1)")
        self.assertEqual([(y["year"], y["games"], y["mine"]) for y in machines.life(st, "snes")], [(1990, 4, 3)])
        self.chip("snes", "Qsnes1", "Super FX")
        self.chip("snes", "Qsnes2", "Super FX2")
        self.chip("snes", "Qsnes3", "")
        self.chip("snes", "Qunread", "Cx4")  # not read yet
        c = machines.carts(st, "snes")
        self.assertEqual((c["source"], c["read"], c["games"]), ("libretro", 3, 2))
        self.assertEqual([(p["kind"], p["name"], p["count"], p["examples"]) for p in c["parts"]],
                         [("chip", "Super FX", 1, ["snes game 1"]), ("chip", "Super FX 2", 1, ["snes game 2"])])
        self.assertEqual(machines.carts(st, "megadrive")["parts"], [])
        self.shelf("gb")  # a library counts its shelf and reads its own headers, as before
        self.assertEqual([y["mine"] for y in machines.life(st, "snes")], [0])
        self.assertEqual(machines.carts(st, "snes"), {"read": 0, "games": 0, "parts": []})

    def test_an_older_store_takes_the_chips_and_rereads_two_systems_with_no_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            Store(str(path))
            db = sqlite3.connect(path)
            db.execute("ALTER TABLE known_names DROP COLUMN chip")
            db.execute("ALTER TABLE known_names DROP COLUMN size")
            db.executemany("INSERT INTO known_state(system, fetched_at, count, linked_at) VALUES(?, ?, 1, 0)",
                           [("snes", time.time()), ("gb", time.time())])
            db.commit()
            db.close()
            st = Store(str(path))
            self.assertIn("chip", {r["name"] for r in st.all("PRAGMA table_info(known_names)")})
            self.assertEqual({r["system"]: r["fetched_at"] == 0 for r in st.all("SELECT * FROM known_state")},
                             {"snes": True, "gb": False})


class LibraryUnchangedTest(unittest.TestCase):
    """An install with a library and nothing picked behaves as before: Send and Request stay."""

    def test_a_library_keeps_send_and_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_library(root / "lib")
            svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
            library.save(svc.store, "lib", root / "lib")
            b = svc.badges()
            self.assertEqual((b["library"], b["send"], b["request"], b["exploring"], b["picked"]),
                             (True, True, True, False, []))
            self.assertEqual(history.followed_systems(svc.store), history.library_systems(svc.store))
            self.assertEqual(svc.welcome()["estimate"]["explore"]["requests"], 0)


if __name__ == "__main__":
    unittest.main()
