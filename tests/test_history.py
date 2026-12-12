import unittest

from linernotes import history
from linernotes.store import Store

NOW = 1_000_000_000.0
OLD = NOW - 30 * history.DAY  # added long before this week


class ReadingOrderTest(unittest.TestCase):
    """Which Wikipedia articles a sync reads first."""

    def setUp(self):
        self.store = Store(":memory:")
        self.n = 0

    def game(self, system, qid, links, title=None, added=OLD, on_device=False,
             in_catalog=True):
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
        if on_device:
            s.run("INSERT INTO device_files(device_id, system, path, game_key) VALUES(1,?,?,?)",
                  (system, str(self.n), key))
        return title

    def system(self, system, count, start=1):
        """`count` games, the first the best known; returns their titles in that order."""
        return [self.game(system, f"Q{system}{i}", links=100 - i) for i in range(start, start + count)]

    def order(self):
        return history.wanted_titles(self.store, now=NOW)

    def test_headliners_of_every_system_come_before_the_rest(self):
        nes = self.system("nes", 20)  # top 15%: three games
        gb = self.system("gb", 7)     # top 15%: one game
        order = self.order()
        self.assertEqual(len(order), 27)
        headliners = set(nes[:3] + gb[:1])
        self.assertEqual(set(order[:4]), headliners)
        self.assertEqual(order[:4], [nes[0], gb[0], nes[1], nes[2]])

    def test_systems_take_turns(self):
        nes = self.system("nes", 20)
        gb = self.system("gb", 7)
        rest = self.order()[4:]
        # One each, the bigger library first, until the smaller one runs out.
        self.assertEqual(rest[:4], [nes[3], gb[1], nes[4], gb[2]])
        self.assertEqual(rest[10:12], [nes[8], gb[6]])
        self.assertEqual(rest[12:], nes[9:])

    def test_first_systems_go_before_all_others(self):
        nes = self.system("nes", 20)
        gb = self.system("gb", 7)
        self.store.set_setting("first_systems", ["gb"])
        self.assertEqual(self.order()[:7], gb)
        self.assertEqual(self.order()[7:10], nes[:3])

    def test_a_game_on_a_handheld_or_added_this_week_is_a_headliner(self):
        nes = self.system("nes", 20)
        carried = self.game("nes", "Qcarried", links=1, on_device=True)
        new = self.game("nes", "Qnew", links=1, added=NOW - history.DAY)
        # 22 games now, so the top 15% by fame is four of them.
        self.assertEqual(self.order()[:6], nes[:4] + [carried, new])

    def test_arcade_sets_of_one_game_ask_for_one_article(self):
        for i in range(5):
            self.game("arcade", "Q1", links=40, title="Galaga")
        self.game("arcade", "Q2", links=5, title="Bosconian")
        self.game("nes", "Q1", links=40, title="Galaga")  # the same item on another system
        self.assertEqual(self.order(), ["Galaga", "Bosconian"])

    def test_without_sitelinks_nothing_is_a_headliner(self):
        # A catalogue read before sitelinks were stored has 0 for every game.
        a = self.game("nes", "Qa", links=0, title="A")
        b = self.game("gb", "Qb", links=0, title="B")
        pinned = self.game("nes", "Qp", links=0, title="Pinned", in_catalog=False)
        self.assertEqual(self.order(), [a, b, pinned])

    def test_a_game_the_catalogue_lacks_comes_last_in_its_system(self):
        nes = self.system("nes", 3)
        pinned = self.game("nes", "Qpinned", links=0, title="Pinned", in_catalog=False)
        self.assertEqual(self.order(), nes + [pinned])

    def test_sync_reads_catalogues_in_system_order(self):
        self.system("nes", 3)
        self.system("gb", 5)
        self.assertEqual(history.system_order(self.store, ["nes", "gb", "psx"]), ["gb", "nes", "psx"])
        self.store.set_setting("first_systems", ["psx", "nes", "snes"])
        self.assertEqual(history.system_order(self.store, ["nes", "gb", "psx"]), ["psx", "nes", "gb"])


if __name__ == "__main__":
    unittest.main()
