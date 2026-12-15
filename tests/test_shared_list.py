import json
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import boxart, corrections, dumps, names
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store
from test_library import make_library

HEADER = corrections.LIST_HEADER
SHA = "sha1:" + "ab" * 20
OTHER = "sha1:" + "cd" * 20


def line(*fields):
    return "\t".join(fields)


def text(*lines):
    return "\n".join([HEADER, *lines]) + "\n"


class RepositoryListTest(unittest.TestCase):
    """The shared list as committed reads, as make check runs it: every file in corrections/."""

    def test_every_file_in_corrections_reads(self):
        files = sorted(corrections.BUNDLED.glob("*"))
        self.assertTrue(files, "corrections/ has the list's files")
        for p in files:
            with self.subTest(file=p.name):
                self.assertEqual(corrections.check_file(p), [])


class FormTest(unittest.TestCase):
    """What a line of the shared list may say (corrections.list_line and read_list)."""

    def test_good_lines(self):
        good = [("gbc", "not_on", "Q54320", "", "Wikidata files it under the Game Boy", "", "2026-12-15"),
                ("snes", "is", SHA, "Q7798922", "https://example.org/", "#12", "2026-12-20"),
                ("snes", "same", SHA, OTHER, "", "", "2026-12-20"),
                ("snes", "same", "Q1", "Q2", "", "", "2026-12-20"),
                ("snes", "apart", SHA, "", "", "", "2026-12-20"),
                ("snes", "kind", SHA, "hack", "", "", "2026-12-20"),
                ("snes", "name", "Q1", "SimCity", "", "", "2026-12-20"),
                ("snes", "year", "Q1", "1991", "", "", "2026-12-20")]
        for f in good:
            with self.subTest(line=f):
                c = corrections.list_line(list(f), f[0])
                self.assertEqual((c["kind"], c["subject"], c["value"], c["ref"]), f[1:4] + (f[5],))
        self.assertEqual(corrections.list_line(list(good[0]), "gbc")["at"], time.mktime(
            (2026, 12, 15, 0, 0, 0, 0, 0, 0)) - time.timezone)

    def test_bad_lines(self):
        bad = [("gb", "not_on", "Q1", "", "", "", "2026-12-15"),  # not the file's system
               ("gbc", "not_on", SHA, "", "", "", "2026-12-15"),  # not_on names an item
               ("gbc", "not_on", "Q1", "Q2", "", "", "2026-12-15"),
               ("gbc", "is", "Q1", "Q2", "", "", "2026-12-15"),  # is names a dump
               ("gbc", "is", SHA, "", "", "", "2026-12-15"),
               ("gbc", "same", SHA, "Q2", "", "", "2026-12-15"),  # a dump for a dump
               ("gbc", "same", SHA, SHA, "", "", "2026-12-15"),
               ("gbc", "apart", SHA, OTHER, "", "", "2026-12-15"),
               ("gbc", "kind", "Q1", "great", "", "", "2026-12-15"),
               ("gbc", "name", "Q1", " SimCity", "", "", "2026-12-15"),
               ("gbc", "year", "Q1", "1800", "", "", "2026-12-15"),
               ("gbc", "not_on", "q1", "", "", "", "2026-12-15"),
               ("gbc", "not_on", "sha1:" + "AB" * 20, "", "", "", "2026-12-15"),
               ("gbc", "not_on", "Q1", "", "", "12", "2026-12-15"),  # a ref is '#12'
               ("gbc", "not_on", "Q1", "", "", "", "15 December"),
               ("gbc", "not_on", "Q1", "", "", "", "2026-02-30"),
               ("gbc", "not_on", "Q1", "", "two  spaces", "", "2026-12-15"),
               ("gbc", "not_on", "Q1", "", ""),  # too few fields
               ("nowhere", "not_on", "Q1", "", "", "", "2026-12-15")]
        for f in bad:
            with self.subTest(line=f), self.assertRaises(ValueError):
                corrections.list_line(list(f), "gbc")
        with self.assertRaises(ValueError):  # a file for no system Liner Notes reads
            corrections.list_line(["nowhere", "not_on", "Q1", "", "", "", "2026-12-15"], "nowhere")
        with self.assertRaises(corrections.UnknownKind):
            corrections.list_line(["gbc", "sequel", "Q1", "", "", "", "2026-12-15"], "gbc")

    def test_duplicates_contradictions_and_unknown_kinds(self):
        rows, problems, unknown = corrections.read_list(text(
            line("snes", "not_on", "Q1", "", "", "", "2026-12-15"),
            line("snes", "not_on", "Q1", "", "", "", "2026-12-16"),  # the same twice
            line("snes", "kind", "Q1", "hack", "", "", "2026-12-16"),  # not on it, and a hack on it
            line("snes", "is", SHA, "Q1", "", "", "2026-12-16"),  # a dump of a game not on it
            line("snes", "is", OTHER, "Q2", "", "", "2026-12-16"),
            line("snes", "not_on", "Q2", "", "", "", "2026-12-16"),  # the other way round
            "",
            "# a comment",
            line("snes", "sequel", "Q3", "Q4", "", "", "2026-12-16"),
            line("snes", "year", "Q3", "1993", "", "", "2026-12-16")), "snes")
        self.assertEqual([(r["kind"], r["subject"]) for r in rows],
                         [("not_on", "Q1"), ("is", OTHER), ("year", "Q3")])
        self.assertEqual([p.split(":")[0] for p in problems], ["line 3", "line 4", "line 5", "line 7"])
        self.assertIn("line 2", problems[0])
        self.assertEqual(unknown, 1)

    def test_header_and_format(self):
        self.assertEqual(corrections.read_list("snes\tnot_on\tQ1\t\t\t\t2026-12-15\n", "snes")[0], [])
        rows, problems, _ = corrections.read_list(
            "# Liner Notes corrections, format 2: something new\nsnes\tnot_on\tQ1\t\t\t\t2026-12-15\n", "snes")
        self.assertEqual(rows, [])
        self.assertIn("newer", problems[0])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "snes.tsv"
            p.write_text(text(line("snes", "not_on", "Q1", "", "", "", "2026-12-15")))
            self.assertEqual(corrections.check_file(p), [])
            p.write_text(text(line("snes", "not_on", "Q1", "", "", "", "2026-12-15")).rstrip("\n"))
            self.assertEqual(corrections.check_file(p), ["snes.tsv: no new line at the end"])
            q = Path(tmp) / "super-nes.tsv"
            q.write_text(text())
            self.assertEqual(len(corrections.check_file(q)), 1)


