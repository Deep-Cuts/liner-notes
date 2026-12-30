"""The database's connections: kept open between calls, one caller at a time."""

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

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

    def test_a_database_from_before_the_catalogues_links_opens(self):
        path = Path(self.store.path).with_name("old.sqlite")
        db = sqlite3.connect(path)
        db.executescript("CREATE TABLE catalog(system TEXT, qid TEXT, label TEXT, aliases TEXT, year INTEGER, "
                         "enwiki TEXT, PRIMARY KEY(system, qid)); CREATE TABLE catalog_state(system TEXT PRIMARY KEY, "
                         "fetched_at REAL, count INTEGER); INSERT INTO catalog VALUES('gb', 'Q1', 'A', '[]', 1990, ''); "
                         "INSERT INTO catalog_state VALUES('gb', 5, 1);")
        db.close()
        store = Store(path)
        self.addCleanup(store.close)
        self.assertEqual(store.one("SELECT links, kind FROM catalog")["links"], 0)
        self.assertEqual(store.one("SELECT fetched_at FROM catalog_state")["fetched_at"], 0)  # read again

    def test_a_store_at_rest_is_one_file_that_can_be_put_back(self):
        path, copy = Path(self.store.path), Path(self.store.path).with_name("copy")
        self.store.set_setting("a", "backed up")
        self.store.rest()
        shutil.copyfile(path, copy)
        self.store.set_setting("a", "later")
        self.store.rest()
        shutil.copyfile(copy, path)
        self.assertEqual(self.store.setting("a"), "backed up")
        self.assertEqual(len(self.store._idle), 1)  # and connections are kept again

    def test_reading_ahead_reads_it_all_and_keeps_the_locks(self):
        self.store.many("INSERT INTO settings(key, value) VALUES(?, ?)", [(f"k{i}", "x" * 1000) for i in range(6000)])
        self.store.rest()  # all of it in the one file
        read, pread = [], os.pread

        def seen(fd, n, at):
            got = pread(fd, n, at)
            read.append((at, len(got)))
            return got
        with mock.patch.object(os, "pread", seen):
            for t in self.store.read_ahead():
                t.join()
        size, reached = os.path.getsize(self.store.path), 0
        for at, n in sorted(read):
            self.assertLessEqual(at, reached)
            reached = max(reached, at + n)
        self.assertEqual(reached, size)
        # A handle of ours closed on the file would drop the locks SQLite holds on it, and another
        # program could then take the database for its own: the shared lock on it is still ours.
        self.store.set_setting("a", 1)
        for t in self.store.read_ahead():
            t.join()
        took = subprocess.run([sys.executable, "-c", "import fcntl, sys; "
                               "fcntl.lockf(open(sys.argv[1], 'r+b'), fcntl.LOCK_EX | fcntl.LOCK_NB, 510, 0x40000002)",
                               self.store.path], capture_output=True, text=True)
        self.assertIn("BlockingIOError", took.stderr)

    def test_a_closed_store_still_answers_and_keeps_nothing_open(self):
        self.store.set_setting("a", 1)
        self.store.close()
        self.assertEqual(self.store.setting("a"), 1)
        self.assertEqual(self.store._idle, [])


if __name__ == "__main__":
    unittest.main()
