import time
import unittest

from linernotes import history, systems
from linernotes.store import Store
from linernotes.wiki import client

NOW = 1_000_000_000.0
OLD = NOW - 30 * history.DAY  # added long before this week


class ReadingOrderTest(unittest.TestCase):
    """Which Wikipedia articles a sync reads first."""

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)
        self.n = 0

    def game(self, system, qid, links, title=None, added=OLD, on_device=False,
             in_catalog=True, opened=None):
        """One library file matched to `qid`, whose article is `title`."""
        self.n += 1
        key = f"lib/{system}/{self.n}"
        title = title or f"{system} {qid}"
        s = self.store
        s.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
              "VALUES(?,?,?,?,?,?,?,?,?)", (key, "lib", system, system, str(self.n), title, title, added, added))
        s.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?,?,'title',?)", (key, qid, NOW))
        if in_catalog:
            s.run("INSERT OR REPLACE INTO catalog(system, qid, label, enwiki, links) VALUES(?,?,?,?,?)",
                  (system, qid, title, title, links))
        s.run("INSERT OR REPLACE INTO items(qid, label, enwiki, fetched_at) VALUES(?,?,?,?)",
              (qid, title, title, NOW))
        if opened is not None:
            s.run("INSERT INTO opened(key, at) VALUES(?,?)", (key, opened))
        if on_device:
            s.run("INSERT INTO device_files(device_id, system, path, game_key) VALUES(1,?,?,?)",
                  (system, str(self.n), key))
        return title

    def system(self, system, count, start=1):
        """`count` games, the first the best known; returns their titles in that order."""
        return [self.game(system, f"Q{system}{i}", links=100 - i) for i in range(start, start + count)]

    def order(self):
        return history.wanted_titles(self.store, now=NOW)

    def headliners(self, system):
        # Bands 0 and 2 are the headliners of chosen and other systems.
        return {r["title"] for r in history.reading_order(self.store, now=NOW)
                if r["system"] == system and r["band"] in (0, 2)}

    def test_headliners_of_every_system_come_before_the_rest(self):
        nes = self.system("nes", 20)  # top 15%: three games
        gb = self.system("gb", 6)     # top 15%: one game
        order = self.order()
        self.assertEqual(len(order), 26)
        self.assertEqual(order[:4], [nes[0], gb[0], nes[1], nes[2]])

    def test_systems_keep_pace_with_each_other(self):
        nes = self.system("nes", 20)
        gb = self.system("gb", 6)
        rest = self.order()[4:]
        self.assertEqual([t for t in rest if t in nes], nes[3:])
        self.assertEqual([t for t in rest if t in gb], gb[1:])
        # Each system moves through its own list at the same pace, so the
        # smaller one is neither done at once nor left for last.
        self.assertEqual(rest[:3], [nes[3], gb[1], nes[4]])
        self.assertLess(rest.index(gb[-1]), rest.index(nes[-3]))
        self.assertGreater(rest.index(gb[-1]), rest.index(nes[-4]))

    def test_ties_do_not_swell_the_headliners(self):
        famous = [self.game("nes", f"Qf{i}", links=10 + i) for i in range(25)]
        for i in range(75):
            self.game("nes", f"Qtwo{i:02}", links=2)
        for i in range(100):
            self.game("nes", f"Qone{i:03}", links=1)
        self.assertEqual(len(self.headliners("nes")), 30)  # 15% of 200
        self.assertTrue(set(famous) <= self.headliners("nes"))

    def test_first_systems_go_before_all_others(self):
        nes = self.system("nes", 20)
        gb = self.system("gb", 6)
        self.store.set_setting("first_systems", ["gb"])
        self.assertEqual(self.order()[:6], gb)
        self.assertEqual(self.order()[6:9], nes[:3])

    def test_a_game_on_a_handheld_or_added_since_is_a_headliner(self):
        nes = self.system("nes", 20)
        carried = self.game("nes", "Qcarried", links=1, on_device=True)
        new = self.game("nes", "Qnew", links=1, added=NOW - history.DAY)
        # 22 games now, so the top 15% by fame is four of them.
        self.assertEqual(self.headliners("nes"), set(nes[:4] + [carried, new]))

    def test_a_game_opened_this_month_is_a_headliner(self):
        nes = self.system("nes", 20)
        looked_at = self.game("nes", "Qlooked", links=1, opened=NOW - 29 * history.DAY)
        self.game("nes", "Qlong_ago", links=1, opened=NOW - 31 * history.DAY)
        # 22 games now, so the top 15% by fame is four of them.
        self.assertEqual(self.headliners("nes"), set(nes[:4] + [looked_at]))
        self.assertLess(self.order().index(looked_at), self.order().index(nes[4]))

    def test_a_library_copied_in_this_week_still_reads_famous_games_first(self):
        # The first read dates games by their files, and a fresh copy's
        # files are all from this week.
        week = NOW - 3600
        nes = [self.game("nes", f"Qn{i:02}", links=100 - i, added=week) for i in range(40)]
        gb = [self.game("gb", f"Qg{i}", links=100 - i, added=week) for i in range(4)]
        self.assertEqual(self.headliners("nes"), set(nes[:6]))
        self.assertEqual(set(self.order()[:7]), set(nes[:6] + gb[:1]))

    def test_a_system_folder_copied_in_this_week_is_not_all_new(self):
        old = self.system("nes", 20)
        week = NOW - 3 * history.DAY
        fresh = [self.game("gb", f"Qg{i:02}", links=100 - i, added=week) for i in range(40)]
        self.assertEqual(self.headliners("gb"), set(fresh[:6]))
        order = self.order()
        self.assertLess(order.index(old[3]), order.index(fresh[-1]))
        # A game that arrives after the folder was first read is new.
        later = self.game("gb", "Qlater", links=1, added=NOW - 3600)
        self.assertIn(later, self.headliners("gb"))

    def test_a_handheld_holding_a_whole_system_does_not_jump_the_queue(self):
        nes = self.system("nes", 40)
        gb = [self.game("gb", f"Qg{i}", links=100 - i, on_device=True) for i in range(4)]
        self.assertEqual(self.headliners("gb"), set(gb))
        order = self.order()
        self.assertLess(order.index(nes[5]), order.index(gb[-1]))

    def test_arcade_sets_of_one_game_ask_for_one_article(self):
        for i in range(5):
            self.game("arcade", "Q1", links=40, title="Galaga")
        self.game("arcade", "Q2", links=5, title="Bosconian")
        self.game("nes", "Q1", links=40, title="Galaga")  # the same item on another system
        self.assertEqual(self.order(), ["Galaga", "Bosconian"])

    def test_arcade_sets_count_as_one_game_for_fame(self):
        for i in range(30):
            self.game("arcade", "Q1", links=50, title="Galaga")
        others = [self.game("arcade", f"Q{i}", links=20 - i) for i in range(2, 12)]
        # 11 games, not 40 files: two headliners.
        self.assertEqual(self.headliners("arcade"), {"Galaga", others[0]})

    def test_without_sitelinks_nothing_is_a_headliner(self):
        # A catalogue read before sitelinks were stored has 0 for every game.
        psx = self.system("psx", 20)
        a = self.game("nes", "Qa", links=0, title="A")
        b = self.game("gb", "Qb", links=0, title="B")
        pinned = self.game("nes", "Qp", links=0, title="Pinned", in_catalog=False)
        self.assertEqual(self.headliners("nes") | self.headliners("gb"), set())
        self.assertEqual(self.order()[:5], psx[:3] + [a, b])
        self.assertGreater(self.order().index(pinned), self.order().index(a))

    def test_a_game_the_catalogue_lacks_comes_last_in_its_system(self):
        nes = self.system("nes", 3)
        pinned = self.game("nes", "Qpinned", links=0, title="Pinned", in_catalog=False)
        self.assertEqual(self.order(), nes + [pinned])

    def test_system_order(self):
        self.system("nes", 3)
        self.system("gb", 5)
        self.assertEqual(history.system_order(self.store, ["nes", "gb", "psx"]), ["gb", "nes", "psx"])
        self.store.set_setting("first_systems", ["psx", "nes", "snes"])
        self.assertEqual(history.system_order(self.store, ["nes", "gb", "psx"]), ["psx", "nes", "gb"])

    def test_sync_reads_catalogues_in_system_order(self):
        self.system("nes", 5)
        self.system("gb", 3)
        self.assertEqual(self.catalogues_read(), ["nes", "gb"])
        self.store.set_setting("first_systems", ["gb"])
        self.store.run("UPDATE catalog_state SET fetched_at = 0")
        self.assertEqual(self.catalogues_read(), ["gb", "nes"])

    def catalogues_read(self):
        asked = []

        class Wiki:
            def json(self, url, params=None, data=None, retry=None):
                if "query" in params:
                    asked.extend(sid for sid in ("nes", "gb") if all(
                        f"wd:{q} " in params["query"] for q in systems.get(sid).platforms))
                    return {"results": {"bindings": []}}
                return {"entities": {}}

        history.sync(self.store, Wiki())
        return asked



