import tempfile
import threading
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no network, no folder removed under a job)
from linernotes import history, library
from linernotes.app import Service
from linernotes.config import Config, Library
from test_library import make_library


class WantTest(unittest.TestCase):
    """Requests: a list of the games you want."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.root = root
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        library.save(self.svc.store, "lib", root / "lib")
        self.said = []
        self.svc.notify = self.said.append

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_game_is_wanted(self):
        out = self.svc.want({"system": "gb", "title": "  Lantern   Moth ", "qid": "Q300"})
        self.assertEqual(out["state"], "wanted")
        r = self.svc.requests()[0]
        self.assertEqual((r["title"], r["state"], r["qid"], r["ext"]), ("Lantern Moth", "wanted", "Q300", {}))
        self.assertEqual(self.said, ["Requested **Lantern Moth** (Game Boy)."])
        again = self.svc.want({"system": "gb", "title": "lantern moth", "qid": "Q300"})
        self.assertEqual((again["id"], again["already"]), (out["id"], True))
        self.assertEqual(len(self.svc.requests()), 1)
        self.assertEqual(self.svc.want({"system": "nes", "title": "Lantern Moth", "qid": "Q300"})["state"], "wanted")
        for bad in ({"system": "", "title": "X game"}, {"system": "gb", "title": "x"},
                    {"system": "gb", "title": "Lantern Moth", "qid": "300"}):
            with self.assertRaises(ValueError):
                self.svc.want(bad)
        # Folder systems can be wanted too.
        self.assertEqual(self.svc.want({"system": "dos", "title": "Cave Crawler"})["state"], "wanted")
        self.assertIn("dos", [s["id"] for s in self.svc.requestable_systems()])

    def test_two_clicks_at_once_make_one_request(self):
        ask = {"system": "gb", "title": "Lantern Moth", "qid": "Q300"}
        ready = threading.Barrier(4)
        looking = self.svc._open_request

        def slowly(*args):
            found = looking(*args)
            time.sleep(0.02)  # the other clicks look meanwhile
            return found
        self.svc._open_request = slowly
        threads = [threading.Thread(target=lambda: (ready.wait(), self.svc.want(ask))) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.svc.requests()), 1)

    def test_passing_on_a_game_moves_no_other_to_a_page_already_seen(self):
        st = self.svc.store
        st.many("INSERT INTO catalog(system, qid, label, aliases, links, dumped) VALUES(?, ?, ?, '[]', ?, 1)",
                [(s, f"Q{n}{i}", f"{s} {i}", 50 - i) for n, s in enumerate(("gb", "nes", "snes"), 1) for i in range(6)])
        every = [g["qid"] for g in self.svc.missing()["games"]]
        shown = [g["qid"] for g in self.svc.missing(limit=9)["games"]]
        self.assertEqual(shown, every[:9])
        for qid in [q for q in shown if q.startswith("Q1")]:  # three of one system, whose others would move up a turn
            self.svc.not_interested(qid)
        rest = self.svc.missing(limit=20, offset=6)  # six of the nine are still on the page
        self.assertEqual([g["qid"] for g in rest["games"]], every[9:])
        self.assertEqual(rest["total"], len(every) - 3)

    def dumped_catalogue(self):
        """Game Boy and NES lists whose dumps have been read: Q300 dumped on the Game Boy, Q301 on
        neither, Q302 on a system whose dumps don't decide (NULL), Q303 on the NES only, Q304 nowhere."""
        st = self.svc.store
        st.many("INSERT INTO catalog(system, qid, label, aliases, links, dumped) VALUES(?, ?, ?, '[]', ?, ?)",
                [("gb", "Q300", "Lantern Moth", 50, 1), ("gb", "Q301", "Moth Two", 40, 0),
                 ("gb", "Q302", "Moth Three", 30, None), ("gb", "Q303", "Moth Four", 20, 0),
                 ("nes", "Q303", "Moth Four", 20, 1), ("gb", "Q304", "Moth Five", 10, 0),
                 ("nes", "Q304", "Moth Five", 10, 0)])
        st.many("INSERT INTO catalog_state(system, fetched_at, count) VALUES(?, 1, 5)", [("gb",), ("nes",)])

    def test_missing_lists_games_no_dump_backs_apart(self):
        self.dumped_catalogue()
        qids = lambda d: [(g["qid"], g["system"]) for g in d["games"]]
        self.assertEqual(qids(self.svc.missing("gb", sort="known")), [("Q300", "gb"), ("Q302", "gb")])
        no = self.svc.missing("gb", sort="known", nodump=True)
        self.assertEqual((qids(no), no["total"]), ([("Q301", "gb"), ("Q303", "gb"), ("Q304", "gb")], 3))
        self.assertEqual({g["dumped"] for g in no["games"]}, {0})
        # Across systems a game is in one group or the other: Moth Four is the NES's to find.
        self.assertEqual(qids(self.svc.missing(sort="known")), [("Q300", "gb"), ("Q302", "gb"), ("Q303", "nes")])
        self.assertEqual([q for q, _ in qids(self.svc.missing(sort="known", nodump=True))], ["Q301", "Q304"])
        self.assertEqual(self.svc.missing_counts(), {"gb": 2, "nes": 1})
        self.assertEqual(self.svc.item("gb", "Q301")["dumped"], 0)
        self.assertEqual(self.svc.item("nes", "Q303")["dumped"], 1)

    def test_a_game_no_dump_backs_is_not_requested(self):
        self.dumped_catalogue()
        st = self.svc.store
        st.run("INSERT INTO requests(system, title, qid, state, created_at, updated_at) "
               "VALUES('gb', 'Moth Five', 'Q304', 'wanted', 0, 0)")
        with self.assertRaises(ValueError) as e:
            self.svc.want({"system": "gb", "title": "Moth Two", "qid": "Q301"})
        self.assertIn("No dump of Moth Two is known for the Game Boy", str(e.exception))
        self.assertTrue(self.svc.want({"system": "gb", "title": "Moth Five", "qid": "Q304"})["already"])  # left alone
        self.assertEqual(self.svc.want({"system": "nes", "title": "Moth Four", "qid": "Q303"})["state"], "wanted")
        self.assertEqual(self.svc.want({"system": "gb", "title": "Moth Three", "qid": "Q302"})["state"], "wanted")
        self.assertEqual(self.svc.want({"system": "gb", "title": "Moth Two"})["state"], "wanted")  # by name alone

    def test_owning_a_game_counts_by_the_dumps_game(self):
        """A copy matched to the item the dumps joined owns their broader item there, and the other way
        round: Tetris for the NES and Tetris are one game on the NES."""
        st = self.svc.store
        st.many("INSERT INTO catalog(system, qid, label, aliases, links, dumped) VALUES('gb', ?, ?, '[]', ?, 1)",
                [("Q310", "Comet Garden for Game Boy", 5), ("Q311", "Comet Garden", 50), ("Q312", "Other", 1)])
        st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', 1, 3)")
        st.run("INSERT INTO titles(system, grp, name, sort_name, qid, work_qid, seen_at) "
               "VALUES('gb', 'comet', 'Comet Garden', 'comet garden', 'Q310', 'Q311', 0)")
        missing = lambda: sorted(g["qid"] for g in self.svc.missing("gb")["games"])
        self.assertEqual(missing(), ["Q310", "Q311", "Q312"])
        history.pin(st, "lib/gb/Comet Garden (World).gb", "Q310")
        self.assertEqual(missing(), ["Q312"])
        history.pin(st, "lib/gb/Comet Garden (World).gb", "Q311")
        self.assertEqual(missing(), ["Q312"])

    def test_a_game_you_have_is_not_wanted(self):
        with self.assertRaises(ValueError):
            self.svc.want({"system": "gb", "title": "The Orbit"})

    def test_another_game_of_the_same_name_is_not_the_one_wanted(self):
        key = "lib/gb/Comet Garden (World).gb"
        self.svc.store.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, 'Q100', 'title', 0)", (key,))
        self.assertEqual(self.svc._in_library("gb", "Comet Garden", "Q100"), key)
        self.assertEqual(self.svc._in_library("gb", "Comet Garden", None), key)
        self.assertIsNone(self.svc._in_library("gb", "Comet Garden", "Q200"))

    def test_wanted_games_are_done_once_they_turn_up(self):
        by_name = self.svc.want({"system": "gb", "title": "Lantern Moth"})["id"]
        by_item = self.svc.want({"system": "gb", "title": "Moth of Lanterns", "qid": "Q300"})["id"]
        other = self.svc.want({"system": "nes", "title": "Lantern Moth"})["id"]
        self.assertEqual(self.svc.settle_wanted(), 0)
        (self.root / "lib" / "gb" / "Lantern Moth (USA).gb").write_bytes(b"\0" * 64)
        library.save(self.svc.store, "lib", self.root / "lib")
        key = "lib/gb/Lantern Moth (USA).gb"
        history.pin(self.svc.store, key, "Q300")
        self.assertEqual(self.svc.settle_wanted(), 2)
        for rid in (by_name, by_item):
            r = self.svc.store.one("SELECT state, game_key, detail FROM requests WHERE id=?", (rid,))
            self.assertEqual((r["state"], r["game_key"], r["detail"]), ("done", key, "Arrived in the library"))
        self.assertEqual(self.svc.store.one("SELECT state FROM requests WHERE id=?", (other,))["state"], "wanted")
        self.assertIn("**Lantern Moth** (Game Boy) is in the library.", self.said)
        self.assertEqual(self.svc.settle_wanted(), 0)

    def test_a_wanted_game_goes_to_its_device_when_it_arrives(self):
        device = self.svc.save_device({"name": "Pocket", "host": "192.0.2.10"})["id"]
        self.svc.want({"system": "gb", "title": "Lantern Moth", "device": device})
        sent = []
        self.svc.send = lambda key, device_id: sent.append((key, device_id))
        (self.root / "lib" / "gb" / "Lantern Moth (USA).gb").write_bytes(b"\0" * 64)
        library.save(self.svc.store, "lib", self.root / "lib")
        self.svc.settle_wanted()
        self.assertEqual(sent, [("lib/gb/Lantern Moth (USA).gb", device)])

    def test_name_only_games_show_their_request(self):
        rid = self.svc.want({"system": "gb", "title": "Lantern Moth"})["id"]
        games = [{"qid": None, "name": "Lantern Moth", "system": "gb"},
                 {"qid": None, "name": "Lantern Moth", "system": "nes"}]
        self.svc._add_request_state(games)
        self.assertEqual(games[0]["request"], {"id": rid, "state": "wanted", "progress": 0, "detail": ""})
        self.assertIsNone(games[1]["request"])

    def test_removing_a_wanted_game(self):
        rid = self.svc.want({"system": "gb", "title": "Lantern Moth"})["id"]
        self.svc.cancel_request(rid)
        self.assertEqual(self.svc.requests(), [])


if __name__ == "__main__":
    unittest.main()
