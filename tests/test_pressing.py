"""The monthly pressing (pressing.py): its format, and merging one without losing what the install
read or decided itself. Offline, from the fixtures: the PDP-1's catalogue, Spacewar!'s credits and
the Tennis for Two article."""

import contextlib
import gzip
import hashlib
import io
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

import test_dumps
import test_mame
import test_names
from linernotes import __main__ as cli
from linernotes import art, boxart, corrections, dumps, gems, history, names, needs, pressing, welcome
from linernotes.store import Store
from linernotes.wiki import wikidata, wikipedia

FIX = Path(__file__).parent / "fixtures"
READ = 1_790_000_000.0  # when the source store read everything


class Wiki:
    """The PDP-1's catalogue query, and nothing for its other names and hidden games."""

    def json(self, url, params=None, data=None, retry=None):
        if "?places" in params["query"] or "?hidden" in params["query"]:
            return {"results": {"bindings": []}}
        return json.loads((FIX / "sparql-pdp1.json").read_text())


def tennis(revid=1369467010) -> dict:
    doc = wikipedia.reduce((FIX / "tennis-for-two.html").read_text())
    doc["revid"] = revid
    return doc


def source_store() -> Store:
    """A store that read the PDP-1 first hand: catalogue, Spacewar!'s credits, its article, the
    machine and its article, a year's article and a studio."""
    s = Store(":memory:")
    with mock.patch("time.time", return_value=READ):
        history.refresh_catalog(s, Wiki(), "pdp1")
        described = json.loads((FIX / "describe-spacewar.json").read_text())
        with mock.patch.object(wikidata, "describe", return_value=(described["items"], described["labels"])):
            history.refresh_facts(s, object(), qids=["Q782919"])
        history.save_article(s, "Spacewar!", tennis())
        history.save_article(s, "PDP-1", tennis(5))
        history.save_article(s, "1962 in video games", tennis(6))
        s.run("INSERT INTO machines(system, qid, enwiki, facts, infobox, fetched_at) VALUES(?,?,?,?,?,?)",
              ("pdp1", "Q1758866", "PDP-1", json.dumps({"maker": ["Q1406"], "reader": 2}),
               json.dumps([["CPU", "18-bit"]]), READ))
        s.run("INSERT INTO studios(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,?,?)",
              ("Q2634274", "Steve Russell", None, json.dumps({"founders": [], "reader": 1}), READ))
    return s


def table(store, sql) -> list[dict]:
    return store.all(sql)


class PressingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "2027-01"
        self.src = source_store()
        self.addCleanup(self.src._memory.close)
        self.index = pressing.export(self.src, self.dir, ["pdp1"], tag="2027-01")

    def empty(self) -> Store:
        s = Store(":memory:")
        self.addCleanup(s._memory.close)
        return s

    # -- the format --

    def test_the_layout_is_an_index_and_gzip_json_lines(self):
        names = sorted(p.name for p in self.dir.iterdir())
        self.assertEqual(names, ["index.json", "pdp1.articles.jsonl.gz", "pdp1.jsonl.gz", "shared.jsonl.gz"])
        index = json.loads((self.dir / "index.json").read_text())
        self.assertEqual((index["pressing"], index["tag"]), (1, "2027-01"))
        self.assertEqual(index["sources"]["wikidata"]["licence"], "CC0-1.0")
        self.assertEqual(index["sources"]["wikipedia"]["licence"], "CC-BY-SA-4.0")
        data = next(f for f in index["files"] if f["name"] == "pdp1.jsonl.gz")
        self.assertEqual(data["rows"], {"catalog": 2, "items": 1})
        self.assertEqual(data["read_at"], {"wikidata": READ})
        self.assertEqual(data["bytes"], (self.dir / "pdp1.jsonl.gz").stat().st_size)
        lines = gzip.decompress((self.dir / "pdp1.jsonl.gz").read_bytes()).decode().splitlines()
        self.assertEqual(json.loads(lines[0]), {"pressing": 1, "tag": "2027-01", "system": "pdp1", "part": "data"})
        spacewar = next(json.loads(x) for x in lines[1:] if '"Q782919"' in x and '"catalog"' in x)
        self.assertEqual(spacewar["t"], "catalog")
        self.assertIsInstance(spacewar["aliases"], list)  # plain JSON in the pack, not the store's text
        shared = next(f for f in index["files"] if f["name"] == "shared.jsonl.gz")
        self.assertEqual(shared["rows"]["machines"], 1)
        self.assertEqual(shared["rows"]["articles"], 2)  # the machine's and 1962's
        self.assertIn("Q2634274", {json.loads(x).get("qid") for x in
                                   gzip.decompress((self.dir / "shared.jsonl.gz").read_bytes()).decode().splitlines()})

    def test_the_same_rows_make_the_same_bytes(self):
        again = Path(self.tmp.name) / "again"
        index = pressing.export(self.src, again, ["pdp1"], tag="2027-01")
        self.assertEqual([f["sha256"] for f in index["files"]], [f["sha256"] for f in self.index["files"]])

    def test_stored_article_html_reduces_to_itself(self):
        doc = tennis()
        self.assertEqual(pressing.again(doc["lead"], doc["sections"]),
                         {"lead": doc["lead"], "sections": doc["sections"], "words": doc["words"]})

    def test_article_html_is_reduced_again_so_a_pack_brings_no_tag_the_app_would_not_keep(self):
        doc = pressing.again('<p onclick="x()">Hi <script>alert(1)</script><a href="javascript:x()">there</a> '
                             '<a href="https://evil.example/" data-wiki="Spacewar!" style="x">game</a> '
                             '<img src=x onerror=y><a href="https://example.org/">out</a></p>',
                             [{"title": "Story <b>", "level": 2, "html": "<p>It <iframe>x</iframe>ran.</p>"}])
        self.assertNotIn("script", doc["lead"])
        self.assertNotIn("onclick", doc["lead"])
        self.assertNotIn("javascript", doc["lead"])
        self.assertNotIn("evil", doc["lead"])  # a Wikipedia link points at Wikipedia, whatever it said
        self.assertIn('<a href="https://en.wikipedia.org/wiki/Spacewar!" data-wiki="Spacewar!">game</a>', doc["lead"])
        self.assertIn('<a href="https://example.org/">out</a>', doc["lead"])
        self.assertEqual(doc["sections"], [{"title": "Story <b>", "level": 2, "html": "<p>It ran.</p>"}])

    # -- merging --

    def test_a_pressing_merges_into_an_empty_store(self):
        dst = self.empty()
        report = pressing.merge(dst, self.dir)
        self.assertEqual(report["systems"], ["pdp1"])
        cols = "system, qid, label, aliases, year, enwiki, links, kind, released, others, places, fixed"
        self.assertEqual(table(dst, f"SELECT {cols} FROM catalog ORDER BY qid"),
                         table(self.src, f"SELECT {cols} FROM catalog ORDER BY qid"))
        self.assertEqual(dst.one("SELECT fetched_at, count, reread FROM catalog_state WHERE system = 'pdp1'"),
                         {"fetched_at": READ, "count": 2, "reread": 0})  # the age of the read, not now
        for sql in ("SELECT * FROM items", "SELECT * FROM labels ORDER BY qid", "SELECT * FROM machines",
                    "SELECT * FROM studios", "SELECT title, revid, lead, sections, words, checked_at FROM articles "
                                             "ORDER BY title"):
            self.assertEqual(table(dst, sql), table(self.src, sql), sql)
        self.assertEqual(len(table(dst, "SELECT * FROM labels")), 9)  # every name the credits give
        got = dst.setting("pressing")
        self.assertEqual(got["tag"], "2027-01")
        self.assertEqual(got["files"], {f["name"]: f["sha256"] for f in self.index["files"]})
        self.assertTrue(any(e["kind"] == "pressing" and "pdp1.jsonl.gz" in e["message"] for e in dst.events()))
        self.assertFalse(history.catalog_due(dst.one("SELECT * FROM catalog_state WHERE system = 'pdp1'")))

    def test_a_pin_and_a_correction_survive_a_merge(self):
        dst = self.empty()
        dst.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                "VALUES('lib/pdp1/spacewar.bin', 'lib', 'pdp1', 'pdp1', 'spacewar.bin', 'Spacewar', 'spacewar', 1, 1)")
        history.pin(dst, "lib/pdp1/spacewar.bin", "Q999999")
        pressing.merge(dst, self.dir)
        corrections.save(dst, "pdp1", "name", "Q782919", "Spacewar! (PDP-1)")
        self.assertEqual(dst.one("SELECT label FROM catalog WHERE qid = 'Q782919'")["label"], "Spacewar! (PDP-1)")
        # Next month's pressing: the same games, read later.
        with mock.patch("time.time", return_value=READ + 86400 * 30):
            history.refresh_catalog(self.src, Wiki(), "pdp1", since=READ + 1)
        nxt = Path(self.tmp.name) / "next"
        pressing.export(self.src, nxt, ["pdp1"], "2027-02")
        report = pressing.merge(dst, nxt)
        self.assertEqual(report["systems"], ["pdp1"])
        self.assertEqual(dst.one("SELECT qid, method FROM matches"), {"qid": "Q999999", "method": "pinned"})
        row = dst.one("SELECT label, fixed FROM catalog WHERE qid = 'Q782919'")
        self.assertEqual(row["label"], "Spacewar! (PDP-1)")
        self.assertEqual(json.loads(row["fixed"])["label"], "Spacewar!")
        self.assertEqual(dst.one("SELECT source, state FROM corrections"), {"source": "yours", "state": ""})
        # A pressing written from a corrected store carries the source, not the correction.
        out = pressing.export(dst, Path(self.tmp.name) / "mine", ["pdp1"], "2027-02")
        self.assertEqual(out["files"][1]["sha256"],
                         next(f for f in pressing.read_index(nxt)["files"] if f["name"] == "pdp1.jsonl.gz")["sha256"])

    def test_what_the_install_read_since_stays(self):
        dst = self.empty()
        later = READ + 3600
        dst.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('pdp1', ?, 1)", (later,))
        dst.run("INSERT INTO catalog(system, qid, label) VALUES('pdp1', 'Q1', 'Read here')")
        dst.run("INSERT INTO items(qid, label, fetched_at) VALUES('Q782919', 'Read here', ?)", (later,))
        dst.run("INSERT INTO articles(title, revid, lead, fetched_at, checked_at) VALUES('Spacewar!', 1369467011, "
                "'<p>Newer</p>', ?, ?)", (later, later))
        report = pressing.merge(dst, self.dir)
        self.assertEqual(report["systems"], [])
        self.assertEqual(dst.one("SELECT label FROM catalog")["label"], "Read here")
        self.assertEqual(dst.one("SELECT label FROM items WHERE qid = 'Q782919'")["label"], "Read here")
        self.assertEqual(dst.one("SELECT lead FROM articles WHERE title = 'Spacewar!'")["lead"], "<p>Newer</p>")
        data = next(r for r in report["files"] if r["name"] == "pdp1.jsonl.gz")
        self.assertEqual(data["kept"], {"items": 1})

    def test_an_older_read_is_replaced_and_a_same_revision_takes_the_later_check(self):
        dst = self.empty()
        dst.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('pdp1', ?, 1)", (READ - 1,))
        dst.run("INSERT INTO catalog(system, qid, label, dumped) VALUES('pdp1', 'Q782919', 'Old', 1)")
        dst.run("INSERT INTO items(qid, label, fetched_at) VALUES('Q782919', 'Old', ?)", (READ - 1,))
        dst.run("INSERT INTO articles(title, revid, lead, fetched_at, checked_at) VALUES('Spacewar!', 1369467010, "
                "'<p>Same</p>', 5, 5)")
        dst.run("INSERT INTO known_state(system, fetched_at, linked_at) VALUES('pdp1', 1, 99)")
        pressing.merge(dst, self.dir)
        row = dst.one("SELECT label, dumped FROM catalog WHERE qid = 'Q782919'")
        self.assertEqual(row, {"label": "Spacewar!", "dumped": 1})  # what the dumps said stays
        self.assertEqual(dst.one("SELECT label FROM items")["label"], "Spacewar!")
        self.assertGreater(dst.one("SELECT linked_at FROM known_state")["linked_at"], 99)  # joined again, at once
        art = dst.one("SELECT lead, checked_at FROM articles WHERE title = 'Spacewar!'")
        self.assertEqual(art, {"lead": "<p>Same</p>", "checked_at": READ})

    def test_a_catalogue_read_by_an_older_reading_is_read_again(self):
        index = json.loads((self.dir / "index.json").read_text())
        index["sources"]["wikidata"]["catalog_reading"] = wikidata.CATALOG_READING - 1
        (self.dir / "index.json").write_text(json.dumps(index))
        dst = self.empty()
        pressing.merge(dst, self.dir)
        self.assertEqual(dst.one("SELECT reread FROM catalog_state")["reread"], 1)

    def test_a_file_merged_already_is_skipped(self):
        dst = self.empty()
        pressing.merge(dst, self.dir)
        again = pressing.merge(dst, self.dir)
        self.assertTrue(all(r.get("already") for r in again["files"]))
        self.assertFalse(any(r.get("already") for r in pressing.merge(dst, self.dir, force=True)["files"]))

    def test_only_the_systems_asked_for_and_shared(self):
        dst = self.empty()
        report = pressing.merge(dst, self.dir, ["nes"])
        self.assertEqual([r["name"] for r in report["files"]], ["shared.jsonl.gz"])
        self.assertIsNone(dst.one("SELECT * FROM catalog"))

    def test_the_user_tables_are_never_written(self):
        dst = self.empty()
        mine = ("matches", "corrections", "stamp_overrides", "need_overrides", "not_interested", "opened",
                "requests", "devices", "cards", "art", "igdb")
        before = {t: table(dst, f"SELECT * FROM {t}") for t in mine}
        pressing.merge(dst, self.dir)
        self.assertEqual({t: table(dst, f"SELECT * FROM {t}") for t in mine}, before)
        # Besides its own: the versions of the readings and joins it brings the store to (names.settle).
        self.assertEqual({r["key"] for r in table(dst, "SELECT key FROM settings")},
                         {"pressing", "names_reading", "names_linking", "names_chips", "dumps_linking"})

    # -- what is refused, skipped and counted --

    def rewrite(self, name, edit):
        """Rewrite one data file through `edit(lines) -> lines`, and its index entry to match."""
        from hashlib import sha256
        p = self.dir / name
        lines = [json.loads(x) for x in gzip.decompress(p.read_bytes()).decode().splitlines()]
        data = gzip.compress("".join(json.dumps(x) + "\n" for x in edit(lines)).encode())
        p.write_bytes(data)
        index = json.loads((self.dir / "index.json").read_text())
        for f in index["files"]:
            if f["name"] == name:
                f["sha256"], f["bytes"] = sha256(data).hexdigest(), len(data)
        (self.dir / "index.json").write_text(json.dumps(index))

    def test_a_file_that_is_not_the_one_the_index_names_is_refused_whole(self):
        p = self.dir / "pdp1.jsonl.gz"
        p.write_bytes(p.read_bytes() + b"x")
        dst = self.empty()
        with self.assertRaises(pressing.Refused):
            pressing.merge(dst, self.dir)
        self.assertIsNone(dst.one("SELECT * FROM catalog"))

    def test_a_newer_format_is_refused(self):
        index = json.loads((self.dir / "index.json").read_text())
        (self.dir / "index.json").write_text(json.dumps({**index, "pressing": pressing.FORMAT + 1}))
        with self.assertRaisesRegex(pressing.Refused, "newer Liner Notes"):
            pressing.read_index(self.dir)
        (self.dir / "index.json").write_text(json.dumps({**index, "min_app": "99.0.0"}))
        with self.assertRaisesRegex(pressing.Refused, "99.0.0"):
            pressing.read_index(self.dir)

    def test_a_newer_file_format_is_left_for_the_one_this_version_reads(self):
        index = json.loads((self.dir / "index.json").read_text())
        f2 = {**index["files"][1], "name": "pdp1.f2.jsonl.gz", "format": 2}
        index["files"].append(f2)
        (self.dir / "index.json").write_text(json.dumps(index))
        self.assertNotIn("pdp1.f2.jsonl.gz", [f["name"] for f in pressing.read_index(self.dir)["files"]])

    def test_a_header_of_a_newer_format_or_another_file_is_refused(self):
        self.rewrite("pdp1.jsonl.gz", lambda ls: [{**ls[0], "pressing": 2}] + ls[1:])
        with self.assertRaisesRegex(pressing.Refused, "format 2"):
            pressing.merge(self.empty(), self.dir)
        self.rewrite("pdp1.jsonl.gz", lambda ls: [{**ls[0], "pressing": 1, "system": "nes"}] + ls[1:])
        with self.assertRaisesRegex(pressing.Refused, "another file"):
            pressing.merge(self.empty(), self.dir)

    def test_unknown_tables_and_fields_and_bad_rows_are_skipped_and_counted(self):
        def edit(ls):
            out = []
            for x in ls:
                if x.get("t") == "catalog" and x["qid"] == "Q782919":
                    x = {**x, "year": 12345, "mood": "glad"}
                out.append(x)
            return out + [{"t": "tapes", "sha1": "0" * 40}, {"t": "dumps", "sha1": "0" * 40},
                          {"t": "catalog", "system": "pdp1", "qid": "not a qid",
                                                              "label": "x"},
                          {"t": "catalog", "system": "nes", "qid": "Q5", "label": "on another system"},
                          {"t": "items", "qid": "Q7", "facts": "not an object", "fetched_at": READ}]
        self.rewrite("pdp1.jsonl.gz", edit)
        dst = self.empty()
        report = pressing.merge(dst, self.dir)
        data = next(r for r in report["files"] if r["name"] == "pdp1.jsonl.gz")
        self.assertEqual(data["skipped"], {"fields": {"catalog.year (bad)": 1, "catalog.mood": 1, "items.facts (bad)": 1},
                                           "tables": {"tapes": 1}, "invalid": {"catalog": 2, "dumps": 1}})
        self.assertIsNone(dst.one("SELECT year FROM catalog WHERE qid = 'Q782919'")["year"])
        self.assertEqual(dst.one("SELECT facts FROM items WHERE qid = 'Q7'")["facts"], "{}")
        self.assertEqual(dst.one("SELECT COUNT(*) AS n FROM catalog")["n"], 2)

    # -- the command line --

    def test_press_export_check_and_merge_from_the_command_line(self):
        data = Path(self.tmp.name) / "data"
        out = Path(self.tmp.name) / "cli"
        self.addCleanup(lambda: cli._LOCK and cli._LOCK.close())  # held for the life of a real process
        with mock.patch.dict(os.environ, {"LINER_NOTES_DATA": str(data)}):
            src = Store(cli.config.load().db)
            with mock.patch("time.time", return_value=READ):
                history.refresh_catalog(src, Wiki(), "pdp1")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(cli.main(["press", "export", "--systems", "pdp1", "--out", str(out)]), 0)
            self.assertIn("pdp1.jsonl.gz", err.getvalue())
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                self.assertEqual(cli.main(["press", "check", str(out)]), 0)
            self.assertIn('pdp1.jsonl.gz: {"rows": {"catalog": 2}}', said.getvalue())
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["press", "merge", str(out)]), 0)
                self.assertEqual(cli.main(["press", "export", "--systems", "nowhere", "--out", str(out)]), 2)
        self.assertLess(abs(time.time() - src.setting("pressing")["merged_at"]), 60)
        # A pressing merged before the first start leaves the welcome to come.
        new = Path(self.tmp.name) / "new"
        with mock.patch.dict(os.environ, {"LINER_NOTES_DATA": str(new)}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["press", "merge", str(out)]), 0)
            self.assertFalse(welcome.settle(Store(cli.config.load().db)))


