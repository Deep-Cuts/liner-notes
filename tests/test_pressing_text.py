"""A pressing's data as sorted text in masters (pressing.py, docs/design/masters.md section 3):
``export(text=True)`` writes it, ``text_rows`` reads it back, ``pack`` makes a pressing of it. A
packed pressing merges into an install exactly as an exported one does, the same tree packs to the
same bytes, and a split articles file packs to the same file as an unsplit one. Offline, from the
fixtures test_pressing reads."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_pressing
from linernotes import __main__ as cli
from linernotes import pressing
from linernotes.store import Store

READ = test_pressing.READ
TAG = "2027-01"


def files(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(Path(folder).iterdir())}


class TextTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.masters = self.root / "masters"
        self.masters.mkdir()
        (self.masters / "withdrawn.tsv").write_text("# kind, system, key, day, ref, why\n")

    def store(self) -> Store:
        s = Store(":memory:")
        self.addCleanup(s._memory.close)
        return s

    def lists_store(self):
        """test_pressing's install that read the Game Boy's, the Arcade's, the Neo Geo's and the
        C64's lists and names, MAME's needs and a gem, with its helpers (correct, held)."""
        lt = test_pressing.ListsTest()
        lt.setUp()
        self.addCleanup(lt.doCleanups)
        return lt, lt.read()

    def round_trip(self, src: Store, ids: list[str]) -> tuple[Path, Path]:
        """The same store exported as a pressing, and exported as text then packed."""
        exported, packed = self.root / "exported", self.root / "packed"
        pressing.export(src, exported, ids, tag=TAG)
        pressing.export(src, self.masters, ids, text=True, retool_licence="BSD 3-Clause, in full")
        pressing.pack(self.masters, packed, TAG)
        return exported, packed

    def test_a_packed_pressing_merges_as_an_exported_one_does(self):
        src = test_pressing.source_store()
        self.addCleanup(src._memory.close)
        exported, packed = self.round_trip(src, ["pdp1"])
        a, b = self.store(), self.store()
        pressing.merge(a, exported)
        pressing.merge(b, packed)
        for sql in ("SELECT * FROM catalog ORDER BY qid", "SELECT * FROM catalog_state", "SELECT * FROM items",
                    "SELECT * FROM labels ORDER BY qid", "SELECT * FROM machines", "SELECT * FROM studios",
                    "SELECT title, revid, lead, sections, words, checked_at FROM articles ORDER BY title"):
            self.assertEqual(test_pressing.table(b, sql), test_pressing.table(a, sql), sql)
        self.assertTrue(test_pressing.table(b, "SELECT * FROM labels"))  # the comparison compared something
        ia, ib = (json.loads((d / "index.json").read_text()) for d in (exported, packed))
        self.assertEqual(ib["sources"], ia["sources"])
        self.assertEqual([(f["name"], f["rows"], f["read_at"]) for f in ib["files"]],
                         [(f["name"], f["rows"], f["read_at"]) for f in ia["files"]])
        self.assertIn("BSD 3-Clause, in full", (packed / "CREDITS.md").read_text())
        self.assertTrue((packed / "LICENCE.md").is_file())

    def test_dump_lists_names_needs_and_gems_come_through_too(self):
        lt, src = self.lists_store()
        ids = ["gb", "arcade", "neogeo", "c64"]
        exported, packed = self.round_trip(src, ids)
        held = []
        for folder in (exported, packed):
            dst = lt.store()
            lt.correct(dst)
            pressing.merge(dst, folder)
            held.append(lt.held(dst))
        for k in held[0]:
            self.assertEqual(held[1][k], held[0][k], k)
        self.assertTrue(held[1]["dumps"] and held[1]["names"] and held[1]["needs"] and held[1]["gems"])

    def test_rows_are_sorted_by_table_then_key_whatever_order_the_store_gives(self):
        lt, src = self.lists_store()
        pressing.export(src, self.masters, ["gb"], text=True)
        first = files(self.masters / "data")
        lines = (self.masters / "data" / "gb.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(lines[0]), {"pressing": 1, "system": "gb", "part": "data"})
        rows = [json.loads(x) for x in lines[1:]]
        keys = [pressing.sort_key(r["t"], r) for r in rows]
        self.assertEqual(keys, sorted(keys))
        tables = [r["t"] for r in rows]
        self.assertEqual(sorted(set(tables), key=tables.index),
                         [t for t in pressing.TABLES if t in tables])  # TABLES' order
        self.assertLess(tables.index("catalog"), tables.index("dumps"))
        # The same rows put in backwards make the same text.
        backwards = lt.store()
        for t in ("catalog", "catalog_state", "dumps", "titles", "title_parts", "dump_state", "known_names",
                  "known_state", "settings"):
            got = src.all(f"SELECT * FROM {t} ORDER BY rowid DESC")
            for r in got:
                backwards.run(f"INSERT OR REPLACE INTO {t}({', '.join(r)}) VALUES({', '.join('?' * len(r))})",
                              tuple(r.values()))
        again = self.root / "again"
        pressing.export(backwards, again, ["gb"], text=True)
        self.assertEqual(files(again / "data")["gb.jsonl"], first["gb.jsonl"])

    def test_numbers_sort_as_numbers(self):
        rows = [{"sha1": "a", "kind": "title", "rank": n, "take": "t"} for n in (10, 2, 1)]
        self.assertEqual([r["rank"] for r in sorted(rows, key=lambda r: pressing.sort_key("frames", r))], [1, 2, 10])

    def test_the_same_tree_packs_to_the_same_bytes(self):
        src = test_pressing.source_store()
        self.addCleanup(src._memory.close)
        pressing.export(src, self.masters, ["pdp1"], text=True)
        state = json.loads((self.masters / "data" / "state.json").read_text())
        self.assertEqual(state["files"]["pdp1.jsonl"], {"read_at": {"wikidata": READ}})
        pressing.pack(self.masters, self.root / "one", TAG)
        with mock.patch("time.time", return_value=READ + 999_999):
            pressing.pack(self.masters, self.root / "two", TAG)
        self.assertEqual(files(self.root / "one"), files(self.root / "two"))
        index = json.loads((self.root / "one" / "index.json").read_text())
        newest = max(v for f in index["files"] for v in f["read_at"].values())
        self.assertEqual(index["built"], pressing.datetime.datetime.fromtimestamp(
            newest, pressing.datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))  # the newest read, not now
        with self.assertRaises(ValueError):  # never over another pressing
            pressing.pack(self.masters, self.root / "one", TAG)

    def test_a_split_articles_file_packs_to_the_same_file(self):
        src = test_pressing.source_store()
        self.addCleanup(src._memory.close)
        for n, title in enumerate(("Zork", "1942", "apple", "Bubble"), 10):
            src.run("INSERT INTO catalog(system, qid, label, aliases, enwiki) VALUES('pdp1', ?, ?, '[]', ?)",
                    (f"Q{n}", title, title))
            test_pressing.history.save_article(src, title, test_pressing.tennis(n))
        pressing.export(src, self.masters, ["pdp1"], text=True)
        pressing.pack(self.masters, self.root / "whole", TAG)
        with mock.patch.object(pressing, "TEXT_SPLIT", 1000):
            pressing.export(src, self.masters, ["pdp1"], text=True)
        split = sorted(p.name for p in (self.masters / "data").glob("pdp1.articles*"))
        self.assertEqual(split, ["pdp1.articles.0.jsonl", "pdp1.articles.a.jsonl", "pdp1.articles.b.jsonl",
                                 "pdp1.articles.s.jsonl", "pdp1.articles.z.jsonl"])
        self.assertIn("pdp1.articles.jsonl", json.loads((self.masters / "data" / "state.json").read_text())["files"])
        pressing.pack(self.masters, self.root / "split", TAG)
        self.assertEqual(files(self.root / "split"), files(self.root / "whole"))
        pressing.export(src, self.masters, ["pdp1"], text=True)  # back to one file: the split ones go
        self.assertEqual(sorted(p.name for p in (self.masters / "data").glob("pdp1.articles*")),
                         ["pdp1.articles.jsonl"])

    def test_a_tree_with_a_withdrawn_row_is_not_packed_and_the_log_reaches_the_index(self):
        src = test_pressing.source_store()
        self.addCleanup(src._memory.close)
        pressing.export(src, self.masters, ["pdp1"], text=True)
        log = self.masters / "withdrawn.tsv"
        log.write_text(log.read_text() + "article\t\tSpacewar!\t2027-01-04\t#3\tthe notice's sender\n")
        with self.assertRaises(pressing.Refused):
            pressing.pack(self.masters, self.root / "out", TAG)
        # The commit that adds the line deletes the rows.
        src.run("DELETE FROM articles WHERE title = 'Spacewar!'")
        pressing.export(src, self.masters, ["pdp1"], text=True)
        index = pressing.pack(self.masters, self.root / "out", TAG)
        self.assertEqual(index["withdrawn"], [{"kind": "article", "system": "", "key": "Spacewar!",
                                               "day": "2027-01-04", "ref": "#3"}])
        self.assertNotIn("sender", (self.root / "out" / "index.json").read_text())

    def test_export_text_pack_and_check_from_the_command_line(self):
        data = self.root / "install"
        out = self.root / "cli"
        self.addCleanup(lambda: cli._LOCK and cli._LOCK.close())
        with mock.patch.dict(os.environ, {"LINER_NOTES_DATA": str(data)}):
            src = Store(cli.config.load().db)
            with mock.patch("time.time", return_value=READ):
                test_pressing.history.refresh_catalog(src, test_pressing.Wiki(), "pdp1")
            with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["press", "export", "--systems", "pdp1", "--text", str(self.masters)]), 0)
                self.assertEqual(cli.main(["press", "check-masters", str(self.masters)]), 0)
                self.assertEqual(cli.main(["press", "pack", str(self.masters), str(out), "--tag", TAG]), 0)
                self.assertEqual(cli.main(["press", "pack", str(self.masters), str(self.root / "x"), "--tag", "x"]), 1)
            self.assertIn("pdp1.jsonl", err.getvalue())
            with contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(cli.main(["press", "check", str(out)]), 0)
            self.assertIn('pdp1.jsonl.gz: {"rows": {"catalog": 2}}', said.getvalue())

    def test_text_export_preserves_existing_tosec_source_and_files(self):
        data = self.masters / pressing.TEXT
        data.mkdir()
        (data / "c64.tosec.jsonl").write_text('{"pressing":1,"system":"c64","part":"tosec"}\n')
        tosec_source = {"licence": "none stated; credited", "release": "2025-03-13", "url": "https://www.tosecdev.org"}
        (data / pressing.STATE).write_text(json.dumps({
            "pressing": pressing.FORMAT,
            "files": {"c64.tosec.jsonl": {"read_at": {"tosec": READ}}},
            "sources": {"tosec": tosec_source},
        }))
        src = test_pressing.source_store()
        self.addCleanup(src._memory.close)
        state = pressing.export(src, self.masters, ["pdp1"], text=True)
        saved = json.loads((data / pressing.STATE).read_text())
        for obj in (state, saved):
            self.assertEqual(obj["files"]["c64.tosec.jsonl"], {"read_at": {"tosec": READ}})
            self.assertIn("pdp1.jsonl", obj["files"])
            self.assertEqual(obj["sources"]["tosec"], tosec_source)
            self.assertIn("wikidata", obj["sources"])


if __name__ == "__main__":
    unittest.main()