GAMES = {"Q101": "Tetris", "Q102": "Super Mario Land", "Q103": "Wario Land 3"}


def gbc_store():
    st = Store(":memory:")
    for qid, label in GAMES.items():
        st.run("INSERT INTO catalog(system, qid, label, aliases, year) VALUES('gbc', ?, ?, ?, 1989)",
               (qid, label, json.dumps([label])))
    st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gbc', ?, 3)", (time.time(),))
    return st


GBC = text(line("gbc", "not_on", "Q101", "", "Wikidata files it under the Game Boy", "", "2026-12-15"),
           line("gbc", "not_on", "Q102", "", "", "#4", "2026-12-15"))


class LoadTest(unittest.TestCase):
    """The shared list's rows: loaded over a system's, applied at once, beaten by yours, set aside."""

    def setUp(self):
        self.st = gbc_store()
        self.addCleanup(self.st._memory.close)

    def kind(self, qid):
        return self.st.one("SELECT kind FROM catalog WHERE system = 'gbc' AND qid = ?", (qid,))["kind"]

    def shared(self, qid, kind="not_on"):
        return self.st.one("SELECT * FROM corrections WHERE source = 'shared' AND subject = ? AND kind = ?",
                           (qid, kind))

    def test_load_replaces_the_systems_rows_and_applies_them(self):
        self.assertEqual(corrections.load_shared(self.st, "gbc", GBC), {"lines": 2, "skipped": 0, "unknown": 0})
        self.assertEqual((self.kind("Q101"), self.kind("Q102"), self.kind("Q103")), ("elsewhere", "elsewhere", ""))
        r = self.shared("Q102")
        self.assertEqual((r["ref"], r["state"], time.strftime("%Y-%m-%d", time.gmtime(r["at"]))),
                         ("#4", "", "2026-12-15"))
        out = corrections.load_shared(self.st, "gbc", text(
            line("gbc", "not_on", "Q102", "", "", "#4", "2026-12-15"), "gbc\tnot_on\tbad"))
        self.assertEqual(out, {"lines": 1, "skipped": 1, "unknown": 0})
        self.assertEqual((self.kind("Q101"), self.kind("Q102")), ("", "elsewhere"))  # Q101 left the list
        corrections.drop_shared(self.st, "gbc")
        self.assertEqual(self.kind("Q102"), "")
        self.assertIsNone(self.st.one("SELECT 1 AS x FROM corrections"))

    def test_yours_win_and_set_aside(self):
        corrections.load_shared(self.st, "gbc", GBC)
        mine = corrections.save(self.st, "gbc", "kind", "Q101", "hack")["correction"]
        self.assertEqual(self.kind("Q101"), "hack")  # yours over the shared list's not_on
        corrections.save(self.st, "gbc", "not_on", "Q101")  # in place of your kind
        with self.assertRaises(ValueError):  # yours already wins over it on the same kind
            corrections.set_aside(self.st, self.shared("Q101")["id"])
        corrections.undo(self.st, self.st.one(
            "SELECT id FROM corrections WHERE source = 'yours' AND kind = 'not_on'")["id"])
        self.assertEqual(self.kind("Q101"), "elsewhere")  # the shared one again; your kind went with not_on
        self.assertIsNone(self.st.one("SELECT 1 AS x FROM corrections WHERE id = ?", (mine["id"],)))
        aside = corrections.set_aside(self.st, self.shared("Q102")["id"])
        self.assertEqual((aside["correction"]["aside"], aside["shared"]["subject"]), (True, "Q102"))
        self.assertEqual((self.kind("Q102"), self.shared("Q102")["state"]), ("", "aside"))
        game = corrections.of_game(self.st, "gbc", "Q102")
        self.assertEqual(sorted((c["source"], c["aside"]) for c in game["list"]), [("shared", False), ("yours", True)])
        # Set aside again changes nothing; a new copy of the list keeps it set aside.
        corrections.set_aside(self.st, self.shared("Q102")["id"])
        corrections.load_shared(self.st, "gbc", GBC)
        self.assertEqual(self.kind("Q102"), "")
        corrections.undo(self.st, aside["correction"]["id"])  # Bring it back
        self.assertEqual((self.kind("Q102"), self.shared("Q102")["state"]), ("elsewhere", ""))
        with self.assertRaises(KeyError):
            corrections.set_aside(self.st, aside["correction"]["id"])  # only the shared list's
        self.assertEqual([e["message"].split(" the")[0] for e in self.st.events()[:2]],
                         ["Brought back", "Set aside"])

    def test_a_set_aside_outlives_a_rival_of_yours(self):
        corrections.load_shared(self.st, "gbc", GBC)
        corrections.set_aside(self.st, self.shared("Q101")["id"])
        mine = corrections.save(self.st, "gbc", "kind", "Q101", "homebrew")["correction"]
        corrections.undo(self.st, mine["id"])
        self.assertEqual(self.kind("Q101"), "")  # still set aside


