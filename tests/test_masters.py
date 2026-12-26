"""Masters' check (masters.py, docs/design/masters.md): every file it keeps parses and nothing its
takedown log lists is in it. Offline, on a tree made here."""

import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linernotes import __main__ as cli
from linernotes import masters, pressbuild, pressing

SHA = "a" * 40
TAKE = "0123456789abcdef"
PNG = pressing.PNG_SIGNATURE + b"a frame"
READ = 1_790_000_000.0


def manifest_line(sha1=SHA, kind="title", rank=1, take=TAKE, data=PNG, system="nes") -> str:
    return "\t".join([system, sha1, "no-intro", kind, str(rank), take, "256", "240", str(len(data)), "600",
                      "r1", "owner", "2026-12-15", hashlib.sha256(data).hexdigest()])


class MastersTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for d in ("data", "frames", "verdicts"):
            (self.root / d).mkdir()
            (self.root / d / ".gitkeep").write_text("")
        (self.root / "withdrawn.tsv").write_text("# kind, system, key, day, ref, why\n")

    def problems(self) -> list[str]:
        return masters.check(self.root)[0]

    def fill(self) -> None:
        """A system's data and articles, the shared file, a frame and a verdict, all in order."""
        data = self.root / "data"
        w = pressing.TextWriter(data, "nes", "data")
        w.row("items", {"qid": "Q2", "label": "Tin Knight", "description": None, "enwiki": "Tin Knight",
                        "facts": {}, "fetched_at": READ})
        w.row("catalog", {"system": "nes", "qid": "Q2", "label": "Tin Knight", "aliases": [], "year": 1990,
                          "enwiki": "Tin Knight", "links": 3, "kind": "", "released": "", "others": [], "places": []})
        w.row("catalog", {"system": "nes", "qid": "Q10", "label": "Lantern Moth", "aliases": ["Hotaru"],
                          "year": 1991, "enwiki": None, "links": 1, "kind": "", "released": "", "others": [],
                          "places": []})
        w.close()
        w = pressing.TextWriter(data, "nes", "articles")
        for title in ("Tin Knight", "Lantern Moth"):
            w.row("articles", {"title": title, "revid": 7, "lead": "<p>Hi</p>", "sections": [], "words": 1,
                               "fetched_at": READ, "checked_at": READ})
        w.close()
        w = pressing.TextWriter(data, None, "shared")
        w.row("labels", {"qid": "Q5", "label": "Moth Works", "enwiki": None, "fetched_at": READ})
        w.close()
        (data / "state.json").write_text(json.dumps({"pressing": 1, "sources": {},
                                                     "files": {"nes.jsonl": {"read_at": {"wikidata": READ}}}}))
        (self.root / "frames" / "nes" / SHA).mkdir(parents=True)
        (self.root / "frames" / "nes" / SHA / f"{TAKE}.png").write_bytes(PNG)
        (self.root / "frames" / "nes.tsv").write_text(masters.MANIFEST_HEADER + "\n" + manifest_line() + "\n")
        (self.root / "verdicts" / "nes.tsv").write_text(
            "# Picture Disc verdicts, format 1\n"
            + "\t".join(["nes", SHA, "snap", "*", "none", "", "", "2026-12-15"]) + "\n"
            + "\t".join(["nes", SHA, "title", TAKE, "best", "", "", "2026-12-15"]) + "\n")

    def withdraw(self, *lines: str) -> None:
        with open(self.root / "withdrawn.tsv", "a") as f:
            f.write("".join(line + "\n" for line in lines))

    def test_an_empty_tree_is_in_order(self):
        problems, held = masters.check(self.root)
        self.assertEqual(problems, [])
        self.assertEqual(held, {"data": {}, "frames": 0, "verdicts": 0, "withdrawn": 0})

    def test_a_filled_tree_is_in_order_and_its_rows_are_sorted(self):
        self.fill()
        problems, held = masters.check(self.root)
        self.assertEqual(problems, [])
        self.assertEqual(held["data"]["nes.jsonl"], {"catalog": 2, "items": 1})
        self.assertEqual((held["frames"], held["verdicts"]), (1, 2))
        lines = (self.root / "data" / "nes.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(lines[0]), {"pressing": 1, "system": "nes", "part": "data"})  # no tag
        self.assertEqual([(json.loads(x)["t"], json.loads(x)["qid"]) for x in lines[1:]],
                         [("catalog", "Q10"), ("catalog", "Q2"), ("items", "Q2")])  # by table, then key
        self.assertTrue(lines[1].startswith('{"t":"catalog","system":"nes","qid":"Q10","label":'))

    def test_what_the_log_withdraws_fails_the_check(self):
        self.fill()
        self.withdraw("article\t\tLantern Moth\t2027-01-04\t#3\ta notice from its publisher",
                      f"frame\tnes\t{SHA}/{TAKE}\t2027-01-04\t#4\tthe publisher's logo",
                      "item\tsnes\tQ2\t2027-01-04\t#5\tthe SNES game's: its credits go, nes' catalogue row stays")
        problems = self.problems()
        self.assertEqual(sorted(problems), [
            "data/nes.articles.jsonl: line 2: the article 'Lantern Moth' is withdrawn",
            "data/nes.jsonl: line 4: the item Q2 is withdrawn",
            f"frames/nes.tsv: line 2: the frame {SHA}/{TAKE} is withdrawn"])
        # A PNG no line lists is caught too, as the same dump captured again makes the same frame.
        (self.root / "frames" / "nes.tsv").write_text(masters.MANIFEST_HEADER + "\n")
        self.assertIn(f"frames/nes: nes/{SHA}/{TAKE}.png is withdrawn", self.problems())

    def test_a_withdrawal_needs_its_why_in_masters_and_never_reaches_an_index(self):
        self.withdraw("article\t\tLantern Moth\t2027-01-04\t#3")
        self.assertEqual(len(self.problems()), 1)
        self.assertEqual(pressbuild.read_withdrawn(self.root / "withdrawn.tsv")[0]["why"], "")  # a build reads it
        (self.root / "withdrawn.tsv").write_text("article\t\tLantern Moth\t2027-01-04\t#3\tthe notice's details\n")
        got = pressbuild.read_withdrawn(self.root / "withdrawn.tsv", why=True)
        self.assertEqual(got[0]["why"], "the notice's details")
        index = pressing.write_index(self.root, "2027-01", [], built=READ, withdrawn=got)
        self.assertEqual(index["withdrawn"], [{"kind": "article", "system": "", "key": "Lantern Moth",
                                               "day": "2027-01-04", "ref": "#3"}])

    def test_rows_out_of_order_in_the_wrong_file_or_unreadable_fail(self):
        self.fill()
        p = self.root / "data" / "nes.jsonl"
        lines = p.read_text().splitlines()
        p.write_text("\n".join([lines[0], lines[2], lines[1], lines[3],
                                '{"t":"labels","qid":"Q5","label":"x","enwiki":null,"fetched_at":1}',
                                '{"t":"catalog","system":"snes","qid":"Q99","label":"x"}',
                                '{"t":"catalog","qid":"nope","label":"x"}']) + "\n")
        problems = self.problems()
        self.assertIn("data/nes.jsonl: line 3: out of order (by table, then key)", problems)
        self.assertIn("data/nes.jsonl: line 5: a labels row, which a data file doesn't carry", problems)
        self.assertIn("data/nes.jsonl: line 6: a catalog row of snes", problems)
        self.assertTrue(any(x.startswith("data/nes.jsonl: line 7: a catalog row that doesn't read") for x in problems))
        (self.root / "data" / "shared.jsonl").write_text('{"pressing":1,"tag":"2027-01","system":null,"part":"shared"}\n')
        self.assertIn("data/shared.jsonl: shared.jsonl: its header names another file.", self.problems())

    def test_files_masters_does_not_keep_and_frames_that_differ_fail(self):
        self.fill()
        (self.root / "data" / "nes.jsonl.gz").write_bytes(b"")
        (self.root / "data" / "notes.txt").write_text("")
        other = "b" * 40
        (self.root / "frames" / "nes" / other).mkdir()
        (self.root / "frames" / "nes" / other / f"{TAKE}.png").write_bytes(PNG)
        (self.root / "frames" / "nes" / SHA / f"{TAKE}.png").write_bytes(PNG + b"!")
        (self.root / "verdicts" / "nes.tsv").write_text("nes\tnot-a-sha1\ttitle\t0123\tok\t\t\t\n")
        problems = self.problems()
        for want in ("data/nes.jsonl.gz: not a file masters keeps", "data/notes.txt: not a file masters keeps",
                     f"frames/nes: nes/{other}/{TAKE}.png is in no manifest line",
                     f"frames/nes.tsv: line 2: frames/nes/{SHA}/{TAKE}.png is not the PNG its line names",
                     "verdicts/nes.tsv: line 1: not a verdict line"):
            self.assertIn(want, problems)

    def test_frames_and_verdicts_by_liner_notes_ids(self):
        """Picture Disc's publish writes Liner Notes' ids: its own zx is zxspectrum here."""
        sha = "c" * 40
        (self.root / "frames" / "zxspectrum" / sha).mkdir(parents=True)
        (self.root / "frames" / "zxspectrum" / sha / f"{TAKE}.png").write_bytes(PNG)
        (self.root / "frames" / "zxspectrum.tsv").write_text(
            masters.MANIFEST_HEADER + "\n" + manifest_line(sha1=sha, system="zxspectrum") + "\n")
        (self.root / "verdicts" / "zxspectrum.tsv").write_text(
            "\t".join(["zxspectrum", sha, "title", TAKE, "ok", "", "", "2026-12-16"]) + "\n")
        self.assertEqual(self.problems(), [])
        for folder in ("frames", "verdicts"):
            (self.root / folder / "zxspectrum.tsv").rename(self.root / folder / "zx.tsv")
        (self.root / "frames" / "zxspectrum").rename(self.root / "frames" / "zx")
        problems = self.problems()
        for want in ("frames/zx: not a system's folder (by Liner Notes' id)", "frames/zx.tsv: not a file masters keeps",
                     "verdicts/zx.tsv: not a file masters keeps"):
            self.assertIn(want, problems)

    def test_a_frame_withdrawn_by_its_dos_program_reads(self):
        """Picture Disc's DOS games are withdrawn by a program; the line reads here, and keeping the
        dumps it starts out is Picture Disc's publish's job, since nothing here names their programs."""
        self.fill()
        self.withdraw("frame\tdos\tprogram:0a0b0c0d:4096\t2027-01-04\t#6\tthe holder's notice",
                      "frame\t\tPROGRAM:FFFF0001:512\t2027-01-04\t#6\tthe same, every system")
        self.assertEqual(self.problems(), [])
        got = pressbuild.read_withdrawn(self.root / "withdrawn.tsv", why=True)
        self.assertEqual(pressbuild._frames_gone(got), [])
        self.withdraw("frame\tdos\tprogram:0a0b0c0d\t2027-01-04\t#6\tno size")
        self.assertEqual(len(self.problems()), 1)

    def test_a_split_articles_file_holds_only_its_letter(self):
        data = self.root / "data"
        w = pressing.TextWriter(data, "nes", "articles")
        for title in ("Tin Knight", "Lantern Moth", "1942", "tiny"):
            w.row("articles", {"title": title, "revid": 1, "lead": "x" * 40, "sections": [], "words": 1,
                               "fetched_at": READ, "checked_at": READ})
        with mock.patch.object(pressing, "TEXT_SPLIT", 100):
            w.close()
        self.assertEqual(sorted(p.name for p in data.glob("*.jsonl")),
                         ["nes.articles.0.jsonl", "nes.articles.l.jsonl", "nes.articles.t.jsonl"])
        self.assertEqual(self.problems(), [])
        (data / "nes.articles.l.jsonl").write_text((data / "nes.articles.t.jsonl").read_text())
        self.assertIn("data/nes.articles.l.jsonl: line 2: 'Tin Knight' belongs in another letter's file",
                      self.problems())

    def test_press_check_masters_from_the_command_line(self):
        out = io.StringIO()
        env = mock.patch.dict(os.environ, {"LINER_NOTES_DATA": str(self.root / "install")})
        with env, contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["press", "check-masters", str(self.root)]), 0)
        self.assertIn("every file in order", out.getvalue())
        self.withdraw("bogus")
        with env, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err := io.StringIO()):
            self.assertEqual(cli.main(["press", "check-masters", str(self.root)]), 1)
        self.assertIn("withdrawn.tsv:", err.getvalue())

    def test_rotate_manifests_are_checked(self):
        rot = self.root / "rotate"
        rot.mkdir()
        a, b = "a" * 40, "b" * 40
        (rot / "wonderswan.tsv").write_text(
            masters.ROTATE_HEADER + "\n"
            f"wonderswan\t{a}\t270\t2026-12-21\n"
            f"wonderswan\t{b}\t90\t2026-12-21\n")
        problems, held = masters.check(self.root)
        self.assertEqual(problems, [])
        self.assertEqual(held["rotate"], 2)

        # Wrong system id, wrong header, bad degrees, bad field count, out of order/duplicate.
        (rot / "ws.tsv").write_text(masters.ROTATE_HEADER + "\n")
        (rot / "wonderswancolor.tsv").write_text("# wrong header\n")
        (rot / "wonderswan.tsv").write_text(
            masters.ROTATE_HEADER + "\n"
            f"wonderswan\t{b}\t270\t2026-12-21\n"
            f"wonderswan\t{a}\t45\t2026-12-21\n"
            f"wonderswan\t{b}\t90\t2026-12-21\n"
            "wonderswan\tonly\tthree\n")
        problems = self.problems()
        for want in (
            "rotate/ws.tsv: not a file masters keeps",
            f"rotate/wonderswancolor.tsv: line 1: not exactly {masters.ROTATE_HEADER!r}",
            "rotate/wonderswan.tsv: line 3: not a rotate line",
            "rotate/wonderswan.tsv: line 4: out of order or duplicate (by system, sha1)",
            "rotate/wonderswan.tsv: line 5: expected 4 fields (system, sha1, degrees, day)",
        ):
            self.assertIn(want, problems)

    def test_state_slices_are_checked(self):
        self.fill()
        p = self.root / "data" / "state.json"
        state = json.loads(p.read_text())
        state["slices"] = {"0": READ, "11": READ + 10}
        p.write_text(json.dumps(state))
        self.assertEqual(self.problems(), [])
        state["slices"] = {"12": READ, "0": "nope"}
        p.write_text(json.dumps(state))
        problems = self.problems()
        self.assertIn("data/state.json: slices: '12' is not a valid slice entry", problems)
        self.assertIn("data/state.json: slices: '0' is not a valid slice entry", problems)