class ListsTest(unittest.TestCase):
    """Dumps, their games and names from a pressing (phase 2): an install that merges one holds the
    same dumps, games, joins, names and Missing groups as one that read the lists itself, with the
    corrections both have applied. The Game Boy's lists and rdb (test_dumps), MAME's list for the
    Arcade and the Neo Geo (test_mame), and the Commodore 64's rdb alone, which has no dump lists."""

    GB = (("Q1", "Lantern Moth", 1992), ("Q2", "The Hollow Family", 1993), ("Q3", "Snow Ward", 1990),
          ("Q5", "Tin Knight", 1994), ("Q6", "Nothing Dumped", 1995))
    ARCADE = (("Q11", "Pac-Man", 1980), ("Q12", "Gran Trak 10", 1974), ("Q13", "Computer Space", 1971))
    C64 = (("Q21", "Lantern Moth", 1993), ("Q22", "Paper Comet", 1985))
    RECS = test_dumps.RECS + [{"name": "Hotaru Ga (Japan) [T-En by Someone]", "releaseyear": 1991}]
    MAME_RECS = [{"name": "Pac-Man (Midway)", "releaseyear": 1980, "developer": "Namco"}]
    C64_RECS = [{"name": "Lantern Moth (USA)", "releaseyear": 1993, "developer": "Moth Works"},
                {"name": "Paper Comet (Europe)", "releaseyear": 1985}, {"name": "Unknown Thing (Europe)"}]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.dir = self.root / "2027-01"

    def store(self) -> Store:
        s = Store(":memory:")
        self.addCleanup(s._memory.close)
        return s

    def correct(self, st: Store) -> None:
        """The corrections both installs have: a dump made a game of its own, a game renamed, a
        dump said to be a Wikidata game, a catalogue game said to be no game."""
        corrections.save(st, "gb", "apart", "sha1:" + test_dumps.sha(3))
        corrections.save(st, "gb", "name", "sha1:" + test_dumps.sha(7), "The Hollow Family Deluxe")
        corrections.save(st, "gb", "is", "sha1:" + test_dumps.sha(9), "Q5")
        corrections.save(st, "arcade", "year", "sha1:" + dumps.machine_sha("gtrak10"), "1975")

    def read(self) -> Store:
        """An install that read everything itself, at READ."""
        st = self.store()
        for sid, games in (("gb", self.GB), ("arcade", self.ARCADE), ("neogeo", self.ARCADE), ("c64", self.C64)):
            for qid, label, year in games:
                st.run("INSERT INTO catalog(system, qid, label, aliases, year) VALUES(?,?,?,?,?)",
                       (sid, qid, label, json.dumps([label]), year))
            st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES(?,?,?)", (sid, READ, len(games)))
        self.correct(st)
        with mock.patch("time.time", return_value=READ):
            needs.refresh(st, None, test_mame.fetch(), ["mame"])
            for sid, recs in (("gb", self.RECS), ("arcade", self.MAME_RECS), ("neogeo", []), ("c64", self.C64_RECS)):
                names.refresh(st, sid, lambda url, timeout=None, r=recs: test_names.rdb(r), gate=boxart.Gate(),
                              clonelists=self.root / "clonelists", dumps_fetch=test_dumps.Lists())
        st.run("INSERT INTO needs_found(source, subject, need, level) VALUES('wikipedia', 'Lantern Moth', "
               "'lightgun', 'optional')")
        st.set_setting(needs.WIKI_STATE, {"at": READ, "articles": 1})
        st.run("INSERT INTO gems(title, snippet, fetched, why, why_rev, warmed, shown) VALUES"
               "('Lantern Moth', 'a <span>cult</span> hit', ?, 'It has a cult following.', 7, 5, 6)", (READ,))
        st.set_setting(gems.STATE, {"at": READ, "count": 1})
        return st

    def held(self, st: Store) -> dict:
        """Everything the dumps, their joins and the names come to, by keys that don't depend on ids."""
        grp = "(SELECT grp FROM titles t WHERE t.id = {})"
        return {
            "dumps": table(st, f"SELECT system, sha1, name, crc32, size, serial, region, langs, flags, source, grp, "
                               f"{grp.format('dumps.title')} AS game FROM dumps ORDER BY system, sha1"),
            "titles": table(st, "SELECT system, grp, name, sort_name, year, month, developer, publisher, genre, kind, "
                                "qid, work_qid, how, gone_at IS NULL AS here, fixed FROM titles ORDER BY system, grp"),
            "parts": table(st, f"SELECT {grp.format('p.title')} AS game, name, qid FROM title_parts p ORDER BY 1, 2"),
            "dumped": table(st, "SELECT system, qid, dumped FROM catalog ORDER BY system, qid"),
            "state": table(st, "SELECT system, files, count FROM dump_state ORDER BY system"),
            "names": table(st, f"SELECT system, key, title, search, year, developer, publisher, genre, source, qid, "
                               f"langs, fan_langs, chip, size, {grp.format('known_names.title_id')} AS game "
                               f"FROM known_names ORDER BY system, source, key"),
            "corrections": table(st, "SELECT system, kind, subject, state FROM corrections ORDER BY 1, 2, 3"),
            "needs": table(st, "SELECT * FROM needs_found ORDER BY source, subject, need"),
            "gems": table(st, "SELECT title, snippet, fetched, why, why_rev FROM gems ORDER BY title"),
            "unlisted": {sid: [r["name"] for r in dumps.unlisted(st, sid)] for sid in ("gb", "arcade", "neogeo")},
        }

    def test_a_merged_install_holds_what_one_that_read_the_lists_holds(self):
        src = self.read()
        index = pressing.export(src, self.dir, ["gb", "arcade", "neogeo", "c64"], tag="2027-01")
        rows = {f["name"]: f["rows"] for f in index["files"]}
        self.assertEqual(rows["gb.jsonl.gz"]["dumps"], 9)
        self.assertEqual(rows["arcade.jsonl.gz"]["dumps"], 8)
        self.assertNotIn("dumps", rows["c64.jsonl.gz"])
        self.assertEqual(rows["c64.jsonl.gz"]["known_names"], 3)
        self.assertEqual(index["sources"]["mame"]["release"], "mame0289")
        # Not one correction is in it: the games as the lists made them.
        gb = [json.loads(x) for x in gzip.open(self.dir / "gb.jsonl.gz").read().splitlines()[1:]]
        self.assertFalse([r for r in gb if r["t"] == "titles" and r["grp"].startswith(corrections.APART)])
        self.assertIn("The Hollow Family", {r["name"] for r in gb if r["t"] == "titles"})
        lists = [r for r in gb if r["t"] in ("dumps", "titles", "title_parts", "known_names")]
        self.assertFalse({"qid", "work_qid", "how", "dumped", "title_id"} & {k for r in lists for k in r})
        self.assertFalse(any("title" in r for r in lists if r["t"] == "dumps"))  # a game's id is the install's

        dst = self.store()
        self.correct(dst)
        report = pressing.merge(dst, self.dir)
        self.assertEqual(sorted(report["joined"]), ["arcade", "c64", "gb", "neogeo"])
        want, got = self.held(src), self.held(dst)
        for k in want:
            self.assertEqual(got[k], want[k], k)
        self.assertTrue(want["titles"] and want["names"] and want["parts"])  # the comparison compared something
        self.assertIn(("gb", "Q5", 1), {(r["system"], r["qid"], r["dumped"]) for r in want["dumped"]})
        self.assertIn(("gb", "Q6", 0), {(r["system"], r["qid"], r["dumped"]) for r in want["dumped"]})
        # The read times are the pressing's, and nothing is due to be downloaded again.
        self.assertEqual(dst.one("SELECT fetched_at FROM dump_state WHERE system = 'gb'")["fetched_at"], READ)
        self.assertEqual(dst.one("SELECT fetched_at FROM known_state WHERE system = 'c64'")["fetched_at"], READ)
        with mock.patch("time.time", return_value=READ + 86400):
            self.assertEqual(needs.due(dst), [])
            self.assertFalse(any(names.due(dst, sid) for sid in ("gb", "arcade", "neogeo", "c64")))
        self.assertEqual(dst.setting(needs.MAME_STATE)["release"], "mame0289")
        # The gem's warm-up and showing are the install's alone.
        self.assertEqual(dst.one("SELECT warmed, shown FROM gems"), {"warmed": None, "shown": None})

    def test_what_the_install_read_since_stays_and_its_own_gem_state_too(self):
        src = self.read()
        pressing.export(src, self.dir, ["gb"], tag="2027-01")
        dst = self.store()
        dst.run("INSERT INTO dump_state(system, fetched_at, files, count) VALUES('gb', ?, '{}', 0)", (READ + 1,))
        dst.run("INSERT INTO gems(title, snippet, fetched, why, why_rev, warmed, shown) VALUES"
                "('Lantern Moth', 'old', 1, 'An older why.', 9, 5, 6), ('Gone Gem', '', 1, NULL, NULL, NULL, NULL)")
        report = pressing.merge(dst, self.dir)
        gb = next(r for r in report["files"] if r["name"] == "gb.jsonl.gz")
        self.assertEqual((gb.get("dumps"), gb["kept"]["dumps"]), (None, 9))
        self.assertEqual(dst.one("SELECT COUNT(*) AS n FROM dumps")["n"], 0)
        self.assertEqual(table(dst, "SELECT title, snippet, why, why_rev, warmed, shown FROM gems"),
                         [{"title": "Lantern Moth", "snippet": "a <span>cult</span> hit", "why": "An older why.",
                           "why_rev": 9, "warmed": 5, "shown": 6}])

    def test_lists_read_by_an_older_reading_are_read_again(self):
        src = self.read()
        pressing.export(src, self.dir, ["gb"], tag="2027-01")
        index = json.loads((self.dir / "index.json").read_text())
        index["sources"]["libretro-database"]["dumps_reading"] = 0
        (self.dir / "index.json").write_text(json.dumps(index))
        dst = self.store()
        pressing.merge(dst, self.dir)
        self.assertEqual(dst.one("SELECT COUNT(*) AS n FROM dumps")["n"], 9)  # kept meanwhile
        self.assertTrue(dumps.due(dst, "gb"))

    def test_a_forged_row_brings_no_game_a_correction_makes_and_no_dump_of_another_system(self):
        src = self.read()
        pressing.export(src, self.dir, ["gb"], tag="2027-01")
        path = self.dir / "gb.jsonl.gz"
        lines = gzip.open(path).read().splitlines()
        extra = [{"t": "titles", "system": "gb", "grp": "apart:" + "0" * 40, "name": "Forged"},
                 {"t": "dumps", "system": "gb", "sha1": "1" * 40, "name": "Forged", "source": "no-intro",
                  "grp": "apart:" + "0" * 40},
                 {"t": "dumps", "system": "nes", "sha1": "2" * 40, "name": "Elsewhere", "source": "no-intro",
                  "grp": "lantern moth"},
                 {"t": "dumps", "system": "gb", "sha1": "NOT HEX", "name": "Bad", "source": "no-intro", "grp": "x"},
                 {"t": "needs_found", "source": "mame", "subject": "pacman", "need": "lightgun", "level": "required"}]
        with gzip.GzipFile(path, "wb", mtime=0) as f:
            f.write(b"\n".join(lines + [json.dumps(x).encode() for x in extra]) + b"\n")
        index = json.loads((self.dir / "index.json").read_text())
        for f in index["files"]:
            if f["name"] == "gb.jsonl.gz":
                f["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        (self.dir / "index.json").write_text(json.dumps(index))
        dst = self.store()
        report = pressing.merge(dst, self.dir)
        gb = next(r for r in report["files"] if r["name"] == "gb.jsonl.gz")
        self.assertEqual(gb["skipped"]["invalid"], {"titles": 1, "dumps": 3, "needs_found": 1})
        self.assertEqual(gb["dumps"], 9)
        self.assertFalse(dst.one("SELECT 1 AS x FROM titles WHERE name = 'Forged'"))
        self.assertFalse(dst.one("SELECT 1 AS x FROM needs_found WHERE subject = 'pacman' AND need = 'lightgun'"))


class PictureNamesTest(unittest.TestCase):
    """The picture-name index a pressing carries: an install lists no libretro-thumbnails tree, asks
    for no name the index lacks, and asks for the file a link leads to at once."""

    REPO = "Nintendo_-_Game_Boy"
    PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32 + b"\0\0\0\0IEND\xaeB`\x82"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        src = Store(":memory:")
        self.addCleanup(src._memory.close)
        src.run("INSERT INTO catalog(system, qid, label, aliases, year) VALUES('gb', 'Q1', 'Lantern Moth', "
                "'[\"Lantern Moth\"]', 1992)")
        src.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 1)", (READ,))
        src.many("INSERT INTO art_names(repo, kind, name, target) VALUES(?,?,?,?)",
                 [(self.REPO, "box", "Lantern Moth (USA).png", ""),
                  (self.REPO, "box", "Hotaru Ga (Japan).png", "Lantern Moth (USA).png"),
                  (self.REPO, "title", "Lantern Moth (USA).png", "")])
        src.run("INSERT INTO art_names_state(repo, read_at, count) VALUES(?, ?, 3)", (self.REPO, READ))
        self.dir = self.root / "2027-01"
        pressing.export(src, self.dir, ["gb"], tag="2027-01")
        self.dst = Store(":memory:")
        self.addCleanup(self.dst._memory.close)
        self.urls = []

    def fetch(self, url, timeout=None):
        self.urls.append(url)
        if url.endswith(urllib.parse.quote("Named_Boxarts/Lantern Moth (USA).png")):
            return self.PNG
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    def test_the_index_is_merged_and_lists_no_tree(self):
        report = pressing.merge(self.dst, self.dir)
        gb = next(r for r in report["files"] if r["name"] == "gb.jsonl.gz")
        self.assertEqual(gb["written"]["picture names"], 3)
        self.assertEqual(self.dst.one("SELECT target FROM art_names WHERE name = 'Hotaru Ga (Japan).png'")["target"],
                         "Lantern Moth (USA).png")
        self.assertTrue(boxart.names_due(self.dst, "gb"))
        self.assertEqual(boxart.refresh(self.dst, "gb", fetch=self.fetch, gate=boxart.Gate()), 1)
        self.assertEqual(self.urls, [])
        self.assertEqual(self.dst.one("SELECT name FROM boxart WHERE qid = 'Q1'")["name"], "Lantern Moth (USA).png")
        # Picked: not due again until the catalogue or the index moves.
        self.assertFalse(boxart.names_due(self.dst, "gb"))

    def test_no_name_the_index_lacks_is_asked_for_and_a_link_is_followed_at_once(self):
        pressing.merge(self.dst, self.dir)
        game = {"key": "lib/gb/a", "system": "gb", "qid": None, "cover": None, "screenshots": None}
        got = art.get(self.dst, self.root / "art", {**game, "path": "Paper Comet (USA).gb"}, "box", self.fetch,
                      boxart.Gate(), switched=False)
        self.assertEqual((got, self.urls), ((None, False), []))
        path, new = art.get(self.dst, self.root / "art", {**game, "key": "lib/gb/b", "path": "Hotaru Ga (Japan).gb"},
                            "box", self.fetch, boxart.Gate(), switched=False)
        self.assertTrue(new and path.read_bytes() == self.PNG)
        self.assertEqual(len(self.urls), 1)
        self.assertTrue(self.urls[0].endswith(urllib.parse.quote("Named_Boxarts/Lantern Moth (USA).png")))

    def test_new_names_look_again_for_the_systems_pictures_libretro_lacked(self):
        for key, kind, file, error in (("lib/gb/a", "snap", None, ""), ("lib/gb/a", "title", "gb/t.png", ""),
                                       ("lib/gb/b", "snap", None, "timed out"), ("lib/nes/c", "snap", None, ""),
                                       ("item:gb/Q1", "snap", None, ""), ("item:gbc/Q1", "snap", None, "")):
            self.dst.run("INSERT INTO art(key, kind, file, via, tried_at, retry_at, tries, error) "
                         "VALUES(?,?,?,'',0,0,0,?)", (key, kind, file, error))
        for key, system in (("lib/gb/a", "gb"), ("lib/gb/b", "gb"), ("lib/nes/c", "nes")):
            self.dst.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                         "VALUES(?, 'lib', ?, ?, 'x', 'x', 'x', 0, 0)", (key, system, system))
        pressing.merge(self.dst, self.dir)
        left = {(r["key"], r["kind"]) for r in self.dst.all("SELECT key, kind FROM art")}
        # The misses go; a picture, a failure still waiting and other systems' misses stay.
        self.assertEqual(left, {("lib/gb/a", "title"), ("lib/gb/b", "snap"), ("lib/nes/c", "snap"),
                                ("item:gbc/Q1", "snap")})

    def test_a_repository_the_pressing_read_before_the_install_did_stays(self):
        self.dst.run("INSERT INTO art_names_state(repo, read_at, count) VALUES(?, ?, 0)", (self.REPO, READ + 1))
        report = pressing.merge(self.dst, self.dir)
        gb = next(r for r in report["files"] if r["name"] == "gb.jsonl.gz")
        self.assertEqual(gb["kept"]["picture names"], 3)
        self.assertIsNone(self.dst.one("SELECT 1 AS x FROM art_names"))


if __name__ == "__main__":
    unittest.main()
