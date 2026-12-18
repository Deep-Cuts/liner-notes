import datetime
import http.client
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import app, art, boxart, history, library
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32 + b"\0\0\0\0IEND\xaeB`\x82"
API = "https://api.github.com/repos/libretro-thumbnails/x/git/trees/master:Named_Boxarts"
RAW = "https://raw.githubusercontent.com/libretro-thumbnails/"


def raw(repo: str, rel: str) -> str:
    return RAW + f"{repo}/master/" + urllib.parse.quote(rel)


def missing(url):
    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)


def too_many(url, headers=None):
    raise urllib.error.HTTPError(url, 429, "Too Many Requests", headers or {}, None)


def unreachable(url):
    raise urllib.error.URLError("no route to host")


class FakeGitHub:
    """raw.githubusercontent.com with only the files given; everything else is a 404.
    A value that is a function is called instead (to raise, say)."""

    def __init__(self, files=(), limited=False):
        self.files = {raw(repo, rel): data for repo, rel, data in files}
        self.limited = limited
        self.fail = None  # a function to call for every URL instead
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if self.limited:
            return too_many(url, {"Retry-After": "120"})
        if self.fail:
            return self.fail(url)
        got = self.files.get(url)
        if callable(got):
            return got(url)
        if got is not None:
            return got
        return missing(url)