class FakeStop:
    """A job's stop event that records its waits instead of sleeping."""

    def __init__(self, stop_after: int | None = None):
        self.waits = []
        self.stop_after = stop_after

    def is_set(self):
        return self.stop_after is not None and len(self.waits) >= self.stop_after

    def wait(self, seconds):
        self.waits.append(seconds)
        return self.is_set()


class DailyCeilingTest(unittest.TestCase):
    """A sync that uses up the day's requests waits for the next day and goes on."""

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                       "VALUES('lib/gb/a', 'lib', 'gb', 'gb', 'a', 'A', 'A', 1, 1)")

    def wiki(self, spent: int):
        """Answers like an empty catalogue, after refusing `spent` times for the day."""
        test = self

        class Wiki:
            asked = 0

            def json(self, url, params=None, data=None, retry=None):
                Wiki.asked += 1
                if Wiki.asked <= spent:
                    raise client.Spent("daily limit", time.time() + 3600)
                return {"results": {"bindings": []}}
        return Wiki()

    def test_the_sync_waits_for_tomorrow_then_goes_on(self):
        stop = FakeStop()
        wiki = self.wiki(spent=1)
        report = history.sync(self.store, wiki, ["gb"], stop=stop)
        self.assertEqual(report["systems"]["gb"]["catalogue"], 0)
        self.assertEqual(len(stop.waits), 1)
        self.assertAlmostEqual(stop.waits[0], 3600, delta=60)
        self.assertEqual(wiki.asked, 2)
        self.assertIn("daily limit", self.store.events()[0]["message"])

    def test_stopping_while_it_waits_ends_the_sync(self):
        with self.assertRaises(history.Stopped):
            history.sync(self.store, self.wiki(spent=5), ["gb"], stop=FakeStop(stop_after=1))

    def test_a_forced_sync_does_not_read_its_catalogues_again_after_the_wait(self):
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                       "VALUES('lib/nes/b', 'lib', 'nes', 'nes', 'b', 'B', 'B', 1, 1), "
                       "('lib/nes/c', 'lib', 'nes', 'nes', 'c', 'C', 'C', 1, 1)")
        asked = []

        class Wiki:
            def json(self, url, params=None, data=None, retry=None):
                sid = next(s for s in ("nes", "gb") if all(
                    f"wd:{q} " in params["query"] for q in systems.get(s).platforms))
                asked.append(sid)
                if asked == ["nes", "gb"]:  # the day ends at the second catalogue
                    raise client.Spent("daily limit", time.time() + 3600)
                return {"results": {"bindings": []}}
        history.sync(self.store, Wiki(), ["nes", "gb"], stop=FakeStop(), force_catalog=True)
        self.assertEqual(asked, ["nes", "gb", "gb"])

    def test_without_a_stop_event_it_says_so_instead(self):
        with self.assertRaises(client.Spent):
            history.sync(self.store, self.wiki(spent=1), ["gb"])


if __name__ == "__main__":
    unittest.main()
