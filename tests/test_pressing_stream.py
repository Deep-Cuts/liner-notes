"""Large frames tars, streamed (9adecb48, docs/design/shared-data.md section 9, "Large tars"): the
build and an install write a file of the pressing to disk a block at a time, hashing it on the way,
under a cap of its own, and never hold a frames tar whole. The frames are the one-pixel test PNGs
of test_pressing_frames, never a game's."""

import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import offline  # noqa: F401  (no downloads)
import test_pressbuild
import test_pressing_fetch
from test_pressing_frames import release
from linernotes import boxart, frames, names, pressbuild, pressing
from linernotes.store import Store


class Answer(io.BytesIO):
    """An open HTTP response: its body, a Content-Length (or none), read in the blocks asked for."""

    def __init__(self, data: bytes, length: int | None = None):
        super().__init__(data)
        self.headers = {} if length is None else {"Content-Length": str(length)}
        self.reads: list[int] = []

    def read(self, n=-1):
        self.reads.append(n)
        return super().read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def streaming(serve):
    """A host's ``save``, as names.save does it, over `serve(url)`'s bytes: the caps it was given."""
    caps = {}

    def save(url, path, cap):
        caps[url.rsplit("/", 1)[1]] = cap
        data = serve(url)
        return names.stream(Answer(data, len(data)), path, cap)
    return save, caps


class StreamTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "gb.frames.tar"

    def test_a_file_is_written_a_block_at_a_time_and_hashed_on_the_way(self):
        data = bytes(range(256)) * (names.BLOCK // 64)  # four blocks
        r = Answer(data, len(data))
        self.assertEqual(names.stream(r, self.path, len(data)), hashlib.sha256(data).hexdigest())
        self.assertEqual(self.path.read_bytes(), data)
        self.assertTrue(all(0 < n <= names.BLOCK for n in r.reads))
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["gb.frames.tar"])

    def test_past_its_cap_nothing_is_left(self):
        with self.assertRaisesRegex(ValueError, "too large"):  # said before a byte is read
            names.stream(Answer(b"x" * 10, 10), self.path, 9)
        with self.assertRaisesRegex(ValueError, "too large"):  # no length: stopped one byte past
            r = Answer(b"x" * (names.BLOCK * 3))
            names.stream(r, self.path, names.BLOCK + 5)
        self.assertLessEqual(sum(r.reads), names.BLOCK + 6)
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_a_file_cut_short_is_incomplete_and_left_out(self):
        with self.assertRaises(boxart.Incomplete):
            names.stream(Answer(b"x" * 10, 20), self.path, 100)
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_a_fetch_without_a_save_of_its_own_writes_whole_under_the_same_cap(self):
        gh = pressbuild.GitHub()
        self.assertEqual(names.saver(gh), gh.save)
        self.assertIs(getattr(names.fetch_bytes, "save", None), None)  # tests/offline's: never the network
        save = names.saver(lambda url: b"abc")
        self.assertEqual(save("u", self.path, 3), hashlib.sha256(b"abc").hexdigest())
        with self.assertRaisesRegex(ValueError, "too large"):
            save("u", self.path, 2)

    def test_the_builds_github_streams_with_its_headers(self):
        seen = []

        def opener(req, timeout=None):
            seen.append(req.get_header("Authorization"))
            return Answer(b"tar" * 10, 30)
        gh = pressbuild.GitHub("secret", opener=opener)
        digest = gh.save("https://github.com/x/y/releases/download/t/gb.tar", self.path, 30)
        self.assertEqual(digest, hashlib.sha256(b"tar" * 10).hexdigest())
        self.assertEqual((seen, gh.requests, gh.bytes), ([None], 1, 30))


