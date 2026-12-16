"""Building a pressing from the sources (pressbuild.py, docs/design/shared-data.md section 5): what a
first build asks for, that a build from the previous pressing asks only for what moved, withdrawn
rows, the credit and licence files, the picture-name index with its links, and that what it writes
reads through and merges into an empty store."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

import offline  # noqa: F401  (no downloads)
import test_dumps
from test_names import rdb
from linernotes import __main__ as cli
from linernotes import boxart, dumps, gems, machines, names, needs, pressbuild, pressing
from linernotes.store import Store
from linernotes.wiki import client as wclient
from linernotes.wiki import wikidata, wikipedia

OLD_EDIT = 1_700_000_000.0  # when an item no build saw edited was last edited
REPO = "Nintendo_-_Game_Boy"
GAMES = (("Q1", "Lantern Moth", 1992), ("Q2", "The Hollow Family", 1993), ("Q3", "Snow Ward", 1990))
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


class Wiki:
    """Wikidata and Wikipedia as the build's readers see them, counting each kind of request."""

    def __init__(self):
        self.asked: dict[str, list] = {}
        self.edits: dict[str, float] = {}  # qid: when it was edited, past OLD_EDIT
        self.revs: dict[str, int] = {}  # title: its revision, past 1
        self.requests = 0

    def ask(self, kind, what):
        self.asked.setdefault(kind, []).append(what)
        self.requests += 1

    def catalog(self, client, platforms):
        self.ask("catalog", platforms)
        return [{"qid": q, "names": [label], "year": year, "enwiki": label, "links": 3} for q, label, year in GAMES]

    def describe(self, client, qids, known=frozenset()):
        self.ask("describe", list(qids))
        return ({q: {"label": dict((g[0], g[1]) for g in GAMES).get(q, q), "description": "", "enwiki": None,
                     "facts": {}, "identifiers": {}} for q in qids}, {})

    def edited(self, client, qids):
        self.ask("edited", list(qids))
        return {q: self.edits.get(q, OLD_EDIT) for q in qids}

    def revisions(self, client, titles):
        self.ask("revisions", list(titles))
        return {t: self.revs.get(t, 1) for t in titles}

    def fetch(self, client, title, with_infobox=False):
        self.ask("article", title)
        doc = wikipedia.reduce(f"<html><body><section><p>{title} is a game.</p></section></body></html>")
        doc["revid"] = self.revs.get(title, 1)
        return doc

    def machine(self, store, client, sid):
        self.ask("machine", sid)
        store.run("INSERT OR REPLACE INTO machines(system, qid, enwiki, facts, infobox, fetched_at) "
                  "VALUES(?, 'Q186437', 'Game Boy', ?, '[]', strftime('%s','now'))",
                  (sid, json.dumps({"reader": machines.READER})))

    def needs(self, client):
        self.ask("needs", None)
        return {"Lantern Moth": {"lightgun": "optional"}}

    def search(self, client):
        self.ask("gems", None)
        return [{"title": "Lantern Moth", "snippet": "a <span>cult</span> hit"}]

    @contextlib.contextmanager
    def on(self):
        with mock.patch.object(wikidata, "catalog", self.catalog), \
                mock.patch.object(wikidata, "describe", self.describe), \
                mock.patch.object(wikidata, "edited", self.edited), \
                mock.patch.object(wikipedia, "revisions", self.revisions), \
                mock.patch.object(wikipedia, "fetch", self.fetch), \
                mock.patch.object(machines, "_read_one", self.machine), \
                mock.patch.object(needs, "wikipedia_needs", self.needs), \
                mock.patch.object(gems, "search", self.search):
            yield


