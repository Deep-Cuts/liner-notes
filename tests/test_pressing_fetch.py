"""Fetching the monthly pressing (pressing.fetch, docs/design/shared-data.md sections 4 and 6): a
pressing built with press build from the Game Boy's fixtures, read from a folder and from a fake
GitHub serving that folder's files. Only the files of followed systems and shared are downloaded,
each checked against its sha256; nothing published is quiet; trouble is said once and waited out;
withdrawn rows go only while they are still the pressing's."""

import datetime
import gzip
import hashlib
import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import offline  # noqa: F401  (no downloads)
import test_pressbuild
from linernotes import adult, boxart, follow, pressbuild, pressing
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store

TAG = "2027-01"
RELEASE = f"https://github.com/Deep-Cuts/pressings/releases/download/{TAG}/"


def built() -> Path:
    """The Game Boy's pressing, as press build writes it from test_pressbuild's fake sources."""
    global _BUILT
    if _BUILT is None or not _BUILT.is_dir():  # another module's teardown may have taken it
        tmp = tempfile.mkdtemp(prefix="pressing-fetch-")
        _BUILT = Path(tmp) / TAG
        wiki = test_pressbuild.Wiki()
        with wiki.on():
            pressbuild.build(_BUILT, ["gb"], wiki, test_pressbuild.GitHub(), boxart.Gate(), tag=TAG)
    return _BUILT


_BUILT = None


def tearDownModule():
    if _BUILT is not None:
        shutil.rmtree(_BUILT.parent, ignore_errors=True)


class GitHub:
    """github.com serving a pressing folder as the latest release; `published` False answers 404."""

    def __init__(self, folder: Path, published: bool = True):
        self.folder, self.published, self.urls = folder, published, []

    def __call__(self, url, timeout=None):
        self.urls.append(url)
        if self.published and url == pressing.URL:
            return (self.folder / "index.json").read_bytes()
        if self.published and url.startswith(RELEASE) and (self.folder / url[len(RELEASE):]).is_file():
            return (self.folder / url[len(RELEASE):]).read_bytes()
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)


