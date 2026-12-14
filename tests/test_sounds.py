import json
import tempfile
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import library, sounds, systems
from linernotes.app import Service
from linernotes.config import Config, Library
from test_library import make_library

COMET = "lib/gb/Comet Garden (World).gb"
ORBIT = "lib/gb/Orbit, The (USA).gb"
KINDS = {"synth", "pulse", "square", "triangle", "noise", "sample", "fm", "wave", "beeper", "software", "cd", "filter"}


class SoundsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")

    def test_every_chip_is_a_known_system_with_voices_the_page_can_draw(self):
        for sid, c in sounds.CHIPS.items():
            self.assertIsNotNone(systems.get(sid), sid)
            self.assertTrue(c["name"] and c["maker"] and c["text"] and 1970 < c["year"] < 2010, sid)
            for kind, n, text in c["voices"]:
                self.assertIn(kind, KINDS, sid)
                self.assertTrue(n >= 1 and text, sid)
            self.assertNotRegex(c["text"] + "".join(t for _, _, t in c["voices"]), "[–—]")

    def test_a_systems_page_tells_its_chip_and_who_wrote_for_it(self):
        for key, qid, composers in ((COMET, "Q1", ["Q500", "Q501"]), (ORBIT, "Q2", ["Q500"])):
            self.st.run("INSERT INTO items(qid, label, description, enwiki, facts, fetched_at) VALUES(?, ?, '', NULL, ?, ?)",
                        (qid, qid, json.dumps({"facts": {"P86": [{"id": c} for c in composers]}}), time.time()))
            self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, ?, 'title', 0)", (key, qid))
        self.st.run("INSERT INTO labels(qid, label, fetched_at) VALUES('Q500', 'Koji Kondo', 0), ('Q501', 'Kazumi Totaka', 0)")
        self.assertEqual(sounds.writers(self.st, "gb"), [{"qid": "Q500", "games": 2}, {"qid": "Q501", "games": 1}])
        snd = self.svc.machine("gb")["sound"]
        self.assertEqual(snd["name"], "Game Boy APU")
        self.assertEqual([v["kind"] for v in snd["voices"]], ["pulse", "wave", "noise"])
        self.assertEqual([(w["name"], w["games"]) for w in snd["writers"]], [("Koji Kondo", 2), ("Kazumi Totaka", 1)])
        music = self.svc.behind(COMET)["music"]
        self.assertEqual(music["chip"], {"name": "Game Boy APU", "system": "gb", "line": "Written for the Game Boy APU"})

    def test_a_machine_without_a_chip_has_no_sound(self):
        self.assertIsNone(sounds.chip("arcade"))
        self.assertNotIn("sound", self.svc.machine("arcade") or {})


if __name__ == "__main__":
    unittest.main()
