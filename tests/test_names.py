import json
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import history, library, names
from linernotes.app import Service
from linernotes.config import Config, Library
from test_app import FakeWiki
from test_library import make_library


def pack(v) -> bytes:
    """Just enough MessagePack for a libretro-database file."""
    if v is None:
        return b"\xc0"
    if isinstance(v, int):
        if 0 <= v <= 0x7f:
            return bytes([v])
        return b"\xcd" + v.to_bytes(2, "big") if v <= 0xffff else b"\xce" + v.to_bytes(4, "big")
    if isinstance(v, bytes):
        return b"\xc4" + bytes([len(v)]) + v
    if isinstance(v, str):
        b = v.encode()
        return (bytes([0xa0 | len(b)]) if len(b) < 32 else b"\xd9" + bytes([len(b)])) + b
    return bytes([0x80 | len(v)]) + b"".join(pack(k) + pack(x) for k, x in v.items())


def rdb(recs: list[dict]) -> bytes:
    body = b"".join(pack(r) for r in recs)
    return b"RARCHDB\0" + (16 + len(body)).to_bytes(8, "big") + body + b"\xc0" + pack({"count": len(recs)})


GB_DUMPS = [
    {"name": "Lantern Moth (USA)", "releaseyear": 1992, "developer": "Moth Works", "crc": b"\1\2\3\4"},
    {"name": "Lantern Moth (Europe) (Rev 1)", "releaseyear": 1991, "developer": "Moth Works",
     "publisher": "Glowsoft", "genre": "Platform"},
    {"name": "Lantern Moth (USA) (Proto)", "releaseyear": 1990, "developer": "Someone Else"},
    {"name": "Hollow Family, The (Japan)", "releaseyear": 1993},
    {"name": "Tin Knight Demo", "releaseyear": 1994},
    {"name": "Comet Garden (World)", "releaseyear": 2019},  # the library has it, matched
    {"name": "Hidden Thing (World)"},  # the library hides it: it counts as one you don't have
    {"name": "Orbit, The (USA)"},  # the library has it
    {"crc": b"\x09\x09\x09\x09"},  # a dump with no name
]