def count(store, sql, args=()) -> int:
    return store.one(sql, args)["n"]


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.folder = self.root / "pressing"
        shutil.copytree(built(), self.folder)
        self.downloads = self.root / "data" / "pressing"
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)

    def fetch(self, value="", followed=("gb",), host=None, now=None):
        return pressing.fetch(self.store, value, list(followed), self.downloads, host, boxart.Gate(), now=now)

    def events(self) -> list[str]:
        return [r["message"] for r in self.store.all("SELECT message FROM events WHERE kind = 'pressing'")]

    def test_the_latest_release_is_read_and_only_the_wanted_files_come(self):
        host = GitHub(self.folder)
        out = self.fetch(host=host)
        self.assertEqual(out["systems"], ["gb"])
        self.assertEqual(host.urls, [pressing.URL, RELEASE + "shared.jsonl.gz", RELEASE + "gb.jsonl.gz",
                                     RELEASE + "gb.articles.jsonl.gz"])
        self.assertEqual(count(self.store, "SELECT COUNT(*) AS n FROM catalog WHERE system = 'gb'"), 3)
        self.assertEqual(count(self.store, "SELECT COUNT(*) AS n FROM dumps WHERE system = 'gb'"), 9)
        self.assertEqual(count(self.store, "SELECT COUNT(*) AS n FROM articles WHERE title = 'Lantern Moth'"), 1)
        # What came from it is noted, and no download is left behind.
        self.assertEqual(self.store.one("SELECT tag FROM pressed WHERE kind = 'article' AND key = 'Lantern Moth'"),
                         {"tag": TAG})
        self.assertTrue(self.store.one("SELECT 1 AS x FROM pressed WHERE kind = 'catalog' AND key = 'gb'"))
        self.assertEqual(sorted(p.name for p in self.downloads.iterdir()), ["index.json"])
        # Read again before the next month's turn: not due, and nothing new would come anyway.
        self.assertFalse(pressing.due(self.store, "", ["gb"]))
        host.urls.clear()
        again = self.fetch(host=host)
        self.assertEqual(host.urls, [pressing.URL])
        self.assertTrue(all(r.get("already") for r in again["files"]))

    def test_a_system_no_one_follows_is_not_downloaded(self):
        host = GitHub(self.folder)
        self.fetch(followed=(), host=host)
        self.assertEqual(host.urls, [pressing.URL, RELEASE + "shared.jsonl.gz"])
        self.assertEqual(count(self.store, "SELECT COUNT(*) AS n FROM catalog"), 0)
        # Following it after: the pressing just read brings it, without waiting for the month.
        self.assertTrue(pressing.due(self.store, "", ["gb"]))
        self.assertFalse(pressing.due(self.store, "", []))

    def test_a_folder_is_merged_where_it_is(self):
        out = self.fetch(value=str(self.folder), host=GitHub(self.folder, published=False))
        self.assertEqual(out["systems"], ["gb"])
        self.assertFalse(self.downloads.exists())
        self.assertEqual(count(self.store, "SELECT COUNT(*) AS n FROM catalog WHERE system = 'gb'"), 3)

    def test_nothing_published_is_quiet_and_asked_again_next_month(self):
        host = GitHub(self.folder, published=False)
        now = datetime.datetime(2026, 12, 15, 22, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(self.fetch(host=host, now=now), {"published": False})
        self.assertEqual(host.urls, [pressing.URL])
        self.assertEqual(self.events(), [])
        self.assertIsNone(self.store.one("SELECT 1 AS x FROM wiki_failures"))
        self.assertFalse(pressing.due(self.store, "", ["gb"], now=now + 86400))
        turn = pressing.next_check(self.store.setting(pressing.FETCH))
        when = datetime.datetime.fromtimestamp(turn, datetime.timezone.utc)
        self.assertEqual((when.year, when.month), (2027, 1))
        self.assertIn(when.day, (3, 4, 5, 6))
        self.assertTrue(pressing.due(self.store, "", ["gb"], now=turn))

    def test_a_bad_file_is_refused_said_once_and_waited_out(self):
        (self.folder / "gb.jsonl.gz").write_bytes(gzip.compress(b'{"pressing": 1}\n'))
        host = GitHub(self.folder)
        out = self.fetch(host=host)
        self.assertIn("sha256", out["error"])
        self.assertEqual(count(self.store, "SELECT COUNT(*) AS n FROM catalog"), 0)
        self.assertTrue(self.store.one("SELECT 1 AS x FROM gems"))  # shared came first and stays merged
        self.assertIn(RELEASE + "gb.articles.jsonl.gz", host.urls)  # one bad file holds back no other
        self.assertEqual(len(self.events()), 3)  # what merged, then the trouble
        self.assertFalse(pressing.due(self.store, "", ["gb"]))  # waiting
        self.store.run("UPDATE wiki_failures SET retry_at = 0 WHERE kind = ?", (pressing.FAILED,))
        self.assertTrue(pressing.due(self.store, "", ["gb"]))
        host = GitHub(self.folder)
        self.fetch(host=host)
        self.assertNotIn(RELEASE + "shared.jsonl.gz", host.urls)  # merged already
        self.assertEqual(len(self.events()), 3)  # said once
        self.assertEqual(self.store.one("SELECT tries FROM wiki_failures WHERE kind = ?", (pressing.FAILED,)),
                         {"tries": 2})

    def test_github_down_waits_and_the_install_reads_for_itself(self):
        def down(url, timeout=None):
            raise urllib.error.URLError("no network")
        out = self.fetch(host=down)
        self.assertIn("no network", out["error"])
        self.assertEqual(len(self.events()), 1)
        retry = self.store.one("SELECT retry_at FROM wiki_failures WHERE kind = ?", (pressing.FAILED,))["retry_at"]
        self.assertLess(retry, time.time() + 3600)  # trouble that passes: minutes, not days
        self.assertEqual(self.store.setting(pressing.FETCH, {}), {})

    def test_off_reads_nothing(self):
        host = GitHub(self.folder)
        self.assertIsNone(self.fetch(value="off", host=host))
        self.assertFalse(pressing.due(self.store, "off", ["gb"]))
        self.assertEqual(host.urls, [])

    def test_a_newer_format_is_said_and_left_for_next_month(self):
        index = json.loads((self.folder / "index.json").read_text())
        index["pressing"] = pressing.FORMAT + 1
        (self.folder / "index.json").write_text(json.dumps(index))
        out = self.fetch(host=GitHub(self.folder))
        self.assertIn("newer Liner Notes", out["error"])
        self.assertIsNone(self.store.one("SELECT 1 AS x FROM wiki_failures"))
        self.assertFalse(pressing.due(self.store, "", ["gb"]))
        with mock.patch.object(pressing, "__version__", "99.0"):  # updated since: looked at again
            self.assertTrue(pressing.due(self.store, "", ["gb"]))

    def test_stop_for_now_stops_a_merge_between_files(self):
        stop = threading.Event()
        stop.set()
        out = pressing.fetch(self.store, str(self.folder), ["gb"], self.downloads, stop=stop)
        self.assertEqual(out, {"stopped": True, "files": []})
        self.assertTrue(pressing.due(self.store, str(self.folder), ["gb"]))

    def test_a_merge_brings_no_hidden_adult_game_back(self):
        s = self.store
        for key, name in (("lib/gb/n.gb", "Naughty Moth"), ("lib/gb/l.gb", "Lewd Moth")):
            s.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                  "VALUES(?, 'lib', 'gb', 'gb', ?, ?, ?, 1, 1)", (key, key[7:], name, name.lower()))
        s.run("INSERT INTO catalog(system, qid, label, aliases) VALUES('gb', 'Q666', 'Naughty Moth', '[\"Naughty Moth\"]')")
        s.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', 1, 1)")
        s.run("INSERT INTO matches(key, qid, method, matched_at) VALUES('lib/gb/n.gb', 'Q666', 'title', 1)")
        s.run("INSERT INTO items(qid, facts, fetched_at) VALUES('Q666', ?, 1)",
              (json.dumps({"facts": {"P136": [{"id": "Q999"}]}}),))
        s.run("INSERT INTO labels(qid, label, fetched_at) VALUES('Q999', ?, 1)", (min(adult.ADULT_LABELS),))
        t = s.insert("INSERT INTO titles(system, grp, name, sort_name, genre, seen_at) "
                     "VALUES('gb', 'Lewd Moth', 'Lewd Moth', 'lewd moth', 'Adult', 1)")
        s.run("INSERT INTO dumps(system, sha1, name, title, grp, source) VALUES('gb', ?, 'Lewd Moth (USA)', ?, 'Lewd Moth', 'no-intro')", ("e" * 40, t))
        s.run("INSERT INTO cartridge(key, sha1) VALUES('lib/gb/l.gb', ?)", ("e" * 40,))

        def hidden():
            adult.rebuild(s)
            return {r["id"] for r in s.all("SELECT id FROM adult WHERE kind = 'game'")}
        self.assertEqual(hidden(), {"lib/gb/n.gb", "lib/gb/l.gb"})
        self.leave_out("Q666", "Lewd Moth")
        self.fetch(value=str(self.folder))
        self.assertGreater(count(s, "SELECT COUNT(*) AS n FROM catalog"), 1)
        self.assertGreater(count(s, "SELECT COUNT(*) AS n FROM dumps"), 1)
        self.assertEqual(hidden(), {"lib/gb/n.gb", "lib/gb/l.gb"})

    def leave_out(self, *games):
        """The pressing as one that knew these games for adult, and says so."""
        index = json.loads((self.folder / "index.json").read_text())
        index["withheld"]["gb"] = " ".join(map(pressing._left, games))
        (self.folder / "index.json").write_text(json.dumps(index))

    def test_a_merge_keeps_what_it_leaves_out_and_nothing_else_it_lacks(self):
        s = self.store
        for qid, name in (("Q666", "Naughty Moth"), ("Q667", "Merged Moth")):  # the second under a new item since
            s.run("INSERT INTO catalog(system, qid, label, aliases) VALUES('gb', ?, ?, ?)", (qid, name, json.dumps([name])))
            s.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                  "VALUES(?, 'lib', 'gb', 'gb', ?, ?, ?, 1, 1)", (f"lib/gb/{qid}", qid, name, name.lower()))
            s.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, ?, 'title', 1)", (f"lib/gb/{qid}", qid))
        s.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', 1, 2)")
        s.run("INSERT INTO adult(kind, system, id, source) VALUES('qid', 'gb', 'Q667', 'wikidata')")
        self.leave_out("Q666")  # "not adult" by the owner's word, or not known here for it: no mark
        self.fetch(value=str(self.folder))
        self.assertEqual({r["qid"] for r in s.all("SELECT qid FROM catalog WHERE qid IN ('Q666', 'Q667')")}, {"Q666"})
        self.assertEqual(s.one("SELECT qid FROM matches WHERE key = 'lib/gb/Q666'"), {"qid": "Q666"})

    def test_a_sign_in_page_is_not_taken_for_a_pressing(self):
        (self.folder / "index.json").write_text("<html>Sign in</html>")
        self.fetch(host=GitHub(self.folder))
        self.assertTrue(self.store.one("SELECT 1 AS x FROM wiki_failures WHERE kind = ?", (pressing.FAILED,)))
        self.assertEqual(self.store.setting(pressing.FETCH, {}), {})  # not read this month

    def test_a_merge_stopped_part_way_joins_what_it_merged_next_time(self):
        whole = Store(":memory:")
        self.addCleanup(whole._memory.close)
        for s in (whole, self.store):
            s.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                  "SELECT 'lib/gb/a', 'lib', 'gb', 'gb', 'a.gb', 'Lantern Moth', 'lantern moth', 1, 1")
        pressing.fetch(whole, str(self.folder), ["gb"], self.downloads)
        matched = "SELECT qid FROM matches"
        self.assertTrue(whole.one(matched)["qid"])
        self.fetch(value=str(self.folder), followed=())  # this month's turn: the system is followed after it
        with mock.patch.object(pressing, "settle_merged", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):  # a restart between the last file and the joins
                pressing.fetch(self.store, str(self.folder), ["gb"], self.downloads)
        self.assertIsNone(self.store.one(matched))
        self.assertTrue(pressing.due(self.store, str(self.folder), ["gb"]))
        pressing.fetch(self.store, str(self.folder), ["gb"], self.downloads)
        self.assertEqual(self.store.one(matched), whole.one(matched))
        self.assertFalse(pressing.due(self.store, str(self.folder), ["gb"]))

    def withdraw(self, entries):
        index = json.loads((self.folder / "index.json").read_text())
        index["withdrawn"] = entries
        (self.folder / "index.json").write_text(json.dumps(index))

    def test_a_withdrawn_row_goes_only_while_it_is_the_pressings(self):
        self.fetch(value=str(self.folder))
        self.store.run("UPDATE articles SET revid = revid + 1 WHERE title = '1992 in video games'")  # read here since
        self.withdraw([{"kind": "article", "key": "Lantern Moth", "day": "2027-01-04", "ref": "#3"},
                       {"kind": "article", "key": "1992 in video games", "day": "2027-01-04", "ref": "#4"},
                       {"kind": "item", "key": "Q2", "system": "gb", "day": "2027-01-04", "ref": "#5"}])
        self.assertEqual(pressing.withdraw(self.store, pressing.read_index(self.folder)), 3)
        self.assertIsNone(self.store.one("SELECT 1 AS x FROM articles WHERE title = 'Lantern Moth'"))
        self.assertTrue(self.store.one("SELECT 1 AS x FROM articles WHERE title = '1992 in video games'"))
        self.assertIsNone(self.store.one("SELECT 1 AS x FROM items WHERE qid = 'Q2'"))
        self.assertIsNone(self.store.one("SELECT 1 AS x FROM catalog WHERE qid = 'Q2'"))
        self.assertTrue(self.store.one("SELECT 1 AS x FROM catalog WHERE qid = 'Q1'"))


