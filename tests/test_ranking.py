import json
import time
import unittest

from linernotes import ranking, systems
from linernotes.ranking import Game
from linernotes.store import Store

NES, SNES, DOS, ZX, PDP1 = (systems.get(s) for s in ("nes", "snes", "dos", "zxspectrum", "pdp1"))

DOOM_FACTS = {"P577": [
    {"date": "1993-12-10", "platform": "Q47604", "places": ["Q49"]},
    {"date": "1995-09-01", "platform": "Q183259", "places": ["Q49"]},
]}


def spread(n: int, top: int, prefix: str = "Q") -> list[Game]:
    """n games with sitelinks evenly from top down to 0."""
    return [Game(qid=f"{prefix}{i}", links=round(top * (n - 1 - i) / (n - 1))) for i in range(n)]


class RankTest(unittest.TestCase):
    def test_each_system_is_ranked_against_itself(self):
        # Every PS2-like game is written about more than any Spectrum-like one,
        # yet each system's best is Canon and its least written about a Footnote.
        big = ranking.rank_system(spread(100, 90, "QB"), NES)
        small = ranking.rank_system(spread(100, 20, "QS"), ZX)
        self.assertEqual(big["QB0"].rank, 5)
        self.assertEqual(small["QS0"].rank, 5)
        self.assertEqual(big["QB99"].rank, 1)
        self.assertEqual(small["QS99"].rank, 1)
        tiers = [r.rank for r in big.values()]
        self.assertLessEqual(tiers.count(5), 6)  # V stays rare
        self.assertGreater(tiers.count(2), tiers.count(4))
        self.assertIn("top 1%", big["QB0"].rank_reason)
        self.assertTrue(big["QB0"].rank_reason.startswith("Ranked V (Canon) for Nintendo Entertainment System"))

    def test_article_depth_and_awards_move_a_game_within_its_tier_band(self):
        games = spread(100, 50)
        a, b = Game(qid="QA", links=25, words=9000), Game(qid="QZ", links=25, words=100)
        b2 = Game(qid="QW", links=25, words=100, facts={"P166": [{"id": "Q1"}, {"id": "Q2"}, {"id": "Q3"}]})
        out = ranking.rank_system(games + [a, b, b2], NES)
        self.assertGreater(out["QA"].score, out["QZ"].score)
        self.assertGreater(out["QW"].score, out["QZ"].score)

    def test_a_small_catalogue_crowns_nobody(self):
        out = ranking.rank_system(spread(5, 40), PDP1)
        self.assertEqual(max(r.rank for r in out.values()), 4)

    def test_games_nobody_writes_about_are_footnotes(self):
        out = ranking.rank_system([Game(qid=f"Q{i}") for i in range(40)], ZX)
        self.assertEqual({r.rank for r in out.values()}, {1})
        # A little-covered system: its best known game has 3 sitelinks, short of IV and V.
        out = ranking.rank_system(spread(100, 3), ZX)
        self.assertLessEqual(out["Q0"].rank, 3)

    def test_infamous_games_are_held_down(self):
        et = Game(qid="QET", links=95, words=3000,
                  lead="E.T. is a 1982 adventure game. It is often cited as one of the worst video games of all time.")
        out = ranking.rank_system(spread(100, 90) + [et], NES)
        self.assertEqual(out["QET"].stamp, "infamous")
        self.assertEqual(out["QET"].rank, 2)
        self.assertIn("worst", out["QET"].stamp_reason)
        # An obscure game the lead calls bad is not famous enough to be infamous.
        dud = Game(qid="QD", links=0, words=300, lead="It is one of the worst video games ever made.")
        self.assertIsNone(ranking.rank_system(spread(100, 90) + [dud], NES)["QD"].stamp)
        # A sentence about one version doesn't damn the game.
        lego = Game(qid="QL", links=60, words=3000,
                    lead="The DS version is considered one of the worst video games of all time.")
        self.assertIsNone(ranking.rank_system(spread(100, 90) + [lego], NES)["QL"].stamp)

    def test_one_stamp_in_priority_order(self):
        def everything(**less):
            g = dict(qid="QX", links=40, words=3000, japan=True, based_on=("Old Game", 1985), year=1993,
                     facts=DOOM_FACTS,
                     lead="X is a 1993 game for MS-DOS. It has a cult following. Its enhanced remake "
                          "is the remake fans know. It is one of the worst video games of all time.")
            g.update(less)
            return ranking.rank_system(spread(100, 90) + [Game(**g)], SNES)["QX"]
        self.assertEqual(everything().stamp, "infamous")
        no_bad = "X is a 1993 remake of Old Game for MS-DOS. It has a cult following."
        self.assertEqual(everything(lead=no_bad).stamp, "remake")
        self.assertEqual(everything(lead=no_bad, based_on=None).stamp, "remake")  # the lead alone says so
        no_remake = "X is a 1993 game for MS-DOS. It has a cult following."
        self.assertEqual(everything(lead=no_remake, based_on=None).stamp, "port")
        self.assertEqual(everything(lead="It has a cult following.", based_on=None, facts={}).stamp, "import")
        self.assertEqual(everything(lead="It has a cult following.", based_on=None, facts={}, japan=False).stamp,
                         "cult")
        self.assertIsNone(everything(lead="A game.", based_on=None, facts={}, japan=False).stamp)

    def test_a_stamp_chosen_by_hand_wins(self):
        g = Game(qid="QX", links=40, facts=DOOM_FACTS, override="cult")
        self.assertEqual(ranking.rank_system([g], SNES)["QX"].stamp, "cult")
        g.override = ""
        self.assertIsNone(ranking.rank_system([g], SNES)["QX"].stamp)
        g.override = "infamous"
        out = ranking.rank_system(spread(100, 30) + [Game(qid="QI", links=90, override="infamous")], SNES)
        self.assertEqual((out["QI"].stamp, out["QI"].rank), ("infamous", 2))


