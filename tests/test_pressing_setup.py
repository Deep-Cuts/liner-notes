"""This month's pressing on the first run (docs/design/shared-data.md section 6, phase 6): setup's
screens read its index alone and say what it brings, the estimate counts only what it lacks, the
merge starts when setup ends (or on Leave for now) with no contact, and nothing published or the
host down falls back to today's estimate."""

import shutil
import tempfile
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (no downloads)
from test_app import wait_for
from test_pressing_fetch import GitHub, built, count
from test_pressing_fetch import tearDownModule  # noqa: F401  (the built pressing goes with this module too)
from linernotes import follow, pressing, welcome
from linernotes.app import Service
from linernotes.config import Config, Library


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "lib").mkdir()
        self.folder = root / "pressing"
        shutil.copytree(built(), self.folder)
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], host="127.0.0.1",
                                  port=0, pressings=str(self.folder)))
        self.svc.store.set_setting("setup_done", False)
        follow.set_picked(self.svc.store, ["gb"])

    def test_the_pace_screen_says_what_the_pressing_brings(self):
        p = self.svc.welcome()["pressing"]
        self.assertEqual(p["state"], "ready")
        self.assertEqual((p["tag"], p["month"]), ("2027-01", "January 2027"))
        self.assertEqual(p["covered"], ["gb"])
        self.assertEqual([s["short"] for s in p["systems"]], ["Game Boy"])
        index = pressing.read_index(self.folder)
        wanted = [f for f, _ in pressing.wanted(index, ["gb"])]
        self.assertEqual(p["bytes"], sum(f["bytes"] for f in wanted))
        self.assertEqual(p["says"], "a minute or two")
        # Nothing is merged before setup ends: the index alone was read.
        self.assertEqual(count(self.svc.store, "SELECT COUNT(*) AS n FROM catalog"), 0)
        self.assertEqual(self.svc.store.setting(pressing.FETCH), None)

    def test_the_estimate_counts_only_what_the_pressing_lacks(self):
        full = welcome.estimate(self.svc.store, 1.0)["requests"]
        lacks = welcome.estimate(self.svc.store, 1.0, pressed=["gb"])["requests"]
        self.assertGreater(full, 0)
        self.assertLess(lacks, full / 10)
        self.assertEqual(self.svc.welcome()["estimate"]["requests"], lacks)

    def test_nothing_published_and_the_host_down_keep_todays_estimate(self):
        self.svc.config.pressings = ""
        w = self.svc.welcome()  # offline.py answers 404: nothing published
        self.assertEqual(w["pressing"], {"state": "none"})
        self.assertEqual(w["estimate"]["requests"], welcome.estimate(self.svc.store, 1.0)["requests"])
        self.svc._peeked = (0.0, None, None)

        def down(url, timeout=None):
            raise OSError("no route to host")
        self.svc.pressing_fetch = down
        self.assertEqual(self.svc.welcome()["pressing"]["state"], "away")
        self.svc.config.pressings = "off"
        self.assertEqual(self.svc.welcome()["pressing"], {"state": "off"})

    def test_setup_is_asked_github_once_while_its_screens_go_by(self):
        host = GitHub(self.folder)
        self.svc.config.pressings = ""
        self.svc.pressing_fetch = host
        for _ in range(3):
            self.assertEqual(self.svc.welcome()["pressing"]["state"], "ready")
        self.assertEqual(host.urls, [pressing.URL])

    def test_leave_for_now_merges_the_pressing_with_no_contact(self):
        del self.svc._pressing_due
        self.assertEqual(self.svc.contact(), "")
        self.svc.start_pressing()
        job = wait_for(self.svc, "pressing")
        self.assertEqual(job["state"], "done")
        self.assertEqual(count(self.svc.store, "SELECT COUNT(*) AS n FROM catalog WHERE system = 'gb'"), 3)
        self.assertFalse(self.svc.store.setting("setup_done"))
        p = self.svc.welcome()["pressing"]
        self.assertEqual((p["state"], p["bytes"], p["files"]), ("ready", 0, 0))
        self.svc.start_pressing()  # merged: nothing to start
        self.assertEqual(len([j for j in self.svc.jobs.list() if j["name"] == "pressing"]), 1)

    def test_setup_ending_starts_the_merge(self):
        del self.svc._pressing_due
        self.svc.warm_spotlight = lambda: None
        self.svc.update_settings({"setup_done": True})
        wait_for(self.svc, "pressing")
        self.assertEqual(count(self.svc.store, "SELECT COUNT(*) AS n FROM catalog WHERE system = 'gb'"), 3)

    def test_the_jobs_line_counts_systems(self):
        lines = []
        del self.svc._pressing_due
        pressing.fetch(self.svc.store, str(self.folder), ["gb"], self.svc.config.data / "pressing", progress=lines.append)
        self.assertIn("Merging this month's pressing: what every system shares", lines)
        self.assertIn("Merging this month's pressing: Game Boy, 1 of 1", lines)
        self.assertEqual(pressing.merging({"system": "snes"}, ["nes", "snes", "gb"]),
                         "Merging this month's pressing: Super NES, 2 of 3")


if __name__ == "__main__":
    unittest.main()