class Frames(unittest.TestCase):
    """A folder, the fake Wikimedia and a Game Boy build with frames, as test_pressing_frames has."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.wiki = test_pressbuild.Wiki()

    def build(self, name, frames_src):
        with self.wiki.on():
            return pressbuild.build(self.root / name, ["gb"], self.wiki, test_pressbuild.GitHub(), boxart.Gate(),
                                    tag="2027-01", frames=frames_src)

    def store(self) -> Store:
        s = Store(":memory:")
        self.addCleanup(s._memory.close)
        return s


class BuildTest(Frames):
    def test_the_build_streams_each_system_tar_of_the_latest_release(self):
        rel = release(self.root / "rel")
        base = pressbuild.FRAMES_DOWNLOAD.format(tag="frames-2027.01")

        class Host(test_pressbuild.GitHub):
            def __call__(self, url, timeout=None):
                if url == pressbuild.FRAMES_LATEST:
                    return json.dumps({"tag_name": "frames-2027.01"}).encode()
                if url.startswith(base):
                    if url.endswith(".tar"):
                        raise AssertionError(f"{url} fetched whole")
                    return (rel / url[len(base):]).read_bytes()
                return super().__call__(url, timeout)
        host = Host()
        host.save, caps = streaming(lambda url: (rel / url[len(base):]).read_bytes())
        with self.wiki.on():
            report = pressbuild.build(self.root / "first", ["gb"], self.wiki, host, boxart.Gate(),
                                      tag="2027-01", frames=pressbuild.frames_source(""))
        self.assertEqual(report["errors"], [])
        self.assertEqual(caps, {"gb.tar": pressing.FRAMES_MAX})
        self.assertEqual((report["frames"]["tag"], report["frames"]["takes"]), ("frames-2027.01", 5))

    def test_a_streamed_tar_that_doesnt_match_its_sums_is_refused(self):
        rel = release(self.root / "rel")
        base = "https://mirror.example/frames/"

        def served(url, timeout=None):
            return (rel / url[len(base):]).read_bytes() + (b"\0" * 512 if url.endswith(".tar") else b"")
        served.save, caps = streaming(served)
        shots = self.root / "shots"
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            pressbuild.read_frames(self.store(), base, ["gb"], served, boxart.Gate(), shots)
        self.assertEqual(caps, {"gb.tar": pressing.FRAMES_MAX})
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith("shots.")], [])


class InstallTest(Frames):
    def host(self):
        folder = self.root / "first"
        self.build("first", release(self.root / "rel"))
        host = test_pressing_fetch.GitHub(folder)
        whole = host.__call__

        def call(url, timeout=None):
            if url != pressing.URL:
                raise AssertionError(f"{url} fetched whole")
            return whole(url, timeout)
        call.save, caps = streaming(whole)
        return folder, call, caps

    def test_an_install_streams_each_file_under_the_size_its_index_gives(self):
        folder, call, caps = self.host()
        dst, shots = self.store(), self.root / "frames"
        out = pressing.fetch(dst, "", ["gb"], self.root / "dl", call, boxart.Gate(), frames_dir=shots)
        self.assertEqual(len(out["files"]), 4)
        index = pressing.read_index(folder)
        self.assertEqual(caps, {f["name"]: f["bytes"] for f in index["files"] if f["name"] in caps})
        self.assertIn("gb.frames.tar", caps)
        self.assertEqual(len({(t["sha1"], t["take"]) for (s, sha1), ts in frames.index(shots).items()
                              for t in frames.takes(shots, s, sha1)}), 5)
        self.assertEqual(sorted(p.name for p in (self.root / "dl").iterdir()), ["index.json"])

    def test_a_tar_larger_than_its_index_says_is_refused_with_nothing_left(self):
        folder, call, caps = self.host()
        index = json.loads((folder / "index.json").read_text())
        tar = next(f for f in index["files"] if f["part"] == "frames")
        tar["bytes"] -= 1
        (folder / "index.json").write_text(json.dumps(index))
        out = pressing.fetch(self.store(), "", ["gb"], self.root / "dl", call, boxart.Gate(),
                             frames_dir=self.root / "frames")
        self.assertIn("too large", out["error"])
        self.assertEqual(sorted(p.name for p in (self.root / "dl").iterdir()), ["index.json"])

    def test_caps(self):
        self.assertEqual(pressing.cap({"part": "frames", "bytes": 10}), 10)
        self.assertEqual(pressing.cap({"part": "frames"}), pressing.FRAMES_MAX)
        self.assertEqual(pressing.cap({"part": "data", "bytes": 10 ** 12}), names.MAX_BYTES)
        self.assertEqual(pressing.cap({"part": "data", "bytes": True}), names.MAX_BYTES)


if __name__ == "__main__":
    unittest.main()
