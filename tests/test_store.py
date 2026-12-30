"""The database's connections: kept open between calls, one caller at a time."""

import tempfile
import threading
import unittest
from pathlib import Path

from linernotes.store import IDLE, Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "x.sqlite")
        self.addCleanup(self.store.close)

    def test_a_write_that_fails_half_way_leaves_nothing_for_the_next_call(self):
        with self.assertRaises(RuntimeError):
            with self.store.connect() as db:
                db.execute("INSERT INTO settings(key, value) VALUES('half', '1')")
                raise RuntimeError("stopped")
        self.assertIsNone(self.store.setting("half"))
        self.store.set_setting("whole", 1)
        self.assertEqual([r["key"] for r in self.store.all("SELECT key FROM settings WHERE key IN ('half', 'whole')")], ["whole"])

    def test_every_thread_sees_what_was_last_written(self):
        wrong = []

        def work(n):
            for i in range(40):
                self.store.set_setting(f"t{n}", i)
                if self.store.setting(f"t{n}") != i:
                    wrong.append((n, i))
        threads = [threading.Thread(target=work, args=(n,)) for n in range(IDLE + 4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(wrong, [])
        self.assertLessEqual(len(self.store._idle), IDLE)

    def test_a_closed_store_still_answers_and_keeps_nothing_open(self):
        self.store.set_setting("a", 1)
        self.store.close()
        self.assertEqual(self.store.setting("a"), 1)
        self.assertEqual(self.store._idle, [])


if __name__ == "__main__":
    unittest.main()
