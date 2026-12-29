import hashlib
import re
import struct
import tempfile
import time
import unittest
import zlib
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import app, corrections, frames, gems, history, library, spotlight
from linernotes.app import Service
from linernotes.config import Config, Library

HEAD = ("# Picture Disc index, format 1: system, sha1, list, kind, rank, take, width, height, bytes, frame, "
        "recipe, by, day\n")


def png(shade: int) -> bytes:
    """A one-pixel grey PNG: no game's pictures in these tests."""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, shade]))) + chunk(b"IEND", b""))


def line(system, sha1, kind, rank, take, listed="no-intro"):
    return "\t".join([system, sha1, listed, kind, str(rank), take, "384", "272", "1700", "2000",
                      "63fc7951dd0c", "owner", "2026-12-15"]) + "\n"


def lay_out(folder: Path, rows: list[tuple], pictures: bool = True, extra: str = "") -> None:
    """An extracted frames release: index.tsv and <system>/<sha1>/<take>.png for each row."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.tsv").write_text(HEAD + "".join(line(*r) for r in rows) + extra)
    if pictures:
        for n, (system, sha1, _kind, _rank, take, *_rest) in enumerate(rows):
            (folder / system / sha1).mkdir(parents=True, exist_ok=True)
            (folder / system / sha1 / f"{take}.png").write_bytes(png(n * 40))


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "frames"

    def tearDown(self):
        self.tmp.cleanup()

    def test_takes_come_titles_first_by_rank_and_only_with_their_picture(self):
        sha = "a" * 40
        lay_out(self.folder, [("c64", sha, "snap", 2, "2" * 16), ("c64", sha, "title", 1, "1" * 16),
                              ("c64", sha, "snap", 1, "3" * 16)],
                extra="c64\tnot a sha1\tunlisted\ttitle\t1\t" + "4" * 16 + "\nshort line\n")
        got = frames.takes(self.folder, "c64", sha.upper())
        self.assertEqual([(t["kind"], t["rank"]) for t in got], [("title", 1), ("snap", 1), ("snap", 2)])
        self.assertEqual(frames.view(got[0]), {"take": "1" * 16, "kind": "title", "rank": 1, "list": "no-intro",
                                               "width": 384, "height": 272})
        self.assertEqual(frames.systems(self.folder), {"c64"})
        self.assertEqual(frames.shots(got), ["pd-" + "3" * 16, "pd-" + "2" * 16, "pd-" + "1" * 16])
        frames.path(self.folder, got[1]).unlink()  # a take whose picture isn't here doesn't show
        self.assertEqual([t["rank"] for t in frames.takes(self.folder, "c64", sha)], [1, 2])
        self.assertEqual(frames.takes(self.folder, "nes", sha), [])
        self.assertEqual(frames.takes(self.folder, "c64", None), [])

    def test_a_hand_made_folder_s_zx_takes_are_the_zx_spectrum_s(self):
        sha = "c" * 40  # picture-disc publish --own keeps Picture Disc's id, in the lines and the paths
        lay_out(self.folder, [("zx", sha, "title", 1, "7" * 16), ("zx", sha, "snap", 1, "8" * 16)])
        self.assertEqual(frames.systems(self.folder), {"zxspectrum"})
        got = frames.takes(self.folder, "zxspectrum", sha)
        self.assertEqual([t["take"] for t in got], ["7" * 16, "8" * 16])
        self.assertEqual(frames.path(self.folder, got[0]), self.folder / "zx" / sha / ("7" * 16 + ".png"))
        self.assertTrue(frames.path(self.folder, got[0]).is_file())
        self.assertEqual(frames.parse((self.folder / "index.tsv").read_text())[("zx", sha)][0]["system"], "zx")

    def test_picture_disc_ids_cover_mapped_consoles(self):
        rows = [("a5200", "0" * 40, "title", 1, "9" * 16),
                ("a7800", "1" * 40, "title", 1, "a" * 16),
                ("gg", "4" * 40, "title", 1, "d" * 16),
                ("ws", "2" * 40, "title", 1, "b" * 16),
                ("wsc", "3" * 40, "title", 1, "c" * 16),
                ("dc", "5" * 40, "title", 1, "e" * 16),
                ("gc", "6" * 40, "title", 1, "f" * 16)]
        lay_out(self.folder, rows)
        self.assertEqual(frames.systems(self.folder), {"atari5200", "atari7800", "gamegear", "wonderswan", "wonderswancolor", "dreamcast", "gamecube"})
        self.assertEqual(frames.takes(self.folder, "atari5200", "0" * 40)[0]["take"], "9" * 16)
        self.assertEqual(frames.takes(self.folder, "atari7800", "1" * 40)[0]["take"], "a" * 16)
        self.assertEqual(frames.takes(self.folder, "gamegear", "4" * 40)[0]["take"], "d" * 16)
        self.assertEqual(frames.takes(self.folder, "wonderswan", "2" * 40)[0]["take"], "b" * 16)
        self.assertEqual(frames.takes(self.folder, "wonderswancolor", "3" * 40)[0]["take"], "c" * 16)
        self.assertEqual(frames.takes(self.folder, "dreamcast", "5" * 40)[0]["take"], "e" * 16)
        self.assertEqual(frames.takes(self.folder, "gamecube", "6" * 40)[0]["take"], "f" * 16)

    def test_a_changed_index_is_read_again_and_none_is_nothing(self):
        self.assertEqual(frames.index(self.folder), {})
        lay_out(self.folder, [("c64", "b" * 40, "title", 1, "5" * 16)])
        self.assertEqual(len(frames.takes(self.folder, "c64", "b" * 40)), 1)
        time.sleep(0.01)
        lay_out(self.folder, [("c64", "b" * 40, "title", 1, "5" * 16), ("c64", "b" * 40, "snap", 1, "6" * 16)])
        self.assertEqual(len(frames.takes(self.folder, "c64", "b" * 40)), 2)


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        c64 = root / "lib" / "c64"
        c64.mkdir(parents=True)
        self.body = b"\x01\x08" + b"a little program" * 8
        (c64 / "Comet Garden.prg").write_bytes(self.body)
        (c64 / "Orbit Relay.prg").write_bytes(b"\x01\x08another")
        (c64 / "Lantern Moth.prg").write_bytes(b"\x01\x08a third")
        (c64 / "images").mkdir()
        (c64 / "images" / "Lantern Moth-snap.png").write_bytes(png(9))
        self.sha = hashlib.sha1(self.body).hexdigest()
        self.moth = hashlib.sha1(b"\x01\x08a third").hexdigest()
        self.data = root / "data"
        self.svc = Service(Config(data=self.data, libraries=[Library("lib", root / "lib")], port=0))
        library.save(self.svc.store, "lib", root / "lib")
        self.key = "lib/c64/Comet Garden.prg"
        self.title, self.snap, self.snap2 = "1" * 16, "2" * 16, "3" * 16
        lay_out(self.data / "frames", [("c64", self.sha, "title", 1, self.title, "unlisted"),
                                       ("c64", self.sha, "snap", 1, self.snap, "unlisted"),
                                       ("c64", self.sha, "snap", 2, self.snap2, "unlisted"),
                                       ("c64", self.moth, "snap", 1, "4" * 16)])

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def test_a_game_page_shows_the_takes_for_its_file_and_asks_libretro_for_neither_slot(self):
        g = self.svc.game(self.key)  # its file is hashed now: it is small, and the frames cover the C64
        self.assertEqual([(f["kind"], f["rank"], f["take"]) for f in g["frames"]],
                         [("title", 1, self.title), ("snap", 1, self.snap), ("snap", 2, self.snap2)])
        self.assertNotIn("title", g["fill"])
        self.assertNotIn("snap", g["fill"])
        self.assertEqual(frames.sha1_of(self.svc.store, self.key), self.sha)
        path = self.svc.media(self.key, "pd-" + self.snap)
        self.assertEqual(path.read_bytes()[:4], b"\x89PNG")
        self.assertIsNone(self.svc.media(self.key, "pd-" + "4" * 16))  # another file's take
        self.assertIsNone(self.svc.media(self.key, "pd-../../x"))
        before = g["art"]
        (self.data / "frames" / "c64" / self.sha / f"{self.snap2}.png").unlink()
        g = self.svc.game(self.key)
        self.assertEqual(len(g["frames"]), 2)
        self.assertNotEqual(g["art"], before)  # the tag names the takes, so a cached page asks again

    def test_a_game_without_takes_still_asks_libretro(self):
        g = self.svc.game("lib/c64/Orbit Relay.prg")
        self.assertEqual(g["frames"], [])

    def test_the_library_s_own_screenshots_come_with_the_takes(self):
        g = self.svc.game("lib/c64/Lantern Moth.prg")
        self.assertEqual(g["shots"], 1)
        self.assertEqual([f["take"] for f in g["frames"]], ["4" * 16])

    def test_cards_show_the_title_screen_where_there_is_no_box(self):
        self.svc.game(self.key)  # hashed
        self.svc.store.run("INSERT INTO art(key, kind, file, via, tried_at, retry_at, tries, error) "
                           "VALUES(?, 'box', NULL, '', ?, 0, 0, '')", (self.key, time.time()))  # libretro has none
        cards = {c["key"]: c for c in self.svc.games(system="c64")["games"]}
        self.assertEqual(cards[self.key]["frame"], self.title)
        self.assertEqual(cards["lib/c64/Orbit Relay.prg"]["frame"], "")

    def test_the_frames_systems_are_hashed_in_the_background(self):
        self.assertIn("c64", app._hashed_systems(self.data))
        self.assertNotIn("c64", app._hashed_systems())

    def test_gems_and_the_spotlight_show_the_takes_as_the_game_s_own(self):
        self.svc.game(self.key)
        self.assertEqual(gems.pictures(self.svc.store, self.data, {"key": self.key, "system": "c64", "qid": "Q1"})["shot"],
                         "disc")
        history.pin(self.svc.store, self.key, "Q1")
        got = spotlight.pictures(self.svc.store, self.data, self.svc.config, [{"qid": "Q1", "owned": True}])
        self.assertEqual(got["Q1"]["shots"], ["pd-" + self.snap, "pd-" + self.snap2, "pd-" + self.title])


class WrongFrameTest(unittest.TestCase):
    """A picture correction turns down a library game's takes on this install, until Undo."""

    setUp, tearDown = ServiceTest.setUp, ServiceTest.tearDown

    def fix(self, *marks, evidence=""):
        return self.svc.correct({"system": "c64", "kind": "picture", "subject": "sha1:" + self.sha,
                                 "value": " ".join(marks), "evidence": evidence})

    def test_a_wrong_take_leaves_the_page_and_comes_back_on_undo(self):
        self.svc.game(self.key)  # hashed
        out = self.fix(f"snap:{self.snap}:story")
        self.assertEqual(out["correction"]["value"], f"snap:{self.snap}:story")
        self.assertFalse(out["rejoin"])
        self.assertNotIn("job", out)  # a frame joins nothing again
        g = self.svc.game(self.key)
        self.assertEqual([f["take"] for f in g["frames"]], [self.title, self.snap2])
        self.assertNotIn("snap", g["fill"])  # the next gameplay take fills the slot
        fx = g["frame_fix"]
        self.assertEqual(fx["sha1"], self.sha)
        self.assertEqual([(t["take"], t["wrong"]) for t in fx["takes"]],
                         [(self.title, ""), (self.snap, "story"), (self.snap2, "")])
        self.assertEqual(fx["correction"]["says"], "a gameplay picture is wrong")
        self.assertIsNotNone(self.svc.media(self.key, "pd-" + self.snap))  # still served, for the dialog
        listed = self.svc.system_corrections("c64")["list"]
        self.assertEqual([(c["name"], c["says"]) for c in listed], [("Comet Garden", "a gameplay picture is wrong")])
        self.assertIn("Corrected Comet Garden (Commodore 64): a gameplay picture is wrong.",
                      [e["message"] for e in self.svc.store.events()])
        # Saving again replaces it whole; two of a kind say so.
        self.fix(f"snap:{self.snap}:story", f"snap:{self.snap2}:blank")
        g = self.svc.game(self.key)
        self.assertEqual([f["take"] for f in g["frames"]], [self.title])
        self.assertIn("snap", g["fill"])  # libretro's snap, with no take left
        self.assertEqual(g["frame_fix"]["correction"]["says"], "2 gameplay pictures are wrong")
        self.svc.correct({"undo": g["frame_fix"]["correction"]["id"]})
        g = self.svc.game(self.key)
        self.assertEqual(len(g["frames"]), 3)
        self.assertIsNone(g["frame_fix"]["correction"])

    def test_none_of_a_kind_gives_its_slot_to_the_next_source(self):
        self.svc.game(self.key)
        self.svc.store.run("INSERT INTO art(key, kind, file, via, tried_at, retry_at, tries, error) "
                           "VALUES(?, 'box', NULL, '', ?, 0, 0, '')", (self.key, time.time()))  # libretro has none
        self.fix("title:*:boot", f"title:{self.title}:wrong")  # the '*' covers the take
        g = self.svc.game(self.key)
        self.assertEqual(g["frame_fix"]["correction"]["value"], "title:*:boot")
        self.assertEqual(g["frame_fix"]["none"], {"title": "boot"})
        self.assertEqual(g["frame_fix"]["correction"]["says"], "none of its title screens is right")
        self.assertEqual([f["kind"] for f in g["frames"]], ["snap", "snap"])
        self.assertIn("title", g["fill"])
        cards = {c["key"]: c for c in self.svc.games(system="c64")["games"]}
        self.assertEqual(cards[self.key]["frame"], self.snap)  # its gameplay stands in for the box
        got = spotlight.pictures(self.svc.store, self.data, self.svc.config, [{"qid": "Q1", "owned": True}])
        self.assertEqual(got, {})  # not matched yet: nothing to say there
        history.pin(self.svc.store, self.key, "Q1")
        got = spotlight.pictures(self.svc.store, self.data, self.svc.config, [{"qid": "Q1", "owned": True}])
        self.assertEqual(got["Q1"]["shots"], ["pd-" + self.snap, "pd-" + self.snap2])

    def test_marks_are_checked(self):
        for bad in ("", "snap", f"snap:{self.snap}", f"snap:{self.snap}:ugly", f"box:{self.snap}:wrong",
                    "snap:12:wrong", " ".join(f"snap:{i:016x}:wrong" for i in range(41))):
            with self.assertRaises(ValueError, msg=bad):
                self.fix(bad)
        with self.assertRaises(ValueError):
            self.svc.correct({"system": "c64", "kind": "picture", "subject": "Q1", "value": f"snap:{self.snap}:wrong"})
        self.assertEqual(corrections.picture_value(f"snap:{self.snap2.upper()}:wrong title:{self.title}:text "
                                                   f"snap:*:blank"), f"title:{self.title}:text snap:*:blank")

    def test_share_fills_in_picture_disc_s_form_and_names_no_file(self):
        self.svc.game(self.key)
        out = self.fix(f"title:{self.title}:boot", "snap:*:story", evidence="The tape loader's border")
        d = self.svc.share_correction(out["correction"]["id"])
        self.assertIsNone(d["wikidata"])
        self.assertIsNone(d["report"])
        self.assertEqual(d["sentence"], "Comet Garden: a title screen is wrong and none of its gameplay pictures is right")
        self.assertEqual([(f["kind"], f["take"], f["reason"]) for f in d["frames"]],
                         [("title", self.title, "boot"), ("snap", "*", "story")])
        url = d["frames"][0]["url"]
        self.assertTrue(url.startswith(frames.WRONG_FRAME + "?template=wrong-frame.yml&"))
        for part in (f"&system=c64&sha1={self.sha}&take={self.title}&",
                     "&reason=boot%20%28the%20machine%27s%20or%20emulator%27s%20own%20screen%29&"):
            self.assertIn(part, url)
        self.assertIn("The tape loader's border", d["frames"][0]["words"])
        self.assertIn("None of its gameplay pictures is right.", d["frames"][1]["words"])
        for f in d["frames"]:  # the file's name is no dump list's: the issue names only the dump
            self.assertEqual(f["title"], "Wrong frame: a c64 dump")
            self.assertNotIn("Comet", f["url"])
            self.assertNotIn("prg", f["url"])
        self.assertEqual(self.svc.store.one("SELECT COUNT(*) AS n FROM corrections")["n"], 1)  # nothing else saved

    def test_the_mirror_keeps_it_and_the_shared_list_refuses_it(self):
        self.fix(f"snap:{self.snap}:story")
        text = (self.data / corrections.MIRROR).read_text()
        line = f"c64\tpicture\tsha1:{self.sha}\tsnap:{self.snap}:story\t"
        self.assertIn(line, text)
        other = Service(Config(data=Path(self.tmp.name) / "other", libraries=[], port=0))
        self.addCleanup(other.close)
        self.assertEqual(corrections.import_text(other.store, text)["new"], 1)
        self.assertEqual(corrections.pictures(other.store), {("c64", self.sha): {self.snap: "story"}})
        rows, problems, _ = corrections.read_list(corrections.LIST_HEADER + "\n" + text.splitlines()[-1] + "\n", "c64")
        self.assertEqual(rows, [])
        self.assertIn("yours only", problems[0])