class Response:
    """What urlopen hands back: a body, maybe cut short of its Content-Length."""

    def __init__(self, body: bytes, length: int | None = None):
        self.body = body
        self.headers = {"Content-Length": str(len(body) if length is None else length)}

    def read(self, n=-1):
        return self.body if n < 0 else self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Clock:
    """A clock that only moves when something sleeps."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s


GB = "Nintendo_-_Game_Boy"


class ArtTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        gb = root / "lib" / "gb"
        (gb / "images").mkdir(parents=True)
        for name in ("Lantern Moth (USA).gb", "Tin Knight: Return? (USA).gb", "Hollow Family (Japan).gb",
                     "Comet Garden (World).gb", "Orbit Relay (USA).gb"):
            (gb / name).write_bytes(b"\0" * 64)
        (gb / "images" / "Comet Garden (World)-boxart.png").write_bytes(b"library cover")
        (gb / "images" / "Orbit Relay (USA)-snap.png").write_bytes(b"library snap")
        (root / "lib" / "pdp1").mkdir()
        (root / "lib" / "pdp1" / "Spacewar! (1962).zip").write_bytes(b"\0")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        library.save(self.svc.store, "lib", root / "lib")
        st = self.svc.store
        # Wikidata matches, how well known each game is, and the box art names boxart.py picked.
        for qid, rom, label, links in (("Q1", "Lantern Moth (USA).gb", "Lantern Moth", 30),
                                       ("Q2", "Tin Knight: Return? (USA).gb", "Tin Knight Returns", 5),
                                       ("Q3", "Hollow Family (Japan).gb", "Hollow Family", 60)):
            st.run("INSERT INTO matches(key, qid, method, score, candidates, matched_at) "
                   "VALUES(?, ?, 'title', 1, '[]', 0)", (f"lib/gb/{rom}", qid))
            st.run("INSERT INTO catalog(system, qid, label, aliases, links) VALUES('gb', ?, ?, '[]', ?)",
                   (qid, label, links))
        st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('gb', 'Q2', ?, 'Tin Knight Returns (USA).png')",
               (GB,))
        self.github = FakeGitHub()
        self.svc.boxart_bytes = self.github

    def tearDown(self):
        self.tmp.cleanup()

    def key(self, rom: str) -> str:
        return f"lib/gb/{rom}"

    def game(self, rom: str) -> dict:
        return dict(self.svc.store.one("""SELECT g.key, g.system, g.path, g.cover, g.screenshots, m.qid
                                          FROM games g LEFT JOIN matches m ON m.key = g.key WHERE g.key=?""",
                                       (self.key(rom),)))

    def held_by_two(self):
        """Wait until some lock has a second thread waiting for it."""
        deadline = time.time() + 5
        while not any(n >= 2 for _, n in list(boxart._locks.values())) and time.time() < deadline:
            time.sleep(0.005)

    # -- lookup order ----------------------------------------------------------------------------

    def test_the_rom_name_first_then_the_items_name(self):
        self.assertIsNone(self.svc.picture(self.key("Tin Knight: Return? (USA).gb"), "snap"))
        self.assertEqual(self.github.urls, [
            raw(GB, "Named_Snaps/Tin Knight_ Return_ (USA).png"),  # libretro's clean-up of : and ?
            raw(GB, "Named_Snaps/Tin Knight Returns (USA).png"),
        ])

    def test_a_hit_on_the_rom_name_asks_nothing_more(self):
        self.github.files[raw(GB, "Named_Titles/Lantern Moth (USA).png")] = PNG
        p = self.svc.picture(self.key("Lantern Moth (USA).gb"), "title")
        self.assertEqual(p.read_bytes(), PNG)
        self.assertTrue(p.is_relative_to(self.svc.config.data / "art"))
        self.assertEqual(len(self.github.urls), 1)
        self.assertEqual(self.svc.picture(self.key("Lantern Moth (USA).gb"), "title"), p)
        self.assertEqual(len(self.github.urls), 1)  # kept, not asked again

    def test_each_of_the_systems_repositories_in_turn(self):
        from unittest import mock
        with mock.patch.dict(boxart.REPOS, {"gb": (GB, "Second")}):
            self.svc.picture(self.key("Lantern Moth (USA).gb"), "box")
        self.assertEqual(self.github.urls, [raw(GB, "Named_Boxarts/Lantern Moth (USA).png"),
                                            raw("Second", "Named_Boxarts/Lantern Moth (USA).png")])

    def test_names_follow_symlinks(self):
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = b"Lantern Moth (World).png"
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (World).png")] = PNG
        self.assertEqual(self.svc.picture(self.key("Lantern Moth (USA).gb"), "snap").read_bytes(), PNG)

    def test_systems_libretro_lacks_ask_nothing(self):
        self.assertIsNone(self.svc.picture("lib/pdp1/Spacewar! (1962).zip", "snap"))
        self.assertIsNone(self.svc.picture("lib/gb/nope.gb", "snap"))
        self.assertIsNone(self.svc.picture(self.key("Lantern Moth (USA).gb"), "logo"))
        self.assertEqual(self.github.urls, [])

    def test_user_agent_names_the_version_and_project(self):
        import linernotes
        self.assertEqual(boxart.AGENT, f"LinerNotes/{linernotes.__version__} "
                                       "(+https://github.com/Deep-Cuts/liner-notes)")

    # -- library wins ------------------------------------------------------------------------------

    def test_library_art_always_wins(self):
        self.github.files.update({raw(GB, f"Named_{k}/Comet Garden (World).png"): PNG
                                  for k in ("Boxarts", "Titles", "Snaps")})
        comet = self.key("Comet Garden (World).gb")
        orbit = self.key("Orbit Relay (USA).gb")
        self.assertIsNone(self.svc.picture(comet, "box"))  # the library has a cover
        self.assertEqual(self.svc.media(comet, "cover").read_bytes(), b"library cover")
        self.assertIsNone(self.svc.picture(orbit, "snap"))  # and a screenshot
        self.assertIsNone(self.svc.picture(orbit, "title"))
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self.svc.game(orbit)["fill"], ["box"])  # a screenshot is no box: one is still looked for
        self.assertEqual(self.svc.game(comet)["fill"], ["title", "snap"])
        cards = {c["key"]: c for c in self.svc.games(system="gb")["games"]}
        self.assertFalse(cards[comet]["fill"])
        self.assertTrue(cards[self.key("Lantern Moth (USA).gb")]["fill"])

    def test_cover_falls_back_to_the_fetched_box_and_the_tag_changes(self):
        key = self.key("Lantern Moth (USA).gb")
        before = self.svc.game(key)
        card = {c["key"]: c for c in self.svc.games(system="gb")["games"]}[key]
        self.assertEqual(before["fill"], ["box", "title", "snap"])
        self.github.files[raw(GB, "Named_Boxarts/Lantern Moth (USA).png")] = PNG
        self.assertEqual(self.svc.media(key, "cover").read_bytes(), PNG)
        after = self.svc.game(key)
        self.assertNotEqual(after["art"], before["art"])
        self.assertEqual(after["fetched"], ["box"])
        card_after = {c["key"]: c for c in self.svc.games(system="gb")["games"]}[key]
        self.assertNotEqual(card_after["art"], card["art"])
        self.assertTrue(card_after["fill"])

    # -- forgetting ----------------------------------------------------------------------------------------

    def cards(self) -> dict:
        return {c["key"]: c for c in self.svc.games(system="gb")["games"]}

    def test_forgetting_deletes_fetched_pictures_and_changes_their_tags(self):
        st, data = self.svc.store, self.svc.config.data
        lantern, hollow = self.key("Lantern Moth (USA).gb"), self.key("Hollow Family (Japan).gb")
        comet = self.key("Comet Garden (World).gb")
        st.run("INSERT INTO catalog(system, qid, label, aliases, links) VALUES('gb', 'Q9', 'Far Shore', '[]', 9)")
        st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('gb', 'Q9', ?, 'Far Shore (USA).png')", (GB,))
        self.github.files.update({raw(GB, "Named_Boxarts/Lantern Moth (USA).png"): PNG,
                                  raw(GB, "Named_Snaps/Lantern Moth (USA).png"): PNG,
                                  raw(GB, "Named_Boxarts/Far Shore (USA).png"): PNG})
        # Every tag a browser may have kept a picture under: before it came, and after.
        seen = {"card": {self.cards()[lantern]["art"]}, "page": {self.svc.game(lantern)["art"]}}
        self.assertIsNotNone(self.svc.picture(lantern, "box"))
        self.assertIsNotNone(self.svc.picture(lantern, "snap"))
        self.assertIsNone(self.svc.picture(hollow, "title"))  # libretro has none: remembered
        self.assertIsNotNone(self.svc.boxart_image("gb", "Q9"))
        seen["card"].add(self.cards()[lantern]["art"])
        seen["page"].add(self.svc.game(lantern)["art"])
        box = self.svc.missing("gb")["games"][0]
        self.assertEqual(box["qid"], "Q9")
        # The Requests page: a request filed as a game without its own cover, and one still a wish.
        for qid, key in (("Q1", lantern), ("Q9", None)):
            st.run("INSERT INTO requests(system, title, qid, state, game_key, created_at, updated_at) "
                   "VALUES('gb', ?, ?, 'done', ?, 0, 0)", (qid, qid, key))
        before = {r["qid"]: (r["art"], r["box"]) for r in self.svc.requests()}
        comet_tag = self.cards()[comet]["art"]
        library_cover = self.svc.media(comet, "cover")

        out = self.svc.forget_pictures()
        self.assertEqual((out["done"], out["pictures"], out["covers"], out["bytes"]), (True, 2, 1, 3 * len(PNG)))
        self.assertEqual(list(data.rglob("*.png")), [])
        self.assertIsNone(st.one("SELECT 1 AS x FROM art WHERE file IS NOT NULL"))
        self.assertTrue(st.one("SELECT 1 AS x FROM art WHERE key=? AND kind='title' AND file IS NULL", (hollow,)))
        self.assertEqual(library_cover.read_bytes(), b"library cover")  # the library's own art stays
        self.assertNotIn(self.cards()[lantern]["art"], seen["card"])
        self.assertNotIn(self.svc.game(lantern)["art"], seen["page"])
        self.assertNotEqual(self.svc.missing("gb")["games"][0]["box"], box["box"])
        after = {r["qid"]: (r["art"], r["box"]) for r in self.svc.requests()}
        self.assertNotEqual(after["Q1"][0], before["Q1"][0])  # its game's fetched box
        self.assertNotEqual(after["Q9"][1], before["Q9"][1])  # its Discover cover
        self.assertEqual(self.cards()[comet]["art"], comet_tag)  # a library cover keeps its tag
        self.assertEqual(Service(self.svc.config)._era, 1)  # browsers outlive a restart
        self.assertTrue(any(e["message"].startswith("Forgot 2 fetched pictures and 1 cover for games you don't")
                            for e in st.events(5)))
        # They come back as pages show them; what libretro lacks is not asked for again.
        asked = len(self.github.urls)
        self.assertIsNotNone(self.svc.picture(lantern, "box"))
        self.assertIsNone(self.svc.picture(hollow, "title"))
        self.assertEqual(len(self.github.urls), asked + 1)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root deletes from a read-only folder")
    def test_a_picture_that_wont_go_still_gets_a_new_tag(self):
        lantern = self.key("Lantern Moth (USA).gb")
        self.github.files[raw(GB, "Named_Boxarts/Lantern Moth (USA).png")] = PNG
        seen = {self.cards()[lantern]["art"]}
        path = self.svc.picture(lantern, "box")
        seen.add(self.cards()[lantern]["art"])
        path.parent.chmod(0o555)  # the folder won't give it up
        try:
            out = self.svc.forget_pictures()
        finally:
            path.parent.chmod(0o755)
        self.assertEqual((out["done"], out["pictures"], out["failed"]), (True, 0, 1))
        self.assertTrue(path.is_file())
        self.assertNotIn(self.cards()[lantern]["art"], seen)  # so no browser shows its cached copy
        self.assertIn("1 picture could not be deleted", self.svc.store.events(5)[1]["message"])

    def test_a_cancelled_forget_says_what_happened(self):
        self.github.files[raw(GB, "Named_Boxarts/Lantern Moth (USA).png")] = PNG
        self.assertIsNotNone(self.svc.picture(self.key("Lantern Moth (USA).gb"), "box"))
        delete = app._delete_pngs

        def cancelled_meanwhile(folder):
            for j in self.svc.jobs.list():
                if j["name"] == "forget":
                    self.svc.jobs.cancel(j["id"])  # from the jobs list, while it deletes
            return delete(folder)
        with mock.patch.object(app, "_delete_pngs", cancelled_meanwhile):
            out = self.svc.forget_pictures()
        self.assertEqual((out["done"], out["pictures"]), (True, 1))  # it ran to the end all the same
        # Cancelled while it waited behind a fill: nothing was deleted, and it says so.
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        started, go = threading.Event(), threading.Event()

        def slow(url):
            started.set()
            go.wait(5)
            return PNG
        self.github.fail = slow
        fill = self.svc.fill_pictures()
        self.assertTrue(started.wait(5))
        got = []
        asking = threading.Thread(target=lambda: got.append(self.svc.forget_pictures(wait=5)))
        asking.start()
        deadline = time.monotonic() + 5
        while not any(j["name"] == "forget" and j["state"] == "queued" for j in self.svc.jobs.list()):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)
        forget = next(j for j in self.svc.jobs.list() if j["name"] == "forget" and j["state"] == "queued")
        self.svc.jobs.cancel(forget["id"])
        go.set()
        asking.join(10)
        self.wait(fill)
        self.assertEqual(got, [{"done": False, "stopped": True}])

    def test_forgetting_refuses_a_picture_folder_that_is_a_link(self):
        data = self.svc.config.data
        elsewhere = Path(self.tmp.name) / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "keep.png").write_bytes(PNG)
        for name in ("art", "boxart"):
            (data / name).symlink_to(elsewhere, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "link to another folder"):
                self.svc.forget_pictures()
            with self.assertRaisesRegex(ValueError, "link to another folder"):
                self.svc._forget(None)  # the job itself checks again
            (data / name).unlink()
        self.assertTrue((elsewhere / "keep.png").is_file())
        self.assertEqual(self.svc._era, 0)
        self.assertFalse(any(j["name"] == "forget" for j in self.svc.jobs.list()))

    def test_settings_count_the_pictures_again_only_when_they_change(self):
        lantern = self.key("Lantern Moth (USA).gb")
        self.github.files.update({raw(GB, "Named_Boxarts/Lantern Moth (USA).png"): PNG,
                                  raw(GB, "Named_Boxarts/Tin Knight Returns (USA).png"): PNG})
        with mock.patch.object(app, "_pngs", wraps=app._pngs) as walk:
            first = self.svc.reading()
            self.svc.reading()
            self.assertEqual(walk.call_count, 2)  # art and boxart, once: the second read kept them
            stray = self.svc.config.data / "art" / "gb" / "x.png"
            stray.parent.mkdir(parents=True)
            stray.write_bytes(PNG)
            self.assertEqual(self.svc.reading()["pictures"], first["pictures"])  # not walked for this
            self.svc.picture(lantern, "box")  # a page fetched one
            self.assertEqual(self.svc.reading()["pictures"]["count"], 2)
            self.svc.boxart_image("gb", "Q2")  # a Discover cover
            self.assertEqual(self.svc.reading()["covers"]["count"], 1)
            self.svc.reading()
            self.assertEqual(walk.call_count, 6)
            self.svc.forget_pictures()
            self.assertEqual(self.svc.reading()["pictures"]["count"], 0)
            self.svc.github = boxart.Gate(sleep=lambda s: None)
            self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = PNG
            self.wait(self.svc.fill_pictures())  # the background fetched one
            self.assertEqual(self.svc.reading()["pictures"]["count"], 1)
            with mock.patch.object(app, "DISK_FRESH", 0):  # and now and then while a fill runs
                stray.write_bytes(PNG)
                self.assertEqual(self.svc.reading()["pictures"]["count"], 2)

    def test_forgetting_waits_for_a_running_fill_to_stop(self):
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        started, go = threading.Event(), threading.Event()

        def slow(url):
            started.set()
            go.wait(5)
            return PNG
        self.github.fail = slow
        fill = self.svc.fill_pictures()
        self.assertTrue(started.wait(5))
        self.assertEqual(self.svc.forget_pictures(wait=0.1), {"done": False})  # still waiting its turn
        self.assertTrue(fill.stop.is_set())
        go.set()
        self.wait(fill)
        forget = next(self.svc.jobs.get(j["id"]) for j in self.svc.jobs.list() if j["name"] == "forget")
        self.wait(forget)
        self.assertEqual((fill.state, forget.state), ("stopped", "done"))
        self.assertGreaterEqual(forget.started, fill.finished)
        self.assertEqual(list(self.svc.config.data.rglob("*.png")), [])  # what the fill got went too

    def test_a_cover_the_library_gains_later_wins_over_the_fetched_box(self):
        key = self.key("Lantern Moth (USA).gb")
        self.github.files[raw(GB, "Named_Boxarts/Lantern Moth (USA).png")] = PNG
        self.assertIsNotNone(self.svc.picture(key, "box"))
        self.svc.store.run("UPDATE games SET cover = 'gb/images/Lantern Moth (USA)-boxart.png' WHERE key = ?", (key,))
        self.assertEqual(self.svc.game(key)["fetched"], [])
        card = {c["key"]: c for c in self.svc.games(system="gb")["games"]}[key]
        self.assertEqual(card["art"], app._art("gb/images/Lantern Moth (USA)-boxart.png"))
        self.assertFalse(card["fill"])

    def test_a_fetched_box_keeps_the_games_crest_and_stamp(self):
        key = self.key("Lantern Moth (USA).gb")
        self.svc.store.run("INSERT INTO ranks(system, qid, score, rank, stamp) VALUES('gb', 'Q1', 0.9, 4, 'cult')")
        before = {c["key"]: c for c in self.svc.games(system="gb")["games"]}[key]
        self.github.files[raw(GB, "Named_Boxarts/Lantern Moth (USA).png")] = PNG
        self.assertIsNotNone(self.svc.picture(key, "box"))
        card = {c["key"]: c for c in self.svc.games(system="gb")["games"]}[key]
        page = self.svc.game(key)
        for g in (before, card, page):
            self.assertEqual((g["rank"], g["stamp"]), (4, "cult"))
        self.assertTrue(card["fill"])
        self.assertEqual(page["fetched"], ["box"])
        self.assertNotEqual(card["art"], before["art"])

    # -- games you don't have (item pages) -------------------------------------------------------------

    def far_shore(self):
        """Q9, a Game Boy game you don't have, with a picture name from boxart.py."""
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases, links) VALUES('gb', 'Q9', 'Far Shore', '[]', 9)")
        st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('gb', 'Q9', ?, 'Far Shore (USA).png')", (GB,))

    def test_a_game_you_dont_have_gets_its_pictures_on_view(self):
        self.far_shore()
        page = self.svc.item("gb", "Q9")
        self.assertEqual(page["fill"], ["title", "snap"])
        self.assertEqual(self.github.urls, [])  # the page itself asks GitHub for nothing
        self.github.files[raw(GB, "Named_Titles/Far Shore (USA).png")] = PNG
        path = self.svc.item_picture("gb", "Q9", "title")
        self.assertEqual(path.read_bytes(), PNG)
        self.assertTrue(path.is_relative_to(self.svc.config.data / "art"))
        # Under the item's own name only: it has no ROM to name it after.
        self.assertEqual(self.github.urls, [raw(GB, "Named_Titles/Far Shore (USA).png")])
        self.assertEqual(self.svc.item_picture("gb", "Q9", "title"), path)
        self.assertEqual(len(self.github.urls), 1)  # kept, not asked again
        # The tag changes once it is here, so no browser keeps the miss it saw before.
        self.assertNotEqual(self.svc.item("gb", "Q9")["art"], page["art"])
        # A snap libretro doesn't have is remembered until a refresh, and the page stops asking for it.
        self.assertIsNone(self.svc.item_picture("gb", "Q9", "snap"))
        self.assertIsNone(self.svc.item_picture("gb", "Q9", "snap"))
        self.assertEqual(len(self.github.urls), 2)
        self.svc.store.run("UPDATE art SET tried_at = tried_at - 400 * 86400")  # however long ago
        self.assertEqual(self.svc.item("gb", "Q9")["fill"], ["title"])
        self.assertIsNone(self.svc.item_picture("gb", "Q9", "snap"))
        self.assertEqual(len(self.github.urls), 2)
        # Its box is Discover's cover.
        self.github.files[raw(GB, "Named_Boxarts/Far Shore (USA).png")] = PNG
        box = self.svc.item_picture("gb", "Q9", "box")
        self.assertTrue(box.is_relative_to(self.svc.config.data / "boxart"))
        self.assertEqual(box, self.svc.boxart_image("gb", "Q9"))

    def test_a_game_you_dont_have_tries_again_soon_after_passing_trouble(self):
        self.far_shore()
        self.github.fail = unreachable
        self.assertIsNone(self.svc.item_picture("gb", "Q9", "snap"))
        self.assertIsNone(self.svc.item_picture("gb", "Q9", "snap"))
        self.assertEqual(len(self.github.urls), 1)  # remembered for a while
        row = self.svc.store.one("SELECT * FROM art WHERE key=?", (art.item_key("gb", "Q9"),))
        self.assertAlmostEqual(row["retry_at"] - time.time(), boxart.RETRY_SOON, delta=60)
        self.assertEqual(self.svc.item("gb", "Q9")["fill"], ["title"])
        self.svc.store.run("UPDATE art SET retry_at = ?", (time.time() - 1,))
        self.github.fail = None
        self.github.files[raw(GB, "Named_Snaps/Far Shore (USA).png")] = PNG
        self.assertIsNotNone(self.svc.item_picture("gb", "Q9", "snap"))
        # A cut-short picture is not kept.
        self.github.files[raw(GB, "Named_Titles/Far Shore (USA).png")] = PNG[:30]
        self.assertIsNone(self.svc.item_picture("gb", "Q9", "title"))
        self.assertEqual(len(list((self.svc.config.data / "art").rglob("*.png"))), 1)

    def test_a_game_you_dont_have_asks_nothing_without_a_name(self):
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases) VALUES('gb', 'Q8', 'No Name', '[]')")
        self.assertEqual((self.svc.item("gb", "Q8")["fill"], self.svc.item("gb", "Q8")["box"]), ([], ""))
        for kind in ("box", "title", "snap", "logo"):
            self.assertIsNone(self.svc.item_picture("gb", "Q8", kind))
        self.assertIsNone(self.svc.item_picture("pdp1", "Q8", "snap"))  # libretro has no PDP-1
        self.assertIsNone(self.svc.item_picture("gb", "8", "snap"))
        self.assertEqual(self.github.urls, [])
        self.assertIsNone(st.one("SELECT 1 AS x FROM art"))  # nothing tried, nothing remembered

    def test_picture_kinds_are_for_the_library_not_item_pages(self):
        self.far_shore()
        self.svc.update_settings({"picture_kinds": []})
        self.assertIsNone(self.svc.picture(self.key("Lantern Moth (USA).gb"), "snap"))
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self.svc.item("gb", "Q9")["fill"], ["title", "snap"])
        self.github.files[raw(GB, "Named_Snaps/Far Shore (USA).png")] = PNG
        self.assertIsNotNone(self.svc.item_picture("gb", "Q9", "snap"))
        # Never in the background: the fill is for library games only.
        self.svc.update_settings({"picture_kinds": ["title", "snap"]})
        self.assertNotIn(art.item_key("gb", "Q9"), [g["key"] for g in art.order(self.svc.store)])

    def test_forgetting_covers_item_pages(self):
        self.far_shore()
        data = self.svc.config.data
        self.github.files.update({raw(GB, "Named_Titles/Far Shore (USA).png"): PNG,
                                  raw(GB, "Named_Boxarts/Far Shore (USA).png"): PNG})
        seen = {self.svc.item("gb", "Q9")["art"]}
        boxes = {self.svc.item("gb", "Q9")["box"]}
        self.assertIsNotNone(self.svc.item_picture("gb", "Q9", "title"))
        self.assertIsNone(self.svc.item_picture("gb", "Q9", "snap"))  # libretro has none: remembered
        self.assertIsNotNone(self.svc.item_picture("gb", "Q9", "box"))
        seen.add(self.svc.item("gb", "Q9")["art"])
        out = self.svc.forget_pictures()
        self.assertEqual((out["done"], out["pictures"], out["covers"]), (True, 1, 1))
        self.assertEqual(list(data.rglob("*.png")), [])
        key = art.item_key("gb", "Q9")
        self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM art WHERE key=? AND file IS NOT NULL", (key,)))
        self.assertTrue(self.svc.store.one("SELECT 1 AS x FROM art WHERE key=? AND kind='snap'", (key,)))
        page = self.svc.item("gb", "Q9")
        self.assertNotIn(page["art"], seen)  # the era moved: no browser shows its cached copy
        self.assertNotIn(page["box"], boxes)
        self.assertEqual(page["fill"], ["title"])
        # It comes back as the page shows it; the snap libretro lacks is not asked for again.
        asked = len(self.github.urls)
        self.assertIsNotNone(self.svc.item_picture("gb", "Q9", "title"))
        self.assertIsNone(self.svc.item_picture("gb", "Q9", "snap"))
        self.assertEqual(len(self.github.urls), asked + 1)

    # -- misses -------------------------------------------------------------------------------------

    def test_a_miss_is_remembered_until_a_refresh(self):
        key = self.key("Lantern Moth (USA).gb")
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertEqual(len(self.github.urls), 1)
        # Not for a while: for good, however long ago it was.
        self.svc.store.run("UPDATE art SET tried_at = 0, retry_at = 0")
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertEqual(len(self.github.urls), 1)
        self.assertEqual(self.svc.game(key)["fill"], ["box", "title"])
        card = {c["key"]: c for c in self.svc.games(system="gb")["games"]}[key]
        self.assertTrue(card["fill"])  # the box hasn't been tried
        self.assertIsNone(self.svc.picture(key, "box"))
        card = {c["key"]: c for c in self.svc.games(system="gb")["games"]}[key]
        self.assertFalse(card["fill"])
        # Refresh on the game's page forgets both; GitHub is asked again on the next view.
        self.assertEqual(self.svc.refresh("game", key=key), {"reading": False, "pictures": 2})
        self.assertEqual(self.svc.game(key)["fill"], ["box", "title", "snap"])
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertEqual(len(self.github.urls), 3)

    def test_a_new_name_for_the_item_is_tried_at_once(self):
        key = self.key("Lantern Moth (USA).gb")
        self.assertIsNone(self.svc.picture(key, "snap"))  # no name for Q1 yet: the ROM's only
        self.svc.store.run("INSERT INTO boxart(system, qid, repo, name) VALUES('gb', 'Q1', ?, 'Lantern Moth (World).png')",
                           (GB,))
        self.assertEqual(self.svc.game(key)["fill"], ["box", "title", "snap"])
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (World).png")] = PNG
        self.assertEqual(self.svc.picture(key, "snap").read_bytes(), PNG)
        self.assertEqual(self.github.urls, [raw(GB, "Named_Snaps/Lantern Moth (USA).png"),
                                            raw(GB, "Named_Snaps/Lantern Moth (World).png")])

    def test_what_is_not_a_picture_is_not_kept(self):
        key = self.key("Lantern Moth (USA).gb")
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = b"<html>" + b" " * 600
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertFalse(list((self.svc.config.data / "art").rglob("*.png")))
        row = self.svc.store.one("SELECT * FROM art WHERE key=?", (key,))
        self.assertEqual((row["file"], row["error"]), (None, ""))

    def test_a_link_out_of_the_repository_is_not_followed(self):
        key = self.key("Lantern Moth (USA).gb")
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = b"../../../etc/passwd"
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertEqual(self.github.urls, [raw(GB, "Named_Snaps/Lantern Moth (USA).png")])

    # -- broken downloads -----------------------------------------------------------------------------

    def test_a_download_cut_short_is_not_kept(self):
        whole = PNG + b"\0" * 400
        with mock.patch("urllib.request.urlopen", return_value=Response(whole[:20], len(whole))):
            with self.assertRaises(boxart.Incomplete):
                boxart.fetch_bytes(raw(GB, "Named_Snaps/x.png"))
        with mock.patch("urllib.request.urlopen", return_value=Response(whole)):
            self.assertEqual(boxart.fetch_bytes(raw(GB, "Named_Snaps/x.png")), whole)

    def test_a_cut_short_picture_is_tried_again_soon_and_views_wait_four_seconds_at_most(self):
        key = self.key("Lantern Moth (USA).gb")
        self.svc.boxart_bytes = boxart.fetch_bytes
        timeouts = []

        def urlopen(req, timeout):
            timeouts.append(timeout)
            return Response(PNG[:12], len(PNG))
        with mock.patch("urllib.request.urlopen", urlopen):
            self.assertIsNone(self.svc.picture(key, "snap"))
            self.assertIsNone(self.svc.boxart_image("gb", "Q2"))
        self.assertEqual(len(timeouts), 2)
        self.assertTrue(all(0 < s <= boxart.VIEW_DEADLINE for s in timeouts), timeouts)
        self.assertFalse(list(self.svc.config.data.rglob("*.png")))
        self.assertFalse(list(self.svc.config.data.rglob("*.part")))
        row = self.svc.store.one("SELECT * FROM art WHERE key=?", (key,))
        self.assertIsNone(row["file"])
        self.assertAlmostEqual(row["retry_at"] - time.time(), boxart.RETRY_SOON, delta=60)
        self.assertTrue(list((self.svc.config.data / "boxart").rglob("*.err")))
        self.assertFalse(list((self.svc.config.data / "boxart").rglob("*.miss")))

    def test_a_damaged_picture_is_a_failure_that_backs_off(self):
        key = self.key("Lantern Moth (USA).gb")
        damaged = b"\x89PNG\r\n\x1a\n" + b"\0" * 700  # whole as sent, but no IEND
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = damaged
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertFalse(list((self.svc.config.data / "art").rglob("*.png")))
        row = self.svc.store.one("SELECT * FROM art WHERE key=?", (key,))
        self.assertEqual(row["tries"], 1)
        self.assertAlmostEqual(row["retry_at"] - time.time(), 86400, delta=60)
        self.svc.store.run("UPDATE art SET retry_at = 0")
        self.svc.picture(key, "snap")
        row = self.svc.store.one("SELECT * FROM art WHERE key=?", (key,))
        self.assertAlmostEqual(row["retry_at"] - time.time(), 7 * 86400, delta=60)

    def test_a_failure_that_passes_is_tried_again_in_minutes_not_a_month(self):
        key = self.key("Lantern Moth (USA).gb")
        self.github.fail = unreachable
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertEqual(len(self.github.urls), 1)  # remembered for a while
        row = self.svc.store.one("SELECT * FROM art WHERE key=?", (key,))
        self.assertAlmostEqual(row["retry_at"] - time.time(), boxart.RETRY_SOON, delta=60)
        self.svc.store.run("UPDATE art SET retry_at = ?", (time.time() - 1,))
        self.github.fail = None
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = PNG
        self.assertIsNotNone(self.svc.picture(key, "snap"))

    def test_an_outage_is_logged_once(self):
        said = lambda: sum("Could not reach GitHub" in e["message"] for e in self.svc.store.events(50))
        self.github.fail = unreachable
        for rom in ("Lantern Moth (USA).gb", "Hollow Family (Japan).gb", "Tin Knight: Return? (USA).gb"):
            self.assertIsNone(self.svc.picture(self.key(rom), "snap"))
        self.assertEqual((len(self.github.urls), said()), (3, 1))
        self.github.fail = None
        self.svc.picture(self.key("Comet Garden (World).gb"), "snap")  # GitHub answers (404)
        self.github.fail = unreachable
        self.svc.picture(self.key("Comet Garden (World).gb"), "title")
        self.assertEqual(said(), 2)

    def test_files_and_locks_are_left_tidy(self):
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = PNG
        self.svc.picture(self.key("Lantern Moth (USA).gb"), "snap")
        self.svc.picture(self.key("Hollow Family (Japan).gb"), "snap")
        self.assertEqual(boxart._locks, {})
        target = Path(self.tmp.name) / "taken.png"
        (target / "inside").mkdir(parents=True)  # a folder where the picture should go
        with self.assertRaises(boxart.Unwritable):
            boxart.save(target, PNG)
        self.assertEqual([p.name for p in target.parent.iterdir() if p.name.endswith(".part")], [])

    def test_a_data_folder_that_takes_no_pictures_is_said_once(self):
        said = lambda: sum("Could not save" in e["message"] for e in self.svc.store.events(50))
        folder = self.svc.config.data / "art"
        folder.write_bytes(b"")  # a file where the folder should be
        for rom in ("Lantern Moth (USA).gb", "Hollow Family (Japan).gb"):
            self.github.files[raw(GB, f"Named_Titles/{rom[:-3]}.png")] = PNG
            self.assertIsNone(self.svc.picture(self.key(rom), "title"))
        self.assertIsNone(self.svc.picture(self.key("Lantern Moth (USA).gb"), "title"))
        self.assertEqual((len(self.github.urls), said()), (2, 1))  # not fetched on every view; said once
        row = self.svc.store.one("SELECT * FROM art WHERE key=? AND kind='title'",
                                 (self.key("Lantern Moth (USA).gb"),))
        self.assertAlmostEqual(row["retry_at"] - time.time(), boxart.RETRY_SOON, delta=60)
        self.github.files[raw(GB, "Named_Boxarts/Tin Knight Returns (USA).png")] = PNG
        (self.svc.config.data / "boxart").write_bytes(b"")
        self.assertIsNone(self.svc.boxart_image("gb", "Q2"))
        self.assertEqual(said(), 1)
        self.svc.store.run("UPDATE art SET retry_at = 0")
        report = art.fill(self.svc.store, folder, self.github, boxart.Gate(sleep=lambda s: None))
        self.assertEqual(report["stopped"], "cannot save")
        # Once a picture saves, the next refusal is news again.
        folder.unlink()
        self.svc.store.run("UPDATE art SET retry_at = 0")
        self.assertIsNotNone(self.svc.picture(self.key("Lantern Moth (USA).gb"), "title"))
        shutil.rmtree(folder)
        folder.write_bytes(b"")
        self.assertIsNone(self.svc.picture(self.key("Hollow Family (Japan).gb"), "title"))
        self.assertEqual(said(), 2)

    def test_a_save_cut_short_leaves_no_picture(self):
        target = self.svc.config.data / "art" / "gb" / "snap" / "x.png"

        def half(path, data):
            with open(path, "wb") as f:
                f.write(data[:len(data) // 2])
            raise OSError(28, "No space left on device")
        with mock.patch.object(Path, "write_bytes", half), self.assertRaises(boxart.Unwritable):
            boxart.save(target, PNG)
        self.assertEqual(list(target.parent.iterdir()), [])

    def test_a_whole_png_may_carry_bytes_after_its_end(self):
        self.assertTrue(boxart.is_png(PNG + b"\0" * 100 + b"a comment"))
        self.assertFalse(boxart.is_png(PNG[:-1]))
        self.assertFalse(boxart.is_png(b"GIF89a" + PNG))

    def test_too_big_a_picture_is_refused(self):
        with mock.patch("urllib.request.urlopen", return_value=Response(b"\0" * (boxart.MAX_BYTES + 1))):
            with self.assertRaises(ValueError):
                boxart.fetch_bytes(raw(GB, "Named_Snaps/x.png"))

    def test_a_discover_cover_cut_short_is_tried_again_soon(self):
        self.github.files[raw(GB, "Named_Boxarts/Tin Knight Returns (USA).png")] = PNG[:30]  # no length to check
        self.assertIsNone(self.svc.boxart_image("gb", "Q2"))
        covers = self.svc.config.data / "boxart"
        self.assertTrue(list(covers.rglob("*.err")))
        self.assertFalse(list(covers.rglob("*.miss")))

    # -- how long a view waits ---------------------------------------------------------------------

    def test_a_view_waits_briefly_behind_another_fetch_of_its_picture(self):
        inside, go = threading.Event(), threading.Event()

        def slow(url):
            inside.set()
            go.wait(5)
            return missing(url)
        fill = threading.Thread(target=art.image, args=(self.svc.store, self.svc.config.data / "art",
                                                        self.game("Lantern Moth (USA).gb"), "title", slow,
                                                        boxart.Gate()))
        fill.start()
        got = []
        try:
            self.assertTrue(inside.wait(5))
            with mock.patch.object(boxart, "SLOT_WAIT", 0.1):
                view = threading.Thread(target=lambda: got.append(
                    self.svc.picture(self.key("Lantern Moth (USA).gb"), "title")))
                started = time.time()
                view.start()
                view.join(3)
                took = time.time() - started
        finally:
            go.set()
            fill.join()
        self.assertEqual(got, [None])
        self.assertLess(took, 1.5)
        self.assertEqual(self.github.urls, [])

    def test_a_view_gives_up_at_its_deadline_across_names_and_links(self):
        def link(url):
            time.sleep(0.15)
            return b"elsewhere.png"  # every name a link to another
        self.github.fail = link
        with mock.patch.object(boxart, "VIEW_DEADLINE", 0.4):
            started = time.time()
            self.assertIsNone(self.svc.picture(self.key("Tin Knight: Return? (USA).gb"), "snap"))
            took = time.time() - started
        self.assertLess(took, 1.0)
        self.assertLessEqual(len(self.github.urls), 3)
        self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM art"))  # not a miss

    def test_a_discover_cover_waits_no_longer_than_a_page_may(self):
        gate = self.svc.github = boxart.Gate()
        inside, go = threading.Semaphore(0), threading.Event()

        def slow(url):
            inside.release()
            go.wait(5)
            return PNG
        holders = [threading.Thread(target=gate.get, args=(slow, f"https://raw.githubusercontent.com/{i}"))
                   for i in range(2)]
        for t in holders:
            t.start()
        try:
            self.assertTrue(inside.acquire(timeout=5) and inside.acquire(timeout=5))
            with mock.patch.object(boxart, "SLOT_WAIT", 0.05):
                started = time.time()
                self.assertIsNone(self.svc.boxart_image("gb", "Q2"))
                took = time.time() - started
        finally:
            go.set()
            for t in holders:
                t.join()
        self.assertLess(took, 1.0)

    def test_two_fetches_of_one_picture_make_one_request(self):
        inside, go = threading.Event(), threading.Event()
        urls = []

        def slow(url):
            urls.append(url)
            inside.set()
            go.wait(5)
            return missing(url)
        args = (self.svc.store, self.svc.config.data / "art", self.game("Lantern Moth (USA).gb"), "snap", slow,
                boxart.Gate())
        first, second = (threading.Thread(target=art.image, args=args) for _ in range(2))
        first.start()
        self.assertTrue(inside.wait(5))
        second.start()
        self.held_by_two()
        go.set()
        first.join()
        second.join()
        self.assertEqual(len(urls), 1)

    def test_a_lock_stays_one_lock_while_anyone_holds_or_waits_for_it(self):
        a_in, a_go, b_in, b_go = (threading.Event() for _ in range(4))

        def hold(entered, go):
            with boxart.lock("x"):
                entered.set()
                go.wait(5)
        a = threading.Thread(target=hold, args=(a_in, a_go))
        b = threading.Thread(target=hold, args=(b_in, b_go))
        a.start()
        self.assertTrue(a_in.wait(5))
        b.start()
        self.held_by_two()
        a_go.set()
        try:
            self.assertTrue(b_in.wait(5))
            with self.assertRaises(boxart.Busy):  # b holds it now: nobody else gets in
                with boxart.lock("x", timeout=0.05):
                    pass
        finally:
            b_go.set()
            a.join()
            b.join()
        self.assertEqual(boxart._locks, {})

    # -- the gate -----------------------------------------------------------------------------------------

    def test_a_429_stops_everything_and_is_not_a_miss(self):
        key = self.key("Lantern Moth (USA).gb")
        self.github.limited = True
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertGreaterEqual(self.svc.github.closed("raw.githubusercontent.com"), 119)
        self.assertIsNone(self.svc.boxart_image("gb", "Q2"))
        self.assertIsNone(self.svc.picture(key, "title"))
        self.assertEqual(len(self.github.urls), 1)  # nothing else went out
        self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM art"))
        self.assertIn("slow down", self.svc.store.events(1)[0]["message"])
        # It outlives a restart.
        again = Service(self.svc.config)
        self.assertGreaterEqual(again.github.closed("raw.githubusercontent.com"), 100)
        self.svc.github = boxart.Gate()
        self.github.limited = False
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = PNG
        self.assertIsNotNone(self.svc.picture(key, "snap"))

    def test_each_host_stops_on_its_own(self):
        wall = 1_000_000.0
        gate = boxart.Gate(wall=lambda: wall)
        spent = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(wall + 900)}
        with self.assertRaises(boxart.RateLimited):
            gate.get(lambda url: (_ for _ in ()).throw(
                urllib.error.HTTPError(url, 403, "Forbidden", spent, None)), API)
        self.assertGreater(gate.closed("api.github.com"), 890)  # until the allowance resets
        self.assertEqual(gate.closed("raw.githubusercontent.com"), 0)
        self.assertEqual(gate.get(lambda url: PNG, raw(GB, "Named_Snaps/x.png")), PNG)
        # A plain 403 is a refusal, not a stop.
        gate = boxart.Gate()
        with self.assertRaises(urllib.error.HTTPError):
            gate.get(lambda url: (_ for _ in ()).throw(
                urllib.error.HTTPError(url, 403, "Forbidden", {"X-RateLimit-Remaining": "12"}, None)), API)
        self.assertEqual(gate.closed(), 0)

    def test_the_stop_doubles_and_two_at_once_count_once(self):
        clock = Clock()
        closes = []
        gate = boxart.Gate(clock=clock, sleep=clock.sleep, on_close=lambda host, s: closes.append(s))
        url = raw(GB, "Named_Snaps/x.png")
        with self.assertRaises(boxart.RateLimited):
            gate.get(too_many, url)
        gate.close("raw.githubusercontent.com", {})  # a second 429 that was already in flight
        self.assertEqual(closes, [60.0])
        clock.now += 61
        with self.assertRaises(boxart.RateLimited):
            gate.get(too_many, url)
        self.assertEqual(closes, [60.0, 120.0])
        clock.now += 121
        gate.get(lambda u: PNG, url)  # a request that works starts the count again
        with self.assertRaises(boxart.RateLimited):
            gate.get(too_many, url)
        self.assertEqual(closes[-1], 60.0)

    def test_on_view_at_most_two_at_once(self):
        gate = boxart.Gate()
        inside, go = threading.Semaphore(0), threading.Event()

        def slow(url):
            inside.release()
            go.wait()
            return PNG
        threads = [threading.Thread(target=gate.get, args=(slow, f"https://raw.githubusercontent.com/{i}"))
                   for i in range(2)]
        for t in threads:
            t.start()
        try:
            self.assertTrue(inside.acquire(timeout=5) and inside.acquire(timeout=5))
            third = []

            def try_third():  # both slots taken: a third waits no longer than asked
                try:
                    gate.get(slow, "https://raw.githubusercontent.com/2", timeout=0)
                except boxart.Busy:
                    third.append("busy")
            t = threading.Thread(target=try_third)
            t.start()
            t.join(5)
            self.assertEqual(third, ["busy"])
            self.svc.github = gate
            with mock.patch.object(boxart, "SLOT_WAIT", 0.01):
                self.assertIsNone(self.svc.picture(self.key("Lantern Moth (USA).gb"), "snap"))
            self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM art"))  # not a miss either
        finally:
            go.set()
        for t in threads:
            t.join()
        self.assertEqual(gate.get(lambda u: PNG, "https://raw.githubusercontent.com/3", timeout=0), PNG)

    # -- which kinds (picture_kinds) ---------------------------------------------------------------------

    def test_all_three_kinds_are_on_until_the_owner_says_otherwise(self):
        self.assertEqual(self.svc.settings()["picture_kinds"], ["box", "title", "snap"])
        self.assertEqual(self.svc.update_settings({"picture_kinds": ["snap", "box", "snap"]})["picture_kinds"],
                         ["box", "snap"])
        self.assertEqual(self.svc.update_settings({"picture_kinds": []})["picture_kinds"], [])

    def test_picture_kinds_is_kept_once_each_in_a_fixed_order(self):
        self.assertEqual(art.check_kinds(["snap", "box", "snap", "title", "box"]), ["box", "title", "snap"])
        self.assertEqual(art.check_kinds(["snap", "title"]), ["title", "snap"])
        self.svc.update_settings({"picture_kinds": ["snap", "box", "snap"]})
        self.assertEqual(self.svc.store.setting("picture_kinds"), ["box", "snap"])  # as stored, not only as read

    def test_picture_kinds_takes_only_a_list_of_kind_names(self):
        for bad in ("box", None, ["box", "logo"], [1], {"box": True}):
            with self.assertRaises(ValueError, msg=bad):
                self.svc.update_settings({"picture_kinds": bad})
        self.assertEqual(self.svc.settings()["picture_kinds"], ["box", "title", "snap"])
        self.svc.store.set_setting("picture_kinds", "garbled")  # a hand-edited database
        self.assertEqual(art.kinds_on(self.svc.store), ["box", "title", "snap"])

    def test_a_kind_switched_off_is_never_asked_for_on_view(self):
        self.github.files.update({raw(GB, f"Named_{k}/Lantern Moth (USA).png"): PNG
                                  for k in ("Boxarts", "Titles", "Snaps")})
        key = self.key("Lantern Moth (USA).gb")
        self.svc.update_settings({"picture_kinds": ["title"]})
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertIsNone(self.svc.media(key, "cover"))  # no cover of its own, and no box fetched
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self.svc.game(key)["fill"], ["title"])
        cards = {c["key"]: c for c in self.svc.games(system="gb")["games"]}
        self.assertFalse(cards[key]["fill"])
        self.assertIsNotNone(self.svc.picture(key, "title"))
        self.assertEqual(self.github.urls, [raw(GB, "Named_Titles/Lantern Moth (USA).png")])
        self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM art WHERE kind != 'title'"))  # no miss recorded

    def test_library_art_still_shows_with_every_kind_off(self):
        self.svc.update_settings({"picture_kinds": []})
        comet = self.key("Comet Garden (World).gb")
        self.assertEqual(self.svc.media(comet, "cover").read_bytes(), b"library cover")
        self.assertEqual(self.svc.media(self.key("Orbit Relay (USA).gb"), "0").read_bytes(), b"library snap")
        self.assertEqual(self.svc.game(comet)["fill"], [])
        self.assertEqual(self.github.urls, [])

    def test_a_picture_fetched_before_its_kind_was_switched_off_still_shows(self):
        key = self.key("Lantern Moth (USA).gb")
        self.github.files[raw(GB, "Named_Boxarts/Lantern Moth (USA).png")] = PNG
        self.assertIsNotNone(self.svc.picture(key, "box"))
        self.svc.update_settings({"picture_kinds": ["title", "snap"]})
        self.assertEqual(self.svc.media(key, "cover").read_bytes(), PNG)
        self.assertIn("box", self.svc.game(key)["fill"])
        self.assertTrue({c["key"]: c for c in self.svc.games(system="gb")["games"]}[key]["fill"])
        self.assertEqual(len(self.github.urls), 1)

    def test_the_background_fetches_only_the_kinds_switched_on(self):
        clock = Clock()
        gate = boxart.Gate(clock=clock, sleep=clock.sleep)
        self.svc.update_settings({"picture_kinds": ["box", "snap"]})
        fetch = FakeGitHub()
        art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate)
        folders = {urllib.parse.unquote(u).rsplit("/", 2)[-2] for u in fetch.urls}
        self.assertEqual(folders, {"Named_Snaps"})  # box still waits for a view
        self.svc.update_settings({"picture_kinds": ["box"]})
        self.svc.store.run("DELETE FROM art")
        self.assertEqual(art.order(self.svc.store), [])
        before = len(fetch.urls)
        report = art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate, kinds=("title", "snap"))
        self.assertEqual((report["games"], len(fetch.urls)), (0, before))

    def test_the_schedule_starts_no_fill_with_title_and_snap_off(self):
        self.svc.store.set_setting("setup_done", True)
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        self.svc.update_settings({"picture_kinds": ["box"]})
        self.svc._last = {"scan": time.time(), "retry": time.time(), "art": time.time() - app.ART_EVERY - 1}
        self.svc._tick()
        self.assertEqual(self.svc.jobs.list(), [])

    # -- background fill and pacing ---------------------------------------------------------------------

    def test_background_fills_titles_and_snaps_best_known_first(self):
        self.svc.store.run("UPDATE games SET hidden = 1 WHERE key = ?", (self.key("Comet Garden (World).gb"),))
        order = [g["key"] for g in art.order(self.svc.store)]
        self.assertEqual(order, [self.key("Hollow Family (Japan).gb"), self.key("Lantern Moth (USA).gb"),
                                 self.key("Tin Knight: Return? (USA).gb")])

    def test_a_game_opened_lately_gets_its_pictures_early(self):
        tin = self.key("Tin Knight: Return? (USA).gb")
        self.svc.store.run("INSERT INTO opened(key, at) VALUES(?, ?)", (tin, time.time()))
        # A headliner now, behind only the system's best known game; before Lantern Moth, which is better known.
        self.assertEqual([g["key"] for g in art.order(self.svc.store)],
                         [self.key("Hollow Family (Japan).gb"), tin, self.key("Lantern Moth (USA).gb"),
                          self.key("Comet Garden (World).gb")])

    def test_background_paces_pictures_and_never_fetches_box_art(self):
        clock = Clock()
        gate = boxart.Gate(clock=clock, sleep=clock.sleep)
        seen = []  # (time, folder, game)
        fetch = FakeGitHub([(GB, "Named_Titles/Hollow Family (Japan).png", PNG)])

        def timed(url):
            folder, name = urllib.parse.unquote(url).rsplit("/", 2)[-2:]
            seen.append((clock(), folder, name.split()[0]))
            return fetch(url)
        report = art.fill(self.svc.store, self.svc.config.data / "art", timed, gate)
        self.assertEqual(report["fetched"], 1)
        self.assertFalse(any(folder == "Named_Boxarts" for _, folder, _ in seen))
        starts, within = [], []
        for (t0, *a), (t1, *b) in zip(seen, seen[1:]):
            (within if a == b else starts).append(t1 - t0)
        self.assertTrue(within, "Tin Knight's second name is part of its picture")
        self.assertTrue(all(art.FLOOR <= d < art.PACE for d in within), within)
        picture_starts = [t for n, (t, *k) in enumerate(seen) if n == 0 or seen[n - 1][1:] != tuple(k)]
        self.assertTrue(all(b - a >= art.PACE for a, b in zip(picture_starts, picture_starts[1:])), seen)
        before = len(fetch.urls)
        art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate)
        self.assertEqual(len(fetch.urls), before)  # every miss remembered: a second pass asks nothing

    def test_the_background_waits_its_pace_holding_no_lock(self):
        clock = Clock()
        held = []

        def sleep(s):
            if s > art.FLOOR:  # a pace, not the floor between one picture's requests
                held.append([k for k in boxart._locks if k.startswith("art:")])
            clock.sleep(s)
        art.fill(self.svc.store, self.svc.config.data / "art", FakeGitHub(), boxart.Gate(clock=clock, sleep=sleep))
        self.assertTrue(held)
        self.assertEqual([h for h in held if h], [])

    def test_the_fill_counts_only_what_it_downloaded(self):
        self.github.files[raw(GB, "Named_Titles/Lantern Moth (USA).png")] = PNG
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = unreachable
        clock = Clock()
        gate = boxart.Gate(clock=clock, sleep=clock.sleep)
        first = art.fill(self.svc.store, self.svc.config.data / "art", self.github, gate)
        self.svc.store.run("UPDATE art SET retry_at = 0 WHERE error != ''")  # ten minutes on
        second = art.fill(self.svc.store, self.svc.config.data / "art", self.github, gate)
        self.assertEqual((first["fetched"], second["fetched"]), (1, 0))

    def test_background_stops_on_a_429(self):
        clock = Clock()
        gate = boxart.Gate(clock=clock, sleep=clock.sleep)
        fetch = FakeGitHub(limited=True)
        report = art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate)
        self.assertEqual((report["stopped"], len(fetch.urls)), ("rate limited", 1))
        art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate)
        self.assertEqual(len(fetch.urls), 1)  # still closed

    def test_background_stops_when_github_cannot_be_reached(self):
        clock = Clock()
        gate = boxart.Gate(clock=clock, sleep=clock.sleep)
        fetch = FakeGitHub()
        fetch.fail = unreachable
        report = art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate)
        self.assertEqual((report["stopped"], len(fetch.urls)), ("failing", art.FAILURES))

    def test_background_skips_a_picture_that_keeps_failing(self):
        clock = Clock()
        gate = boxart.Gate(clock=clock, sleep=clock.sleep)

        def too_big(url):
            raise ValueError("picture too large")
        fetch = FakeGitHub([(GB, "Named_Titles/Hollow Family (Japan).png", too_big)])
        report = art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate)
        self.assertEqual(report["failed"], 1)
        self.assertGreater(report["missing"], 0)  # the rest went on
        asked = [u for u in fetch.urls if "Hollow" in u and "Titles" in u]
        art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate)
        self.assertEqual([u for u in fetch.urls if "Hollow" in u and "Titles" in u], asked)

    def test_background_job_runs_in_its_own_lane(self):
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = PNG
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        job = self.svc.fill_pictures()
        self.wait(job)
        self.assertEqual((job.lane, job.state), ("art", "done"))
        self.assertEqual(job.result["fetched"], 1)
        self.assertIn("snap", self.svc.game(self.key("Lantern Moth (USA).gb"))["fetched"])

    def test_stop_for_now_stops_the_fill_and_the_schedule_but_not_a_view(self):
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        started, go = threading.Event(), threading.Event()

        def slow(url):
            started.set()
            go.wait(5)
            return PNG
        self.github.fail = slow
        job = self.svc.fill_pictures()
        self.assertTrue(started.wait(5))
        self.svc.stop_background()
        go.set()
        self.wait(job)
        self.assertEqual((job.state, job.result["stopped"]), ("stopped", "stopped"))  # at its next game
        with self.assertRaises(app.Paused):
            self.svc.fill_pictures()
        self.svc._last = {"scan": time.time(), "retry": time.time(), "art": time.time() - app.ART_EVERY - 1}
        with mock.patch.object(art, "order", wraps=art.order) as order:
            self.svc._tick()
        order.assert_not_called()  # the schedule doesn't even look for work
        self.assertEqual([j["name"] for j in self.svc.jobs.list()], ["pictures"])  # no new fill
        # A page still gets its pictures, and Discover its covers.
        self.github.fail = None
        self.github.files[raw(GB, "Named_Boxarts/Lantern Moth (USA).png")] = PNG
        self.github.files[raw(GB, "Named_Boxarts/Tin Knight Returns (USA).png")] = PNG
        self.assertIsNotNone(self.svc.picture(self.key("Lantern Moth (USA).gb"), "box"))
        self.assertIsNotNone(self.svc.boxart_image("gb", "Q2"))
        # Resume starts the stopped fill again.
        self.svc.resume_background()
        again = max(self.svc.jobs.list(), key=lambda j: j["id"])
        self.assertEqual(again["name"], "pictures")
        self.wait(self.svc.jobs.get(again["id"]))
        self.assertEqual(self.svc.jobs.get(again["id"]).state, "done")


    # -- on this day ----------------------------------------------------------------------------------

    def released(self, qid: str, days_from_today: int = 0, system: str = "gb") -> None:
        day = datetime.date.fromisoformat(time.strftime("%Y-%m-%d")) + datetime.timedelta(days=days_from_today)
        self.svc.store.run("UPDATE catalog SET released = ? WHERE system = ? AND qid = ?",
                           (f"1992-{day:%m-%d}", system, qid))

    def on_this_day(self):
        """Far Shore (Q9, which you don't have) and Lantern Moth (Q1, which you do) came out today;
        Gale Runner (Q8, which you don't have) in a week. The Game Boy's cover names are fresh."""
        self.far_shore()
        st = self.svc.store
        st.set_setting("setup_done", True)
        st.run("INSERT INTO catalog(system, qid, label, aliases, links) VALUES('gb', 'Q8', 'Gale Runner', '[]', 99)")
        st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('gb', 'Q8', ?, 'Gale Runner (USA).png')", (GB,))
        self.released("Q9")
        self.released("Q1")
        self.released("Q8", 7)
        st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 5)", (time.time() - 60,))
        st.run("INSERT INTO boxart_state(system, fetched_at, count) VALUES('gb', ?, 3)", (time.time(),))
        self.svc.boxart_fetch = lambda url: self.fail(f"asked for the names again: {url}")
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        self.github.files.update({
            raw(GB, "Named_Boxarts/Far Shore (USA).png"): PNG, raw(GB, "Named_Titles/Far Shore (USA).png"): PNG,
            raw(GB, "Named_Snaps/Far Shore (USA).png"): PNG,
            raw(GB, "Named_Boxarts/Lantern Moth (USA).png"): PNG})

    def asked(self):
        """The pictures asked for, as (folder, first word of the name)."""
        out = []
        for u in self.github.urls:
            folder, name = urllib.parse.unquote(u).rsplit("/", 2)[-2:]
            out.append((folder, name.split()[0]))
        return out

    def test_the_games_on_this_day_get_their_pictures_before_the_rest(self):
        self.on_this_day()
        job = self.svc.fill_pictures()
        self.wait(job)
        self.assertEqual(job.state, "done")
        asked = self.asked()
        # Lantern Moth first (better known): the box it lacks too, by its ROM's name, then the rest.
        self.assertEqual(asked[:6], [("Named_Boxarts", "Lantern"), ("Named_Titles", "Lantern"),
                                     ("Named_Snaps", "Lantern"), ("Named_Boxarts", "Far"),
                                     ("Named_Titles", "Far"), ("Named_Snaps", "Far")])
        rest = asked[6:]
        self.assertTrue(rest and all(folder != "Named_Boxarts" for folder, _ in rest), rest)  # box waits for a view
        self.assertNotIn("Gale", [name for _, name in asked])  # next week's game waits for its day
        self.assertEqual((job.result["today"], job.result["fetched"]), (4, 0))  # libretro lacks the rest
        # The game you don't have keeps them where its page looks: the cover with Discover's, the rest
        # with the item's pictures.
        self.assertEqual(self.svc.item("gb", "Q9")["fill"], ["title", "snap"])
        self.assertEqual(sorted(r["kind"] for r in self.svc.store.all(
            "SELECT kind FROM art WHERE key = ? AND file IS NOT NULL", (art.item_key("gb", "Q9"),))), ["snap", "title"])
        self.assertTrue(boxart.cover_settled(self.svc.store, self.svc.config.data / "boxart", "gb", "Q9"))
        self.assertIsNotNone(self.svc.boxart_image("gb", "Q9"))
        self.assertIn("box", self.svc.game(self.key("Lantern Moth (USA).gb"))["fetched"])
        self.assertTrue(any("games on this day: 4 fetched" in e["message"] for e in self.svc.store.events(20)))
        # Read once: nothing is asked again, and the schedule has nothing to start for them.
        self.assertFalse(self.svc._today_wanted())
        before = len(self.github.urls)
        self.wait(self.svc.fill_pictures())
        self.assertEqual(len(self.github.urls), before)

    def test_pictures_for_the_games_on_this_day_keep_to_the_owners_kinds_for_the_library(self):
        self.on_this_day()
        self.svc.update_settings({"picture_kinds": ["title"]})
        report = art.fill_today(self.svc.store, self.svc.config.data / "art", self.svc.config.data / "boxart",
                                self.github, self.svc.github)
        asked = self.asked()
        self.assertIn(("Named_Titles", "Lantern"), asked)
        self.assertNotIn(("Named_Boxarts", "Lantern"), asked)
        self.assertNotIn(("Named_Snaps", "Lantern"), asked)
        # A game you don't have gets all three, as on its page.
        self.assertEqual([k for k, n in asked if n == "Far"], ["Named_Boxarts", "Named_Titles", "Named_Snaps"])
        self.assertEqual(report["fetched"], 3)  # libretro has no title for Lantern Moth

    def test_a_running_fill_makes_way_for_the_games_on_this_day(self):
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        started, go = threading.Event(), threading.Event()
        files = self.github.files

        def held(url):
            started.set()
            go.wait(5)
            return PNG
        files[raw(GB, "Named_Titles/Hollow Family (Japan).png")] = held  # the fill's first picture
        job = self.svc.fill_pictures()
        self.assertTrue(started.wait(5))
        # Meanwhile the history sync reads the games on this day, and asks for their pictures.
        self.on_this_day()
        files[raw(GB, "Named_Titles/Hollow Family (Japan).png")] = held
        files[raw(GB, "Named_Snaps/Tin Knight Returns (USA).png")] = PNG  # one for after the day's games
        self.svc._today_pictures()
        self.assertEqual([j["name"] for j in self.svc.jobs.list()], ["pictures"])  # the same fill
        go.set()
        self.wait(job)
        self.assertEqual(job.state, "done")
        asked = self.asked()
        far = asked.index(("Named_Boxarts", "Far"))
        # Hollow Family's picture finishes, then the day's games, then the rest of the fill.
        self.assertEqual(asked[:2], [("Named_Titles", "Hollow"), ("Named_Snaps", "Hollow")])
        self.assertEqual(asked[2:far], [("Named_Boxarts", "Lantern"), ("Named_Titles", "Lantern"),
                                        ("Named_Snaps", "Lantern")])
        self.assertEqual(asked[far:far + 3], [("Named_Boxarts", "Far"), ("Named_Titles", "Far"),
                                              ("Named_Snaps", "Far")])
        self.assertIn(("Named_Titles", "Tin"), asked[far + 3:])
        self.assertEqual(asked.count(("Named_Titles", "Hollow")), 1)
        # The report counts the fill on both sides of the day's games.
        self.assertEqual((job.result["fetched"], job.result["today"], job.result["stopped"]), (2, 4, ""))
        self.assertTrue(any("libretro-thumbnails: 2 fetched" in e["message"] for e in self.svc.store.events(20)))

    def test_a_wake_up_for_this_day_the_ending_fill_missed_is_taken_at_the_next_tick(self):
        self.on_this_day()
        self.svc._today_due.set()  # set as a fill ended, past its last look
        self.svc._last = {"scan": time.time(), "retry": time.time(), "art": time.time(), "names": time.time()}
        self.svc.stop_background()
        self.svc._tick()
        self.assertEqual(self.svc.jobs.list(), [])  # not while stopped
        self.svc._paused = False
        self.svc._tick()  # within a minute, not the hour
        jobs = self.svc.jobs.list()
        self.assertEqual([j["name"] for j in jobs], ["pictures"])
        self.wait(self.svc.jobs.get(jobs[0]["id"]))
        self.assertIn(("Named_Titles", "Far"), self.asked())
        self.assertFalse(self.svc._today_due.is_set())
        self.svc._tick()
        self.assertEqual(len(self.svc.jobs.list()), 1)  # taken: nothing more

    def test_a_new_day_asks_for_pictures_before_the_reading_ends(self):
        self.on_this_day()
        self.svc.store.set_setting("contact", "ops@example.org")
        self.svc.store.set_setting("auto_history", False)  # the day's games are read either way
        seen = []

        def read_today():
            seen.append([j["name"] for j in self.svc.jobs.list()])
        self.svc.read_today = read_today
        self.svc._last = {"scan": time.time(), "retry": time.time(), "art": time.time(), "day": "2000-01-01"}
        self.svc._tick()
        self.assertEqual(seen, [["pictures"]])  # the pictures were already on their way
        self.wait(self.svc.jobs.get(self.svc.jobs.list()[0]["id"]))

    def test_an_owned_game_on_this_day_wants_only_the_kinds_switched_on(self):
        self.on_this_day()
        self.svc.store.run("DELETE FROM catalog WHERE qid = 'Q9'")  # Lantern Moth alone, which you have
        self.assertTrue(self.svc._today_wanted())  # its box, title screen and snap
        self.svc.update_settings({"picture_kinds": []})
        self.assertFalse(self.svc._today_wanted())
        self.svc.update_settings({"picture_kinds": ["snap"]})
        self.assertTrue(self.svc._today_wanted())
        self.svc.store.run("UPDATE games SET screenshots = '[\"x.png\"]' WHERE key = ?",
                           (self.key("Lantern Moth (USA).gb"),))
        self.assertFalse(self.svc._today_wanted())  # it has its own

    def test_one_game_you_dont_have_fetches_its_three_pictures(self):
        self.on_this_day()
        st, data = self.svc.store, self.svc.config.data
        self.assertEqual(art.item_wanted(st, data / "boxart", "gb", "Q9"), ["box", "title", "snap"])
        fetches = art.item_fetches(st, data / "art", data / "boxart", "gb", "Q9", self.github, self.svc.github)
        self.assertEqual([k for k, _ in fetches], ["box", "title", "snap"])
        got = [call() for _, call in fetches]
        self.assertTrue(all(new for _, new in got))
        self.assertEqual(got[0][0], boxart.cover_path(st, data / "boxart", "gb", "Q9"))
        self.assertEqual(self.svc.item_picture("gb", "Q9", "box"), got[0][0])  # where Discover looks
        self.assertEqual(self.svc.item_picture("gb", "Q9", "snap"), got[2][0])  # and its page
        self.assertEqual(art.item_wanted(st, data / "boxart", "gb", "Q9"), [])
        self.assertEqual([new for _, new in (call() for _, call in art.item_fetches(
            st, data / "art", data / "boxart", "gb", "Q9", self.github, kinds=art.ITEM_PICTURES))],
            [False, False, False])  # here already: nothing downloaded again
        self.assertEqual(art.item_wanted(st, data / "boxart", "gb", "Q7"), [])  # no name: nothing to ask

    def test_a_list_of_names_that_keeps_failing_is_not_asked_for_every_hour_for_this_day(self):
        self.on_this_day()
        st = self.svc.store
        st.run("DELETE FROM boxart_state")  # the names are due
        st.run("DELETE FROM boxart")
        asked = []

        def down(url):
            asked.append(url)
            raise urllib.error.HTTPError(url, 500, "Server Error", {}, None)
        self.svc.boxart_fetch = down
        st.run("UPDATE games SET screenshots = '[\"x.png\"]'")
        st.run("DELETE FROM catalog WHERE qid = 'Q1'")
        self.assertTrue(self.svc._today_wanted())
        self.wait(self.svc.fill_pictures())
        self.assertEqual(len(asked), 1)
        self.assertFalse(self.svc._today_wanted())  # remembered: the schedule starts nothing for it
        self.assertFalse(boxart.names_due(st, "gb"))
        self.wait(self.svc.fill_pictures())
        self.assertEqual(len(asked), 1)
        row = st.one("SELECT * FROM wiki_failures WHERE kind = ?", (boxart.NAMES_FAILED,))
        self.assertAlmostEqual(row["retry_at"] - time.time(), boxart.RETRY_SOON, delta=60)
        # Failing again doubles the wait; a refusal waits days; a list that comes clears it.
        st.run("UPDATE wiki_failures SET retry_at = 0")
        self.wait(self.svc.fill_pictures())
        row = st.one("SELECT * FROM wiki_failures WHERE kind = ?", (boxart.NAMES_FAILED,))
        self.assertAlmostEqual(row["retry_at"] - time.time(), 2 * boxart.RETRY_SOON, delta=60)
        st.run("UPDATE wiki_failures SET retry_at = 0, tries = 0")
        self.svc.boxart_fetch = lambda url: (asked.append(url), missing(url))[1]
        self.wait(self.svc.fill_pictures())
        row = st.one("SELECT * FROM wiki_failures WHERE kind = ?", (boxart.NAMES_FAILED,))
        self.assertAlmostEqual(row["retry_at"] - time.time(), 86400, delta=60)
        st.run("UPDATE wiki_failures SET retry_at = 0")
        self.svc.boxart_fetch = lambda url: {"tree": [{"path": "Far Shore (USA).png", "type": "blob"}]}
        self.wait(self.svc.fill_pictures())
        self.assertIsNone(st.one("SELECT 1 AS x FROM wiki_failures WHERE kind = ?", (boxart.NAMES_FAILED,)))
        self.assertTrue(st.one("SELECT 1 AS x FROM boxart_state WHERE system = 'gb'"))
        self.assertFalse(boxart.names_due(st, "gb"))

    def test_stop_for_now_holds_the_pictures_for_the_games_on_this_day(self):
        self.on_this_day()
        self.svc.stop_background()
        self.svc._today_pictures()
        self.assertEqual(self.svc.jobs.list(), [])
        self.assertEqual(self.svc._held, {"pictures"})
        self.assertEqual(self.github.urls, [])
        # The first tick of a new day holds them too, without looking.
        self.svc._last = {"scan": time.time(), "retry": time.time(), "art": time.time(), "day": "2000-01-01"}
        with mock.patch.object(history, "on_this_day", wraps=history.on_this_day) as looked:
            self.svc._tick()
        looked.assert_not_called()
        self.assertEqual(self.svc._held, {"pictures", "today"})
        self.svc.resume_background()
        job = self.svc.jobs.list()
        self.assertEqual(sorted(j["name"] for j in job), ["pictures"])  # no contact: no reading, only pictures
        self.wait(self.svc.jobs.get(job[0]["id"]))
        self.assertIn(("Named_Titles", "Far"), self.asked())

    def test_setup_holds_the_pictures_for_the_games_on_this_day(self):
        self.on_this_day()
        self.svc.store.set_setting("setup_done", False)
        self.svc._today_pictures()
        self.assertEqual((self.svc.jobs.list(), self.svc._held), ([], set()))

    def test_the_schedule_fills_in_the_games_on_this_day(self):
        self.on_this_day()
        self.svc.store.run("UPDATE games SET screenshots = '[\"x.png\"]'")  # the library wants nothing
        self.assertEqual(art.order(self.svc.store), [])
        self.svc._last = {"scan": time.time(), "retry": time.time(), "art": time.time() - app.ART_EVERY - 1,
                          "names": time.time()}
        self.svc._tick()
        jobs = self.svc.jobs.list()
        self.assertEqual([j["name"] for j in jobs], ["pictures"])
        self.wait(self.svc.jobs.get(jobs[0]["id"]))
        self.assertEqual({n for _, n in self.asked()}, {"Lantern", "Far"})
        self.assertEqual(len(self.asked()), 4)  # Lantern Moth has screenshots: its box only

    def test_forgetting_covers_the_games_on_this_day(self):
        self.on_this_day()
        self.wait(self.svc.fill_pictures())
        data = self.svc.config.data
        self.assertEqual(len(list(data.rglob("*.png"))), 4)  # Lantern Moth's box, and Far Shore's three
        out = self.svc.forget_pictures()
        self.assertEqual((out["pictures"], out["covers"]), (3, 1))
        self.assertEqual(list(data.rglob("*.png")), [])
        self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM art WHERE key = ? AND file IS NOT NULL",
                                             (art.item_key("gb", "Q9"),)))
        self.assertTrue(self.svc._today_wanted())  # they come back with the next fill

    def wait(self, job):
        deadline = time.time() + 3
        while job.state in ("queued", "running") and time.time() < deadline:
            time.sleep(0.01)

    # -- the schedule ---------------------------------------------------------------------------------

    def test_the_schedule_fills_only_when_there_is_work_and_not_at_once(self):
        self.svc.store.set_setting("setup_done", True)  # a new install waits for its welcome (test_welcome)
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        self.svc._stop.set()
        self.svc._schedule()  # sets the clocks, then stops at once
        self.svc._last.update(scan=time.time(), retry=time.time())
        self.svc._tick()
        self.assertEqual(self.svc.jobs.list(), [])  # ten minutes after a start, not one
        self.svc._last["art"] = time.time() - app.ART_EVERY - 1
        self.svc.store.run("UPDATE games SET screenshots = '[\"x.png\"]'")
        self.svc._tick()
        self.assertEqual(self.svc.jobs.list(), [])  # nothing to fill
        self.svc.store.run("UPDATE games SET screenshots = '[]' WHERE key = ?", (self.key("Lantern Moth (USA).gb"),))
        self.svc._last["art"] = time.time() - app.ART_EVERY - 1
        self.svc.github.close(boxart.RAW_HOST, {"Retry-After": "600"})
        self.svc._tick()
        self.assertEqual(self.svc.jobs.list(), [])  # GitHub asked for a pause
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        self.svc.github.close("api.github.com", {"Retry-After": "600"})  # the lists' host, not the pictures'
        self.svc._tick()
        jobs = self.svc.jobs.list()
        self.assertEqual([j["lane"] for j in jobs], ["art"])
        self.wait(self.svc.jobs.get(jobs[0]["id"]))