class WantedTest(unittest.TestCase):
    def index(self, *systems_):
        files = [{"name": "shared.jsonl.gz", "system": None, "part": "shared", "sha256": "0" * 64}]
        for s in systems_:
            files += [{"name": f"{s}.jsonl.gz", "system": s, "part": "data", "sha256": "1" * 64},
                      {"name": f"{s}.articles.jsonl.gz", "system": s, "part": "articles", "sha256": "2" * 64}]
        return {"tag": TAG, "files": files}

    def test_shared_then_each_followed_system_then_mames_lists(self):
        got = [(f["name"], lists) for f, lists in pressing.wanted(self.index("nes", "gb", "arcade", "neogeo"),
                                                                   ["gb", "neogeo"])]
        self.assertEqual(got, [("shared.jsonl.gz", False), ("gb.jsonl.gz", False), ("gb.articles.jsonl.gz", False),
                               ("neogeo.jsonl.gz", False), ("neogeo.articles.jsonl.gz", False),
                               ("arcade.jsonl.gz", True)])

    def test_the_source(self):
        self.assertEqual(pressing.source(""), pressing.URL)
        self.assertIsNone(pressing.source("off"))
        self.assertEqual(pressing.source("https://mirror.example/pressings"), "https://mirror.example/pressings/index.json")
        self.assertEqual(pressing.source("/srv/pressing"), Path("/srv/pressing"))
        self.assertEqual(pressing.file_url(pressing.URL, TAG, "nes.jsonl.gz"), RELEASE + "nes.jsonl.gz")
        self.assertEqual(pressing.file_url("https://mirror.example/p/index.json", TAG, "nes.jsonl.gz"),
                         "https://mirror.example/p/nes.jsonl.gz")

    def test_the_monthly_turn(self):
        def at(*a):
            return datetime.datetime(*a, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(pressing.next_check({}), 0.0)
        self.assertEqual(pressing.next_check({"at": at(2027, 1, 2), "day": 5, "hour": 7}), at(2027, 1, 5, 7))
        self.assertEqual(pressing.next_check({"at": at(2027, 1, 5, 8), "day": 5, "hour": 7}), at(2027, 2, 5, 7))
        self.assertEqual(pressing.next_check({"at": at(2027, 12, 20), "day": 3, "hour": 0}), at(2028, 1, 3))


class ServiceTest(unittest.TestCase):
    """The names job reads the pressing first; tests never find it due unless they ask (offline.py)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "lib").mkdir()
        self.folder = root / "pressing"
        shutil.copytree(built(), self.folder)
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], host="127.0.0.1",
                                  port=0, pressings=str(self.folder)))

    def test_the_names_job_merges_the_pressing_of_the_systems_followed(self):
        self.assertIsNone(self.svc.refresh_pressing())  # never due in tests
        del self.svc._pressing_due
        follow.set_picked(self.svc.store, ["gb"])
        self.assertTrue(self.svc._names_due())
        out = self.svc.refresh_pressing()
        self.assertEqual(out["systems"], ["gb"])
        self.assertEqual(count(self.svc.store, "SELECT COUNT(*) AS n FROM catalog WHERE system = 'gb'"), 3)
        self.assertFalse(self.svc._pressing_due())
        self.assertIsNone(self.svc.refresh_pressing())

    def test_nothing_published_leaves_the_install_as_it_was(self):
        del self.svc._pressing_due
        self.svc.config.pressings = ""
        follow.set_picked(self.svc.store, ["gb"])
        self.assertEqual(self.svc.refresh_pressing(), {"published": False})  # offline.py answers 404
        self.assertEqual(count(self.svc.store, "SELECT COUNT(*) AS n FROM catalog"), 0)
        self.assertEqual(count(self.svc.store, "SELECT COUNT(*) AS n FROM events WHERE kind = 'pressing'"), 0)
        self.assertFalse(self.svc._pressing_due())

    def test_what_a_stopped_merge_owes_is_joined_with_no_index_to_read(self):
        del self.svc._pressing_due
        s = self.svc.store
        follow.set_picked(s, ["gb"])
        s.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
              "VALUES('lib/gb/a', 'lib', 'gb', 'gb', 'a.gb', 'Lantern Moth', 'lantern moth', 1, 1)")
        with mock.patch.object(pressing, "settle_merged", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.svc.refresh_pressing()
        self.svc.config.pressings = ""  # and now nothing is published where it looks
        self.svc.refresh_pressing()
        self.assertTrue(s.one("SELECT qid FROM matches")["qid"])
        self.assertFalse(self.svc._pressing_due())  # nor is it asked again each hour


if __name__ == "__main__":
    unittest.main()
