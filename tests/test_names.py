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
from linernotes.store import Store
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

    def test_goodtools_hacks_and_pirate_carts_are_not_games(self):
        for skip in ("Super Link Bros. [h][Super Mario Bros.]", "Aladdin 4 (Asia)[p]", "Tin Knight (USA)[h2]",
                     "Tin Knight (USA)[h Vimm][iNES title]", "Tin Knight (Japan)[hM04]", "Tin Knight (J)[p1][!]",
                     "Tin Knight (Asia)[p][tr ko]", "Tin Knight [Hack by Moth Works]"):
            self.assertIsNone(names.parse_name(skip), skip)
        for name, want in (("Uchuusen - Cosmo Carrier (Japan)[h][tr en Gil Galad]", "Uchuusen - Cosmo Carrier"),
                           ("Vs. Tin Knight (VS DualSystem)[P1 mode]", "Vs. Tin Knight"),
                           ("Tin Knight (Europe)[tr pt Guto][pt-br]", "Tin Knight"),
                           ("Tin Knight (USA)[b2][o][a][!]", "Tin Knight")):
            self.assertEqual(names.parse_name(name), want, name)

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


class LinkTest(unittest.TestCase):
    """Joining libretro-database's names to the Wikidata catalogue (names.link)."""

    def setUp(self):
        self.st = Store(":memory:")
        self.addCleanup(self.st._memory.close)

    def game(self, qid, label, aliases=(), others=(), places="", year=None, system="nes"):
        self.st.run("INSERT INTO catalog(system, qid, label, aliases, others, places, year) VALUES(?,?,?,?,?,?,?)",
                    (system, qid, label, json.dumps([label, *aliases]), json.dumps(list(others)), places, year))

    def dump(self, title, langs="", year=None, system="nes"):
        self.st.run("INSERT INTO known_names(system, key, title, search, year, source, langs) "
                    "VALUES(?,?,?,?,?,'libretro',?)",
                    (system, names.name_key(title), title, names.words(title), year, langs))

    def joined(self, system="nes"):
        names.link(self.st, system)
        return {r["title"]: r["qid"] for r in self.st.all(
            "SELECT title, qid FROM known_names WHERE system = ? AND source = 'libretro'", (system,))}

    def test_a_game_by_its_label_before_one_by_an_alias(self):
        # The Lost Levels came first, and Wikidata gives it the American game's name as an alias.
        self.game("Q1", "Super Mario Bros.: The Lost Levels", ["Super Mario Bros. 2", "Super Mario Bros. 2 (Japan)"],
                  places="Q17", year=1986)
        self.game("Q2", "Super Mario Bros. 2", ["Super Mario USA"], places="Q49 Q46 Q17", year=1988)
        self.dump("Super Mario Bros. 2", "en", 1988)
        self.dump("Super Mario Bros. 2 Rev PRG0", "en", 1988)
        self.dump("Super Mario USA", "en,ja", 1992)
        self.assertEqual(self.joined(), {"Super Mario Bros. 2": "Q2", "Super Mario Bros. 2 Rev PRG0": "Q2",
                                         "Super Mario USA": "Q2"})  # every name of its own
        # The Lost Levels, with no dump of its own here, came out where Wikidata says: Japan.
        own = self.st.one("SELECT title, langs FROM known_names WHERE qid = 'Q1'")
        self.assertEqual(own, {"title": "Super Mario Bros.: The Lost Levels", "langs": "ja"})
        self.assertEqual(names.language_of(self.st, [("nes", "Q1")])[("nes", "Q1")], {"langs": ["ja"], "fan": []})

    def test_where_and_when_it_came_out_settle_a_tie(self):
        self.game("Q1", "Moon Patrol", places="Q17", year=1982)
        self.game("Q2", "Moon Patrol", places="Q49", year=1983)
        self.game("Q3", "Tetris", year=1985)
        self.game("Q4", "Tetris", year=1989)
        self.dump("Moon Patrol", "en", 1982)
        self.dump("Tetris", "en", 1989)
        self.assertEqual(self.joined(), {"Moon Patrol": "Q2", "Tetris": "Q4"})

    def test_a_name_written_another_way(self):
        self.game("Q1", "Shining Force Gaiden", ["Shining Force Gaiden: Ensei \u2013 Jashin no Kuni he"], system="gamegear")
        self.game("Q2", "Jikky\u014d Powerful Pro Yaky\u016b 13", system="gamegear")
        self.dump("Shining Force Gaiden - Ensei, Jashin no Kuni e", "ja", system="gamegear")
        self.dump("Jikkyou Powerful Pro Yakyuu 13", "ja", system="gamegear")
        self.assertEqual(self.joined("gamegear"), {"Shining Force Gaiden - Ensei, Jashin no Kuni e": "Q1",
                                                   "Jikkyou Powerful Pro Yakyuu 13": "Q2"})

    def test_pocket_monsters_and_revisions(self):
        self.game("Q1", "Pok\u00e9mon Green", ["Pokemon Green"], year=1996, system="gb")
        self.game("Q2", "Pok\u00e9mon Silver", system="gb")
        for title, langs in (("Pocket Monsters - Midori", "ja"), ("Pocket Monsters - Midori Rev 0", "ja"),
                             ("Pocket Monsters - Midori Rev 1", ""), ("Pokemon - Silver Version", "en"),
                             ("Pocket Monsters Gin", "ja"), ("Pocket Monsters - Aka", "ja")):
            self.dump(title, langs, system="gb")
        self.assertEqual(self.joined("gb"), {"Pocket Monsters - Midori": "Q1", "Pocket Monsters - Midori Rev 0": "Q1",
                                             "Pocket Monsters - Midori Rev 1": "Q1", "Pokemon - Silver Version": "Q2",
                                             "Pocket Monsters Gin": "Q2", "Pocket Monsters - Aka": None})

    def test_names_in_other_languages_come_after_its_own(self):
        self.game("Q1", "Mega Man 4", others=["Rockman 4"])
        self.game("Q2", "Rockman 4")  # another item, named so
        self.game("Q3", "Romance of the Three Kingdoms II", others=["Sangokushi II"])
        self.dump("Rockman 4", "ja")
        self.dump("Sangokushi II", "ja")
        self.assertEqual(self.joined(), {"Rockman 4": "Q2", "Sangokushi II": "Q3"})

    def test_a_name_by_its_main_title(self):
        self.game("Q1", "Dragon Quest V", ["Dragon Quest V: Hand of the Heavenly Bride"], places="Q17", year=2004,
                  system="ps2")
        self.game("Q2", "Shining Force Gaiden II: Jashin no Mezame", year=1993, system="ps2")
        self.game("Q3", "Shin Megami Tensei", year=1992, system="ps2")
        self.game("Q4", "Super Mario World 2: Yoshi's Island", ["Super Mario: Yoshi Island"], year=1995, system="ps2")
        self.game("Q5", "Sorcerian", year=1987, system="ps2")
        self.game("Q6", "Tom & Jerry", year=1989, system="ps2")
        self.game("Q7", "Desert Strike", places="Q49", system="ps2")
        for title, langs, year in (
                ("Dragon Quest V - Tenkuu no Hanayome", "ja", None),  # the game is named just that
                ("Shining Force Gaiden II - Jashin no Kakusei", "ja", 1993),  # both begin so, the same year
                ("Shin Megami Tensei - Persona 3", "en", None),  # a number the game's names don't have
                ("Super Mario - The Last GBA Quest", "en", None),  # begins as one, no year to tell
                ("Sorcerian - Shichisei Mahou no Shito", "ja", 2000),  # years apart
                ("Tom & Jerry - Hunting High and Low", "en", None),  # two names left begin so
                ("Tom & Jerry - Yankee Doodle", "en", None),
                ("Desert Strike - Wangan Sakusen", "ja", 1993)):  # sold where the game didn't come out
            self.dump(title, langs, year, system="ps2")
        got = self.joined("ps2")
        self.assertEqual({t: q for t, q in got.items() if q}, {"Dragon Quest V - Tenkuu no Hanayome": "Q1",
                                                               "Shining Force Gaiden II - Jashin no Kakusei": "Q2"})

    def test_a_main_title_with_another_subtitle_is_another_game(self):
        # Its main title only in a name in another language, as Wikidata often keeps English variants.
        self.game("Q1", "Pip's Letter Voyage", others=["Harbor Street: Pip's Letter Voyage"], year=1999, system="n64")
        self.game("Q2", "Lamp Quest", ["Lamp Quest: Fen's Long Night", "Fen's Ember Trail"], year=1990, system="n64")
        self.game("Q3", "Comet Rally: Night Shift", year=1995, system="n64")
        self.game("Q4", "Orbit Relay: A.T.R.", year=1992, system="n64")
        self.game("Q5", "Moth Garden: Le Jardin de Nuit", year=1996, system="n64")
        self.game("Q6", "Tin Knight: Chapter I - The Copper Gate", year=1991, system="n64")
        for title, langs, year in (
                ("Harbor Street - Pip's Number Trek", "en", 1999),  # another subtitle: another game
                ("Lamp Quest - Fen's Ember Trail", "en", 1990),  # its subtitle is one of the game's names
                ("Comet Rally - Night Shiift", "en", 1995),  # a letter off
                ("Orbit Relay - Automatic Train Robbery", "en", 1992),  # its initials
                ("Moth Garden - Night Garden", "en,fr", 1996),  # the game's subtitle is in French
                ("Tin Knight - The Copper Gate", "en", 1991)):  # numbers aside
            self.dump(title, langs, year, system="n64")
        self.assertEqual(self.joined("n64"), {"Harbor Street - Pip's Number Trek": None,
                                              "Lamp Quest - Fen's Ember Trail": "Q2",
                                              "Comet Rally - Night Shiift": "Q3",
                                              "Orbit Relay - Automatic Train Robbery": "Q4",
                                              "Moth Garden - Night Garden": "Q5",
                                              "Tin Knight - The Copper Gate": "Q6"})
        # In Japanese, a subtitle says nothing: an English game's is a translation.
        self.game("Q7", "Harbor Street: Pip's Letter Voyage", year=1999, system="gb")
        self.dump("Harbor Street - Pip no Kazu no Tabi", "ja", 1999, system="gb")
        self.assertEqual(self.joined("gb"), {"Harbor Street - Pip no Kazu no Tabi": "Q7"})

    def test_a_game_sold_before_an_unreleased_one(self):
        # SNES SimCity: its prototype's item is nearer the dumps' year than the game sold.
        self.game("Q7798922", "SimCity", places="Q17 Q49", year=1989, system="snes")
        self.game("Q106936768", "Sim City", year=1991, system="snes")
        self.game("Q3", "Moth Odyssey", year=1994, system="snes")  # its only item: a prototype's dump
        self.game("Q4", "Lantern Moth Saga", year=1993, system="snes")
        self.game("Q5", "Lantern Moth Saga: Night", year=1993, system="snes")
        self.st.run("UPDATE catalog SET kind = 'unreleased' WHERE qid IN ('Q106936768', 'Q3', 'Q5')")
        self.dump("SimCity", "en,ja", 1991, system="snes")
        self.dump("Moth Odyssey", "en", 1994, system="snes")
        self.dump("Lantern Moth Saga - Yoru no Shou", "ja", 1993, system="snes")  # by its main title
        self.assertEqual(self.joined("snes"), {"SimCity": "Q7798922", "Moth Odyssey": "Q3",
                                               "Lantern Moth Saga - Yoru no Shou": "Q4"})

    def test_romanized_one_way(self):
        self.assertEqual(names.romanized(["koubouki", "kooboki", "yakyuu", "kuni", "he", "ai", "wo"]),
                         ["koboki", "koboki", "yakyu", "kuni", "e", "ai", "o"])
        self.assertEqual(names.romanized(["he", "man"]), ["he", "man"])  # a first word stays

    def test_place_langs(self):
        self.assertEqual(names.place_langs("Q17"), {"ja"})
        self.assertEqual(names.place_langs("Q17 Q49 Q46"), {"ja", "en"})
        self.assertIn("de", names.place_langs("Q46", wide=True))
        self.assertIsNone(names.place_langs(""))
        self.assertIsNone(names.place_langs("Q17 Q13780930"))  # worldwide says no one language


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

    def test_a_broad_search_reads_the_settings_once(self):
        # Reading them for each game found made "pac" and "super" take 3 s on a large library.
        self.data = rdb(GB_DUMPS + [{"name": f"Moth Tale {i} (Japan)"} for i in range(150)])
        self.svc.refresh_names(["gb"])
        st, reads = self.svc.store, []
        setting = st.setting
        st.setting = lambda *a, **k: reads.append(a[0]) or setting(*a, **k)
        got = self.svc.known("moth")
        self.assertGreater(got["total"], 150)
        self.assertEqual(got["games"][-1]["language"], "Japanese only")
        self.assertLessEqual(reads.count("languages"), 3)

    def test_a_game_with_several_names_shows_once(self):
        self.data = rdb(GB_DUMPS + [{"name": "Lantern Moth Rev 1 (Japan)"}])
        self.svc.refresh_names(["gb"])
        self.assertEqual(self.svc.store.one("SELECT qid FROM known_names WHERE title = 'Lantern Moth Rev 1'")["qid"],
                         "Q301")
        self.assertEqual(self.found("lantern moth"), [("Lantern Moth", "Q301")])
        self.assertEqual(names.language_of(self.svc.store, [("gb", "Q301")])[("gb", "Q301")]["langs"], ["en", "ja"])

    def test_a_new_reading_reads_them_again_once(self):
        self.svc.refresh_names(["gb"])
        self.assertFalse(names.due(self.svc.store, "gb"))
        self.svc.store.set_setting("names_reading", 1)
        names.settle(self.svc.store)
        self.assertTrue(names.due(self.svc.store, "gb"))
        self.svc.refresh_names(["gb"])
        names.settle(self.svc.store)
        self.assertFalse(names.due(self.svc.store, "gb"))

    def test_a_new_joining_joins_them_again_once(self):
        self.svc.refresh_names(["gb"])
        st = self.svc.store
        st.run("UPDATE catalog_state SET fetched_at = ? WHERE system = 'gb'", (time.time(),))
        self.svc.refresh_names(["gb"])
        self.assertFalse(names.due(st, "gb"))
        st.set_setting("names_linking", 1)
        names.settle(st)
        self.assertTrue(names.due(st, "gb"))
        self.svc.refresh_names(["gb"])
        names.settle(st)
        self.assertFalse(names.due(st, "gb"))
        self.assertEqual(len(self.urls), 1)  # joined again, not read again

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