class PortTest(unittest.TestCase):
    def test_an_earlier_release_on_another_platform(self):
        doom = Game(qid="Q189784", links=90, facts=DOOM_FACTS, year=1993)
        self.assertEqual(ranking.port_of(doom, SNES, {}), "earlier 1993 MS-DOS release")
        self.assertIsNone(ranking.port_of(doom, DOS, {}))  # MS-DOS and DOS are one platform here

    def test_releases_months_apart_on_consoles_are_not_ports(self):
        g = Game(qid="Q1", facts={"P577": [{"date": "1994-03-01", "platform": "Q10676"},
                                           {"date": "1994-09-01", "platform": "Q183259"}]})
        self.assertIsNone(ranking.port_of(g, SNES, {}))
        # A computer original counts sooner.
        g.facts["P577"][0]["platform"] = "Q100047"
        self.assertEqual(ranking.port_of(g, SNES, {}), "earlier 1994 Amiga release")

    def test_the_lead_names_the_original_platform(self):
        g = Game(qid="Q1", year=1982, lead="Choplifter (stylized as Choplifter!) is a 1982 game "
                                         "written by Dan Gorlin for the Apple II and published by Broderbund.")
        self.assertEqual(ranking.lead_platforms(g.lead), {"Q3017175"})
        self.assertEqual(ranking.port_of(g, NES, {}), "earlier 1982 Apple II release")
        self.assertIsNone(ranking.port_of(g, systems.get("apple2"), {}))
        both = "Shaq Fu is a 1994 fighting game for the Sega Genesis and Super Nintendo Entertainment System."
        self.assertIsNone(ranking.port_of(Game(qid="Q2", year=1994, lead=both), SNES, {}))

    def test_a_game_older_than_its_system(self):
        g = Game(qid="Q1", year=1984)
        self.assertEqual(ranking.port_of(g, systems.get("amiga"), {}),
                         "first released in 1984, before the Amiga came out")

    def test_an_arcade_game_is_never_a_port(self):
        g = Game(qid="Q1", year=1960, lead="X is a game for the Commodore 64.")
        self.assertIsNone(ranking.port_of(g, systems.get("arcade"), {}))

    def test_imports(self):
        self.assertEqual(ranking.import_of(Game(qid="Q1", japan=True), NES), "released only in Japan")
        self.assertEqual(ranking.import_of(Game(qid="Q1", box="Moth (Europe)"), NES), "released only in Europe")
        self.assertIsNone(ranking.import_of(Game(qid="Q1", box="Moth (USA, Europe)"), NES))
        self.assertIsNone(ranking.import_of(Game(qid="Q1", box="Moth (Europe)"), ZX))  # usual for a computer
        jp = Game(qid="Q1", facts={"P577": [{"date": "1990", "platform": "Q172742", "places": ["Q17"]}]})
        self.assertEqual(ranking.import_of(jp, NES), "released only in Japan")


