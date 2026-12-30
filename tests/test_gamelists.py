import difflib
import hashlib
import json
import os
import stat
import struct
import tempfile
import time
import unittest
import unittest.mock
import urllib.error
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import frames, gamelists, igdb, library
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store
from test_app import wait_for

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32 + b"\0\0\0\0IEND\xaeB`\x82"
JPG = b"\xff\xd8\xff\xe0" + b"\0" * 32
LEAD = ("<p><i><b>Comet Garden</b></i> is a 2019 <a href=\"x\">puzzle game</a> for the Game Boy.</p>"
        "<p>It was made in a weekend.</p>")
GAMELIST = """<?xml version="1.0"?>
<gameList>
\t<game>
\t\t<path>./Kept (USA).gb</path>
\t\t<name>Kept</name>
\t\t<desc>The scraper's own words.</desc>
\t\t<developer>Someone</developer>
\t\t<image>./images/Kept (USA)-boxart.png</image>
\t\t<thumbnail>./images/Kept (USA)-boxart.png</thumbnail>
\t</game>
</gameList>
"""


def http_error(url, code):
    return urllib.error.HTTPError(url, code, "nope", {}, None)


class FakeIgdb:
    """Twitch's token endpoint and IGDB's games endpoint, from a list of games."""

    def __init__(self, games=(), refuse=False):
        self.games = list(games)
        self.refuse = refuse
        self.queries = []
        self.tokens = 0

    def __call__(self, url, body, headers, timeout=None):
        if url == igdb.TOKEN:
            if self.refuse:
                raise http_error(url, 400)
            self.tokens += 1
            return json.dumps({"access_token": f"t{self.tokens}", "expires_in": 5000000}).encode()
        text = body.decode()
        self.queries.append(text)
        if "where slug" in text:
            slugs = set(text.split("(", 1)[1].split(")", 1)[0].replace('"', "").split(","))
            return json.dumps([g for g in self.games if g.get("slug") in slugs]).encode()
        if "where id" in text:
            ids = {int(x) for x in text.split("(", 1)[1].split(")", 1)[0].split(",")}
            return json.dumps([g for g in self.games if g["id"] in ids]).encode()
        if "where platforms" in text:
            p = int(text.split("platforms = (", 1)[1].split(")", 1)[0])
            offset = int(text.rsplit("offset ", 1)[1].rstrip(";"))
            on = [{"id": g["id"], "name": g["name"], "alternative_names": g.get("alternative_names", []),
                   "platforms": g.get("platforms", [])} for g in self.games if p in g.get("platforms", [])]
            return json.dumps(on[offset:offset + igdb.PAGE]).encode()
        raise AssertionError(text)


class Images:
    def __init__(self, files):
        self.files = files
        self.urls = []

    def __call__(self, url, timeout=None):
        self.urls.append(url)
        got = self.files.get(url)
        if got is None:
            raise http_error(url, 404)
        if isinstance(got, Exception):
            raise got
        return got


class NamesTest(unittest.TestCase):
    def test_title_of_turns_a_library_name_round(self):
        self.assertEqual(igdb.title_of("Addams Family, The - Pugsley's Hunt (USA) [!]"),
                         "The Addams Family: Pugsley's Hunt")

    def test_a_swapped_word_or_sequel_number_is_no_match(self):
        listed = [{"id": 1, "names": ["Pokemon Blue"], "platforms": [33]},
                  {"id": 2, "names": ["Mega Man II"], "platforms": [33]},
                  {"id": 3, "names": ["Disney's The Lion King"], "platforms": [33]}]
        self.assertEqual(igdb.best("Pokemon Yellow", listed, (33,))[0], None)
        self.assertEqual(igdb.best("Mega Man 2", listed, (33,))[0], 2)
        self.assertEqual(igdb.best("Mega Man 3", listed, (33,))[0], None)
        self.assertEqual(igdb.best("The Lion King", listed, (33,))[0], 3)  # IGDB may add a word


    def test_computer_game_names_need_every_word(self):
        # Wrong matches the first rules made in a real library (ZX Spectrum, Amiga and DOS names).
        wrong = [("Quake I", "Starquake"), ("Red Fred", "Red Heat"), ("Asteroids", "Blasteroids"),
                 ("chaos", "Chase"), ("Bstone", "Brimstone"), ("Grand Prix", "TT Grand Prix"),
                 ("Cobra Mission", "Mission Cobra"), ("Championship Baseball", "Championship Basketball"),
                 ("Break Out", "Factory Breakout"), ("Super League", "European Superleague"),
                 ("ZX Man", "Pac-Man ZX Arcade"), ("Night Fighter", "Final Fight"),
                 ("Grand Prix", "Nigel Mansell's Grand Prix"), ("Z", "Z")]
        for title, name in wrong:
            with self.subTest(title=title):
                listed = [{"id": 1, "names": [name], "platforms": [26]}]
                self.assertIsNone(igdb.best(igdb.title_of(title), listed, (26,))[0])
        right = [("Bulls Eye", "Bullseye"), ("Tintin - Prisoners of the Sun (Europe)",
                                             "The Adventures of Tintin: Prisoners of the Sun"),
                 ("Yogi Bear - Cartoon Capers (USA)", "Yogi Bear's Cartoon Capers"),
                 ("Total Soccer 2002 (Europe)", "Steven Gerrard's Total Soccer 2002"),
                 ("Mega Man II (USA)", "Mega Man 2"), ("Adventure Island II (USA)",
                                                       "Adventure Island II: Aliens in Paradise"),
                 ("Magical Quest Starring Mickey & Minnie (USA)",
                  "Disney's Magical Quest Starring Mickey & Minnie")]
        for title, name in right:
            with self.subTest(title=title):
                listed = [{"id": 1, "names": [name], "platforms": [33]}]
                self.assertEqual(igdb.best(igdb.title_of(title), listed, (33,))[0], 1)

    def test_two_games_that_fit_as_well_are_neither_taken(self):
        lore = [{"id": 1, "names": ["Lands of Lore: The Throne of Chaos"], "platforms": [13]},
                {"id": 2, "names": ["Lands of Lore: Guardians of Destiny"], "platforms": [13]}]
        self.assertIsNone(igdb.best("Lands of Lore", lore, (13,))[0])
        twice = [{"id": 1, "names": ["After Burner"], "platforms": [64]},
                 {"id": 2, "names": ["After Burner"], "platforms": [64]}]
        self.assertEqual(igdb.best("After Burner", twice, (64,))[0], 1)  # one game listed twice
        self.assertIsNone(igdb.best("After Burner", twice, (26,))[0])  # two type-ins

    def test_names_that_fail_the_rules_cost_no_ratio(self):
        # A library of thousands of titles is held against a list of thousands of names, so the
        # ratio, the costly part, is worked out only for names that pass the rules: working it out
        # for every pair kept a core busy for an hour and made every page wait (2026-12-14).
        listed = igdb.prepare([{"id": i, "names": [f"Zork {w} Adventure", f"Galaxian {w}"], "platforms": [15]}
                               for i, w in enumerate(("Gold", "Silver", "Bronze", "Copper") * 50)]
                              + [{"id": 999, "names": ["Mega Man 2"], "platforms": [15]}])
        made = []
        real = difflib.SequenceMatcher
        with unittest.mock.patch.object(difflib, "SequenceMatcher", lambda *a: made.append(a) or real(*a)):
            self.assertIsNone(igdb.best("Mega Man 3", listed, (15,))[0])
            self.assertEqual(made, [])
            self.assertIsNone(igdb.best("Chuckie Egg", listed, (15,))[0])
            self.assertEqual(made, [])
            self.assertEqual(igdb.best("Mega Man II", listed, (15,))[0], 999)
        self.assertEqual(igdb.best("Mega Man II", listed, (15,)),
                         igdb.best("Mega Man II", [{"id": 999, "names": ["Mega Man 2"], "platforms": [15]}], (15,)))

    def test_name_matches_are_made_again_when_the_rules_change(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "db.sqlite")
            for key, how in (("a", "name"), ("b", "wikidata")):
                store.run("INSERT INTO igdb(key, game, how, score, data, tried_at) VALUES(?, 5, ?, 1, '{}', 0)",
                          (key, how))
            self.assertEqual(igdb.forget_old_names(store), 1)
            self.assertEqual([r["key"] for r in store.all("SELECT key FROM igdb")], ["b"])
            self.assertEqual(igdb.forget_old_names(store), 0)


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "db.sqlite")

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_token_is_kept_and_a_401_asks_once_more(self):
        fake = FakeIgdb([{"id": 5, "slug": "comet-garden", "name": "Comet Garden"}])
        client = igdb.Client(self.store, "id", "secret", post=fake, sleep=lambda s: None)
        self.assertEqual(set(client.by_slugs(["comet-garden", "not a slug!"])), {"comet-garden"})
        self.assertEqual(fake.tokens, 1)
        igdb.Client(self.store, "id", "secret", post=fake, sleep=lambda s: None).by_ids([5])
        self.assertEqual(fake.tokens, 1)  # kept in the database across clients
        calls = []

        def expired(url, body, headers, timeout=None):
            calls.append(url)
            if url != igdb.TOKEN and headers["Authorization"] == "Bearer t1":
                raise http_error(url, 401)
            return fake(url, body, headers)
        igdb.Client(self.store, "id", "secret", post=expired, sleep=lambda s: None).by_ids([5])
        self.assertEqual(calls.count(igdb.TOKEN), 1)

    def test_refused_keys(self):
        client = igdb.Client(self.store, "id", "bad", post=FakeIgdb(refuse=True), sleep=lambda s: None)
        with self.assertRaises(igdb.Refused):
            client.by_ids([1])