class SettleTest(unittest.TestCase):
    """The list this version brings is read at start, once a file is new to the install."""

    def setUp(self):
        self.st = gbc_store()
        self.addCleanup(self.st._memory.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_read_when_new_and_dropped_when_gone(self):
        (self.folder / "gbc.tsv").write_text(GBC)
        (self.folder / "notes.txt").write_text("not a list")
        self.assertEqual(corrections.settle_shared(self.st, self.folder), ["gbc"])
        self.assertEqual(self.st.one("SELECT COUNT(*) AS n FROM corrections")["n"], 2)
        self.assertEqual(corrections.settle_shared(self.st, self.folder), [])
        set_ = self.st.setting(corrections.SHARED)
        self.assertEqual(set_["files"], set_["bundled"])
        (self.folder / "gbc.tsv").write_text(text(line("gbc", "not_on", "Q103", "", "", "", "2026-12-16")))
        self.assertEqual(corrections.settle_shared(self.st, self.folder), ["gbc"])
        self.assertEqual([r["subject"] for r in self.st.all("SELECT subject FROM corrections")], ["Q103"])
        (self.folder / "gbc.tsv").unlink()
        self.assertEqual(corrections.settle_shared(self.st, self.folder), ["gbc"])
        self.assertIsNone(self.st.one("SELECT 1 AS x FROM corrections"))

    def test_a_copy_read_from_github_since_is_kept(self):
        data = GBC.encode()
        self.st.set_setting(corrections.SHARED, {"files": {"gbc": dumps.blob_sha(data)}, "bundled": {}, "at": 1})
        (self.folder / "gbc.tsv").write_bytes(data)
        self.assertEqual(corrections.settle_shared(self.st, self.folder), [])  # the same file: not read again
        self.st.set_setting(corrections.SHARED, {"files": {"gbc": "f" * 40}, "bundled": {"gbc": "e" * 40}, "at": 1})
        (self.folder / "gbc.tsv").unlink()
        self.assertEqual(corrections.settle_shared(self.st, self.folder), [])  # GitHub's newer copy stays


class GitHub:
    """GitHub's contents API listing of corrections/ and the raw files, counting what was asked."""

    def __init__(self, files, listing=None):
        self.files, self.asked, self.listing = files, [], listing

    def __call__(self, url, timeout=None):
        self.asked.append(url)
        if url == corrections.LIST_LISTING:
            if isinstance(self.listing, Exception):
                raise self.listing
            return json.dumps(self.listing if self.listing is not None else [
                {"type": "file", "name": n, "sha": dumps.blob_sha(d)} for n, d in self.files.items()]).encode()
        name = url.rsplit("/", 1)[1]
        if name in self.files:
            return self.files[name]
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)