class RerankTest(unittest.TestCase):
    def test_ranks_are_stored_for_catalogue_and_library_games(self):
        st = Store(":memory:")
        now = time.time()
        rows = [("snes", f"Q{i}", f"Game {i}", 2 + i % 50) for i in range(60)]
        rows += [("snes", "Q189784", "Doom", 90), ("dos", "Q189784", "Doom", 90),
                 ("snes", "Q900", "Homebrew", 0)]
        st.many("INSERT INTO catalog(system, qid, label, links, kind) VALUES(?,?,?,?,'')", rows)
        st.run("UPDATE catalog SET kind='homebrew' WHERE qid='Q900'")
        st.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,?,?)",
               ("Q189784", "Doom", "Doom (1993 video game)", json.dumps({"facts": DOOM_FACTS}), now))
        st.run("INSERT INTO articles(title, lead, words, fetched_at, checked_at) VALUES(?,?,?,?,?)",
               ("Doom (1993 video game)", "<p><b>Doom</b> is a 1993 game for <a>MS-DOS</a>.</p>", 9000, now, now))
        st.run("INSERT INTO boxart(system, qid, repo, name, japan) VALUES('snes', 'Q3', 'R', 'Game 3 (Japan)', 1)")
        # The library has Doom on DOS, so what was read for it counts on the SNES too.
        st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
               "VALUES('lib/dos/DOOM', 'lib', 'dos', 'dos', 'DOOM', 'Doom', 'doom', 0, 0)")
        st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES('lib/dos/DOOM', 'Q189784', 'title', 0)")
        out = ranking.rerank(st)
        self.assertEqual(out["games"], 62)  # the homebrew is not ranked
        doom = st.one("SELECT * FROM ranks WHERE system='snes' AND qid='Q189784'")
        self.assertEqual((doom["rank"], doom["stamp"]), (5, "port"))
        self.assertEqual(doom["stamp_reason"], "earlier 1993 MS-DOS release")
        self.assertIsNone(st.one("SELECT stamp FROM ranks WHERE system='dos' AND qid='Q189784'")["stamp"])
        self.assertEqual(st.one("SELECT stamp FROM ranks WHERE system='snes' AND qid='Q3'")["stamp"], "import")
        self.assertEqual(st.setting("rank_version"), ranking.VERSION)
        st.run("INSERT INTO stamp_overrides(system, qid, stamp, at) VALUES('snes', 'Q189784', '', 0)")
        ranking.rerank(st)
        self.assertIsNone(st.one("SELECT stamp FROM ranks WHERE system='snes' AND qid='Q189784'")["stamp"])


    def test_ranking_only_what_a_change_moves_ends_as_ranking_everything_does(self):
        st = Store(":memory:")
        for sid in ("nes", "snes", "dos", "gb"):
            st.many("INSERT INTO catalog(system, qid, label, links, year, enwiki) VALUES(?, ?, ?, ?, 1990, ?)",
                    [(sid, f"Q{sid}{i}", f"{sid} {i}", i % 37, f"{sid} {i}") for i in range(60)])
        # Doom is on two systems, and a Game Boy game is based on it.
        st.many("INSERT INTO catalog(system, qid, label, links, year, enwiki) VALUES(?, ?, ?, ?, ?, ?)",
                [("snes", "Q1", "Doom", 30, 1993, "Doom"), ("dos", "Q1", "Doom", 30, 1993, "Doom"),
                 ("gb", "Q2", "Doomlet", 12, 1998, "Doomlet"), ("nes", "Q3", "Other", 9, 1988, "Other")])
        for qid, title, facts, lead in (("Q1", "Doom", {}, "It has a cult following."),
                                        ("Q2", "Doomlet", {"P144": [{"id": "Q1"}]}, "Doomlet is a 1998 remake of Doom."),
                                        ("Q3", "Other", {}, "It was one of the worst games ever made.")):
            st.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,?,0)",
                   (qid, title, title, json.dumps({"facts": facts})))
            st.run("INSERT INTO articles(title, lead, words, fetched_at, checked_at) VALUES(?,?,5000,0,0)", (title, lead))
        for key, sid, qid in (("a", "dos", "Q1"), ("b", "gb", "Q2"), ("c", "nes", None)):
            st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                   "VALUES(?, 'lib', ?, ?, ?, ?, ?, 0, 0)", (key, sid, sid, key, key, key))
            st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, ?, 'title', 0)", (key, qid))
        ranks = lambda: st.all("SELECT * FROM ranks ORDER BY system, qid")
        ranking.rerank(st)
        for change, sid, qids in (("UPDATE matches SET qid = 'Q3' WHERE key = 'a'", "dos", ["Q1", "Q3"]),
                                  ("UPDATE matches SET qid = 'Q1' WHERE key = 'c'", "nes", ["Q1"]),
                                  ("UPDATE catalog SET year = 1999 WHERE qid = 'Q1'", "snes", ["Q1"]),
                                  ("UPDATE catalog SET kind = 'hack' WHERE qid = 'Q1' AND system = 'dos'", "dos", ["Q1"]),
                                  ("INSERT INTO stamp_overrides(system, qid, stamp, at) VALUES('gb', 'Q2', 'cult', 0)", "gb", [])):
            with self.subTest(change):
                before = ranks()
                st.run(change)
                ranking.rerank(st, ranking.moved(st, sid, qids))
                quick = ranks()
                ranking.rerank(st)
                self.assertEqual(quick, ranks())
                self.assertNotEqual(quick, before)

    def test_reading_a_game_you_dont_have_moves_no_rank_or_stamp(self):
        st = Store(":memory:")
        now = time.time()
        st.many("INSERT INTO catalog(system, qid, label, links, year, enwiki) VALUES('gb', ?, ?, ?, 1995, ?)",
                [(f"Q{i}", f"Game {i}", 4 + i % 13, f"Game {i}") for i in range(1, 61)])
        st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
               "VALUES('lib/gb/Game 40.gb', 'lib', 'gb', 'gb', 'Game 40.gb', 'Game 40', 'game 40', 0, 0)")
        st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES('lib/gb/Game 40.gb', 'Q40', 'title', 0)")

        def read(qid, words, lead, facts=None):
            st.run("INSERT OR REPLACE INTO items(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,?,?)",
                   (qid, qid, f"Game {qid[1:]}", json.dumps({"facts": facts or {}}), now))
            st.run("INSERT OR REPLACE INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) "
                   "VALUES(?, 1, ?, '[]', ?, ?, ?)", (f"Game {qid[1:]}", lead, words, now, now))
        read("Q40", 3000, "<p>A game.</p>")
        ranking.rerank(st)
        ranks = lambda: st.all("SELECT * FROM ranks ORDER BY system, qid")
        before = ranks()
        # Pages opened for games you don't have: long articles, awards, and leads that would stamp them.
        awards = {"P166": [{"id": f"Q90{n}"} for n in range(3)]}
        read("Q5", 9000, "<p>It has a cult following.</p>", awards)
        read("Q12", 12000, "<p>It is notorious. It was named among the worst games of all time.</p>")
        read("Q19", 8000, "<p>Game 19 is a 1995 remake of Game 1.</p>", {"P144": [{"id": "Q1"}]})
        read("Q26", 7000, "<p>A game.</p>", {"P577": [{"date": "1985-01-01", "platform": "Q192851"},
                                                     {"date": "1995-01-01", "platform": "Q186437"}]})
        read("Q33", 100, "<p>A game.</p>")
        ranking.rerank(st)
        self.assertEqual(ranks(), before)
        self.assertEqual(len(before), 60)

if __name__ == "__main__":
    unittest.main()