class GitHub(test_dumps.Lists):
    """GitHub as the build reads it: the Game Boy's dump lists (test_dumps), its rdb, the
    thumbnails' trees and the links in them, the commits and Retool's licence."""

    BOX = [("Lantern Moth (USA).png", "100644", "a1"), ("Hotaru Ga (Japan).png", "120000", None),
           ("Hotaru Ga (Japan) (Rev 1).png", "120000", None), ("Gone (USA).png", "120000", None),
           ("Notes.txt", "100644", "a2")]
    LINKS = {"Hotaru Ga (Japan).png": "Lantern Moth (USA).png",
             "Hotaru Ga (Japan) (Rev 1).png": "Hotaru Ga (Japan).png",  # a link to a link
             "Gone (USA).png": "Not There (USA).png"}

    def __init__(self, folders: dict | None = None):
        super().__init__()
        self.requests = 0
        self.folders = folders or {}  # a listing URL (pressbuild.RDB_LISTING, RETOOL_LISTING): {file: sha}

    def __call__(self, url, timeout=None):
        self.requests += 1
        if url in self.folders:
            self.urls.append(url)
            return json.dumps([{"type": "file", "name": n, "sha": sha} for n, sha in self.folders[url].items()]
                              + [{"type": "dir", "name": "old", "sha": "dddd"}]).encode()
        if url == names.RDB.format(name=urllib.parse.quote("Nintendo - Game Boy")):
            self.urls.append(url)
            return rdb(test_dumps.RECS)
        if url.startswith("https://api.github.com/repos/libretro-thumbnails/"):
            self.urls.append(url)
            if url.endswith(":Named_Boxarts"):
                return json.dumps({"tree": [
                    {"path": p, "mode": m, "type": "blob",
                     "sha": sha or dumps.blob_sha(self.LINKS[p].encode())} for p, m, sha in self.BOX]}).encode()
            if url.endswith(":Named_Titles"):
                return json.dumps({"tree": [{"path": "Lantern Moth (USA).png", "mode": "100644", "type": "blob",
                                             "sha": "b1"}]}).encode()
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if url.startswith(boxart.RAW.format(repo=REPO, path="")):
            self.urls.append(url)
            name = urllib.parse.unquote(url.rsplit("/", 1)[1])
            return self.LINKS[name].encode() if name in self.LINKS else PNG
        if "/commits/" in url:
            self.urls.append(url)
            return json.dumps({"sha": "c" * 40}).encode()
        if url == pressbuild.RETOOL_LICENCE:
            self.urls.append(url)
            return b"BSD 3-Clause License\n\nCopyright (c) unexpectedpanda"
        return super().__call__(url, timeout)