class GateTest(unittest.TestCase):
    def test_a_restart_keeps_only_a_running_stop_and_never_longer_than_it_was(self):
        wall = 1_700_000_000.0
        gate = boxart.Gate(clock=lambda: 0.0, wall=lambda: wall)
        gate.close(boxart.RAW_HOST, {"Retry-After": "60"})
        state = gate.state()
        later = boxart.Gate(clock=lambda: 0.0, wall=lambda: wall + 3 * 86400)
        later.restore(state)
        self.assertEqual(later.closed(), 0)  # long over
        behind = boxart.Gate(clock=lambda: 0.0, wall=lambda: 0.0)  # a clock at 1970 before NTP
        behind.restore(state)
        self.assertTrue(0 < behind.closed(boxart.RAW_HOST) <= 60, behind.closed())
        clock = Clock()
        ran_out = boxart.Gate(clock=clock, wall=lambda: wall)
        ran_out.close(boxart.RAW_HOST, {"Retry-After": "60"})
        clock.now += 61
        self.assertNotIn("until", ran_out.state()[boxart.RAW_HOST])  # a stop that is over isn't kept

    def test_a_corrupt_saved_gate_is_ignored(self):
        gate = boxart.Gate(clock=lambda: 0.0, wall=lambda: 0.0)
        for state in ("x", {"h": "x"}, {7: {}}, {boxart.RAW_HOST: {"until": "soon", "wait": None}},
                      {boxart.RAW_HOST: {"until": float("inf"), "wait": float("nan"), "backoff": float("nan")}},
                      {boxart.RAW_HOST: {"until": 600.0, "backoff": 60.0}},  # saved before stops kept their length
                      {boxart.RAW_HOST: {"until": 600.0, "wait": -5}}):
            gate.restore(state)
        self.assertEqual(gate.closed(), 0)
        gate.close(boxart.RAW_HOST, {"Retry-After": "nan"})
        self.assertGreaterEqual(gate.closed(boxart.RAW_HOST), boxart.BACKOFF[0])  # a 429 still stops it

    def test_a_request_that_works_saves_the_reset_backoff(self):
        clock = Clock()
        saved = []
        gate = boxart.Gate(clock=clock, sleep=clock.sleep, on_change=saved.append)
        with self.assertRaises(boxart.RateLimited):
            gate.get(too_many, raw(GB, "x.png"))
        self.assertEqual(saved[-1][boxart.RAW_HOST]["backoff"], 2 * boxart.BACKOFF[0])
        clock.now += 61
        gate.get(lambda u: PNG, raw(GB, "x.png"))
        self.assertEqual(saved[-1][boxart.RAW_HOST]["backoff"], boxart.BACKOFF[0])

    def test_closed_with_no_host_means_no_stop(self):
        gate = boxart.Gate()
        gate.close("api.github.com", {"Retry-After": "600"})
        self.assertEqual((gate.closed(""), gate.closed(boxart.RAW_HOST)), (0, 0))
        self.assertGreater(gate.closed(), 0)

    def test_only_the_network_is_passing_trouble(self):
        def answer(code):
            return urllib.error.HTTPError("u", code, "x", {}, None)
        passing = [answer(500), answer(503), answer(408), urllib.error.URLError("no route"), TimeoutError(),
                   ConnectionResetError(), http.client.IncompleteRead(b""), boxart.Incomplete("cut short")]
        lasting = [answer(404), answer(403), PermissionError(13, "denied"), OSError(28, "no space"),
                   ValueError("too large"), boxart.Unwritable("full")]
        self.assertEqual([boxart.transient(e) for e in passing], [True] * len(passing))
        self.assertEqual([boxart.transient(e) for e in lasting], [False] * len(lasting))