class ReadTest(unittest.TestCase):
    def test_reads_each_dump(self):
        got = list(names.records(rdb(GB_DUMPS[:2])))
        self.assertEqual(got, GB_DUMPS[:2])

    def test_refuses_other_files_and_cut_ones(self):
        with self.assertRaises(ValueError):
            list(names.records(b"\x89PNG\r\n\x1a\n" + b"\0" * 16))
        with self.assertRaises(ValueError):
            list(names.records(rdb(GB_DUMPS)[:40]))

    def test_names_lose_their_tags(self):
        self.assertEqual(names.parse_name("Tin Knight II (USA, Europe) (Rev 1)"), "Tin Knight II")
        self.assertEqual(names.parse_name("Tin Knight (1990)(Acme)(48K)[a]"), "Tin Knight")
        self.assertEqual(names.parse_name("Hollow Family, The - Night Shift (USA)"),
                         "The Hollow Family - Night Shift")
        self.assertEqual(names.parse_name("Orbit Relay"), "Orbit Relay")
        for skip in ("Tin Knight (USA) (Proto)", "Tin Knight (USA) (Beta 2)", "Tin Knight (Demo)",
                     "Tin Knight Demo", "Hollow Family, The Beta", "Tin Knight (USA) (Hack)", "(USA)"):
            self.assertIsNone(names.parse_name(skip), skip)

    def test_dumps_become_one_game(self):
        rows = {r["title"]: r for r in names.collapse(GB_DUMPS)}
        self.assertEqual(sorted(rows), ["Comet Garden", "Hidden Thing", "Lantern Moth", "The Hollow Family",
                                        "The Orbit"])
        moth = rows["Lantern Moth"]
        self.assertEqual((moth["year"], moth["developer"], moth["publisher"], moth["genre"]),
                         (1991, "Moth Works", "Glowsoft", "Platform"))  # the prototype's 1990 doesn't count
        self.assertEqual((moth["langs"], rows["The Hollow Family"]["langs"], rows["The Orbit"]["fan_langs"]),
                         ("en", "ja", ""))

    def test_languages_from_the_tags(self):
        for name, want in (("Golden Axe III (Japan) (En)", ({"en"}, set())),
                           ("Golden Axe III (Europe) (Virtual Console)", ({"en"}, set())),
                           ("Pocket Monsters - Midori (Japan) (SGB Enhanced)", ({"ja"}, set())),
                           ("Pocket Monsters - Midori Rev 0 (Japan)[tr en LandaR]", (set(), {"en"})),
                           ("Dragon Quest V (Japan) [T-En by DeJap v2.01]", (set(), {"en"})),
                           ("Bomberman GB 3 (J) [S][T+Eng1.00_Mako]", (set(), {"en"})),
                           ("Pokemon - Red Version (USA, Europe)[h Rocket]", (set(), set())),
                           ("Sonic (Europe) (En,Fr,De)", ({"en", "fr", "de"}, set())),
                           ("Tin Knight (1990)(Acme)(de)", ({"de"}, set())),
                           ("Zelda (UE) [!]", ({"en"}, set())),
                           ("Clock Tower (Japan) (En,Ja)[b2]", ({"ja"}, set())),  # the patch's languages
                           ("Orbit Relay", (set(), set()))):
            self.assertEqual(names.languages(name), want, name)

    def test_words_alike_with_a_typo(self):
        self.assertGreater(names.alike(["latern", "moth"], ["lantern", "moth"]), names.FUZZY)
        self.assertLess(names.alike(["tin", "knight", "2"], ["tin", "knight", "3"]), names.FUZZY)


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        st = self.svc.store
        library.save(st, "lib", root / "lib")
        history.sync(st, FakeWiki(), ["gb"])  # the catalogue: Q100 Comet Garden and Q200 The Orbit, both owned
        for qid, label, aliases in (("Q301", "Lantern Moth", ["Moth of Lanterns"]),
                                    ("Q302", "Orbit Relay", []), ("Q303", "Moth Hack", [])):
            st.run("INSERT INTO catalog(system, qid, label, aliases, year, links, kind) VALUES('gb',?,?,?,1995,4,?)",
                   (qid, label, json.dumps([label, *aliases]), "hack" if qid == "Q303" else ""))
        self.urls = []
        self.data = rdb(GB_DUMPS)
        self.svc.names_fetch = lambda url: self.urls.append(url) or self.data

    def tearDown(self):
        self.tmp.cleanup()

    def found(self, q):
        return [(g["name"], g["qid"]) for g in self.svc.known(q)["games"]]

    def test_finds_games_you_dont_have(self):
        self.assertEqual(self.svc.refresh_names(["gb"]), {"gb": 5})
        self.assertEqual(self.urls, [names.RDB.format(name="Nintendo%20-%20Game%20Boy")])
        moth = self.svc.known("lantern moth")["games"]
        self.assertEqual([(g["name"], g["qid"], g["year"], g["developer"]) for g in moth],
                         [("Lantern Moth", "Q301", 1995, "Moth Works")])  # Wikidata's name and year lead
        self.assertEqual(self.found("hollow family"), [("The Hollow Family", None)])
        self.assertEqual(self.found("moth of lanterns"), [("Lantern Moth", "Q301")])  # by its alias
        self.assertEqual(self.found("orbit relay"), [("Orbit Relay", "Q302")])  # Wikidata's alone
        self.assertEqual(self.found("moth hack"), [])  # a hack is not a game to look for
        self.assertEqual(self.found("comet garden"), [])  # in the library, matched
        self.assertEqual(self.found("hidden thing"), [("Hidden Thing", None)])  # hidden in the library
        self.assertEqual(self.found("orbit"), [("Orbit Relay", "Q302")])  # The Orbit is in the library
        self.svc.store.run("UPDATE matches SET qid = NULL WHERE qid = 'Q200'")
        self.assertEqual(self.found("orbit"), [("Orbit Relay", "Q302")])  # unmatched, but there by its name
        self.assertEqual(self.found("tin knight"), [])  # only a demo

    def test_games_in_a_language_you_dont_read(self):
        self.data = rdb(GB_DUMPS + [{"name": "Midori Monsters (Japan)"}, {"name": "Midori Monsters (Japan) [tr en Fan]"},
                                    {"name": "Golden Blade (Japan) (En)"}, {"name": "Monsters Deluxe (USA)"}])
        st = self.svc.store
        for qid, label in (("Q305", "Midori Monsters"), ("Q306", "Golden Blade")):
            st.run("INSERT INTO catalog(system, qid, label, aliases, year, links, kind) VALUES('gb',?,?,'[]',1996,99,'')",
                   (qid, label))
        self.svc.refresh_names(["gb"])

        def missing():
            return [g["qid"] for g in self.svc.missing("gb", sort="name")["games"]]
        self.assertIn("Q305", missing())  # fan translations count unless Settings say not
        self.svc.update_settings({"fan_translations": False})
        self.assertNotIn("Q305", missing())  # Japanese only
        self.assertIn("Q306", missing())  # a Japanese cartridge in English
        self.assertEqual(self.svc.missing_counts()["gb"], len(missing()))
        kept, _ = history.shown(st, [{"qid": "Q305", "systems": ["gb"]}, {"qid": "Q306", "systems": ["gb"]}])
        self.assertEqual([r["qid"] for r in kept], ["Q306"])  # Discover too
        # Search still finds it, after the games you can read, and says why.
        found = self.svc.known("monsters")["games"]
        self.assertEqual([(g["name"], g["language"]) for g in found],
                         [("Monsters Deluxe", ""), ("Midori Monsters", "Japanese only: English fan translation")])
        self.svc.update_settings({"fan_translations": True})
        self.assertIn("Q305", missing())
        self.assertEqual([g["name"] for g in self.svc.known("monsters")["games"]],
                         ["Midori Monsters", "Monsters Deluxe"])  # by fame again, still with its note
        self.svc.update_settings({"fan_translations": False, "other_languages": True})
        self.assertIn("Q305", missing())
        card = next(g for g in self.svc.missing("gb")["games"] if g["qid"] == "Q305")
        self.assertEqual(card["language"], "Japanese only: English fan translation")
        self.svc.update_settings({"other_languages": False, "languages": ["ja"]})
        self.assertIn("Q305", missing())
        with self.assertRaises(ValueError):
            self.svc.update_settings({"languages": ["xx"]})

    def test_a_new_reading_reads_them_again_once(self):
        self.svc.refresh_names(["gb"])
        self.assertFalse(names.due(self.svc.store, "gb"))
        self.svc.store.set_setting("names_reading", 1)
        names.settle(self.svc.store)
        self.assertTrue(names.due(self.svc.store, "gb"))
        self.svc.refresh_names(["gb"])
        names.settle(self.svc.store)
        self.assertFalse(names.due(self.svc.store, "gb"))

    def test_a_typo_still_finds_it(self):
        self.svc.refresh_names(["gb"])
        self.assertEqual(self.found("latern moth"), [("Lantern Moth", "Q301")])
        self.assertEqual(self.found("hollow famly"), [("The Hollow Family", None)])
        self.svc.store.trigram = False  # an SQLite without the trigram tokenizer: whole words only
        self.assertEqual(self.found("latern moth"), [])
        self.assertEqual(self.found("hollow"), [("The Hollow Family", None)])

    def test_the_name_itself_comes_first_then_the_best_known(self):
        self.data = rdb([{"name": "Moth"}, {"name": "Moth Lantern Deluxe"}, {"name": "Mothball"},
                         {"name": "Moth Hunter"}])
        self.svc.refresh_names(["gb"])
        self.svc.store.run("UPDATE catalog SET label = 'Moth Hunter', aliases = '[\"Moth Hunter\"]', links = 9 "
                           "WHERE qid = 'Q302'")
        names.link(self.svc.store, "gb")
        self.assertEqual([g["name"] for g in self.svc.known("moth")["games"]],
                         ["Moth", "Moth Hunter", "Lantern Moth", "Mothball", "Moth Lantern Deluxe"])

    def test_read_once_a_month_and_on_refresh(self):
        self.svc.refresh_names(["gb"])
        self.svc.refresh_names(["gb"])
        self.assertEqual(len(self.urls), 1)
        self.assertFalse(names.due(self.svc.store, "gb"))
        self.svc.store.run("UPDATE known_state SET fetched_at = fetched_at - ?", (31 * 86400,))
        self.assertTrue(names.due(self.svc.store, "gb"))
        self.svc.refresh_names(["gb"])
        self.assertEqual(len(self.urls), 2)
        self.svc.refresh_names(["gb"], since=9e9)  # a refresh that began after the last read
        self.assertEqual(len(self.urls), 3)

    def test_joined_again_when_the_catalogue_is_read_again(self):
        self.svc.refresh_names(["gb"])
        st = self.svc.store
        st.run("UPDATE catalog SET aliases = ? WHERE qid = 'Q301'", (json.dumps(["Lantern Moth", "Glow Bug"]),))
        st.run("UPDATE catalog_state SET fetched_at = ? WHERE system = 'gb'", (9e9,))
        self.assertTrue(names.due(st, "gb"))
        self.svc.refresh_names(["gb"])
        self.assertEqual(len(self.urls), 1)  # joined again, not read again
        self.assertEqual(self.found("glow bug"), [("Lantern Moth", "Q301")])
        self.assertEqual(self.found("moth of lanterns"), [])

    def test_waits_for_the_catalogue(self):
        self.assertIsNone(names.refresh(self.svc.store, "nes", self.svc.names_fetch))
        self.assertFalse(names.due(self.svc.store, "nes"))
        self.assertEqual(self.urls, [])

    def test_a_refusal_waits_a_day(self):
        def refuse(url):
            self.urls.append(url)
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
        self.svc.names_fetch = refuse
        self.assertEqual(self.svc.refresh_names(["gb"]), {})
        self.assertFalse(names.due(self.svc.store, "gb"))
        self.assertEqual(self.svc.refresh_names(["gb"]), {"gb": None})
        self.assertEqual(len(self.urls), 1)
        self.assertIn("Game names for Game Boy failed", self.svc.store.events()[0]["message"])

    def test_a_second_file_not_there_is_skipped(self):
        from unittest import mock

        def second_missing(url):
            if "Second" in url:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return self.data
        with mock.patch.dict(names.EXTRA, {"gb": ("Nintendo - Game Boy", "Second")}):
            self.assertEqual(names.refresh(self.svc.store, "gb", second_missing), 5)

    def test_the_schedule_reads_them_when_due_and_holds_them_while_stopped(self):
        self.svc.store.set_setting("setup_done", True)  # a new install waits for its welcome (test_welcome)
        now = time.time()
        self.svc._last = {"scan": now, "retry": now, "art": now, "gems": now}
        self.svc.stop_background()
        self.svc._tick()
        self.assertEqual((self.svc.jobs.list(), self.urls), ([], []))
        self.svc.resume_background()
        self.svc._last["names"] = 0.0
        self.svc._tick()
        jobs = [j for j in self.svc.jobs.list() if j["name"] == "names"]
        self.assertEqual(len(jobs), 1)
        job = self.svc.jobs.get(jobs[0]["id"])
        deadline = time.time() + 5
        while job.state in ("queued", "running") and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual((job.state, job.result["gb"]), ("done", 5))  # psx, segacd: no catalogue yet
        self.assertFalse(names.due(self.svc.store, "gb"))
        self.assertIn("Game names: 5 names for 1 system from libretro-database",
                      [e["message"] for e in self.svc.store.events()])


if __name__ == "__main__":
    unittest.main()
