import json
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from linernotes import history, library, welcome
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store
from linernotes.web import server
from linernotes.wiki import client as wclient
from test_library import make_library


class SetupFlagTest(unittest.TestCase):
    """setup_done: asked of a new install, never of one that was in use before it existed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.lib = root / "lib"
        self.cfg = Config(data=root / "data", libraries=[Library("lib", self.lib)], port=0)

    def tearDown(self):
        self.tmp.cleanup()

    def old_install(self, *sql: str, **settings) -> Store:
        """A database as an earlier version left it: no setup_done."""
        st = Store(self.cfg.db)
        library.save(st, "lib", self.lib)
        for statement in sql:
            st.run(statement)
        for k, v in settings.items():
            st.set_setting(k, v)
        return st

    def test_a_new_install_is_asked(self):
        svc = Service(self.cfg)
        self.assertFalse(svc.settings()["setup_done"])
        self.assertFalse(svc.home()["setup_done"])
        self.assertFalse(svc.welcome()["setup_done"])
        self.assertIs(svc.store.setting("setup_done"), False)  # written down, not worked out each time

    def test_an_install_in_use_is_marked_done_on_upgrade(self):
        cases = {
            "a contact saved on Settings": ((), {"contact": "me@example.org"}),
            "games matched": (("INSERT INTO matches(key, qid, method, matched_at) "
                               "VALUES('lib/gb/Comet Garden (World).gb', 'Q1', 'title', 0)",), {}),
            "a game known to be on no item": (("INSERT INTO matches(key, qid, method, matched_at) "
                                               "VALUES('lib/gb/Comet Garden (World).gb', NULL, 'none', 0)",), {}),
            "credits read": (("INSERT INTO items(qid, fetched_at) VALUES('Q1', 0)",), {}),
            "an article read": (("INSERT INTO articles(title, fetched_at, checked_at) VALUES('Tennis for Two', 0, 0)",), {}),
            "a catalogue read": (("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', 0, 0)",), {}),
        }
        for why, (sql, settings) in cases.items():
            with self.subTest(why):
                self.cfg.db.unlink(missing_ok=True)
                self.old_install(*sql, **settings)
                svc = Service(self.cfg)
                self.assertTrue(svc.settings()["setup_done"])
                self.assertTrue(svc.home()["setup_done"])

    def test_a_library_read_or_a_contact_from_the_server_is_not_use(self):
        self.old_install(interval=2.0)
        self.cfg.contact = "docker@example.org"  # LINER_NOTES_CONTACT on a fresh container
        svc = Service(self.cfg)
        self.assertFalse(svc.settings()["setup_done"])
        self.assertTrue(svc.welcome()["contact_from_server"])

    def test_the_answer_is_kept_once_given(self):
        svc = Service(self.cfg)
        # During the welcome the new install saves a contact and its first sync matches games.
        svc.update_settings({"contact": "me@example.org"})
        svc.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', 0, 0)")
        self.assertFalse(Service(self.cfg).settings()["setup_done"])  # a restart doesn't skip the rest
        svc.update_settings({"setup_done": True})
        svc.store.run("DELETE FROM catalog_state")
        self.assertTrue(Service(self.cfg).settings()["setup_done"])
        self.assertFalse(svc.update_settings({"setup_done": False})["setup_done"])  # "run setup again"

    def test_the_schedule_reads_nothing_from_the_web_until_setup_is_done(self):
        svc = Service(self.cfg)
        library.save(svc.store, "lib", self.lib)
        svc.update_settings({"contact": "me@example.org"})
        started = []
        svc.sync_history = lambda *a, **k: started.append("history")
        svc.fill_pictures = lambda: started.append("pictures")
        svc.scan_library = lambda: started.append("library")
        long_ago = time.time() - 10 * 86400
        svc._last = {"scan": long_ago, "retry": time.time(), "art": long_ago}
        svc._tick()
        self.assertEqual(started, ["library"])  # the library is read; Wikimedia and GitHub wait
        svc.update_settings({"setup_done": True})
        svc._last = {"scan": long_ago, "retry": time.time(), "art": long_ago}
        svc._tick()
        self.assertEqual(started, ["library", "library", "history", "pictures"])


class WelcomeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0)
        self.svc = Service(self.cfg)
        library.save(self.svc.store, "lib", root / "lib")

    def tearDown(self):
        self.tmp.cleanup()

    def test_it_counts_the_library_and_lists_its_systems_best_known_first(self):
        w = self.svc.welcome()
        self.assertEqual(w["counts"]["systems"], 3)
        # Before any catalogue: the system with the most games first.
        self.assertEqual([s["id"] for s in w["systems"]], ["gb", "psx", "segacd"])
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, links) VALUES('segacd', 'Q9', 'Disc Game', 80)")
        st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES('lib/segacd/Disc Game (USA).cue', 'Q9', 'title', 0)")
        self.svc.update_settings({"first_systems": ["psx"]})
        w = self.svc.welcome()
        self.assertEqual([s["id"] for s in w["systems"]], ["segacd", "gb", "psx"])
        self.assertEqual([s["id"] for s in w["systems"] if s["first"]], ["psx"])

    def test_systems_wikidata_cannot_be_asked_about_are_left_out(self):
        self.svc.store.run("UPDATE games SET system = 'nosuchthing' WHERE system = 'psx'")
        self.assertNotIn("nosuchthing", [s["id"] for s in self.svc.welcome()["systems"]])

    def test_the_estimate_follows_the_configured_pace(self):
        st = self.svc.store
        st.run("DELETE FROM games")
        st.many("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                "VALUES(?, 'lib', 'nes', 'nes', ?, ?, ?, 0, 0)",
                [(f"lib/nes/{n}.nes", f"{n}.nes", f"Game {n}", f"game {n}") for n in range(15000)])
        w = self.svc.welcome()
        self.assertEqual(w["interval"], 1.0)
        self.assertEqual(w["estimate"]["requests"], 5700)
        self.assertEqual(w["estimate"]["says"], "about two hours")  # 2 to 2.5 h, measured
        self.svc.update_settings({"interval": 3})
        self.assertEqual(self.svc.welcome()["estimate"]["says"], "about seven hours")

    def test_past_the_daily_ceiling_the_reading_spreads_over_days(self):
        st = self.svc.store
        st.run("DELETE FROM games")
        st.many("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                "VALUES(?, 'lib', 'nes', 'nes', ?, ?, ?, 0, 0)",
                [(f"lib/nes/{n}.nes", f"{n}.nes", f"Game {n}", f"game {n}") for n in range(15000)])
        e = self.svc.welcome()["estimate"]
        self.assertEqual((e["days"], e["ceiling"]), (1, wclient.DAILY_CEILING))  # 5,700 fit in a day
        e = welcome.estimate(st, 1.0, ceiling=2000)
        self.assertEqual((e["requests"], e["days"], e["days_say"]), (5700, 3, "three"))
        self.assertEqual(e["says"], "about two hours")  # the reading itself; the days say when it ends

    def test_the_estimate_is_at_the_idle_pace(self):
        w = self.svc.welcome()
        self.assertEqual((w["interval"], w["active_pace"]), (1.0, wclient.ACTIVE_PACE))
        self.svc._client = wclient.Polite("ops@example.org", gate=wclient.Gate(),
                                          opener=lambda req, timeout: None)
        self.svc._client.gate.touch()  # someone is using the page right now
        self.assertEqual(self.svc.welcome()["estimate"], welcome.estimate(self.svc.store, 1.0))

    def test_a_library_partly_read_counts_only_what_is_left(self):
        st = self.svc.store
        st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', 0, 2)")
        st.many("INSERT INTO catalog(system, qid, label, enwiki, links) VALUES('gb', ?, ?, ?, 1)",
                [("Q1", "Comet Garden", "Comet Garden"), ("Q2", "The Orbit", "The Orbit")])
        st.many("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, ?, 'title', 0)",
                [("lib/gb/Comet Garden (World).gb", "Q1"), ("lib/gb/Orbit, The (USA).gb", "Q2")])
        st.run("INSERT INTO articles(title, fetched_at, checked_at) VALUES('Comet Garden', 0, 0)")
        st.run("INSERT INTO items(qid, fetched_at) VALUES('Q1', 0)")
        # The Orbit's article, its credits (a call of up to 50), and psx and segacd, whose catalogues
        # haven't been read: one game each at the measured rate, rounded up.
        self.assertEqual(welcome.history_requests(st), 1 + 1 + 2)

    def test_the_pictures_estimate_counts_only_kinds_switched_on(self):
        e = self.svc.welcome()["estimate"]
        self.assertEqual(e["picture_kinds"], ["title", "snap"])
        both = e["pictures"]
        self.assertGreater(both, 0)
        self.assertEqual(e["picture_seconds"], both * 2)  # one picture every two seconds
        self.svc.update_settings({"picture_kinds": ["box", "snap"]})
        self.assertEqual(self.svc.welcome()["estimate"]["pictures"], both // 2)
        self.svc.update_settings({"picture_kinds": ["box"]})
        e = self.svc.welcome()["estimate"]
        self.assertEqual((e["pictures"], e["picture_kinds"]), (0, []))

    def test_times_are_said_roughly(self):
        for seconds, says in ((30, "a minute or two"), (7 * 60, "about 5 minutes"), (23 * 60, "about 25 minutes"),
                              (70 * 60, "about an hour"), (2.2 * 3600, "about two hours"),
                              (20 * 3600, "about 20 hours"), (60 * 3600, "about two days")):
            self.assertEqual(welcome.rough(seconds), says)


class WelcomeServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")],
                                  host="127.0.0.1", port=0))
        library.save(self.svc.store, "lib", root / "lib")
        server.Handler.service = self.svc
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def test_opening_the_welcome_counts_as_someone_using_the_page(self):
        gate = wclient.Gate()
        self.svc._client = wclient.Polite("ops@example.org", gate=gate, opener=lambda req, timeout: None)
        idle = gate.active_at
        with urllib.request.urlopen(urllib.request.Request(self.base + "/api/welcome", headers={"X-Poll": "1"})):
            pass
        self.assertEqual(gate.active_at, idle)  # its redraw after a library read is the page's own
        with urllib.request.urlopen(self.base + "/api/welcome"):
            pass
        self.assertGreater(gate.active_at, time.monotonic() - 5)

    def test_the_page_reads_the_welcome_and_finishes_it_through_settings(self):
        with urllib.request.urlopen(self.base + "/api/welcome") as r:
            w = json.loads(r.read())
        self.assertFalse(w["setup_done"])
        self.assertEqual(w["picture_kinds"], ["box", "title", "snap"])
        req = urllib.request.Request(self.base + "/api/settings", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"first_systems": ["gb"], "picture_kinds": ["box"],
                                                      "setup_done": True}).encode())
        with urllib.request.urlopen(req) as r:
            s = json.loads(r.read())
        self.assertEqual((s["first_systems"], s["picture_kinds"], s["setup_done"]), (["gb"], ["box"], True))
        self.assertEqual(history.first_systems(self.svc.store), ["gb"])


if __name__ == "__main__":
    unittest.main()