def make_library(root: Path) -> Path:
    gb = root / "gb"
    (gb / "images").mkdir(parents=True)
    (gb / "gamelist.xml").write_text(GAMELIST)
    os.chmod(gb / "gamelist.xml", 0o664)
    for name in ("Kept (USA).gb", "Comet Garden (World).gb", "Arkanoid II (Japan) (En).gb"):
        (gb / name).write_bytes(b"\0" * 64)
    (gb / "images" / "Kept (USA)-boxart.png").write_bytes(PNG)
    return gb


class WriteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.gb = make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0)
        self.svc = Service(self.cfg)
        self.svc.store.set_setting("setup_done", True)
        library.save(self.svc.store, "lib", root / "lib")
        st = self.svc.store
        # Comet Garden: matched to Q100, its article read, credits and a release day from Wikidata.
        st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?,?,?,?)",
               ("lib/gb/Comet Garden (World).gb", "Q100", "title", time.time()))
        facts = {"facts": {"P178": [{"id": "Q7"}], "P136": [{"id": "Q8"}],
                           "P577": [{"date": "2019"}, {"date": "2019-06-02", "platform": "Q186437"}]},
                 "identifiers": {"P5794": "comet-garden"}}
        st.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,?,?)",
               ("Q100", "Comet Garden", "Comet Garden", json.dumps(facts), time.time()))
        st.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES('Q7', 'Lantern Works', NULL, 0)")
        st.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES('Q8', 'puzzle video game', NULL, 0)")
        st.run("INSERT INTO articles(title, revid, lead, fetched_at, checked_at) VALUES(?,?,?,?,?)",
               ("Comet Garden", 7, LEAD, time.time(), time.time()))
        # A title screen libretro gave for Arkanoid II.
        art = self.cfg.data / "art" / "gb" / "title"
        art.mkdir(parents=True)
        (art / "a.png").write_bytes(PNG)
        st.run("INSERT INTO art(key, kind, file, via, tried_at, retry_at, tries, error) VALUES(?,?,?,?,?,0,0,'')",
               ("lib/gb/Arkanoid II (Japan) (En).gb", "title", "gb/title/a.png", "", time.time()))

    def tearDown(self):
        self.tmp.cleanup()

    def entries(self):
        return {e.findtext("path"): e for e in ET.parse(self.gb / "gamelist.xml").getroot().iter("game")}

    def run_write(self):
        self.svc.write_library()
        return wait_for(self.svc, "write")

    def test_history_and_pictures_fill_the_gaps_only(self):
        job = self.run_write()
        self.assertEqual(job["state"], "done", job)
        e = self.entries()
        comet = e["./Comet Garden (World).gb"]
        self.assertEqual(comet.findtext("name"), "Comet Garden")
        self.assertIn("is a 2019 puzzle game for the Game Boy.\n\nIt was made in a weekend.", comet.findtext("desc"))
        self.assertTrue(comet.findtext("desc").endswith("“Comet Garden”, CC BY-SA 4.0."))
        self.assertEqual(comet.findtext("developer"), "Lantern Works")
        self.assertEqual(comet.findtext("genre"), "Puzzle video game")
        self.assertEqual(comet.findtext("releasedate"), "20190602T000000")  # the day, not the year alone
        ark = e["./Arkanoid II (Japan) (En).gb"]
        self.assertEqual(ark.findtext("image"), "./images/Arkanoid II (Japan) (En)-screenshot.png")
        self.assertEqual((self.gb / "images" / "Arkanoid II (Japan) (En)-screenshot.png").read_bytes(), PNG)
        kept = e["./Kept (USA).gb"]
        self.assertEqual(kept.findtext("desc"), "The scraper's own words.")
        self.assertEqual(kept.findtext("developer"), "Someone")
        self.assertEqual(stat.S_IMODE(os.stat(self.gb / "gamelist.xml").st_mode), 0o664)
        # The library was read again: the game shows its new picture, and nothing is left to write.
        g = self.svc.store.one("SELECT screenshots, description FROM games WHERE key=?",
                               ("lib/gb/Arkanoid II (Japan) (En).gb",))
        self.assertIn("Arkanoid II (Japan) (En)-screenshot.png", g["screenshots"])
        before = (self.gb / "gamelist.xml").read_bytes()
        self.assertEqual(self.run_write()["result"]["written"], 0)
        self.assertEqual((self.gb / "gamelist.xml").read_bytes(), before)

    COMET = "lib/gb/Comet Garden (World).gb"

    def rematch(self, qid, enwiki=None, lead=None, read=True):
        """Comet Garden matched anew: to `qid` (None: to no game), its item read or not yet."""
        st = self.svc.store
        st.run("UPDATE matches SET qid=?, method=? WHERE key=?", (qid, "title" if qid else "none", self.COMET))
        if qid and read:
            self.read_item(qid, enwiki)
        if enwiki:
            st.run("INSERT INTO articles(title, revid, lead, fetched_at, checked_at) VALUES(?,?,?,?,?)",
                   (enwiki, 9, lead, time.time(), time.time()))

    def read_item(self, qid, enwiki=None):
        self.svc.store.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,?,?)",
                           (qid, "Other", enwiki, json.dumps({"facts": {}}), time.time()))

    def edit(self, tag, text):
        """The owner (or a scraper) changes Comet Garden's entry by hand."""
        gl = self.gb / "gamelist.xml"
        tree = ET.parse(gl)
        for el in tree.getroot().iter("game"):
            if el.findtext("path") == "./Comet Garden (World).gb":
                el.find(tag).text = text
        tree.write(gl)
        library.save(self.svc.store, "lib", self.gb.parent)

    def test_a_fixed_match_takes_back_what_the_wrong_one_wrote(self):
        self.assertEqual(self.run_write()["state"], "done")
        wrote = json.loads(self.svc.store.one("SELECT wrote FROM written WHERE key=?", (self.COMET,))["wrote"])
        self.assertEqual({t: s["qid"] for t, s in wrote.items()},
                         {"desc": "Q100", "developer": "Q100", "genre": "Q100", "releasedate": "Q100"})
        self.edit("genre", "Puzzle")  # the owner's word now, not Liner Notes'
        # Matched to a game whose item isn't read yet: nothing to put in place, so nothing moves.
        self.rematch("Q200", read=False)
        before = (self.gb / "gamelist.xml").read_bytes()
        self.run_write()
        self.assertEqual((self.gb / "gamelist.xml").read_bytes(), before)
        # Read, it has no article and no credits: what Q100 gave is taken out, the owner's genre stays.
        self.read_item("Q200")
        self.assertEqual(self.run_write()["result"]["written"], 1)
        comet = self.entries()["./Comet Garden (World).gb"]
        for tag in ("desc", "developer", "releasedate"):
            self.assertIsNone(comet.find(tag), tag)
        self.assertEqual(comet.findtext("genre"), "Puzzle")
        self.assertEqual(self.entries()["./Kept (USA).gb"].findtext("desc"), "The scraper's own words.")
        g = self.svc.store.one("SELECT description, developer FROM games WHERE key=?", (self.COMET,))
        self.assertEqual((g["description"], g["developer"]), ("", ""))
        self.assertEqual(self.svc.store.one("SELECT wrote FROM written WHERE key=?", (self.COMET,))["wrote"], "{}")
        before = (self.gb / "gamelist.xml").read_bytes()
        self.assertEqual(self.run_write()["result"]["written"], 0)
        self.assertEqual((self.gb / "gamelist.xml").read_bytes(), before)

    def test_a_fixed_match_writes_its_own_article_in_place_of_the_old(self):
        self.run_write()
        self.rematch("Q300", "Comet Garden Deluxe", "<p><b>Comet Garden Deluxe</b> is the remake.</p>")
        self.run_write()
        comet = self.entries()["./Comet Garden (World).gb"]
        self.assertEqual(comet.findtext("desc"), "Comet Garden Deluxe is the remake.\n\n"
                         "From the Wikipedia article “Comet Garden Deluxe”, CC BY-SA 4.0.")
        self.assertIsNone(comet.find("developer"))
        # Unmatched altogether, the new article goes too.
        self.rematch(None)
        self.run_write()
        self.assertIsNone(self.entries()["./Comet Garden (World).gb"].find("desc"))

    def test_text_written_before_it_was_recorded(self):
        """Writes from before ``written.wrote``: a description is Liner Notes' own only when it is the
        credited article's lead word for word; credits and an edited description are left alone."""
        self.run_write()
        st = self.svc.store
        st.run("UPDATE written SET wrote='{}'")
        st.set_setting("written_adopted", None)
        self.rematch(None)
        # Kept's scraper text gains a credit line by hand: not Liner Notes' words, so it stays.
        kept_text = "The scraper's own words.\n\n" + gamelists.CREDIT.format(title="Comet Garden")
        gl = self.gb / "gamelist.xml"
        gl.write_text(gl.read_text().replace("The scraper's own words.", kept_text))
        library.save(st, "lib", self.gb.parent)
        self.run_write()
        comet = self.entries()["./Comet Garden (World).gb"]
        self.assertIsNone(comet.find("desc"))
        self.assertEqual(comet.findtext("developer"), "Lantern Works")  # can't be told from a scraper's
        self.assertEqual(self.entries()["./Kept (USA).gb"].findtext("desc"), kept_text)
        self.assertTrue(st.setting("written_adopted"))

    def legacy_then_rematched(self):
        """Comet Garden written for Q100 before Liner Notes kept a record of what it wrote, then matched
        to Q200 instead (read, with no credits), Q100 still among its near names."""
        self.run_write()
        st = self.svc.store
        st.run("UPDATE written SET wrote='{}'")
        self.rematch("Q200")
        st.run("UPDATE matches SET candidates=?, matched_at=? WHERE key=?",
               (json.dumps([{"qid": "Q200"}, {"qid": "Q100"}]), time.time() + 1, self.COMET))

    def test_old_credits_from_a_wrong_match_are_listed_not_changed(self):
        self.legacy_then_rematched()
        before = self.entries()["./Comet Garden (World).gb"]
        self.run_write()
        comet = self.entries()["./Comet Garden (World).gb"]
        for tag in ("developer", "genre", "releasedate"):
            self.assertEqual(comet.findtext(tag), before.findtext(tag), tag)  # nothing changes on its own
        listed = self.svc.old_credits()
        self.assertEqual([(g["key"], g["label"], g["from"]) for g in listed], [(self.COMET, "Comet Garden", "wikidata")])
        self.assertEqual(listed[0]["tags"], {"developer": "Lantern Works", "genre": "Puzzle video game",
                                             "releasedate": "20190602T000000"})
        self.assertEqual(self.svc.settings()["old_credits"], 1)
        self.assertEqual(self.svc.game(self.COMET)["old_credits"]["key"], self.COMET)
        self.assertIsNone(self.svc.game("lib/gb/Kept (USA).gb")["old_credits"])  # one credit alone is not enough
        # One changed by hand since is the owner's: no longer listed.
        self.edit("genre", "Puzzle")
        self.assertEqual(set(self.svc.old_credits()[0]["tags"]), {"developer", "releasedate"})
        # Taken out: replaced by what Q200 gives (nothing), the owner's genre staying.
        self.assertEqual(self.svc.settle_old_credits({"keys": [self.COMET], "take": True}), {"settled": 1, "left": 0})
        self.run_write()
        comet = self.entries()["./Comet Garden (World).gb"]
        self.assertIsNone(comet.find("developer"))
        self.assertIsNone(comet.find("releasedate"))
        self.assertEqual(comet.findtext("genre"), "Puzzle")
        self.assertEqual(self.svc.old_credits(), [])
        self.svc.store.run("UPDATE matches SET matched_at=? WHERE key=?", (time.time() + 2, self.COMET))
        self.run_write()
        self.assertEqual(self.svc.old_credits(), [])

    def test_old_credits_kept_are_never_listed_again(self):
        self.legacy_then_rematched()
        self.run_write()
        self.assertEqual(self.svc.settle_old_credits({"keys": [self.COMET], "take": False})["left"], 0)
        self.svc.store.run("UPDATE matches SET matched_at=? WHERE key=?", (time.time() + 2, self.COMET))
        self.run_write()
        self.assertEqual(self.svc.old_credits(), [])
        self.assertEqual(self.entries()["./Comet Garden (World).gb"].findtext("developer"), "Lantern Works")
        with self.assertRaises(ValueError):
            self.svc.settle_old_credits({"keys": "x", "take": True})

    def test_old_credits_another_match_disagrees_with_are_not_listed(self):
        """A near name whose credits differ on one the gamelist has (a sequel's day) is not the match
        Liner Notes wrote them for."""
        self.legacy_then_rematched()
        st = self.svc.store
        facts = json.loads(st.one("SELECT facts FROM items WHERE qid='Q100'")["facts"])
        facts["facts"]["P577"] = [{"date": "2020-01-01", "platform": "Q186437"}]
        st.run("UPDATE items SET facts=?, fetched_at=? WHERE qid='Q100'", (json.dumps(facts), time.time() + 3))
        self.run_write()
        self.assertEqual(self.svc.old_credits(), [])

    def test_igdb_brings_box_and_screenshots(self):
        fake = FakeIgdb([
            {"id": 5, "slug": "comet-garden", "name": "Comet Garden", "cover": {"image_id": "c1"},
             "screenshots": [{"image_id": "s1"}, {"image_id": "s2"}, {"image_id": "s3"}, {"image_id": "s4"}]},
            {"id": 6, "slug": "arkanoid-ii", "name": "Arkanoid II", "platforms": [33],
             "cover": {"image_id": "c2"}, "screenshots": [{"image_id": "s5"}, {"image_id": "s6"}, {"image_id": "s7"}],
             "summary": "Breakout again.", "involved_companies": [{"developer": True, "company": {"name": "Taito"}}]},
            {"id": 7, "slug": "arkanoid", "name": "Arkanoid", "platforms": [33]}])
        self.svc.igdb_post = fake
        self.svc.store.set_setting("igdb", {"id": "id", "secret": "secret"})
        files = {igdb.cover_url("c1"): JPG, igdb.cover_url("c2"): JPG}
        for i, s in enumerate(("s1", "s2", "s3", "s5", "s6"), 1):
            files[igdb.shot_urls(s)[0]] = PNG
        files[igdb.shot_urls("s3")[0]] = igdb.TooLarge("x")
        files[igdb.shot_urls("s3")[1]] = JPG  # too large as uploaded: IGDB's own 1080p
        self.svc.igdb_get = Images(files)
        job = self.run_write()
        self.assertEqual(job["state"], "done", job)
        rows = {r["key"]: r for r in self.svc.store.all("SELECT key, game, how FROM igdb")}
        self.assertEqual((rows["lib/gb/Comet Garden (World).gb"]["game"], rows["lib/gb/Comet Garden (World).gb"]["how"]),
                         (5, "wikidata"))
        self.assertEqual((rows["lib/gb/Arkanoid II (Japan) (En).gb"]["game"],
                          rows["lib/gb/Arkanoid II (Japan) (En).gb"]["how"]), (6, "name"))
        e = self.entries()
        comet = e["./Comet Garden (World).gb"]
        self.assertEqual(comet.findtext("thumbnail"), "./images/Comet Garden (World)-boxart.jpg")
        shots = sorted(p.name for p in (self.gb / "images").glob("Comet Garden (World)-screenshot*"))
        self.assertEqual(shots, ["Comet Garden (World)-screenshot.png", "Comet Garden (World)-screenshot2.png",
                                 "Comet Garden (World)-screenshot3.jpg"])
        ark = e["./Arkanoid II (Japan) (En).gb"]
        self.assertEqual(ark.findtext("desc"), "Breakout again.\n\nFrom IGDB.")
        self.assertEqual(ark.findtext("developer"), "Taito")
        # Two IGDB screenshots, then libretro's title screen in the last place.
        self.assertEqual(sorted(p.name for p in (self.gb / "images").glob("Arkanoid II*-screenshot*")),
                         ["Arkanoid II (Japan) (En)-screenshot.png", "Arkanoid II (Japan) (En)-screenshot2.png",
                          "Arkanoid II (Japan) (En)-screenshot3.png"])
        self.assertNotIn(igdb.shot_urls("s7")[0], self.svc.igdb_get.urls)  # no room left for a third
        settings = self.svc.settings()
        self.assertTrue(settings["igdb"]["on"])
        self.assertNotIn("secret", json.dumps(settings))

    def igdb_through_q100(self, files=None):
        """IGDB set up, with the game Q100's IGDB id names (5) and the one Q300's names (6)."""
        fake = FakeIgdb([
            {"id": 5, "slug": "comet-garden", "name": "Comet Garden", "cover": {"image_id": "c1"},
             "screenshots": [{"image_id": "s1"}, {"image_id": "s2"}],
             "involved_companies": [{"developer": True, "company": {"name": "Lantern Works"}},
                                    {"publisher": True, "company": {"name": "Wrong Press"}}]},
            {"id": 6, "slug": "comet-garden-deluxe", "name": "Comet Garden Deluxe", "cover": {"image_id": "c3"},
             "involved_companies": [{"publisher": True, "company": {"name": "Deluxe Press"}}]}])
        self.svc.igdb_post = fake
        self.svc.store.set_setting("igdb", {"id": "id", "secret": "secret"})
        self.svc.igdb_get = Images(files or {igdb.cover_url("c1"): JPG, igdb.cover_url("c3"): PNG,
                                             igdb.shot_urls("s1")[0]: PNG, igdb.shot_urls("s2")[0]: PNG})
        return fake

    def test_an_igdb_match_through_a_wrong_item_is_made_again(self):
        self.igdb_through_q100()
        self.assertEqual(self.run_write()["state"], "done")
        st = self.svc.store
        row = lambda: st.one("SELECT game, how, via FROM igdb WHERE key=?", (self.COMET,))  # noqa: E731
        self.assertEqual(row(), {"game": 5, "how": "wikidata", "via": "comet-garden"})
        images = self.gb / "images"
        box, shot, shot2 = (images / f"Comet Garden (World)-{n}" for n in ("boxart.jpg", "screenshot.png", "screenshot2.png"))
        self.assertTrue(box.is_file() and shot.is_file() and shot2.is_file())
        self.assertEqual(self.entries()["./Comet Garden (World).gb"].findtext("publisher"), "Wrong Press")
        shot2.write_bytes(PNG + b"edited")  # the owner's now
        self.assertEqual(igdb.stale_matches(st), [])
        # Matched to Q200 instead, which names no IGDB game: matched again, by name, to none.
        self.rematch("Q200")
        self.assertEqual([r["key"] for r in igdb.stale_matches(st)], [self.COMET])
        self.assertEqual(igdb.stale_matches(st, {"elsewhere"}), [])
        self.run_write()
        self.assertEqual(row()["game"], None)
        comet = self.entries()["./Comet Garden (World).gb"]
        self.assertFalse(box.exists() or shot.exists())
        self.assertTrue(shot2.is_file())  # changed since: it stays
        self.assertIsNone(comet.find("thumbnail"))
        self.assertIsNone(comet.find("publisher"))  # IGDB's, for the wrong game
        self.assertEqual(comet.findtext("image"), "./images/Comet Garden (World)-screenshot2.png")
        pics = json.loads(st.one("SELECT pictures FROM written WHERE key=?", (self.COMET,))["pictures"])
        self.assertEqual(pics, {})
        before = (self.gb / "gamelist.xml").read_bytes()
        self.run_write()
        self.assertEqual((self.gb / "gamelist.xml").read_bytes(), before)

    def test_an_igdb_match_follows_the_item_to_its_own_igdb_game(self):
        self.igdb_through_q100()
        self.run_write()
        st = self.svc.store
        self.rematch("Q300")
        st.run("UPDATE items SET facts=? WHERE qid='Q300'",
               (json.dumps({"facts": {}, "identifiers": {"P5794": "comet-garden-deluxe"}}),))
        self.run_write()
        self.assertEqual(st.one("SELECT game, how, via FROM igdb WHERE key=?", (self.COMET,)),
                         {"game": 6, "how": "wikidata", "via": "comet-garden-deluxe"})
        comet = self.entries()["./Comet Garden (World).gb"]
        self.assertEqual(comet.findtext("publisher"), "Deluxe Press")
        self.assertEqual(comet.findtext("thumbnail"), "./images/Comet Garden (World)-boxart2.png")
        self.assertFalse((self.gb / "images" / "Comet Garden (World)-boxart.jpg").exists())
        # IGDB renaming its game's slug since is no change of the item's.
        st.run("UPDATE igdb SET data=json_set(data, '$.slug', 'renamed') WHERE key=?", (self.COMET,))
        self.assertEqual(igdb.stale_matches(st), [])
        # A match kept before the slug it came through was: the matched game's own slug stands in.
        st.run("UPDATE igdb SET via=NULL WHERE key=?", (self.COMET,))
        self.assertEqual([r["key"] for r in igdb.stale_matches(st)], [self.COMET])

    def test_credits_written_for_an_old_igdb_match_before_records_are_listed(self):
        self.igdb_through_q100()
        self.run_write()
        st = self.svc.store
        st.run("UPDATE written SET wrote='{}'")  # as written before Liner Notes kept a record
        self.rematch("Q200")
        self.run_write()
        comet = self.entries()["./Comet Garden (World).gb"]
        self.assertEqual((comet.findtext("developer"), comet.findtext("publisher")), ("Lantern Works", "Wrong Press"))
        listed = self.svc.old_credits()
        self.assertEqual([(g["key"], g["from"], g["label"]) for g in listed], [(self.COMET, "igdb", "Comet Garden")])
        self.assertEqual(listed[0]["tags"], {"developer": "Lantern Works", "publisher": "Wrong Press"})
        self.svc.settle_old_credits({"keys": [self.COMET], "take": True})
        self.run_write()
        comet = self.entries()["./Comet Garden (World).gb"]
        self.assertIsNone(comet.find("developer"))
        self.assertIsNone(comet.find("publisher"))

    def test_igdb_gives_a_release_date_only_when_it_knows_the_day(self):
        year_only = {"first_release_date": 567907200,  # 1987, which IGDB dates 31 December
                     "release_dates": [{"date": 567907200, "date_format": 2}]}
        self.assertEqual(igdb.facts(year_only)["released"], "")
        self.assertEqual(igdb.first_day(year_only), "1987-12-31")
        day = {"first_release_date": 547257600,  # 6 May 1987 on one platform, 1987 on others
               "release_dates": [{"date": 567907200, "date_format": 2}, {"date": 547257600, "date_format": 0}]}
        self.assertEqual(igdb.facts(day)["released"], "1987-05-06")
        self.assertEqual(igdb.facts({"first_release_date": 547257600})["released"], "")  # read before release_dates

    def test_release_dates_igdb_knows_only_to_the_year_are_taken_out(self):
        # Arkanoid II: IGDB knows only its year. Comet Garden: IGDB's rough date is Wikidata's day too.
        fake = FakeIgdb([
            {"id": 5, "slug": "comet-garden", "name": "Comet Garden", "first_release_date": 1559433600,
             "release_dates": [{"date": 1559433600, "date_format": 2}]},
            {"id": 6, "slug": "arkanoid-ii", "name": "Arkanoid II", "platforms": [33],
             "first_release_date": 567907200, "release_dates": [{"date": 567907200, "date_format": 2}]}])
        self.svc.igdb_post = fake
        self.svc.store.set_setting("igdb", {"id": "id", "secret": "secret"})
        self.svc.igdb_get = Images({})
        self.assertEqual(self.run_write()["state"], "done")
        e = self.entries()
        self.assertIsNone(e["./Arkanoid II (Japan) (En).gb"].find("releasedate"))
        self.assertEqual(e["./Comet Garden (World).gb"].findtext("releasedate"), "20190602T000000")
        # As an older version left it: the match kept without release_dates, its year written as a day.
        st = self.svc.store
        ark = "lib/gb/Arkanoid II (Japan) (En).gb"
        st.run("UPDATE igdb SET data = ? WHERE key = ?",
               (json.dumps({"id": 6, "name": "Arkanoid II", "first_release_date": 567907200}), ark))
        st.set_setting("igdb_fields", None)
        gamelists.apply(self.gb, [gamelists.Fill(path="Arkanoid II (Japan) (En).gb", name="Arkanoid II",
                                                 fields={"releasedate": "19871231T000000"})])
        library.save(st, "lib", self.gb.parent)
        self.assertEqual(st.one("SELECT released FROM games WHERE key = ?", (ark,))["released"], "1987-12-31")
        self.assertEqual(self.run_write()["state"], "done")
        e = self.entries()
        self.assertIsNone(e["./Arkanoid II (Japan) (En).gb"].find("releasedate"))
        self.assertEqual(e["./Comet Garden (World).gb"].findtext("releasedate"), "20190602T000000")
        self.assertEqual(st.one("SELECT released FROM games WHERE key = ?", (ark,))["released"], "")
        self.assertIn("release_dates", json.loads(st.one("SELECT data FROM igdb WHERE key = ?", (ark,))["data"]))
        self.assertEqual(st.setting("igdb_fields"), igdb.FIELDS)
        before = (self.gb / "gamelist.xml").read_bytes()
        queries = len(fake.queries)
        self.assertEqual(self.run_write()["state"], "done")  # once only
        self.assertEqual(len(fake.queries), queries)
        self.assertEqual((self.gb / "gamelist.xml").read_bytes(), before)

    def test_a_year_igdb_knows_only_roughly_is_kept_in_liner_notes_only(self):
        # Arkanoid II: no date in its gamelist, no Wikidata game, and IGDB knows only its year.
        self.svc.igdb_post = FakeIgdb([
            {"id": 6, "slug": "arkanoid-ii", "name": "Arkanoid II", "platforms": [33],
             "first_release_date": 567907200, "release_dates": [{"date": 567907200, "date_format": 2}]}])
        self.svc.store.set_setting("igdb", {"id": "id", "secret": "secret"})
        self.svc.igdb_get = Images({})
        self.assertEqual(self.run_write()["state"], "done")
        st = self.svc.store
        ark = "lib/gb/Arkanoid II (Japan) (En).gb"
        game = lambda: st.one("SELECT released, year FROM games WHERE key = ?", (ark,))  # noqa: E731
        self.assertEqual(game(), {"released": "", "year": 1987})
        self.assertIsNone(self.entries()["./Arkanoid II (Japan) (En).gb"].find("releasedate"))  # never a day
        self.assertIn("Arkanoid II", [c["name"] for c in self.svc.year(1987)["games"]])
        self.assertIsNone(st.one("SELECT year FROM games WHERE key = 'lib/gb/Kept (USA).gb'")["year"])
        library.save(st, "lib", self.gb.parent)  # read again: the year stays
        self.assertEqual(game(), {"released": "", "year": 1987})
        # A Wikidata year wins over IGDB's, and the gamelist's own date over both.
        st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?,?,?,?)", (ark, "Q200", "title", time.time()))
        st.run("INSERT INTO catalog(system, qid, label, year) VALUES('gb', 'Q200', 'Arkanoid II', 1986)")
        self.svc.rerank()
        self.assertEqual(game()["year"], 1986)
        gamelists.apply(self.gb, [gamelists.Fill(path="Arkanoid II (Japan) (En).gb", name="Arkanoid II",
                                                 fields={"releasedate": "19880301T000000"})])
        library.save(st, "lib", self.gb.parent)
        self.assertEqual(game(), {"released": "1988-03-01", "year": 1988})

    def test_the_image_tag_moves_from_the_box_to_a_screen(self):
        fill = gamelists.Fill(path="Kept (USA).gb", name="Kept", shots=["images/Kept (USA)-screenshot.png"])
        (self.gb / "images" / "Kept (USA)-screenshot.png").write_bytes(PNG)
        self.assertEqual(gamelists.apply(self.gb, [fill]), 1)
        kept = self.entries()["./Kept (USA).gb"]
        self.assertEqual(kept.findtext("image"), "./images/Kept (USA)-screenshot.png")
        self.assertEqual(kept.findtext("thumbnail"), "./images/Kept (USA)-boxart.png")

    def test_a_folder_that_refuses_chmod_still_gets_its_gamelist(self):
        # rime's library is a ZFS dataset with aclmode=restricted: chmod fails with EPERM there.
        gl = self.gb / "gamelist.xml"
        os.chmod(gl, 0o600)
        real = os.chmod

        def refuse(path, mode, *a, **kw):
            if str(path).endswith(".part"):
                raise PermissionError(1, "Operation not permitted", str(path))
            return real(path, mode, *a, **kw)

        fill = gamelists.Fill(path="x.gb", name="x", fields={"desc": "y"})
        with unittest.mock.patch("os.chmod", refuse):
            self.assertEqual(gamelists.apply(self.gb, [fill]), 1)
        self.assertEqual(self.entries()["./x.gb"].findtext("desc"), "y")
        self.assertFalse((self.gb / "gamelist.xml.part").exists())

    def test_a_broken_gamelist_is_left_alone(self):
        (self.gb / "gamelist.xml").write_text("<gameList><game>")
        with self.assertRaises(gamelists.Unreadable):
            gamelists.apply(self.gb, [gamelists.Fill(path="x.gb", name="x", fields={"desc": "y"})])
        self.assertEqual((self.gb / "gamelist.xml").read_text(), "<gameList><game>")

    def test_pictures_for_a_gamelist_that_cannot_be_written_are_taken_back(self):
        (self.gb / "gamelist.xml").write_text("<gameList><game>")
        had = sorted(p.name for p in (self.gb / "images").iterdir())
        for _ in range(2):
            self.run_write()
            self.assertEqual(sorted(p.name for p in (self.gb / "images").iterdir()), had)

    def test_a_write_keeps_comments_links_and_full_paths(self):
        gl, real = self.gb / "gamelist.xml", self.gb.parent.parent / "real.xml"
        real.write_text(gl.read_text().replace("<gameList>", "<gameList>\n<!-- mine -->", 1)
                        .replace("./Kept", "/home/pi/RetroPie/roms/gb/Kept", 1))
        gl.unlink()
        gl.symlink_to(real)
        self.assertEqual(self.run_write()["state"], "done")
        self.assertTrue(gl.is_symlink())
        self.assertIn("<!-- mine -->", real.read_text())
        self.assertIn("is a 2019 puzzle game", real.read_text())
        self.assertEqual(sum("Kept" in p for p in self.entries()), 1)

    def test_text_no_xml_can_hold_leaves_the_gamelist_readable(self):
        gamelists.apply(self.gb, [gamelists.Fill(path="Comet Garden (World).gb", name="x", fields={"desc": "one\x0b two\nthree"})])
        self.assertEqual(self.entries()["./Comet Garden (World).gb"].findtext("desc"), "one two\nthree")

    def test_switched_off_or_read_only_writes_nothing(self):
        self.svc.update_settings({"write_library": False})
        self.svc._last = {"scan": time.time(), "retry": time.time(), "art": time.time(), "write": 0.0}
        self.svc._tick()
        self.assertFalse(any(j["name"] == "write" for j in self.svc.jobs.list()))

    def test_keys_are_checked_before_they_are_kept(self):
        self.svc.igdb_post = FakeIgdb(refuse=True)
        with self.assertRaises(ValueError):
            self.svc.update_settings({"igdb_id": "id", "igdb_secret": "bad"})
        self.assertFalse(self.svc.igdb_info()["on"])
        with self.assertRaises(ValueError):
            self.svc.update_settings({"igdb_id": "id"})
        self.svc.igdb_post = FakeIgdb()
        self.svc.store.set_setting("write_library", False)  # keep this test from starting a write
        self.svc.update_settings({"igdb_id": "abcdef", "igdb_secret": "s"})
        info = self.svc.igdb_info()
        self.assertTrue(info["on"])
        self.assertEqual(info["client_id"], "abcd…")
        self.svc.update_settings({"igdb_id": "", "igdb_secret": ""})
        self.assertFalse(self.svc.igdb_info()["on"])