class FetchTest(unittest.TestCase):
    """GitHub's copy, monthly: one listing, then only the changed files of followed systems."""

    def setUp(self):
        self.st = gbc_store()
        self.addCleanup(self.st._memory.close)
        self.gate = boxart.Gate(sleep=lambda s: None)

    def fetch(self, gh, followed=("gbc",), now=None):
        return corrections.fetch_shared(self.st, list(followed), gh, self.gate, now=now)

    def test_reads_what_changed_of_followed_systems(self):
        gh = GitHub({"gbc.tsv": GBC.encode(), "nes.tsv": text().encode(), "readme.md": b"x"})
        self.assertTrue(corrections.shared_due(self.st))
        self.assertEqual(self.fetch(gh, now=1000.0), ["gbc"])
        self.assertEqual(gh.asked, [corrections.LIST_LISTING, corrections.LIST_RAW.format(name="gbc.tsv")])
        self.assertEqual(self.st.one("SELECT COUNT(*) AS n FROM corrections WHERE source = 'shared'")["n"], 2)
        self.assertFalse(corrections.shared_due(self.st, now=1000.0 + 86400))
        self.assertTrue(corrections.shared_due(self.st, now=1000.0 + names.REREAD_DAYS * 86400 + 1))
        gh.asked.clear()
        self.assertEqual(self.fetch(gh), [])  # nothing moved: one request
        self.assertEqual(gh.asked, [corrections.LIST_LISTING])
        gh.files["gbc.tsv"] = text(line("gbc", "not_on", "Q103", "", "", "#9", "2026-12-20")).encode()
        self.assertEqual(self.fetch(gh), ["gbc"])
        self.assertEqual([r["subject"] for r in self.st.all("SELECT subject FROM corrections")], ["Q103"])
        del gh.files["gbc.tsv"]  # the file left the list
        self.assertEqual(self.fetch(gh), ["gbc"])
        self.assertIsNone(self.st.one("SELECT 1 AS x FROM corrections"))
        self.assertTrue(any(e["message"].endswith("read from GitHub: 1 correction.") for e in self.st.events()))

    def test_a_file_that_doesnt_hash_to_the_listing_waits(self):
        gh = GitHub({"gbc.tsv": GBC.encode()}, listing=[{"type": "file", "name": "gbc.tsv", "sha": "0" * 40}])
        self.assertEqual(self.fetch(gh), [])
        self.assertIsNone(self.st.one("SELECT 1 AS x FROM corrections"))
        self.assertNotIn("gbc", self.st.setting(corrections.SHARED)["files"])

    def test_not_published_is_quiet_and_trouble_waits(self):
        quiet = GitHub({}, listing=urllib.error.HTTPError(corrections.LIST_LISTING, 404, "Not Found", None, None))
        self.assertEqual(self.fetch(quiet, now=5000.0), [])
        self.assertEqual(self.st.setting(corrections.SHARED)["at"], 5000.0)
        self.assertEqual(self.st.events(), [])
        down = GitHub({}, listing=urllib.error.HTTPError(corrections.LIST_LISTING, 500, "Server Error", None, None))
        self.st.set_setting(corrections.SHARED, {})
        with self.assertRaises(urllib.error.HTTPError):
            self.fetch(down)
        self.assertFalse(corrections.shared_due(self.st))  # waits after a failure
        self.assertTrue(self.st.one("SELECT 1 AS x FROM wiki_failures WHERE kind = ?", (corrections.SHARED,)))