class PackFramesTest(MastersTest):
    """press pack carries masters' frames (masters.md section 5, step 3): each system's manifest as
    frames rows at the end of its data file, its PNGs as <system>.frames.tar."""

    def test_frames_are_packed_with_their_rows_and_the_same_tree_packs_the_same(self):
        self.fill()
        (self.root / "frames" / "gb" / SHA).mkdir(parents=True)  # a system with frames and no data
        (self.root / "frames" / "gb" / SHA / f"{TAKE}.png").write_bytes(PNG)
        (self.root / "frames" / "gb.tsv").write_text(masters.MANIFEST_HEADER + "\n" + manifest_line(system="gb") + "\n")
        self.assertEqual(self.problems(), [])
        one = pressing.pack(self.root, self.root.parent / (self.root.name + "-one"), "2027-01")
        self.addCleanup(lambda: [p.unlink() for p in (self.root.parent / (self.root.name + "-one")).iterdir()])
        names = [f["name"] for f in one["files"]]
        for want in ("nes.jsonl.gz", "nes.frames.tar", "gb.jsonl.gz", "gb.frames.tar"):
            self.assertIn(want, names)
        out = self.root.parent / (self.root.name + "-one")
        tar = next(f for f in one["files"] if f["name"] == "nes.frames.tar")
        self.assertEqual(tar["rows"], {"frames": 1})
        data = next(f for f in one["files"] if f["name"] == "nes.jsonl.gz")
        rows = list(pressing.rows(out / "nes.jsonl.gz", data, "2027-01"))
        self.assertEqual(rows[-1]["t"], "frames")
        self.assertEqual((rows[-1]["take"], rows[-1]["tag"], rows[-1]["bytes"]), (TAKE, "2027-01", len(PNG)))
        got, left = pressing.pictures(out / "nes.frames.tar", tar, {f"nes/{SHA}/{TAKE}": len(PNG)})
        self.assertEqual((len(got), left), (1, 0))
        self.assertIn("chosen by a person", (out / "CREDITS.md").read_text())
        two = self.root.parent / (self.root.name + "-two")
        pressing.pack(self.root, two, "2027-01")
        self.addCleanup(lambda: [p.unlink() for p in two.iterdir()])
        for f in one["files"]:
            self.assertEqual((out / f["name"]).read_bytes(), (two / f["name"]).read_bytes(), f["name"])


if __name__ == "__main__":
    unittest.main()