class ElsewhereTest(unittest.TestCase):
    """Games you don't have find their takes through their title in the dump lists."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "lib" / "c64").mkdir(parents=True)
        (root / "lib" / "c64" / "Comet Garden.prg").write_bytes(b"\x01\x08a program")
        self.data = root / "data"
        self.svc = Service(Config(data=self.data, libraries=[Library("lib", root / "lib")], port=0))
        library.save(self.svc.store, "lib", root / "lib")
        st = self.svc.store

        def title(grp, name, qid=None, dumps=()):
            st.run("INSERT INTO titles(system, grp, name, sort_name, qid, seen_at) VALUES('nes', ?, ?, ?, ?, 0)",
                   (grp, name, name.lower(), qid))
            tid = st.one("SELECT id FROM titles WHERE grp = ?", (grp,))["id"]
            for sha1, dump, region in dumps:
                st.run("INSERT INTO dumps(system, sha1, name, region, source, title, grp) "
                       "VALUES('nes', ?, ?, ?, 'no-intro', ?, ?)", (sha1, dump, region, tid, grp))
            return tid
        self.usa, self.eur, self.far = "1" * 40, "2" * 40, "3" * 40
        title("tin knight", "Tin Knight", "Q7", [(self.eur, "Tin Knight (Europe)", "Europe"),
                                                  (self.usa, "Tin Knight (USA)", "USA")])
        st.run("INSERT INTO catalog(system, qid, label, aliases, links) VALUES('nes', 'Q7', 'Tin Knight', '[]', 4)")
        self.moth = title("moth lantern", "Moth Lantern", None, [("4" * 40, "Moth Lantern (Japan)", "Japan")])
        title("bare cart", "Bare Cart", None, [("5" * 40, "Bare Cart (USA)", "USA")])
        # Both of Tin Knight's dumps were captured, the USA one best; Moth Lantern's by a dump this install's
        # lists don't hold, which the pressing filed under its title's group.
        folder = self.data / "frames"
        lay_out(folder, [("nes", self.eur, "title", 1, "a" * 16), ("nes", self.usa, "title", 1, "b" * 16),
                         ("nes", self.usa, "snap", 1, "c" * 16), ("nes", self.far, "snap", 1, "d" * 16)])
        text = (folder / "index.tsv").read_text().splitlines()
        text[-1] += "\tmoth lantern\tframes-2026.12"
        (folder / "index.tsv").write_text("\n".join(text) + "\n")

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def test_an_item_page_shows_its_best_dump_s_takes_before_libretro(self):
        g = self.svc.item("nes", "Q7")
        self.assertEqual([(f["kind"], f["take"]) for f in g["frames"]], [("title", "b" * 16), ("snap", "c" * 16)])
        self.assertNotIn("title", g["fill"])
        self.assertNotIn("snap", g["fill"])
        self.assertEqual(self.svc.item_frame("nes", "Q7", "", "c" * 16).read_bytes()[:4], b"\x89PNG")
        self.assertIsNone(self.svc.item_frame("nes", "Q7", "", "a" * 16))  # the other dump's
        self.assertIsNone(self.svc.item_frame("nes", "Q8", "", "c" * 16))

    def test_a_dump_only_page_finds_its_takes_by_its_title_s_group(self):
        g = self.svc.dump_item("nes", "d-" + "4" * 12)
        self.assertEqual([f["take"] for f in g["frames"]], ["d" * 16])
        self.assertEqual(self.svc.item_frame("nes", "", "d-" + "4" * 12, "d" * 16).name, "d" * 16 + ".png")
        self.assertEqual(self.svc.dump_item("nes", "d-" + "5" * 12)["frames"], [])

    def test_cards_without_a_box_show_the_title_screen(self):
        cards = {g["name"]: g for g in self.svc.dump_only("nes")["games"]}
        self.assertEqual(cards["Moth Lantern"]["frame"], "d" * 16)
        self.assertNotIn("frame", cards["Bare Cart"])
        cards = self.svc.missing("nes")["games"]
        self.assertEqual([(g["qid"], g.get("frame")) for g in cards], [("Q7", "b" * 16)])

    def test_a_wrong_take_of_a_game_you_don_t_have(self):
        out = self.svc.correct({"system": "nes", "kind": "picture", "subject": "sha1:" + self.usa,
                                "value": f"title:{'b' * 16}:wrong"})
        self.assertEqual(out["correction"]["kind"], "picture")
        g = self.svc.item("nes", "Q7")
        self.assertEqual([f["take"] for f in g["frames"]], ["c" * 16])
        self.assertEqual([(t["take"], t["wrong"]) for t in g["frame_fix"]["takes"]], [("b" * 16, "wrong"), ("c" * 16, "")])
        self.assertEqual(self.svc.item_frame("nes", "Q7", "", "b" * 16).name, "b" * 16 + ".png")  # for the dialog
        self.assertEqual([(c["qid"], c.get("frame")) for c in self.svc.missing("nes")["games"]], [("Q7", "c" * 16)])
        d = self.svc.share_correction(out["correction"]["id"])
        self.assertEqual(d["frames"][0]["title"], "Wrong frame: Tin Knight")
        # Every take of the dump turned down: the page gives way to libretro, not to the Europe dump's takes.
        self.svc.correct({"system": "nes", "kind": "picture", "subject": "sha1:" + self.usa,
                          "value": "title:*:wrong snap:*:wrong"})
        g = self.svc.item("nes", "Q7")
        self.assertEqual(g["frames"], [])
        self.assertEqual(g["frame_fix"]["none"], {"title": "wrong", "snap": "wrong"})
        # A dump-only game whose take came from a dump this install's lists don't hold.
        self.svc.correct({"system": "nes", "kind": "picture", "subject": "sha1:" + self.far,
                          "value": f"snap:{'d' * 16}:text"})
        g = self.svc.dump_item("nes", "d-" + "4" * 12)
        self.assertEqual(g["frames"], [])
        self.assertEqual(g["frame_fix"]["correction"]["says"], "a gameplay picture is wrong")
        self.assertEqual(g["corrected"]["list"], [])  # the footer has it once, through frame_fix
        self.assertNotIn("frame", {c["name"]: c for c in self.svc.dump_only("nes")["games"]}["Moth Lantern"])

    def test_gems_and_the_spotlight_show_the_takes_of_a_game_you_don_t_have(self):
        st = self.svc.store
        self.assertEqual(gems.pictures(st, self.data, {"key": None, "system": "nes", "qid": "Q7"})["shot"], "item-disc")
        self.assertIsNone(gems.pictures(st, self.data, {"key": None, "system": "nes", "qid": "Q8"})["shot"])
        card = self.svc._gem_card({"qid": "Q7", "system": "nes", "key": None, "label": "Tin Knight", "year": 1990,
                                   "title": "Tin Knight", "box": "", "article": {"lead": "<p>A knight.</p>", "sections": "[]", "title": "Tin Knight", "revid": 1},
                                   "pictures": {"cover": None, "shot": "item-disc"}})
        self.assertEqual(card["shots"], [f"/media/item?system=nes&qid=Q7&i=pd-{t}&v={t}" for t in ("c" * 16, "b" * 16)])
        self.assertEqual(card["shot"], card["shots"][0])
        game = {"qid": "Q7", "owned": False, "systems": ["nes"]}
        got = spotlight.pictures(st, self.data, self.svc.config, [game], place={})
        self.assertEqual(got["Q7"], {"system": "nes", "box": "", "shots": ["pd-" + "c" * 16, "pd-" + "b" * 16]})
        # A take you said is wrong leaves them too.
        self.svc.correct({"system": "nes", "kind": "picture", "subject": "sha1:" + self.usa,
                          "value": f"snap:{'c' * 16}:boot"})
        got = spotlight.pictures(st, self.data, self.svc.config, [game], place={})
        self.assertEqual(got["Q7"]["shots"], ["pd-" + "b" * 16])

    def test_no_frames_means_no_lookups(self):
        for p in sorted((self.data / "frames").rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
        self.assertEqual(self.svc.item("nes", "Q7")["frames"], [])
        self.assertNotIn("frame", self.svc.dump_only("nes")["games"][0])



class WrongFrameFormTest(unittest.TestCase):
    """pressings/.github/ISSUE_TEMPLATE/wrong-frame.yml, the form WRONG_FRAME opens, fills in from
    the address: its field ids are the query's, and each reason's words are one of its options."""

    def test_the_form_has_the_ids_and_reasons_liner_notes_fills(self):
        text = (Path(__file__).resolve().parent.parent / "pressings" / ".github" / "ISSUE_TEMPLATE"
                / "wrong-frame.yml").read_text()
        self.assertEqual(re.findall(r"^\s+id: (\w+)$", text, re.M), ["system", "sha1", "take", "reason", "words"])
        for words in frames.FORM_REASONS.values():
            self.assertIn(f"        - {words}\n", text)
        self.assertTrue(frames.WRONG_FRAME.startswith("https://github.com/Deep-Cuts/pressings/"))

if __name__ == "__main__":
    unittest.main()
