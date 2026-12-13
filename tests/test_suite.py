"""Rules the test files keep, so the suite passes the same on a slow runner as on a fast desk."""

import re
import unittest
from pathlib import Path

HERE = Path(__file__).parent


class SuiteTest(unittest.TestCase):
    def test_every_file_that_builds_a_service_imports_offline_first(self):
        # offline.py keeps tests off the network and closes each Service before its temporary
        # folder goes; a file run on its own gets neither unless it imports it.
        for f in sorted(HERE.glob("test_*.py")):
            text = f.read_text(encoding="utf-8")
            if f.name == Path(__file__).name or "Service(" not in text:
                continue
            first = re.search(r"(?m)^(import offline\b|from linernotes)", text)
            self.assertTrue(first and first.group(1).startswith("import offline"),
                            f"{f.name} builds a Service: import offline before linernotes")


if __name__ == "__main__":
    unittest.main()