C64 = "Commodore_-_64"


class TitleTest(unittest.TestCase):
    """A computer game's pictures by its title, where a pressing's index lists TOSEC names: the
    library names its file "Joe the Whizz Kid.t64", libretro "Joe the Whizz Kid (1985)(Fasoulas,
    Stavros).png"."""

    SNAPS = ["Joe the Whizz Kid (1985)(Fasoulas, Stavros)[cr Triad].png",
             "Joe the Whizz Kid (1985)(Fasoulas, Stavros).png",
             "Joe the Whizz Kid (1985)(Fasoulas, Stavros)[a].png",
             "Last Ninja, The (1987)(System 3)(Disk 1 of 2 Side B)[cr Triad].png",
             "Last Ninja, The (1987)(System 3)(Disk 1 of 2 Side A)[cr Triad].png",
             "Fortress (1984)(Kingsoft).png", "Fortress (1989)(Players).png",
             "Comet Garden (demo) (1986)(Acme).png", "Lantern Moth (USA).png"]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)
        rows = [(C64, "snap", n, "") for n in self.SNAPS] + [(GB, "snap", "Lantern Moth (1991)(Acme).png", "")]
        self.store.many("INSERT INTO art_names(repo, kind, name, target) VALUES(?,?,?,?)", rows)
        for repo in (C64, GB):
            self.store.run("INSERT INTO art_names_state(repo, read_at, count) VALUES(?, 1, ?)",
                           (repo, sum(r[0] == repo for r in rows)))
        self.urls = []

    def fetch(self, url, timeout=None):
        self.urls.append(url)
        return PNG

    def game(self, path, system="c64", name=None, year=None, qid=None):
        key = f"lib/{system}/{path}"
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, year, added_at, "
                       "seen_at) VALUES(?, 'lib', ?, ?, ?, ?, ?, ?, 0, 0)",
                       (key, system, system, path, name or path, (name or path).lower(), year))
        return {"key": key, "system": system, "path": path, "cover": "", "screenshots": "[]", "qid": qid}

    def asked(self, game, kind="snap"):
        path, _ = art.get(self.store, self.root / "art", game, kind, self.fetch, boxart.Gate())
        names = [urllib.parse.unquote(u.rsplit("/Named_Snaps/", 1)[1]) for u in self.urls]
        self.urls.clear()
        return path, names

    def test_a_plain_file_name_finds_the_plainest_dump_of_its_title(self):
        path, names = self.asked(self.game("Joe the Whizz Kid.t64"))
        self.assertEqual(path.read_bytes(), PNG)
        # The ROM's own name isn't in the index, so only the title's is asked for.
        self.assertEqual(names, ["Joe the Whizz Kid (1985)(Fasoulas, Stavros).png"])

    def test_the_first_disk_and_an_article_moved_to_the_front(self):
        _, names = self.asked(self.game("The Last Ninja.d64"))
        self.assertEqual(names, ["Last Ninja, The (1987)(System 3)(Disk 1 of 2 Side A)[cr Triad].png"])

    def test_two_games_of_one_title_need_a_year(self):
        self.assertEqual(self.asked(self.game("Fortress.t64"))[1], [])  # 1984 or 1989: neither
        self.assertEqual(self.asked(self.game("Fortress (1989).t64", name="Fortress", year=1989))[1],
                         ["Fortress (1989)(Players).png"])
        self.store.run("INSERT INTO catalog(system, qid, label, year) VALUES('c64', 'Q9', 'Fortress', 1985)")
        self.assertEqual(self.asked(self.game("Fort.t64", qid="Q9"))[1], ["Fortress (1984)(Kingsoft).png"])

    def test_a_tosec_named_file_finds_its_own_release(self):
        self.assertEqual(self.asked(self.game("Fortress (1984)(Kingsoft)[cr X].t64"))[1],
                         ["Fortress (1984)(Kingsoft).png"])

    def test_a_demo_is_not_the_game(self):
        self.assertEqual(self.asked(self.game("Comet Garden.t64"))[1], [])

    def test_only_computers_and_only_where_an_index_lists_the_names(self):
        self.assertEqual(self.asked(self.game("Lantern Moth.gb", system="gb"))[1], [])  # a console: no title match
        self.store.run("DELETE FROM art_names_state WHERE repo = ?", (C64,))
        # No index: the ROM's own name, as before, and nothing by title.
        self.assertEqual(self.asked(self.game("Joe the Whizz Kid.t64"))[1], ["Joe the Whizz Kid.png"])

    def test_a_game_you_dont_have_finds_its_pictures_by_its_items_title(self):
        # No name for the item (boxart.py's): the C64's TOSEC names find its snap by label and year.
        self.store.run("INSERT INTO catalog(system, qid, label, year) VALUES('c64', 'Q10', 'Joe the Whizz Kid', 1985)")
        self.store.run("INSERT INTO catalog(system, qid, label, year) VALUES('gb', 'Q11', 'Lantern Moth', 1991)")
        boxes = self.root / "boxart"
        self.assertEqual(art.item_view(self.store, "c64", "Q10"), {"fill": ["snap"]})  # no title screens listed
        self.assertEqual(art.item_wanted(self.store, boxes, "c64", "Q10"), ["snap"])  # no cover without a name
        self.assertEqual(art.today(self.store, boxes, [{"qid": "Q10", "systems": ["c64"]},
                                                       {"qid": "Q11", "systems": ["gb"]}]),
                         [{"qid": "Q10", "game": art.item_game("c64", "Q10"), "kinds": ["snap"]}])
        self.assertEqual(art.item_get(self.store, self.root / "art", "c64", "Q10", "title", self.fetch,
                                      boxart.Gate()), (None, False))
        path, downloaded = art.item_get(self.store, self.root / "art", "c64", "Q10", "snap", self.fetch, boxart.Gate())
        self.assertTrue(downloaded and path.read_bytes() == PNG)
        self.assertEqual([urllib.parse.unquote(u.rsplit("/Named_Snaps/", 1)[1]) for u in self.urls],
                         ["Joe the Whizz Kid (1985)(Fasoulas, Stavros).png"])
        self.assertEqual(art.item_wanted(self.store, boxes, "c64", "Q10"), [])
        self.assertEqual(art.item_view(self.store, "c64", "Q10"), {"fill": ["snap"]})  # here now
        # A console's item still needs boxart.py's name: no title match there.
        self.assertEqual(art.item_view(self.store, "gb", "Q11"), {"fill": []})
        self.assertEqual(art.item_wanted(self.store, boxes, "gb", "Q11"), [])

    def test_release_reads_tosec_and_no_intro_names(self):
        self.assertEqual(art.release("Joe the Whizz Kid (1985)(Fasoulas, Stavros)[cr Triad]")[:2],
                         ("joethewhizzkid", (1985, "fasoulas, stavros")))
        self.assertEqual(art.release("Rambo (19xx)(Geir Drange)[t]")[1], (0, "geir drange"))
        self.assertEqual(art.release("Joe Blade (Europe)")[1], (None, "europe"))
        self.assertEqual(art.release("Populous II")[:2], ("populous2", (None, "")))
        self.assertIsNone(art.release("Joe (1985)(Data Companiet)(NO)[cr JA][h ASS]"))  # a hack

    def test_pick_goes_by_the_year_then_the_plainest_dump(self):
        two = {(1984, "kingsoft"): [(0, 0, 0), "K.png", 1], (1989, "players"): [(0, 0, 0), "P.png", 3]}
        self.assertEqual(art.pick(two, 1989), "P.png")
        self.assertEqual(art.pick(two, 1985), "K.png")  # a year either side
        self.assertIsNone(art.pick(two, 1995))
        self.assertIsNone(art.pick(two, None))  # two games, maybe: neither
        self.assertEqual(art.pick(two, None, own=(1984, "kingsoft")), "K.png")
        undated = {**two, (None, "europe"): [(0, 0, 2), "E.png", 1]}
        self.assertEqual(art.pick(undated, None), "E.png")  # the undated is the game as sold
        cracked = {(1987, "a"): [(1, 0, 0), "A.png", 5], (None, "europe"): [(0, 2, 2), "E.png", 1]}
        self.assertEqual(art.pick(cracked, 1987), "E.png")  # fewer flags, though a later disk
        self.assertEqual(art.pick({(1987, "a"): [(1, 0, 0), "A.png", 5], (0, "b"): [(0, 0, 0), "B.png", 1]}, 1987),
                         "A.png")  # an unknown year only when nothing else will do
        self.assertEqual(art.pick({(0, "b"): [(0, 0, 0), "B.png", 1]}, 1995), "B.png")

    def test_a_later_disk_ranks_after_the_first(self):
        first = art.release("Tale (1988)(EA)(Disk 1 of 3 Side A)")
        third = art.release("Tale (1988)(EA)(Disk 3 of 3 Side A)")
        self.assertLess(first[2], third[2])
        self.assertGreater(art.release("Tale (1988)(EA)(Disk 1 of 3 Side B)")[2], first[2])

if __name__ == "__main__":
    unittest.main()