def frame(shade: int) -> bytes:
    """A one-pixel grey PNG standing in for one of Picture Disc's takes."""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, shade]))) + chunk(b"IEND", b""))


class FramesTest(unittest.TestCase):
    """Picture Disc's frames written into a temporary library, and taken back out."""

    TITLE, SNAP, SNAP2 = "1" * 16, "2" * 16, "3" * 16
    COMET = "lib/gb/Comet Garden (World).gb"
    SHOT = "images/Comet Garden (World)-screenshot"

    def setUp(self):
        WriteTest.setUp(self)
        body = b"comet garden" * 8
        (self.gb / "Comet Garden (World).gb").write_bytes(body)
        library.save(self.svc.store, "lib", self.gb.parent)
        self.sha = hashlib.sha1(body).hexdigest()
        g = self.svc.store.one("SELECT size, mtime FROM games WHERE key = ?", (self.COMET,))
        self.svc.store.run("INSERT INTO cartridge(key, size, mtime, crc32, sha1) VALUES(?,?,?,?,?)",
                           (self.COMET, g["size"], g["mtime"], "", self.sha))
        self.folder = self.cfg.data / "frames"
        self.pngs = {self.TITLE: frame(10), self.SNAP: frame(20), self.SNAP2: frame(30)}
        self.lay_out([("title", 1, self.TITLE), ("snap", 1, self.SNAP), ("snap", 2, self.SNAP2)])

    tearDown = WriteTest.tearDown
    entries, run_write = WriteTest.entries, WriteTest.run_write

    def lay_out(self, takes):
        time.sleep(0.01)  # a new index reads as new
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "index.tsv").write_text(frames.HEADER + "\n" + "".join(
            "\t".join(["gb", self.sha, "no-intro", kind, str(rank), take, "160", "144", "90", "600",
                       "63fc7951dd0c", "owner", "2026-12-15"]) + "\n" for kind, rank, take in takes))
        for _kind, _rank, take in takes:
            (self.folder / "gb" / self.sha).mkdir(parents=True, exist_ok=True)
            (self.folder / "gb" / self.sha / f"{take}.png").write_bytes(self.pngs[take])

    def comet(self):
        return self.entries()["./Comet Garden (World).gb"]

    def written(self):
        r = self.svc.store.one("SELECT pictures FROM written WHERE key = ?", (self.COMET,))
        return json.loads(r["pictures"]) if r else {}

    def mark(self, *marks):
        return self.svc.correct({"system": "gb", "kind": "picture", "subject": "sha1:" + self.sha,
                                 "value": " ".join(marks)})

    def test_frames_wait_for_the_setting(self):
        self.assertFalse(self.svc.settings()["write_frames"])
        self.assertTrue(self.svc.settings()["frames_here"])
        self.assertEqual(self.run_write()["state"], "done")
        self.assertIsNone(self.comet().find("image"))
        self.assertFalse(list((self.gb / "images").glob("Comet*")))
        # What libretro gave Arkanoid II is recorded, by the bytes written.
        ark = json.loads(self.svc.store.one("SELECT pictures FROM written WHERE key = ?",
                                            ("lib/gb/Arkanoid II (Japan) (En).gb",))["pictures"])
        self.assertEqual(ark, {"images/Arkanoid II (Japan) (En)-screenshot.png":
                               {"from": "libretro", "kind": "title", "hash": hashlib.sha1(PNG).hexdigest()}})
        with self.assertRaises(ValueError):
            self.svc.update_settings({"write_frames": "yes"})
        self.svc.update_settings({"write_frames": True})
        self.assertEqual(self.run_write()["result"]["written"], 1)
        comet = self.comet()
        # The gameplay take first, as libretro's snap would be; the title screen last.
        self.assertEqual(comet.findtext("image"), f"./{self.SHOT}.png")
        self.assertEqual(comet.findtext("screenshot"), f"./{self.SHOT}.png")
        self.assertEqual((self.gb / f"{self.SHOT}.png").read_bytes(), self.pngs[self.SNAP])
        self.assertEqual((self.gb / f"{self.SHOT}2.png").read_bytes(), self.pngs[self.TITLE])
        self.assertEqual({n: (p["from"], p["take"], p["kind"]) for n, p in self.written().items()},
                         {f"{self.SHOT}.png": ("frame", self.SNAP, "snap"),
                          f"{self.SHOT}2.png": ("frame", self.TITLE, "title")})
        # The page shows the library's copies, not the takes again; the dialog still offers them all.
        page = self.svc.game(self.COMET)
        self.assertEqual([f["take"] for f in page["frames"]], [self.SNAP2])
        self.assertEqual(len(page["frame_fix"]["takes"]), 3)
        before = (self.gb / "gamelist.xml").read_bytes()
        self.assertEqual(self.run_write()["result"]["written"], 0)
        self.assertEqual((self.gb / "gamelist.xml").read_bytes(), before)

    def test_a_wrong_frame_comes_back_out_and_the_next_take_stands_in(self):
        self.svc.update_settings({"write_frames": True})
        self.run_write()
        self.mark(f"snap:{self.SNAP}:story")
        self.assertEqual(self.run_write()["result"]["written"], 1)
        self.assertFalse((self.gb / f"{self.SHOT}.png").exists())
        comet = self.comet()
        self.assertEqual(comet.findtext("image"), f"./{self.SHOT}3.png")
        self.assertEqual((self.gb / f"{self.SHOT}3.png").read_bytes(), self.pngs[self.SNAP2])
        self.assertEqual(sorted(p["take"] for p in self.written().values()), [self.TITLE, self.SNAP2])
        shots = json.loads(self.svc.store.one("SELECT screenshots FROM games WHERE key = ?", (self.COMET,))["screenshots"])
        self.assertNotIn(f"gb/{self.SHOT}.png", shots)
        # None of its gameplay fits: the title screen it keeps takes the tags.
        self.mark("snap:*:wrong")
        self.run_write()
        self.assertFalse((self.gb / f"{self.SHOT}3.png").exists())
        self.assertEqual(self.comet().findtext("image"), f"./{self.SHOT}2.png")
        self.assertEqual([p["take"] for p in self.written().values()], [self.TITLE])
        before = (self.gb / "gamelist.xml").read_bytes()
        self.assertEqual(self.run_write()["result"]["written"], 0)
        self.assertEqual((self.gb / "gamelist.xml").read_bytes(), before)

    def test_a_frame_changed_since_is_the_owner_s(self):
        self.svc.update_settings({"write_frames": True})
        self.run_write()
        (self.gb / f"{self.SHOT}.png").write_bytes(PNG)  # the owner's own picture now, under that name
        self.mark("snap:*:wrong", "title:*:boot")
        self.run_write()
        self.assertEqual((self.gb / f"{self.SHOT}.png").read_bytes(), PNG)
        self.assertEqual(self.comet().findtext("image"), f"./{self.SHOT}.png")
        self.assertFalse((self.gb / f"{self.SHOT}2.png").exists())  # the title screen was still Liner Notes'
        self.assertEqual(self.written(), {})
        before = (self.gb / "gamelist.xml").read_bytes()
        self.run_write()
        self.assertEqual((self.gb / "gamelist.xml").read_bytes(), before)
        self.assertEqual((self.gb / f"{self.SHOT}.png").read_bytes(), PNG)

    def test_a_taken_down_frame_comes_out_but_a_missing_index_takes_nothing(self):
        self.svc.update_settings({"write_frames": True})
        self.run_write()
        (self.folder / "index.tsv").unlink()  # no frames here at all: not a takedown
        self.run_write()
        self.assertTrue((self.gb / f"{self.SHOT}.png").exists())
        self.lay_out([("title", 1, self.TITLE), ("snap", 2, self.SNAP2)])  # the pressing withdrew a take
        self.run_write()
        self.assertFalse((self.gb / f"{self.SHOT}.png").exists())
        self.assertEqual((self.gb / f"{self.SHOT}3.png").read_bytes(), self.pngs[self.SNAP2])
        self.assertTrue((self.gb / f"{self.SHOT}2.png").exists())

    def test_a_correction_has_the_schedule_look_soon(self):
        self.svc._last = {"write": time.time()}
        self.mark(f"snap:{self.SNAP}:story")
        self.assertEqual(self.svc._last["write"], 0.0)


if __name__ == "__main__":
    unittest.main()