class Building(unittest.TestCase):
    """A folder to build in, the fake Wikimedia, and a build of the Game Boy."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.wiki = Wiki()

    def build(self, name, previous=None, withdrawn=None, github=None):
        github = github or GitHub()
        with self.wiki.on():
            report = pressbuild.build(self.root / name, ["gb"], self.wiki, github, boxart.Gate(),
                                      previous=previous, tag="2027-01", withdrawn=withdrawn)
        return report, github

    def empty(self) -> Store:
        s = Store(":memory:")
        self.addCleanup(s._memory.close)
        return s


class BuildTest(Building):
    def test_a_first_build_reads_every_source_and_writes_a_pressing_that_merges(self):
        report, github = self.build("first")
        self.assertEqual(report["errors"], [])
        asked = self.wiki.asked
        self.assertEqual(len(asked["catalog"]), 1)
        self.assertNotIn("edited", asked)  # nothing held yet: no item to check
        self.assertEqual(sorted(q for b in asked["describe"] for q in b), ["Q1", "Q2", "Q3"])
        self.assertIn("Lantern Moth", asked["article"])
        self.assertIn("1992 in video games", asked["article"])
        self.assertEqual((asked["machine"], len(asked["needs"]), len(asked["gems"])), (["gb"], 1, 1))
        out = self.root / "first"
        self.assertEqual(sorted(p.name for p in out.iterdir()),
                         ["CREDITS.md", "LICENCE.md", "gb.articles.jsonl.gz", "gb.jsonl.gz", "index.json",
                          "shared.jsonl.gz"])
        index = json.loads((out / "index.json").read_text())
        self.assertEqual(index["sources"]["libretro-database"]["commit"], "c" * 40)
        gb = next(f for f in index["files"] if f["name"] == "gb.jsonl.gz")
        self.assertEqual(gb["rows"]["catalog"], 3)
        self.assertEqual(gb["rows"]["items"], 3)
        self.assertEqual(gb["rows"]["dumps"], 9)
        self.assertGreater(gb["rows"]["known_names"], 0)
        self.assertEqual(set(gb["read_at"]), {"wikidata", "dumps", "names", "pictures"})
        credits = (out / "CREDITS.md").read_text()
        self.assertIn("commit " + "c" * 40, credits)
        self.assertIn("Copyright (c) unexpectedpanda", credits)
        self.assertIn("CC BY-SA 4.0", (out / "LICENCE.md").read_text())
        for text in (credits, (out / "LICENCE.md").read_text()):
            self.assertNotIn("\u2014", text)
            self.assertNotIn("\u2013", text)
        # press check reads it through, and it merges into an empty store.
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(cli._press_check(pressing, str(out)), 0)
        self.assertIn('"dumps": 9', said.getvalue())
        dst = self.empty()
        merged = pressing.merge(dst, out)
        self.assertEqual(merged["systems"], ["gb"])
        self.assertEqual(dst.one("SELECT COUNT(*) AS n FROM catalog WHERE system = 'gb'")["n"], 3)
        self.assertEqual(dst.one("SELECT COUNT(*) AS n FROM dumps WHERE system = 'gb'")["n"], 9)
        self.assertEqual(dst.one("SELECT COUNT(*) AS n FROM articles WHERE title = 'Lantern Moth'")["n"], 1)
        self.assertEqual(dst.one("SELECT COUNT(*) AS n FROM needs_found WHERE source = 'wikipedia'")["n"], 1)
        self.assertEqual(dst.one("SELECT COUNT(*) AS n FROM gems")["n"], 1)

    def test_the_picture_names_resolve_each_link_to_the_file_it_leads_to(self):
        _, self.github = self.build("first")
        dst = self.empty()
        pressing.merge(dst, self.root / "first")
        got = {(r["kind"], r["name"]): r["target"] for r in dst.all("SELECT kind, name, target FROM art_names")}
        self.assertEqual(got, {("box", "Lantern Moth (USA).png"): "",
                               ("box", "Hotaru Ga (Japan).png"): "Lantern Moth (USA).png",
                               ("box", "Hotaru Ga (Japan) (Rev 1).png"): "Lantern Moth (USA).png",
                               ("title", "Lantern Moth (USA).png"): ""})  # a link to nothing is left out
        # A link to a name in its folder is known from its blob's sha: only the one to nothing is asked for.
        raw = [u for u in self.github.urls if u.startswith(boxart.RAW.format(repo=REPO, path=""))]
        self.assertEqual(raw, [boxart.RAW.format(repo=REPO, path=urllib.parse.quote("Named_Boxarts/Gone (USA).png"))])

    def test_a_tree_the_api_cuts_short_is_read_whole_through_git(self):
        class Cut(GitHub):
            def __call__(self, url, timeout=None):
                if url.endswith(":Named_Snaps"):
                    self.urls.append(url)
                    return json.dumps({"tree": [], "truncated": True}).encode()
                return super().__call__(url, timeout)

        asked = []

        def trees(repo, folders):
            asked.append((repo, folders))
            return {"Named_Snaps": [{"path": "Lantern Moth (1992)(Acme).png", "mode": "100644", "type": "blob",
                                     "sha": "d1"},
                                    {"path": "Moth.png", "mode": "120000", "type": "blob",
                                     "sha": dumps.blob_sha(b"Lantern Moth (1992)(Acme).png")}]}

        store = self.empty()
        got = pressbuild.read_pictures(store, "gb", Cut(), boxart.Gate(), trees=trees)
        self.assertEqual(asked, [(REPO, ["Named_Boxarts", "Named_Titles", "Named_Snaps"])])
        self.assertEqual(got[REPO]["names"], 6)
        snaps = {r["name"]: r["target"] for r in store.all("SELECT name, target FROM art_names WHERE kind = 'snap'")}
        self.assertEqual(snaps, {"Lantern Moth (1992)(Acme).png": "", "Moth.png": "Lantern Moth (1992)(Acme).png"})

    @unittest.skipUnless(shutil.which("git"), "git isn't here")
    def test_git_trees_lists_a_folder_whole_without_its_pictures(self):
        src = self.root / "thumbs"
        (src / "Named_Snaps").mkdir(parents=True)
        (src / "Named_Snaps" / "Joe the Whizz Kid (1985)(Fasoulas, Stavros).png").write_bytes(PNG)
        os.symlink("Joe the Whizz Kid (1985)(Fasoulas, Stavros).png", src / "Named_Snaps" / "Joe.png")
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        for args in (["init", "-q", "-b", "master"], ["config", "uploadpack.allowFilter", "true"], ["add", "-A"],
                     ["commit", "-q", "-m", "x"]):
            subprocess.run(["git", "-C", str(src), *args], check=True, env=env)
        got = pressbuild.git_trees("thumbs", ["Named_Snaps", "Named_Titles"], url=f"file://{self.root}/{{repo}}")
        self.assertEqual(list(got), ["Named_Snaps"])  # no such folder: left out
        by = {e["path"]: e for e in got["Named_Snaps"]}
        self.assertEqual(by["Joe.png"]["mode"], pressbuild.LINK)
        self.assertEqual(by["Joe.png"]["sha"], dumps.blob_sha(b"Joe the Whizz Kid (1985)(Fasoulas, Stavros).png"))
        self.assertEqual(by["Joe the Whizz Kid (1985)(Fasoulas, Stavros).png"]["type"], "blob")

    def test_a_build_from_the_previous_pressing_reads_only_what_moved(self):
        self.build("first")
        self.wiki = Wiki()
        self.wiki.edits = {"Q2": 4e9 - 1}  # edited since the first build read it
        self.wiki.revs = {"Snow Ward": 2}  # its article edited
        report, github = self.build("second", previous=self.root / "first")
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["from"], "2027-01")
        asked = self.wiki.asked
        self.assertEqual(len(asked["catalog"]), 1)  # the catalogue is read every build
        self.assertEqual(sorted(q for b in asked["edited"] for q in b), ["Q1", "Q2", "Q3"])
        self.assertEqual(asked["describe"], [["Q2"]])
        self.assertEqual(asked["article"], ["Snow Ward"])
        # A month hasn't passed: the machine, the categories and the gems are not read again.
        self.assertNotIn("machine", asked)
        self.assertNotIn("needs", asked)
        self.assertNotIn("gems", asked)
        # The DAT whose blob didn't move is not asked for again.
        self.assertNotIn(test_dumps.DAT_URL, github.urls)
        index = json.loads((self.root / "second" / "index.json").read_text())
        gb = next(f for f in index["files"] if f["name"] == "gb.jsonl.gz")
        self.assertEqual((gb["rows"]["catalog"], gb["rows"]["items"], gb["rows"]["dumps"]), (3, 3, 9))
        arts = next(f for f in index["files"] if f["name"] == "gb.articles.jsonl.gz")
        self.assertEqual(arts["rows"]["articles"], 3)
        dst = self.empty()
        pressing.merge(dst, self.root / "second")
        self.assertEqual(dst.one("SELECT revid FROM articles WHERE title = 'Snow Ward'")["revid"], 2)

    def test_names_and_dump_lists_whose_blobs_did_not_move_are_not_read_again(self):
        rdb_url = names.RDB.format(name=urllib.parse.quote("Nintendo - Game Boy"))
        clone_file = "Nintendo - Game Boy (No-Intro).json"

        def github(rdb_sha="r1", list_sha="t1"):
            return GitHub({pressbuild.RDB_LISTING: {"Nintendo - Game Boy.rdb": rdb_sha, "Amstrad - CPC.rdb": "r9"},
                           pressbuild.RETOOL_LISTING: {clone_file: list_sha}})

        def clone_reads(g):
            return [u for u in g.urls if "retool-clonelists-metadata" in u and "Game%20Boy" in u]

        report, first = self.build("first", github=github())
        self.assertEqual(report["errors"], [])
        self.assertIn(rdb_url, first.urls)
        index = json.loads((self.root / "first" / "index.json").read_text())
        self.assertEqual(index["sources"]["libretro-database"]["blobs"],
                         {"gb": {"rdb/Nintendo - Game Boy.rdb": "r1", f"retool/{clone_file}": "t1"}})
        self.assertEqual(index["sources"]["libretro-database"]["dumps_linking"], dumps.LINKING)
        rows = next(f for f in index["files"] if f["name"] == "gb.jsonl.gz")["rows"]
        # Nothing moved: no rdb, DAT or clone list is read, and the rows and blobs carry over, read now.
        self.wiki = Wiki()
        report, second = self.build("second", previous=self.root / "first", github=github())
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["systems"]["gb"]["names"], "unmoved")
        self.assertNotIn(rdb_url, second.urls)
        self.assertNotIn(test_dumps.DAT_URL, second.urls)
        self.assertEqual(clone_reads(second), [])
        again = json.loads((self.root / "second" / "index.json").read_text())
        gb = next(f for f in again["files"] if f["name"] == "gb.jsonl.gz")
        self.assertEqual(gb["rows"], rows)
        self.assertGreater(gb["read_at"]["names"], next(f for f in index["files"]
                                                        if f["name"] == "gb.jsonl.gz")["read_at"]["names"])
        self.assertEqual(again["sources"]["libretro-database"]["blobs"], index["sources"]["libretro-database"]["blobs"])
        # The rdb moved: it is read again. Then Retool's list moved: the pass runs again too.
        for name, g in (("third", github(rdb_sha="r2")), ("fourth", github(rdb_sha="r2", list_sha="t2"))):
            self.wiki = Wiki()
            report, got = self.build(name, previous=self.root / ("second" if name == "third" else "third"), github=g)
            self.assertEqual(report["errors"], [])
            self.assertIn(rdb_url, got.urls)
            self.assertEqual(len(clone_reads(got)), 1)
            self.assertNotIn(test_dumps.DAT_URL, got.urls)  # the DAT's own blob didn't move
        # A pressing an older LINKING made is read again, as are the rows of one with no blobs.
        self.wiki = Wiki()
        with mock.patch.object(dumps, "LINKING", dumps.LINKING + 1):
            _, got = self.build("fifth", previous=self.root / "fourth", github=github(rdb_sha="r2", list_sha="t2"))
        self.assertIn(rdb_url, got.urls)
        self.wiki = Wiki()
        _, got = self.build("sixth", previous=self.root / "fourth")  # GitHub lists neither folder
        self.assertIn(rdb_url, got.urls)
        sixth = json.loads((self.root / "sixth" / "index.json").read_text())
        self.assertNotIn("blobs", sixth["sources"]["libretro-database"])

    def test_withdrawn_rows_are_left_out_and_listed(self):
        tsv = self.root / "withdrawn.tsv"
        tsv.write_text("# kind\tsystem\tkey\tday\tref\n"
                       "article\t\tLantern Moth\t2027-01-04\t#3\n"
                       f"dump\tgb\t{test_dumps.sha(1)}\t2027-01-04\t#4\n"
                       f"picture\t\t{REPO}/Hotaru Ga (Japan).png\t2027-01-04\t#5\n", encoding="utf-8")
        withdrawn = pressbuild.read_withdrawn(tsv)
        report, _ = self.build("first", withdrawn=withdrawn)
        self.assertNotIn("Lantern Moth", self.wiki.asked["article"])
        index = json.loads((self.root / "first" / "index.json").read_text())
        self.assertEqual([w["ref"] for w in index["withdrawn"]], ["#3", "#4", "#5"])
        dst = self.empty()
        pressing.merge(dst, self.root / "first")
        self.assertIsNone(dst.one("SELECT 1 AS x FROM articles WHERE title = 'Lantern Moth'"))
        self.assertIsNone(dst.one("SELECT 1 AS x FROM dumps WHERE sha1 = ?", (test_dumps.sha(1),)))
        self.assertIsNone(dst.one("SELECT 1 AS x FROM art_names WHERE name = 'Hotaru Ga (Japan).png'"))
        self.assertEqual(dst.one("SELECT COUNT(*) AS n FROM dumps")["n"], 8)

    def test_a_withdrawal_that_does_not_parse_stops_the_build(self):
        tsv = self.root / "withdrawn.tsv"
        for line in ("article\tLantern Moth\n", "song\t\tX\t2027-01-04\t#1\n", "item\t\tQ1\tsoon\t#1\n",
                     "item\tnotasystem\tQ1\t2027-01-04\t#1\n"):
            tsv.write_text(line, encoding="utf-8")
            with self.assertRaises(ValueError):
                pressbuild.read_withdrawn(tsv)

    def test_a_folder_that_is_not_empty_is_refused(self):
        (self.root / "full").mkdir()
        (self.root / "full" / "x").write_text("x")
        with self.assertRaises(ValueError):
            self.build("full")


class LegsTest(Building):
    """The monthly workflow's split build: one leg a system with the shared readings left out, then
    the join that makes them once and writes the whole pressing (section 5, "Phase 4 as built")."""

    FOLDERS = {pressbuild.RDB_LISTING: {"Nintendo - Game Boy.rdb": "r1"},
               pressbuild.RETOOL_LISTING: {"Nintendo - Game Boy (No-Intro).json": "t1"}}

    def leg(self, sid="gb", previous=None):
        github = GitHub(self.FOLDERS)
        with self.wiki.on():
            report = pressbuild.build(self.root / "legs" / sid / "pressing", [sid], self.wiki, github,
                                      boxart.Gate(), previous=previous, tag="2027-01", shared_reads=False)
        return report, github

    def join(self, parts, previous=None, name="joined"):
        github = GitHub(self.FOLDERS)
        with self.wiki.on():
            report = pressbuild.build(self.root / name, ["gb"], self.wiki, github, boxart.Gate(),
                                      previous=previous, tag="2027-01", parts=parts)
        return report, github

    def test_a_leg_leaves_the_shared_readings_to_the_join_which_makes_them_once(self):
        report, github = self.leg()
        self.assertEqual(report["errors"], [])
        self.assertNotIn("shared", report)
        for kind in ("machine", "needs", "gems"):
            self.assertNotIn(kind, self.wiki.asked)
        self.assertFalse([u for u in github.urls if "/commits/" in u or u == pressbuild.RETOOL_LICENCE])
        self.assertNotIn("1992 in video games", self.wiki.asked["article"])
        self.wiki = Wiki()
        report, github = self.join([self.root / "legs" / "gb" / "pressing"])
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["carried"], [])
        asked = self.wiki.asked
        for kind in ("catalog", "describe", "edited"):
            self.assertNotIn(kind, asked)  # nothing a system's leg read is read again
        self.assertEqual((asked["machine"], len(asked["needs"]), len(asked["gems"])), (["gb"], 1, 1))
        self.assertIn("1992 in video games", asked["article"])
        self.assertNotIn("Lantern Moth", asked["article"])
        self.assertNotIn(test_dumps.DAT_URL, github.urls)
        index = json.loads((self.root / "joined" / "index.json").read_text())
        self.assertEqual(index["sources"]["libretro-database"]["commit"], "c" * 40)
        self.assertEqual(index["sources"]["libretro-database"]["blobs"],
                         {"gb": {"rdb/Nintendo - Game Boy.rdb": "r1",
                                 "retool/Nintendo - Game Boy (No-Intro).json": "t1"}})
        self.assertIn("Copyright (c) unexpectedpanda", (self.root / "joined" / "CREDITS.md").read_text())
        # The joined pressing holds what one build of the same sources holds.
        self.wiki = Wiki()
        self.build("whole", github=GitHub(self.FOLDERS))
        joined, whole = self.empty(), self.empty()
        pressing.merge(joined, self.root / "joined")
        pressing.merge(whole, self.root / "whole")
        for sql in ("SELECT system, qid, label, year FROM catalog ORDER BY qid",
                    "SELECT qid, label FROM items ORDER BY qid",
                    "SELECT sha1, name, title IS NOT NULL AS joined FROM dumps ORDER BY sha1",
                    "SELECT title, revid FROM articles ORDER BY title",
                    "SELECT system FROM machines", "SELECT source, subject, need FROM needs_found",
                    "SELECT title FROM gems", "SELECT repo, kind, name, target FROM art_names ORDER BY name"):
            self.assertEqual([dict(r) for r in joined.all(sql)], [dict(r) for r in whole.all(sql)], sql)

    def test_a_system_no_leg_read_carries_over_as_it_was(self):
        self.build("first", github=GitHub(self.FOLDERS))
        self.wiki = Wiki()
        report, _ = self.join([], previous=self.root / "first")
        self.assertEqual(report["errors"], [])
        self.assertEqual((report["carried"], report["from"]), (["gb"], "2027-01"))
        for kind in ("catalog", "describe", "edited"):
            self.assertNotIn(kind, self.wiki.asked)
        before = json.loads((self.root / "first" / "index.json").read_text())
        after = json.loads((self.root / "joined" / "index.json").read_text())
        for name in ("gb.jsonl.gz", "gb.articles.jsonl.gz"):
            was = next(f for f in before["files"] if f["name"] == name)
            now = next(f for f in after["files"] if f["name"] == name)
            self.assertEqual((now["rows"], now["read_at"]), (was["rows"], was["read_at"]), name)
        self.assertEqual(after["sources"]["libretro-database"]["blobs"],
                         before["sources"]["libretro-database"]["blobs"])

    def test_a_part_that_is_not_a_pressing_is_an_error_and_its_system_carries_over(self):
        self.build("first")
        broken = self.root / "legs" / "gb" / "pressing"
        broken.mkdir(parents=True)
        (broken / "index.json").write_text("{}")
        self.wiki = Wiki()
        report, _ = self.join([broken], previous=self.root / "first")
        self.assertEqual(report["carried"], ["gb"])
        self.assertTrue(any(e.startswith("part gb:") for e in report["errors"]))

    def test_with_no_previous_pressing_a_system_no_leg_finished_is_left_out(self):
        report, _ = self.join([])
        self.assertEqual((report["carried"], report["left_out"]), ([], ["gb"]))
        index = json.loads((self.root / "joined" / "index.json").read_text())
        self.assertEqual([f["name"] for f in index["files"]], ["shared.jsonl.gz"])
        notes = pressbuild.release_notes(index, report, {})
        self.assertIn("- Game Boy: not in this pressing, no reading finished", notes)

    def test_the_release_notes_say_what_was_read_and_link_the_credits(self):
        self.build("first")
        self.wiki = Wiki()
        report, _ = self.join([], previous=self.root / "first")
        index = json.loads((self.root / "joined" / "index.json").read_text())
        legs = {"gb": {"error": "Today's 0 background requests to Wikimedia are used up", "errors": [],
                       "requests": {"wikimedia": 0}, "seconds": 3}}
        notes = pressbuild.release_notes(index, report, legs)
        self.assertTrue(notes.startswith("Liner Notes' data for January 2027:"))
        self.assertIn("Read this month: 0 of 1 systems. Carried over as they were from the 2027-01 pressing: "
                      "Game Boy.", notes)
        self.assertIn(f"{pressing.HOME}/releases/download/2027-01/CREDITS.md", notes)
        self.assertIn(f"{pressing.HOME}/releases/download/2027-01/LICENCE.md", notes)
        self.assertIn(pressing.TAKEDOWN, notes)
        self.assertIn("## What couldn't be read", notes)
        self.assertIn("- Game Boy: Today's 0 background requests", notes)
        self.assertNotIn("\u2014", notes)
        self.assertNotIn("\u2013", notes)
        # A leg that left no report is said too, and a long list is cut short.
        self.assertIn("- Game Boy: no reading finished", pressbuild.release_notes(index, report, {}))
        many = pressbuild.release_notes(index, {**report, "errors": [f"x{n}" for n in range(60)]}, {})
        self.assertIn(f"- and {60 + 1 - pressbuild.NOTE_ERRORS} more, in the run's log.", many)
        clean = pressbuild.release_notes(index, {**report, "carried": []}, {})
        self.assertNotIn("couldn't", clean)
        self.assertIn("Read this month: 1 of 1 systems.", clean)


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["press", *argv])
        return code, out.getvalue(), err.getvalue()

    def test_withdrawn_checks_every_line(self):
        tsv = self.root / "withdrawn.tsv"
        tsv.write_text("# kind\tsystem\tkey\tday\tref\narticle\t\tLantern Moth\t2027-01-04\t#3\n", encoding="utf-8")
        code, out, _ = self.run_cli("withdrawn", str(tsv))
        self.assertEqual((code, out.strip()), (0, f"{tsv}: 1 withdrawals, every line in order"))
        tsv.write_text("article\tLantern Moth\n", encoding="utf-8")
        code, _, err = self.run_cli("withdrawn", str(tsv))
        self.assertEqual(code, 1)
        self.assertIn(":1:", err)

    def test_systems_lists_every_system_a_pressing_carries(self):
        code, out, _ = self.run_cli("systems")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), pressbuild.every_system())
        self.assertIn("gb", json.loads(out))

    def test_a_build_that_stops_still_reports_what_it_sent(self):
        report = self.root / "report.json"
        with mock.patch.dict(os.environ, {"LINER_NOTES_CONTACT": ""}), \
                mock.patch.object(cli.config, "load", return_value=mock.Mock(contact="")):
            code, _, err = self.run_cli("build", "--out", str(self.root / "out"), "--systems", "gb",
                                        "--report", str(report))
        self.assertEqual(code, 1)
        got = json.loads(report.read_text())
        self.assertEqual(got["requests"], {"wikimedia": 0})
        self.assertTrue(got["error"])

    def test_the_ceiling_is_what_is_left_of_the_budget(self):
        self.assertEqual(pressbuild.client("you@example.org", ceiling=1234).gate.ceiling, 1234)
        self.assertEqual(pressbuild.client("you@example.org", ceiling=-5).gate.ceiling, 0)

    def test_legs_are_read_from_their_folders(self):
        legs = self.root / "legs"
        (legs / "gb" / "pressing").mkdir(parents=True)
        (legs / "gb" / "pressing" / "index.json").write_text("{}")
        (legs / "gb" / "report.json").write_text(json.dumps({"errors": ["x"]}))
        (legs / "nes").mkdir()
        (legs / "nes" / "report.json").write_text(json.dumps({"error": "stopped"}))
        (legs / "snes").mkdir()  # a leg that left nothing
        parts, reports = cli._legs(legs)
        self.assertEqual(parts, [legs / "gb" / "pressing"])
        self.assertEqual(reports, {"gb": {"errors": ["x"]}, "nes": {"error": "stopped"}})

    def test_spent_adds_up_what_the_legs_sent_wikimedia(self):
        legs = self.root / "spent"
        for name, report in (("report-gb", {"requests": {"wikimedia": 120, "github": 9}}),
                             ("report-nes", {"error": "stopped", "requests": {"wikimedia": 30}}),
                             ("report-snes", {"requests": "garbled"})):
            (legs / name).mkdir(parents=True)
            (legs / name / "report.json").write_text(json.dumps(report))
        self.assertEqual(self.run_cli("spent", str(legs))[1].strip(), "150")
        self.assertEqual(self.run_cli("spent", str(self.root / "none"))[1].strip(), "0")


class ClientTest(unittest.TestCase):
    def test_the_build_names_itself_and_keeps_its_own_ceiling(self):
        c = pressbuild.client("https://github.com/Deep-Cuts/pressings")
        self.assertTrue(c.agent.startswith(f"{pressbuild.NAME}/"))
        self.assertIn(f"(+{pressbuild.HOME}; https://github.com/Deep-Cuts/pressings)", c.agent)
        self.assertEqual(c.gate.ceiling, pressbuild.CEILING)
        self.assertIsNot(c.gate, wclient.GATE)
        self.assertEqual(c.min_interval, wclient.MIN_INTERVAL_FLOOR)
        with self.assertRaises(wclient.ContactMissing):
            pressbuild.client("")

    def test_an_install_still_names_only_its_contact(self):
        self.assertTrue(wclient.user_agent("you@example.org").startswith("LinerNotes/"))
        self.assertNotIn("+", wclient.user_agent("you@example.org").split(")")[0])

    def test_github_gets_the_token_on_its_api_only(self):
        seen = []

        class Answer(io.BytesIO):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            seen.append((req.full_url, req.get_header("Authorization")))
            return Answer(b"{}")
        gh = pressbuild.GitHub("secret", opener=opener)
        gh("https://api.github.com/repos/x/y/commits/main")
        gh("https://raw.githubusercontent.com/x/y/main/z")
        self.assertEqual([a for _, a in seen], ["Bearer secret", None])
        self.assertEqual(gh.requests, 2)

    def test_edited_reads_when_each_item_was_last_edited(self):
        class C:
            def __init__(self):
                self.params = []

            def json(self, url, params=None, **kw):
                self.params.append(params)
                return {"entities": {"Q1": {"id": "Q1", "modified": "2026-12-01T10:00:00Z", "lastrevid": 5},
                                     "Q2": {"id": "Q2", "missing": ""}}}
        c = C()
        got = wikidata.edited(c, ["Q1", "Q2"])
        self.assertEqual(got, {"Q1": 1796119200.0})
        self.assertEqual(c.params[0]["props"], "info")
        self.assertEqual(c.params[0]["maxlag"], "5")


if __name__ == "__main__":
    unittest.main()
