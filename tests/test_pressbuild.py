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


class BuildTest(unittest.TestCase):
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
