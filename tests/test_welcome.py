import contextlib
import dataclasses
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import art, history, library, systems, welcome
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store
from linernotes.web import server
from linernotes.wiki import client as wclient
from test_app import FakeNow, wait_for
from test_library import make_library


def unreachable(*args, **kwargs):
    raise OSError("no network in tests")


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
        key = "lib/gb/Comet Garden (World).gb"
        cases = {
            "a library read by an earlier version": ((), {}),
            "a contact saved on Settings": ((), {"contact": "me@example.org"}),
            "a pace chosen on Settings": ((), {"interval": 2.0}),
            "automatic history switched off": ((), {"auto_history": False}),
            "games matched": ((f"INSERT INTO matches(key, qid, method, matched_at) VALUES('{key}', 'Q1', 'title', 0)",), {}),
            "credits read": (("INSERT INTO items(qid, fetched_at) VALUES('Q1', 0)",), {}),
            "an article read": (("INSERT INTO articles(title, fetched_at, checked_at) VALUES('Tennis for Two', 0, 0)",), {}),
            "a catalogue read": (("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', 0, 0)",), {}),
            "a picture fetched": ((f"INSERT INTO art(key, kind, file, tried_at) VALUES('{key}', 'title', 'x.png', 0)",), {}),
            "a page opened": ((f"INSERT INTO opened(key, at) VALUES('{key}', 0)",), {}),
            "a device": (("INSERT INTO devices(name, host, added_at) VALUES('Pocket', '192.0.2.1', 0)",), {}),
            "an event logged": (("INSERT INTO events(at, kind, message) VALUES(0, 'library', 'Library read')",), {}),
        }
        for why, (sql, settings) in cases.items():
            with self.subTest(why):
                self.cfg.db.unlink(missing_ok=True)
                self.old_install(*sql, **settings)
                svc = Service(self.cfg)
                self.assertTrue(svc.settings()["setup_done"])
                self.assertTrue(svc.home()["setup_done"])

    def test_an_empty_database_is_new_whatever_the_server_sets(self):
        self.cfg.contact = "docker@example.org"  # LINER_NOTES_CONTACT on a fresh container
        svc = Service(self.cfg)
        self.assertFalse(svc.settings()["setup_done"])
        self.assertTrue(svc.welcome()["contact_from_server"])

    def test_a_library_with_a_contact_from_the_server_and_a_sync_that_failed_is_in_use(self):
        st = self.old_install("INSERT INTO wiki_failures(kind, key, tries, retry_at, error) "
                              "VALUES('catalog', 'gb', 1, 0, 'timed out')")
        st.log("history", "Catalogue for Game Boy failed: timed out")
        self.cfg.contact = "me@example.org"
        self.assertTrue(Service(self.cfg).settings()["setup_done"])

    def test_a_library_with_fetched_pictures_and_no_contact_is_in_use(self):
        self.old_install("INSERT INTO art(key, kind, file, via, tried_at) "
                         "VALUES('lib/gb/Comet Garden (World).gb', 'title', 'gb/title/x.png', '', 0)")
        svc = Service(self.cfg)
        self.assertEqual(svc.contact(), "")
        self.assertTrue(svc.settings()["setup_done"])

    def test_the_answer_is_kept_once_given(self):
        svc = Service(self.cfg)
        # During the welcome the new install saves a contact, and its library is read.
        svc.update_settings({"contact": "me@example.org", "during_setup": True})
        library.save(svc.store, "lib", self.lib)
        self.assertFalse(Service(self.cfg).settings()["setup_done"])  # a restart doesn't skip the rest
        svc.update_settings({"setup_done": True})
        self.assertTrue(Service(self.cfg).settings()["setup_done"])
        self.assertFalse(svc.update_settings({"setup_done": False})["setup_done"])

    def test_setup_done_takes_only_true_or_false(self):
        svc = Service(self.cfg)
        for bad in ("false", "no", 0, 1, None, [True]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                svc.update_settings({"setup_done": bad, "interval": 5})
        self.assertFalse(svc.settings()["setup_done"])
        self.assertEqual(svc.settings()["interval"], 1.0)  # a refused body changes nothing

    def test_a_contact_saved_on_settings_finishes_setup(self):
        svc = Service(self.cfg)
        svc.update_settings({"contact": ""})
        self.assertFalse(svc.settings()["setup_done"])  # clearing it is not setting up
        svc.update_settings({"contact": "me@example.org", "during_setup": True})
        self.assertFalse(svc.settings()["setup_done"])  # the welcome's own screen: its last one ends it
        self.assertTrue(svc.update_settings({"contact": "me@example.org"})["setup_done"])
        self.assertFalse(svc.badges()["setup"])

    def test_the_contact_is_plain_ascii_and_not_too_long(self):
        svc = Service(self.cfg)
        for bad in ("j\u00f6rg@example.org", "\u5c71\u7530@example.jp", "me\u00a0@example.org", "a" * 190 + "@example.org"):
            with self.assertRaises(ValueError, msg=bad) as caught:
                svc.update_settings({"contact": bad})
            self.assertIn("plain letters", str(caught.exception))
        self.assertEqual(svc.contact(), "")
        self.assertFalse(svc.settings()["setup_done"])
        ok = "User:Somebody; me@example.org"
        self.assertEqual(svc.update_settings({"contact": ok})["contact"], ok)

    def test_null_is_refused_for_first_systems_and_picture_kinds(self):
        svc = Service(self.cfg)
        svc.update_settings({"first_systems": ["gb"], "picture_kinds": ["box"]})
        for key in ("first_systems", "picture_kinds"):
            with self.assertRaises(ValueError, msg=key):
                svc.update_settings({key: None})
        s = svc.settings()
        self.assertEqual((s["first_systems"], s["picture_kinds"]), (["gb"], ["box"]))
        s = svc.update_settings({"first_systems": [], "picture_kinds": []})
        self.assertEqual((s["first_systems"], s["picture_kinds"]), ([], []))

    def test_the_schedule_reads_nothing_from_the_web_until_setup_is_done(self):
        svc = Service(self.cfg)
        library.save(svc.store, "lib", self.lib)
        svc.update_settings({"contact": "me@example.org", "during_setup": True})
        self.assertTrue(svc.badges()["setup"])  # the rail says so on every page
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

    def test_a_sync_that_runs_to_its_end_finishes_setup(self):
        svc = Service(self.cfg)
        library.save(svc.store, "lib", self.lib)
        self.cfg.contact = "me@example.org"
        fake = FakeNow()
        svc.client = lambda: fake
        svc.boxart_fetch = unreachable
        job = svc.sync_history(["gb"])
        wait_for(svc, "history")
        self.assertEqual(job.state, "done", job.error)
        self.assertTrue(svc.settings()["setup_done"])
        self.assertTrue(Service(self.cfg).settings()["setup_done"])

    def test_a_sync_that_stops_short_leaves_setup_as_it_was(self):
        svc = Service(self.cfg)
        library.save(svc.store, "lib", self.lib)
        self.cfg.contact = "me@example.org"
        fake = FakeNow()
        fake.go.clear()  # hold the first request
        svc.client = lambda: fake
        job = svc.sync_history(["gb"])
        svc.jobs.cancel(job.id)
        fake.go.set()
        wait_for(svc, "history")
        self.assertNotEqual(job.state, "done")
        self.assertFalse(svc.settings()["setup_done"])

    def test_a_sync_from_the_command_line_finishes_setup_for_the_next_serve(self):
        from linernotes import __main__ as cli, boxart, config as configmod
        Service(self.cfg)  # the first start: an empty database, a new install
        library.save(Store(self.cfg.db), "lib", self.lib)
        self.cfg.contact = "me@example.org"
        fake = FakeNow()
        with mock.patch.object(configmod, "load", return_value=self.cfg), \
                mock.patch.object(Service, "client", lambda svc: fake), \
                mock.patch.object(boxart, "fetch_json", unreachable), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["sync", "gb"]), 0)
        self.assertTrue(Service(self.cfg).settings()["setup_done"])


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

    def test_a_known_system_with_no_wikidata_platform_is_left_out_and_costs_nothing(self):
        known = systems.get

        def without_platforms(sid):
            s = known(sid)
            return dataclasses.replace(s, platforms=()) if s and s.id == "psx" else s
        before = welcome.history_requests(self.svc.store)
        with mock.patch.object(systems, "get", without_platforms):
            self.assertEqual([s["id"] for s in self.svc.welcome()["systems"]], ["gb", "segacd"])
            self.assertEqual(welcome.history_requests(self.svc.store), before - 1)  # psx's one game
            self.assertEqual(welcome.readable_games(self.svc.store), 3)

    def test_an_empty_or_unreadable_library_has_nothing_to_read(self):
        st = self.svc.store
        self.assertEqual(self.svc.welcome()["estimate"]["readable"], 4)
        st.run("UPDATE games SET system = 'nosuchthing'")
        e = self.svc.welcome()["estimate"]
        self.assertEqual((e["requests"], e["readable"]), (0, 0))
        st.run("DELETE FROM games")
        w = self.svc.welcome()
        self.assertEqual((w["counts"]["games"], w["estimate"]["requests"], w["estimate"]["says"]), (0, 0, "no time"))

    def test_the_estimate_follows_the_configured_pace(self):
        st = self.svc.store
        st.run("DELETE FROM games")
        st.many("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                "VALUES(?, 'lib', 'nes', 'nes', ?, ?, ?, 0, 0)",
                [(f"lib/nes/{n}.nes", f"{n}.nes", f"Game {n}", f"game {n}") for n in range(15000)])
        w = self.svc.welcome()
        self.assertEqual(w["interval"], 1.0)
        self.assertEqual(w["estimate"]["requests"], 5700)
        self.assertEqual(w["estimate"]["says"], "about 2 hours")  # 2 to 2.5 h, measured
        self.svc.update_settings({"interval": 3})
        self.assertEqual(self.svc.welcome()["estimate"]["says"], "about 7 hours")

    def test_past_the_daily_ceiling_the_reading_spreads_over_days(self):
        st = self.svc.store
        st.run("DELETE FROM games")
        st.many("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                "VALUES(?, 'lib', 'nes', 'nes', ?, ?, ?, 0, 0)",
                [(f"lib/nes/{n}.nes", f"{n}.nes", f"Game {n}", f"game {n}") for n in range(15000)])
        e = self.svc.welcome()["estimate"]
        self.assertEqual((e["days"], e["ceiling"]), (1, wclient.DAILY_CEILING))  # 5,700 fit in a day
        e = welcome.estimate(st, 1.0, ceiling=2000)
        self.assertEqual((e["requests"], e["days"], e["ceiling_days"]), (5700, 3, 3))
        self.assertEqual(e["says"], "about 2 hours")  # the reading itself; the days say when it ends
        # A slow pace can take longer than the ceiling allows for: then the length decides the days.
        e = welcome.estimate(st, 30.0)  # 5,700 x 30 s x 1.4 = 2.8 days
        self.assertEqual((e["days"], e["ceiling_days"], e["says"]), (3, 1, "about 3 days"))
        e = welcome.estimate(st, 30.0, ceiling=1000)
        self.assertEqual((e["days"], e["ceiling_days"]), (6, 6))

    def test_the_systems_read_first_have_an_estimate_of_their_own(self):
        st = self.svc.store
        st.run("DELETE FROM games")
        rows = [(f"lib/nes/{n}.nes", "nes", f"{n}.nes", f"Game {n}", f"game {n}") for n in range(1500)]
        rows += [(f"lib/snes/{n}.sfc", "snes", f"{n}.sfc", f"Game {n}", f"game {n}") for n in range(13500)]
        st.many("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                "VALUES(?, 'lib', ?, ?, ?, ?, ?, 0, 0)", [(k, s, s, p, n, sn) for k, s, p, n, sn in rows])
        self.assertEqual(self.svc.welcome()["estimate"]["first"], {"systems": [], "requests": 0, "says": "no time"})
        self.svc.update_settings({"first_systems": ["nes", "gb"]})
        w = self.svc.welcome()
        self.assertEqual(w["first_systems"], ["nes", "gb"])  # in the order chosen
        self.assertEqual(w["estimate"]["first"], {"systems": ["nes", "gb"], "requests": 570, "says": "about 15 minutes"})
        self.assertEqual(w["estimate"]["requests"], 5700)

    def test_systems_sit_in_eras_under_names_short_enough_for_a_tile(self):
        era = {s["id"]: (s["era"], s["short"]) for s in self.svc.welcome()["systems"]}
        self.assertEqual(era, {"gb": ("pocket", "Game Boy"), "psx": ("3d", "PlayStation"), "segacd": ("16bit", "Sega CD")})
        for sid, want in {"nes": "8bit", "atari2600": "early", "arcade": "early", "zxspectrum": "computers",
                          "sega32x": "16bit", "jaguar": "3d", "lynx": "pocket", "xbox": "3d",
                          "wii": "hd", "ps3": "hd", "nds": "pocket", "vita": "pocket"}.items():
            self.assertEqual(welcome.era(systems.get(sid)), want, sid)
        self.assertEqual(welcome.tile_name(systems.get("megadrive")), "Mega Drive")
        self.assertEqual([e["id"] for e in self.svc.welcome()["eras"]], [i for i, _ in welcome.ERAS])

    def test_the_contact_screen_shows_the_real_user_agent(self):
        w = self.svc.welcome()
        self.assertEqual(w["user_agent"], wclient.user_agent("you@example.org"))
        self.assertIn(w["example_contact"], w["user_agent"])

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
        for seconds, says in ((0, "no time"), (30, "a minute or two"), (7 * 60, "about 5 minutes"),
                              (23 * 60, "about 25 minutes"), (2950, "about 50 minutes"), (70 * 60, "about an hour"),
                              (5399, "about an hour"), (5400, "about 2 hours"), (2.2 * 3600, "about 2 hours"),
                              (20 * 3600, "about 20 hours"), (129599, "about 2 days"), (60 * 3600, "about 2 days"),
                              (15 * 86400, "about 15 days")):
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
