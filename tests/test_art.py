import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
from pathlib import Path

from linernotes import art, boxart, library
from linernotes.app import Service
from linernotes.config import Config, Library

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
RAW = "https://raw.githubusercontent.com/libretro-thumbnails/"


def raw(repo: str, rel: str) -> str:
    return RAW + f"{repo}/master/" + urllib.parse.quote(rel)


def missing(url):
    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)


class FakeGitHub:
    """raw.githubusercontent.com with only the files given; everything else is a 404."""

    def __init__(self, files=(), limited=False):
        self.files = {raw(repo, rel): data for repo, rel, data in files}
        self.limited = limited
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if self.limited:
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {"Retry-After": "120"}, None)
        if url in self.files:
            return self.files[url]
        return missing(url)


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
                                       "(+https://github.com/NathanielInman/liner-notes)")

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
        self.assertEqual(self.svc.game(orbit)["fill"], [])  # its snap doubles as its cover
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

    # -- misses -------------------------------------------------------------------------------------

    def test_a_miss_is_remembered_for_30_days(self):
        key = self.key("Lantern Moth (USA).gb")
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertEqual(len(self.github.urls), 1)
        self.assertEqual(self.svc.game(key)["fill"], ["box", "title"])
        card = {c["key"]: c for c in self.svc.games(system="gb")["games"]}[key]
        self.assertTrue(card["fill"])  # the box hasn't been tried
        self.assertIsNone(self.svc.picture(key, "box"))
        card = {c["key"]: c for c in self.svc.games(system="gb")["games"]}[key]
        self.assertFalse(card["fill"])
        self.svc.store.run("UPDATE art SET tried_at = tried_at - 31 * 86400")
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

    def test_a_429_stops_everything_and_is_not_a_miss(self):
        key = self.key("Lantern Moth (USA).gb")
        self.github.limited = True
        self.assertIsNone(self.svc.picture(key, "snap"))
        self.assertGreaterEqual(self.svc.github.closed(), 119)
        self.assertIsNone(self.svc.boxart_image("gb", "Q2"))
        self.assertIsNone(self.svc.picture(key, "title"))
        self.assertEqual(len(self.github.urls), 1)  # nothing else went out
        self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM art"))
        self.assertIn("slow down", self.svc.store.events(1)[0]["message"])
        self.svc.github.closed_until = 0
        self.github.limited = False
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = PNG
        self.assertIsNotNone(self.svc.picture(key, "snap"))

    # -- background fill and pacing ---------------------------------------------------------------------

    def test_background_fills_titles_and_snaps_best_known_first(self):
        order = [g["key"] for g in art.order(self.svc.store)]
        self.assertEqual(order, [self.key("Hollow Family (Japan).gb"), self.key("Lantern Moth (USA).gb"),
                                 self.key("Tin Knight: Return? (USA).gb"), self.key("Comet Garden (World).gb")])

    def test_background_paces_requests_and_never_fetches_box_art(self):
        clock = Clock()
        gate = boxart.Gate(clock=clock, sleep=clock.sleep)
        times = []
        fetch = FakeGitHub([(GB, "Named_Titles/Hollow Family (Japan).png", PNG)])
        report = art.fill(self.svc.store, self.svc.config.data / "art",
                          lambda url: times.append(clock()) or fetch(url), gate)
        self.assertEqual(report["fetched"], 1)
        self.assertFalse(any("Named_Boxarts" in u for u in fetch.urls))
        self.assertEqual(len(times), len(fetch.urls))
        self.assertGreater(len(times), 4)
        self.assertTrue(all(b - a >= art.PACE for a, b in zip(times, times[1:])), times)
        before = len(fetch.urls)
        art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate)
        self.assertEqual(len(fetch.urls), before)  # every miss remembered: a second pass asks nothing

    def test_background_stops_on_a_429(self):
        clock = Clock()
        gate = boxart.Gate(clock=clock, sleep=clock.sleep)
        fetch = FakeGitHub(limited=True)
        report = art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate)
        self.assertEqual((report["stopped"], len(fetch.urls)), ("rate limited", 1))
        report = art.fill(self.svc.store, self.svc.config.data / "art", fetch, gate)
        self.assertEqual(len(fetch.urls), 1)  # still closed

    def test_background_job_runs_in_its_own_lane(self):
        self.github.files[raw(GB, "Named_Snaps/Lantern Moth (USA).png")] = PNG
        self.svc.github = boxart.Gate(sleep=lambda s: None)
        job = self.svc.fill_pictures()
        deadline = time.time() + 10
        while job.state in ("queued", "running") and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual((job.lane, job.state), ("art", "done"))
        self.assertEqual(job.result["fetched"], 1)
        self.assertIn("snap", self.svc.game(self.key("Lantern Moth (USA).gb"))["fetched"])

    def test_on_view_at_most_two_at_once(self):
        gate = boxart.Gate()
        busy, most, lock, go = [0], [0], threading.Lock(), threading.Event()

        def slow(url):
            with lock:
                busy[0] += 1
                most[0] = max(most[0], busy[0])
            go.wait(2)
            with lock:
                busy[0] -= 1
            return PNG
        threads = [threading.Thread(target=gate.get, args=(slow, f"u{i}")) for i in range(5)]
        for t in threads:
            t.start()
        time.sleep(0.2)
        go.set()
        for t in threads:
            t.join()
        self.assertEqual(most[0], 2)


if __name__ == "__main__":
    unittest.main()
