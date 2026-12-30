"""Picture Disc's frames in the pressing (docs/design/shared-data.md, section 9): the build reads a
frames release (checked against its sums, its takedowns and withdrawn.tsv honoured), keeps each
title's takes from its best dump with any, and packs them as <system>.frames.tar with frames rows;
an install merges them into data/frames as frames.py reads it, leaves a take put there by hand
alone, and lets go of a take a later pressing drops or withdraws.

No game's pictures here: each frame is a one-pixel PNG (test_frames.png), keyed by the Game Boy
dumps of test_dumps' list."""

import contextlib
import gzip
import hashlib
import io
import json
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import offline  # noqa: F401  (no downloads)
import test_dumps
import test_pressbuild
from test_frames import lay_out, png
from linernotes import __main__ as cli
from linernotes import boxart, frames, pressbuild, pressing
from linernotes.store import Store

sha = test_dumps.sha
UNLISTED = "9" * 40  # a dump no list the build reads names: a computer's, say
INDEX_HEAD = ("# Picture Disc index, format 1: system, sha1, list, kind, rank, take, width, height, bytes, frame, "
              "recipe, by, day")


def take(n: int) -> str:
    return f"{n:016x}"


# (sha1, kind, rank, take): Lantern Moth's USA dump (the best), its European one and its Japanese
# clone, the Hollow Family, and a dump no list names.
TAKES = [(sha(1), "title", 1, take(1)), (sha(1), "snap", 1, take(2)), (sha(1), "snap", 2, take(3)),
         (sha(2), "title", 1, take(4)), (sha(3), "snap", 1, take(5)), (sha(7), "title", 1, take(6)),
         (UNLISTED, "title", 1, take(7))]


def release(folder: Path, takes=TAKES, takedowns: str = "", tag: str = "frames-2027.01", missing=(),
            own: bool = False, system: str = "gb") -> Path:
    """A Picture Disc frames release as `picture-disc publish` writes one, for one system."""
    folder.mkdir(parents=True, exist_ok=True)
    lines, tar = [INDEX_HEAD], io.BytesIO()
    with tarfile.open(fileobj=tar, mode="w") as t:
        for n, (sha1, kind, rank, tk) in enumerate(takes):
            data = png(n * 30)
            lines.append("\t".join([system, sha1, "no-intro", kind, str(rank), tk, "1", "1", str(len(data)), "60",
                                    "a" * 12, "owner", "2027-01-02"]))
            if tk in missing:
                continue
            info = tarfile.TarInfo(f"{system}/{sha1}/{tk}.png")
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    assets = {"index.tsv.gz": gzip.compress(("\n".join(lines) + "\n").encode()),
              f"{system}.tar": tar.getvalue(),
              "takedowns.tsv": ("# Picture Disc takedowns, format 1: system, subject, ref, day, note\n"
                                + takedowns).encode(),
              "CREDITS.md": f"# Picture Disc frames, {tag}\n\nWe claim no rights in these frames.\n".encode()}
    for name, data in assets.items():
        (folder / name).write_bytes(data)
    (folder / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(d).hexdigest()}  {n}\n"
                                               for n, d in sorted(assets.items())))
    if own:
        (folder / "NOT-FOR-UPLOAD").write_text("own\n")
    return folder


class FramesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.wiki = test_pressbuild.Wiki()

    def build(self, name, frames_src, previous=None, withdrawn=None):
        with self.wiki.on():
            return pressbuild.build(self.root / name, ["gb"], self.wiki, test_pressbuild.GitHub(), boxart.Gate(),
                                    previous=previous, tag="2027-01", withdrawn=withdrawn, frames=frames_src)

    def store(self) -> Store:
        s = Store(":memory:")
        self.addCleanup(s._memory.close)
        return s

    def kept(self, folder: Path) -> set[tuple[str, str]]:
        """(sha1, take) of every take in an install's frames folder whose picture is there."""
        return {(t["sha1"], t["take"]) for (s, sha1), ts in frames.index(folder).items()
                for t in frames.takes(folder, s, sha1)}

    def test_a_build_packs_each_titles_best_takes_and_an_install_merges_them(self):
        src = release(self.root / "rel", takedowns=f"gb\ttake:{sha(1)}:{take(3)}\t#2\t2027-01-01\ttest\n")
        report = self.build("first", src)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["frames"]["tag"], "frames-2027.01")
        self.assertEqual(report["frames"]["left"], {"takedown": 1, "another dump of the title": 2})
        out = self.root / "first"
        index = json.loads((out / "index.json").read_text())
        tar = next(f for f in index["files"] if f["part"] == "frames")
        self.assertEqual((tar["name"], tar["system"], tar["rows"]), ("gb.frames.tar", "gb", {"frames": 4}))
        self.assertEqual(index["sources"]["picture-disc"]["tag"], "frames-2027.01")
        gb = next(f for f in index["files"] if f["name"] == "gb.jsonl.gz")
        self.assertEqual(gb["rows"]["frames"], 4)
        self.assertIn(pressing.FRAMES, gb["read_at"])
        with tarfile.open(out / "gb.frames.tar") as t:
            self.assertEqual(sorted(t.getnames()), sorted(
                f"gb/{s}/{k}.png" for s, k in [(sha(1), take(1)), (sha(1), take(2)), (sha(7), take(6)),
                                                (UNLISTED, take(7))]))
        credits = (out / "CREDITS.md").read_text()
        self.assertIn("## Picture Disc", credits)
        self.assertIn("frames-2027.01", credits)
        # The fair-use framing (masters.md section 8): purposes, no rights, not commercial, takedown.
        for words in ("criticism, review, news reporting and teaching", "chosen by a person",
                      "No rights are claimed", "not for commercial use", "TAKEDOWN.md"):
            self.assertIn(words, credits)
        self.assertIn("not licensed by this pressing", (out / "LICENCE.md").read_text())
        for text in (credits, (out / "LICENCE.md").read_text()):
            self.assertNotIn("\u2014", text)
            self.assertNotIn("\u2013", text)
        # press check reads the tar through against its rows.
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(cli._press_check(pressing, str(out)), 0)
        self.assertIn('gb.frames.tar: {"pictures": 4, "left out": 0}', said.getvalue())
        # An install with a take of its own put there by hand.
        shots = self.root / "data" / "frames"
        lay_out(shots, [("gb", sha(9), "title", 1, take(9))])
        dst = self.store()
        pressing.merge(dst, out, frames_dir=shots)
        self.assertEqual(self.kept(shots), {(sha(1), take(1)), (sha(1), take(2)), (sha(7), take(6)),
                                            (UNLISTED, take(7)), (sha(9), take(9))})
        moth = frames.index(shots)[("gb", sha(1))]
        self.assertEqual([(t["kind"], t["rank"]) for t in moth], [("title", 1), ("snap", 1)])
        grp = dst.one("SELECT grp FROM dumps WHERE sha1 = ?", (sha(1),))["grp"]
        self.assertEqual({(t["grp"], t["tag"]) for t in moth}, {(grp, "frames-2027.01")})
        self.assertEqual(frames.index(shots)[("gb", UNLISTED)][0]["grp"], "")
        self.assertEqual(frames.index(shots)[("gb", sha(9))][0]["grp"], "")  # the hand's line as it was
        self.assertEqual(dst.one("SELECT COUNT(*) AS n FROM pressed WHERE kind = 'frame'")["n"], 4)
        # Merged once: the same files are not merged again.
        again = pressing.merge(dst, out, frames_dir=shots)
        self.assertTrue(all(r.get("already") for r in again["files"]))

        # Next month the release takes down the USA dump and the build withdraws the unlisted one: the
        # install lets go of what the pressing gave, keeps its own, and the title falls to its next dump.
        rel2 = release(self.root / "rel2", tag="frames-2027.02",
                       takedowns=f"gb\tsha1:{sha(1)}\t#3\t2027-02-01\tevery dump\n")
        tsv = self.root / "withdrawn.tsv"
        tsv.write_text(f"frame\tgb\t{UNLISTED}\t2027-02-02\t#4\n", encoding="utf-8")
        report = self.build("second", rel2, previous=out, withdrawn=pressbuild.read_withdrawn(tsv))
        self.assertEqual(report["errors"], [])
        pressing.merge(dst, self.root / "second", frames_dir=shots)
        self.assertEqual(self.kept(shots), {(sha(2), take(4)), (sha(7), take(6)), (sha(9), take(9))})
        self.assertFalse((shots / "gb" / sha(1)).exists())
        self.assertEqual(frames.index(shots)[("gb", sha(2))][0]["tag"], "frames-2027.02")

    def test_an_install_deletes_a_withdrawn_frame_it_was_given_and_never_its_own(self):
        out = self.root / "first"
        self.build("first", release(self.root / "rel"))
        shots = self.root / "frames"
        lay_out(shots, [("gb", sha(7), "snap", 9, take(8))])  # by hand, of a dump the pressing withdraws
        dst = self.store()
        pressing.merge(dst, out, frames_dir=shots)
        index = pressing.read_index(out)
        index["withdrawn"] = [{"kind": "frame", "system": "gb", "key": sha(7), "day": "2027-01-05", "ref": "#9"},
                              {"kind": "frame", "system": "", "key": f"{sha(1)}/{take(2)}", "day": "2027-01-05",
                               "ref": "#9"}]
        self.assertEqual(pressing.withdraw(dst, index, shots), 2)
        self.assertEqual(self.kept(shots), {(sha(1), take(1)), (sha(1), take(3)), (UNLISTED, take(7)),
                                            (sha(7), take(8))})
        lay_out(shots, [("gb", sha(1), "title", 1, take(1))])  # the owner's own since, over the pressing's
        index["withdrawn"] = [{"kind": "frame", "system": "gb", "key": sha(1), "day": "2027-01-06", "ref": "#10"}]
        pressing.withdraw(dst, index, shots)
        self.assertEqual(self.kept(shots), {(sha(1), take(1))})

    def test_the_pressings_takes_come_once_those_put_there_by_hand_are_gone(self):
        self.build("first", release(self.root / "rel"))
        self.build("second", release(self.root / "rel2", tag="frames-2027.02"))  # the same pictures
        shots, dst = self.root / "frames", self.store()
        lay_out(shots, [("gb", *t) for t in TAKES])
        pressing.merge(dst, self.root / "first", frames_dir=shots)
        shutil.rmtree(shots)
        for _ in range(2):  # the data file says what is missing, then the tar it is in is read again
            pressing.merge(dst, self.root / "second", frames_dir=shots)
        self.assertEqual(self.kept(shots), {(sha(1), take(1)), (sha(1), take(2)), (sha(1), take(3)), (sha(7), take(6)),
                                            (UNLISTED, take(7))})

    def test_a_folder_still_being_copied_in_stays_the_owners(self):
        self.build("first", release(self.root / "rel"))
        self.build("second", release(self.root / "rel2", takes=TAKES[1:], tag="frames-2027.02"))
        own, shots, dst = self.root / "own", self.root / "frames", self.store()
        lay_out(own, [("gb", *t) for t in TAKES])
        shots.mkdir()
        shutil.copy(own / "index.tsv", shots)  # the index first, its pictures after the merge
        pressing.merge(dst, self.root / "first", frames_dir=shots)
        shutil.copytree(own / "gb", shots / "gb", dirs_exist_ok=True)
        pressing.merge(dst, self.root / "second", frames_dir=shots)
        self.assertEqual(self.kept(shots), {t[::3] for t in TAKES})

    def test_a_take_put_there_by_hand_outlives_the_pressings_that_gave_it(self):
        self.build("first", release(self.root / "rel"))
        self.build("second", release(self.root / "rel2", takes=TAKES[1:], tag="frames-2027.02"))
        shots, dst = self.root / "frames", self.store()
        lay_out(shots, [("gb", sha(1), "title", 9, take(1))])
        pressing.merge(dst, self.root / "first", frames_dir=shots)
        self.assertIn((sha(1), take(1)), self.kept(shots))
        pressing.merge(dst, self.root / "second", frames_dir=shots)
        self.assertIn((sha(1), take(1)), self.kept(shots))
        # One put there after a pressing gave it, too.
        shots, dst = self.root / "later", self.store()
        pressing.merge(dst, self.root / "first", frames_dir=shots)
        lay_out(shots, [("gb", sha(1), "title", 9, take(1))])
        pressing.merge(dst, self.root / "second", frames_dir=shots)
        self.assertIn((sha(1), take(1)), self.kept(shots))

    def test_takes_put_there_under_picture_discs_id_are_not_given_twice(self):
        self.build("first", release(self.root / "rel"))
        shots = self.root / "frames"
        lay_out(shots, [("picdisc", sha(1), "title", 1, take(1))])
        with mock.patch.dict(frames.PICTURE_DISC_IDS, {"gb": "picdisc"}):
            pressing.merge(self.store(), self.root / "first", frames_dir=shots)
            self.assertEqual([t["take"] for t in frames.takes(shots, "gb", sha(1)) if t["kind"] == "title"], [take(1)])

    def test_a_release_that_doesnt_match_its_sums_leaves_the_previous_frames(self):
        self.build("first", release(self.root / "rel"))
        bad = release(self.root / "rel2", tag="frames-2027.02")
        (bad / "gb.tar").write_bytes((bad / "gb.tar").read_bytes() + b"\0" * 512)
        report = self.build("second", bad, previous=self.root / "first")
        self.assertEqual(len(report["errors"]), 1)
        self.assertIn("SHA256SUMS", report["errors"][0])
        index = json.loads((self.root / "second" / "index.json").read_text())
        self.assertEqual(index["sources"]["picture-disc"]["tag"], "frames-2027.01")
        tar = next(f for f in index["files"] if f["part"] == "frames")
        self.assertEqual(tar["rows"], {"frames": 5})  # the first release's, with no takedown

    def test_a_folder_built_for_ones_own_install_is_refused(self):
        report = self.build("first", release(self.root / "rel", own=True))
        self.assertIn("--own", report["errors"][0])
        self.assertFalse(any(f.name.endswith(".frames.tar") for f in (self.root / "first").iterdir()))

    def test_a_take_whose_picture_is_missing_or_a_line_that_does_not_parse(self):
        report = self.build("first", release(self.root / "rel", missing=(take(1),)))
        self.assertEqual(report["frames"]["left"]["no picture"], 1)
        bad = release(self.root / "rel2", takedowns="gb\tsha1:nothex\t#1\t2027-01-01\n")
        report = self.build("second", bad)
        self.assertIn("takedowns.tsv:2", report["errors"][0])
        tsv = self.root / "withdrawn.tsv"
        tsv.write_text("frame\tgb\tnot-a-sha1\t2027-01-04\t#1\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            pressbuild.read_withdrawn(tsv)

    def test_the_monthly_fetch_merges_the_frames_of_a_followed_system(self):
        self.build("first", release(self.root / "rel"))
        index = pressing.read_index(self.root / "first")
        self.assertEqual([f["part"] for f, _ in pressing.wanted(index, ["gb"])], ["shared", "data", "articles", "frames"])
        dst, shots = self.store(), self.root / "frames"
        out = pressing.fetch(dst, str(self.root / "first"), ["gb"], self.root / "dl", frames_dir=shots)
        self.assertEqual(len(out["files"]), 4)
        self.assertEqual(len(self.kept(shots)), 5)

    def test_picture_discs_zx_is_the_zx_spectrum_here(self):
        src = release(self.root / "rel", takes=[(UNLISTED, "title", 1, take(7))], system="zx")
        shots = self.root / "shots"
        got = pressbuild.read_frames(self.store(), src, ["zxspectrum"], None, boxart.Gate(), shots)
        self.assertEqual(got["systems"], {"zxspectrum": 1})
        self.assertEqual(frames.systems(shots), {"zxspectrum"})
        self.assertEqual(self.kept(shots), {(UNLISTED, take(7))})

    def test_no_frames_release_published_is_quiet(self):
        class NoRelease(test_pressbuild.GitHub):
            def __call__(self, url, timeout=None):
                if url == pressbuild.FRAMES_LATEST:
                    import urllib.error
                    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                return super().__call__(url, timeout)
        with self.wiki.on():
            report = pressbuild.build(self.root / "first", ["gb"], self.wiki, NoRelease(), boxart.Gate(),
                                      tag="2027-01", frames=pressbuild.frames_source(""))
        self.assertEqual(report["errors"], [])
        self.assertFalse(any(f.name.endswith(".frames.tar") for f in (self.root / "first").iterdir()))


if __name__ == "__main__":
    unittest.main()
