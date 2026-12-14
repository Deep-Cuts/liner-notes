import tempfile
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import library, screens, systems
from linernotes.app import Service
from linernotes.config import Config, Library
from test_library import make_library


class ScreensTest(unittest.TestCase):
    def test_every_screen_is_a_known_system_with_a_palette_the_page_can_draw(self):
        for sid, s in screens.SCREENS.items():
            self.assertIsNotNone(systems.get(sid), sid)
            self.assertTrue(s["res"] and s["sprites"] and s["trick"] and s["text"], sid)
            self.assertLessEqual(s["colours"], s["palette"], sid)
            d = s["draw"]
            self.assertEqual(len(d), 1, sid)
            if "rgb" in d:
                self.assertEqual(2 ** sum(d["rgb"]), s["palette"], sid)
            if "list" in d:
                self.assertEqual(len(d["list"]), s["palette"], sid)
                self.assertTrue(all(len(c) == 7 and c.startswith("#") for c in d["list"]), sid)
            self.assertNotRegex(s["text"] + s["trick"], "[–—]")

    def test_a_systems_page_tells_its_screen(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_library(root / "lib")
            svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
            library.save(svc.store, "lib", root / "lib")
            scr = svc.machine("gb")["screen"]
            self.assertEqual((scr["res"], scr["colours"], scr["trick"]), ("160 × 144", 4, "Four greens"))
            self.assertNotIn("screen", svc.machine("arcade") or {})


if __name__ == "__main__":
    unittest.main()
