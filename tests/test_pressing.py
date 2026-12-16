"""The monthly pressing (pressing.py): its format, and merging one without losing what the install
read or decided itself. Offline, from the fixtures: the PDP-1's catalogue, Spacewar!'s credits and
the Tennis for Two article."""

import contextlib
import gzip
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from linernotes import __main__ as cli
from linernotes import corrections, history, pressing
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
        self.assertEqual(dst.one("SELECT linked_at FROM known_state")["linked_at"], 0)  # joined again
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
        self.assertEqual({r["key"] for r in table(dst, "SELECT key FROM settings")}, {"pressing"})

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
            return out + [{"t": "dumps", "sha1": "0" * 40}, {"t": "catalog", "system": "pdp1", "qid": "not a qid",
                                                              "label": "x"},
                          {"t": "catalog", "system": "nes", "qid": "Q5", "label": "on another system"},
                          {"t": "items", "qid": "Q7", "facts": "not an object", "fetched_at": READ}]
        self.rewrite("pdp1.jsonl.gz", edit)
        dst = self.empty()
        report = pressing.merge(dst, self.dir)
        data = next(r for r in report["files"] if r["name"] == "pdp1.jsonl.gz")
        self.assertEqual(data["skipped"], {"fields": {"catalog.year (bad)": 1, "catalog.mood": 1, "items.facts (bad)": 1},
                                           "tables": {"dumps": 1}, "invalid": {"catalog": 2}})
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


if __name__ == "__main__":
    unittest.main()