class ServiceTest(unittest.TestCase):
    """The service reads the list at start and monthly, and sets one aside from the page."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")],
                                  host="127.0.0.1", port=0))
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases, year) "
               "VALUES('gbc', 'Q101', 'Tetris', '[\"Tetris\"]', 1989)")
        st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gbc', ?, 1)", (time.time(),))
        self.svc.shared_dir = root / "corrections"
        self.svc.shared_dir.mkdir()

    def test_bundled_github_and_set_aside(self):
        (self.svc.shared_dir / "gbc.tsv").write_text(GBC)
        self.svc.settle_shared()
        game = corrections.of_game(self.svc.store, "gbc", "Q101")
        self.assertEqual((game["kind"], [c["source"] for c in game["list"]]), ("elsewhere", ["shared"]))
        out = self.svc.correct({"aside": game["list"][0]["id"]})
        self.assertTrue(out["correction"]["aside"])
        self.assertEqual(corrections.of_game(self.svc.store, "gbc", "Q101")["kind"], "")
        self.svc.correct({"undo": out["correction"]["id"]})
        self.assertEqual(corrections.of_game(self.svc.store, "gbc", "Q101")["kind"], "elsewhere")
        with self.assertRaises(ValueError):
            self.svc.correct({"aside": "soon"})
        self.assertEqual(self.svc.refresh_shared(), [])  # tests never find it due (offline.py)
        del self.svc._shared_due
        self.svc.shared_fetch = GitHub({})
        self.assertEqual(self.svc.refresh_shared(), ["gbc"])  # GitHub lists no file: the rows go
        self.assertEqual(corrections.of_game(self.svc.store, "gbc", "Q101")["kind"], "")
        self.assertFalse(self.svc._shared_due())


if __name__ == "__main__":
    unittest.main()
