import json
import random
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import app, art, boxart, gems, history, ranking
from linernotes.app import Service
from linernotes.config import Config
from linernotes.store import Store
from linernotes.wiki import client as wclient
from test_art import Clock

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32 + b"\0\0\0\0IEND\xaeB`\x82"
DAY = 86400

# A search answer as en.wikipedia gives it (formatversion=2, srprop=snippet).
SEARCH = {
    "batchcomplete": True,
    "query": {"searchinfo": {"totalhits": 3}, "search": [
        {"ns": 0, "title": "Hagane: The Final Conflict", "pageid": 1,
         "snippet": "poorly in stores. Since then, the game has gained a <span class=\"searchmatch\">cult</span> "
                    "<span class=\"searchmatch\">following</span> among collectors. Its"},
        {"ns": 0, "title": "The Lost Golem", "pageid": 2,
         "snippet": "relatively hard to find. Despite poor sales, it has become a "
                    "<span class=\"searchmatch\">cult classic</span> among Dreamcast owners."},
        {"ns": 0, "title": "Pathologic", "pageid": 3,
         "snippet": "&quot;Pathologic takes to Kickstarter for remake of <span class=\"searchmatch\">cult "
                    "classic</span>&quot;. [[VG247]]"},
    ]},
}


class FakeSearch:
    """Answers list=search, page by page, counting the requests."""

    def __init__(self, pages=None, fail=None):
        self.pages = pages or [SEARCH]
        self.fail = fail
        self.requests = []

    def json(self, url, params=None, data=None, retry=None):
        self.requests.append(params)
        if self.fail:
            raise self.fail
        assert params["list"] == "search" and params["srlimit"] == "500", params
        assert 'hastemplate:"Infobox video game"' in params["srsearch"]
        return self.pages[int(params.get("sroffset", 0)) // 500]


class FakeWiki(FakeSearch):
    """The search, plus credits and articles for warming: each item's article is `articles[title]`."""

    def __init__(self, articles, enwiki):
        super().__init__()
        self.articles = articles  # title -> lead html
        self.enwiki = enwiki      # qid -> title
        self.asked = []

    def json(self, url, params=None, data=None, retry=None):
        if params.get("action") == "wbgetentities":
            self.asked.append(("facts", params["ids"]))
            return {"entities": {q: {"id": q, "labels": {"en": {"value": f"Label {q}"}},
                                     "sitelinks": {"enwiki": {"title": self.enwiki[q]}} if q in self.enwiki else {},
                                     "claims": {}} for q in params["ids"].split("|")}}
        return super().json(url, params, data, retry)

    def get(self, url, params=None, accept=None, data=None):
        title = url.rsplit("/page/", 1)[1].split("/")[0].replace("_", " ")
        title = __import__("urllib.parse").parse.unquote(title)
        self.asked.append(("article", title))
        lead = self.articles[title]
        page = (f"<html><body><section><p>{lead}</p></section>"
                "<section><h2>Reception</h2><p>Critics liked its music. " + "Word " * 3000 + ".</p></section>"
                "</body></html>")
        return page.encode(), {"content-revision-id": "77"}


class World:
    """A store with catalogue games, gems, articles and pictures, built by hand."""

    def __init__(self, test):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / "data"
        self.store = Store(":memory:")
        test.addCleanup(self.store._memory.close)
        self.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('snes', ?, 1)", (time.time(),))
        self.n = 0

    def game(self, system, qid, title, links=1, kind="", box=True, rank=3):
        self.store.run("INSERT INTO catalog(system, qid, label, enwiki, links, kind, year) VALUES(?,?,?,?,?,?,1994)",
                       (system, qid, title.split(":")[0], title, links, kind))
        if rank:
            self.rank(system, qid, rank)
        if box:
            self.store.run("INSERT INTO boxart(system, qid, repo, name) VALUES(?,?,?,?)",
                           (system, qid, "Repo", f"{title}.png"))

    def rank(self, system, qid, rank=3):
        self.store.run("INSERT OR REPLACE INTO ranks(system, qid, score, rank) VALUES(?,?,?,?)",
                       (system, qid, rank / 5, rank))

    def gem(self, title, snippet=""):
        self.store.run("INSERT INTO gems(title, snippet, fetched) VALUES(?,?,?)", (title, snippet, time.time()))

    def article(self, title, lead="<p>A game.</p>", sections=(), revid=1):
        self.store.run("INSERT INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) "
                       "VALUES(?,?,?,?,?,?,?)", (title, revid, lead, json.dumps(list(sections)), 100,
                                                time.time(), time.time()))

    def cover(self, system, qid):
        """The Discover cover on disk, as boxart.image keeps it."""
        name = self.store.one("SELECT name FROM boxart WHERE system=? AND qid=?", (system, qid))["name"]
        path = self.data / "boxart" / system / f"{qid}-{boxart.version(name)}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(PNG)

    def snap(self, system, qid):
        rel = f"{system}/snap/{qid}.png"
        (self.data / "art" / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.data / "art" / rel).write_bytes(PNG)
        self.store.run("INSERT INTO art(key, kind, file, tried_at) VALUES(?,?,?,?)",
                       (f"item:{system}/{qid}", "snap", rel, time.time()))

    def own(self, system, qid, cover="", screenshots="[]"):
        self.n += 1
        key = f"lib/{system}/{self.n}.rom"
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, cover, screenshots, "
                       "added_at, seen_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (key, "lib", system, system, f"{self.n}.rom", qid, qid, cover, screenshots, 0, 0))
        self.store.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?,?,'title',0)", (key, qid))
        return key

    def ready_gem(self, system, qid, title, **kw):
        self.game(system, qid, title, **kw)
        self.gem(title)
        self.article(title, "<p>A game. It has a cult following.</p>")
        self.cover(system, qid)


class SearchTest(unittest.TestCase):
    def test_the_search_response_parses_into_titles_and_snippets(self):
        hits, nxt = gems.parse(SEARCH)
        self.assertEqual([h["title"] for h in hits], ["Hagane: The Final Conflict", "The Lost Golem", "Pathologic"])
        self.assertIn('<span class="searchmatch">cult</span>', hits[0]["snippet"])
        self.assertIsNone(nxt)
        self.assertEqual(gems.parse({"continue": {"sroffset": 500, "continue": "-||"}, "query": {"search": []}}),
                         ([], 500))
        self.assertEqual(gems.parse({}), ([], None))

    def test_the_query_is_the_six_phrases_ranking_knows(self):
        for p in gems.PHRASES:
            self.assertIn(f'"{p}"', gems.QUERY)
            self.assertTrue(ranking.CULT_RE.fullmatch(p))
        self.assertTrue(gems.QUERY.endswith(' hastemplate:"Infobox video game"'))

    def test_snippets_are_cleaned_of_spans_and_markup(self):
        self.assertEqual(gems.clean_snippet(SEARCH["query"]["search"][2]["snippet"]),
                         '"Pathologic takes to Kickstarter for remake of cult classic". VG247')
        self.assertEqual(gems.clean_snippet("a '''bold''' [[Sega Saturn|Saturn]] {{citation needed}} game [[Wii"),
                         "a bold Saturn game Wii")
        self.assertEqual(gems.clean_snippet("Tom &amp; Jerry  <span class=\"searchmatch\">cult</span>"),
                         "Tom & Jerry cult")

    def test_more_than_500_hits_follow_continue(self):
        first = {"continue": {"sroffset": 500}, "query": {"search": [{"title": f"G{i}"} for i in range(500)]}}
        second = {"query": {"search": [{"title": "G500"}]}}
        fake = FakeSearch([first, second])
        self.assertEqual(len(gems.search(fake)), 501)
        self.assertEqual([p.get("sroffset") for p in fake.requests], [None, "500"])


class RefreshTest(unittest.TestCase):
    def setUp(self):
        self.w = World(self)
        self.store = self.w.store

    def test_the_refresh_is_monthly_and_one_request(self):
        fake = FakeSearch()
        self.assertEqual(gems.refresh(self.store, fake), 3)
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(fake.requests[0]["maxlag"], "5")
        self.assertIsNone(gems.refresh(self.store, fake))  # fresh: nothing asked
        self.assertEqual(len(fake.requests), 1)
        state = self.store.setting(gems.STATE)
        self.store.set_setting(gems.STATE, {**state, "at": state["at"] - 31 * DAY})
        self.assertTrue(gems.search_due(self.store))
        self.assertEqual(gems.refresh(self.store, fake), 3)
        self.assertEqual(len(fake.requests), 2)

    def test_the_search_is_due_after_thirty_days_not_before(self):
        now = time.time()
        self.store.set_setting(gems.STATE, {"at": now - 29 * DAY, "count": 3})
        self.assertFalse(gems.search_due(self.store, now))
        self.store.set_setting(gems.STATE, {"at": now - gems.SEARCH_DAYS * DAY + 60, "count": 3})
        self.assertFalse(gems.search_due(self.store, now))
        self.store.set_setting(gems.STATE, {"at": now - gems.SEARCH_DAYS * DAY, "count": 3})
        self.assertTrue(gems.search_due(self.store, now))

    def test_no_search_before_any_catalogue_is_read(self):
        self.store.run("DELETE FROM catalog_state")
        self.assertFalse(gems.search_due(self.store))
        self.assertIsNone(gems.refresh(self.store, FakeSearch()))

    def test_a_new_search_keeps_what_was_learned_and_drops_what_is_gone(self):
        self.w.gem("The Lost Golem")
        self.w.gem("Gone Game")
        self.store.run("UPDATE gems SET why='x', warmed=5, shown=6 WHERE title='The Lost Golem'")
        gems.refresh(self.store, FakeSearch())
        rows = {r["title"]: r for r in self.store.all("SELECT * FROM gems")}
        self.assertEqual(set(rows), {"Hagane: The Final Conflict", "The Lost Golem", "Pathologic"})
        self.assertEqual((rows["The Lost Golem"]["why"], rows["The Lost Golem"]["warmed"],
                          rows["The Lost Golem"]["shown"]), ("x", 5, 6))
        self.assertIn("cult classic", rows["The Lost Golem"]["snippet"])

    def test_a_failed_search_keeps_last_months_set_and_backs_off(self):
        self.w.gem("The Lost Golem")
        fake = FakeSearch(fail=wclient.WikiError("HTTP 500"))
        with self.assertRaises(wclient.WikiError):
            gems.refresh(self.store, fake)
        self.assertEqual(len(fake.requests), 1)
        self.assertTrue(history.failed_recently(self.store, *gems.FAILURE))
        self.assertFalse(gems.search_due(self.store))  # a day's wait, as a catalogue's
        self.assertIsNone(gems.refresh(self.store, fake))
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual([r["title"] for r in self.store.all("SELECT title FROM gems")], ["The Lost Golem"])
        # A search that finds nothing at all is a failure too, not an empty set.
        self.store.run("DELETE FROM wiki_failures")
        with self.assertRaises(wclient.WikiError):
            gems.refresh(self.store, FakeSearch([{"query": {"search": []}}]))
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM gems")["n"], 1)

    def test_stopped_or_unavailable_is_not_a_failure(self):
        with self.assertRaises(wclient.Stopped):
            gems.refresh(self.store, FakeSearch(fail=wclient.Stopped()))
        self.assertFalse(history.failed_recently(self.store, *gems.FAILURE))


class WhyTest(unittest.TestCase):
    def test_the_lead_comes_before_the_sections(self):
        lead = "<p>Hagane is a 1994 game. It has since gained a <i>cult following</i>.</p>"
        sections = [{"title": "Legacy", "level": 2, "html": "<p>The game became a cult classic in Japan.</p>"}]
        self.assertEqual(gems.article_sentence(lead, sections), "It has since gained a cult following.")
        self.assertEqual(gems.article_sentence("<p>Hagane is a 1994 game.</p>", json.dumps(sections)),
                         "The game became a cult classic in Japan.")

    def test_none_when_no_sentence_says_so(self):
        self.assertEqual(gems.article_sentence("<p>A plain game. Nobody wrote much.</p>", []), "")
        rejected = [
            "It was not expected to gain a cult following at all.",          # a denial
            "Reviewers said it may become a cult classic one day.",           # a hope
            "The game is the sequel to the cult classic from 1993 on Amiga.",  # another game's
            "It borrows heavily from the cult hit Kowloon's Gate, critics noted.",  # another title
            "Like its predecessor, which had gained a cult following, it sold well.",
        ]
        for s in rejected:
            self.assertEqual(gems.article_sentence(f"<p>{s}</p>", []), "", s)
        self.assertTrue(gems.counts("In May 1996 the game gained a cult following among players."))

    def test_only_the_clause_before_the_phrase_can_hedge_it(self):
        for s in ("It did not sell well, but it has since gained a cult following.",
                  "The game never sold well; it has since become a cult classic.",
                  "Although it is not well known, it has a cult following.",
                  "The game didn't sell well but went on to gain cult status."):
            self.assertTrue(gems.counts(s), s)
        for s in ("The game is not a cult classic, despite its fans.",
                  "Years later, it could become a cult classic among collectors."):
            self.assertFalse(gems.counts(s), s)

    def test_abbreviations_and_initials_end_no_sentence(self):
        self.assertEqual(gems.sentences("It was released by Sega Corp. in 1993. Vol. 2 came out later."),
                         ["It was released by Sega Corp. in 1993.", "Vol. 2 came out later."])
        self.assertEqual(gems.sentences("Treasure Inc. made it. It has a cult following among U.S. players."),
                         ["Treasure Inc. made it.", "It has a cult following among U.S. players."])
        self.assertTrue(gems.counts("Developed by Treasure Inc. and released in the U.S. in 1994, "
                                    "the game has a cult following."))

    def test_list_items_are_sentences_of_their_own_and_fragments_no_quote(self):
        lead = ("<p>Wild Guns is a game.</p><ul><li>Rereleased in 2016</li>"
                "<li>It is a cult classic among shooter fans</li></ul><p>It sold poorly.</p>")
        self.assertEqual(gems.article_sentence(lead, []), "")
        lead = "<ul><li>Rereleased in 2016</li><li>It is a cult classic among shooter fans.</li></ul>"
        self.assertEqual(gems.article_sentence(lead, []), "It is a cult classic among shooter fans.")

    def test_a_snippet_ending_in_an_abbreviation_or_a_long_fragment_gives_nothing(self):
        self.assertEqual(gems.snippet_sentence("foo. It became a cult classic, and Nintendo Co."), "")
        self.assertEqual(gems.snippet_sentence(
            "in Japan. It has a <span class=\"searchmatch\">cult classic</span> status among fans of Hudson "
            "Soft Co. Ltd. It"), "")
        self.assertEqual(gems.snippet_sentence(
            "sold poorly. It has gained a <span class=\"searchmatch\">cult following</span> among collectors "
            "of Super Famicom games who prize its music and its"), "")
        self.assertEqual(gems.snippet_sentence(
            "made by Sega. It has a <span class=\"searchmatch\">cult following</span> in the U.S. and Europe. Later"),
            "It has a cult following in the U.S. and Europe.")

    def test_the_snippet_counts_only_when_it_holds_a_whole_sentence(self):
        hits = {h["title"]: h["snippet"] for h in SEARCH["query"]["search"]}
        self.assertEqual(gems.snippet_sentence(hits["The Lost Golem"]),
                         "Despite poor sales, it has become a cult classic among Dreamcast owners.")
        # The sentence is whole, the cut fragment after it is not.
        self.assertEqual(gems.snippet_sentence(hits["Hagane: The Final Conflict"]),
                         "Since then, the game has gained a cult following among collectors.")
        self.assertEqual(gems.snippet_sentence(hits["Pathologic"]), "")  # a citation's title
        self.assertEqual(gems.snippet_sentence("gained a cult following among collectors. The"), "")  # its start cut off

    def test_why_prefers_the_article_then_the_snippet_and_keeps_it(self):
        w = World(self)
        w.gem("The Lost Golem", SEARCH["query"]["search"][1]["snippet"])
        gem = w.store.one("SELECT * FROM gems")
        art = {"lead": "<p>It is a 2000 game.</p>", "sections": "[]", "revid": 4}
        self.assertEqual(gems.why(w.store, gem, art),
                         "Despite poor sales, it has become a cult classic among Dreamcast owners.")
        self.assertEqual(w.store.one("SELECT why_rev FROM gems")["why_rev"], 4)
        art = {"lead": "<p>It is a 2000 game. It has a cult following in Europe.</p>", "sections": "[]", "revid": 5}
        gem = w.store.one("SELECT * FROM gems")
        self.assertEqual(gems.why(w.store, gem, art), "It has a cult following in Europe.")  # a new revision
        self.assertEqual(gems.story(art["lead"], "It has a cult following in Europe."), "It is a 2000 game.")

    def test_no_quote_rather_than_a_fragment(self):
        w = World(self)
        w.gem("Pathologic", SEARCH["query"]["search"][2]["snippet"])
        gem = w.store.one("SELECT * FROM gems")
        self.assertEqual(gems.why(w.store, gem, {"lead": "<p>A game.</p>", "sections": "[]", "revid": 1}), "")
        self.assertEqual(w.store.one("SELECT why FROM gems")["why"], "")  # looked for, none found


class CandidateTest(unittest.TestCase):
    def setUp(self):
        self.w = World(self)
        self.store = self.w.store

    def qids(self):
        return sorted((r["system"], r["qid"]) for r in gems.candidates(self.store))

    def test_titles_map_to_catalogue_games_on_every_system_by_exact_title(self):
        self.w.game("snes", "Q1", "Hagane: The Final Conflict")
        self.w.game("pcengine", "Q2", "Gate of Thunder")
        self.w.game("megadrive", "Q2", "Gate of Thunder")
        self.w.game("snes", "Q3", "Hagane")  # a different article
        self.w.game("snes", "Q4", "Hacked Hagane: The Final Conflict", kind="hack")
        for t in ("Hagane: The Final Conflict", "Gate of Thunder", "Not In The Catalogue"):
            self.w.gem(t)
        self.assertEqual(self.qids(), [("megadrive", "Q2"), ("pcengine", "Q2"), ("snes", "Q1")])

    def test_canon_on_any_system_is_left_out(self):
        self.w.game("psx", "Q10", "Symphony")
        self.w.game("saturn", "Q10", "Symphony")
        self.w.game("snes", "Q11", "Wild Guns")
        self.w.gem("Symphony")
        self.w.gem("Wild Guns")
        self.w.rank("psx", "Q10", 5)
        self.w.rank("saturn", "Q10", 4)
        self.assertEqual(self.qids(), [("snes", "Q11")])

    def test_a_game_not_ranked_yet_is_left_out(self):
        # The first sync: the library's games were ranked at the scan, the catalogue read since.
        self.w.own("snes", "Qmine")
        self.w.rank("snes", "Qmine", 1)
        self.w.game("snes", "QEB", "EarthBound", links=90, rank=0)
        self.w.gem("EarthBound")
        self.assertEqual(self.qids(), [])  # it may yet turn out to be canon: it does
        self.w.rank("snes", "QEB", 5)
        self.assertEqual(self.qids(), [])
        self.w.rank("snes", "QEB", 4)
        self.assertEqual(self.qids(), [("snes", "QEB")])

    def test_rank_four_everywhere_is_a_gem_and_five_anywhere_is_not(self):
        self.w.game("snes", "Q1", "Hagane", rank=4)
        self.w.game("pcengine", "Q1", "Hagane", rank=4)
        self.w.game("snes", "Q2", "Wild Guns", rank=4)
        self.w.game("megadrive", "Q2", "Wild Guns", rank=5)
        self.w.gem("Hagane")
        self.w.gem("Wild Guns")
        self.assertEqual(self.qids(), [("pcengine", "Q1"), ("snes", "Q1")])

    def test_a_hack_under_a_gems_own_title_is_left_out(self):
        self.w.game("snes", "Q1", "Wild Guns")
        self.w.game("snes", "Q9", "Wild Guns", kind="hack")  # Wikidata points a hack at the same article
        self.w.gem("Wild Guns")
        self.assertEqual(self.qids(), [("snes", "Q1")])

    def test_not_interested_and_quiet_systems_are_left_out(self):
        self.w.game("snes", "Q11", "Wild Guns")
        self.w.game("nes", "Q12", "Little Samson")
        self.w.game("gb", "Q13", "Kaeru no Tame ni Kane wa Naru")
        for t in ("Wild Guns", "Little Samson", "Kaeru no Tame ni Kane wa Naru"):
            self.w.gem(t)
        self.store.run("INSERT INTO not_interested(qid, at) VALUES('Q11', 0)")
        self.store.set_setting("quiet_systems", ["nes", "gb"])
        self.w.own("gb", "Q13")  # a game you have still counts on a quiet system
        self.assertEqual(self.qids(), [("gb", "Q13")])


class ReadyTest(unittest.TestCase):
    def setUp(self):
        self.w = World(self)
        self.store = self.w.store

    def ready(self):
        return sorted((r["system"], r["qid"]) for r in gems.ready(self.store, self.w.data))

    def test_ready_needs_an_article_lead_and_a_picture(self):
        self.w.game("snes", "Q1", "Wild Guns")
        self.w.gem("Wild Guns")
        self.assertEqual(self.ready(), [])
        self.w.article("Wild Guns", "")  # read, but with no lead
        self.w.cover("snes", "Q1")
        self.assertEqual(self.ready(), [])
        self.store.run("UPDATE articles SET lead='<p>Wild Guns is a 1994 game.</p>'")
        self.assertEqual(self.ready(), [("snes", "Q1")])
        row = gems.ready(self.store, self.w.data)[0]
        self.assertEqual(row["pictures"], {"cover": "box", "shot": None})

    def test_a_screen_alone_is_enough(self):
        self.w.game("snes", "Q1", "Wild Guns")
        self.w.gem("Wild Guns")
        self.w.article("Wild Guns", "<p>A game.</p>")
        self.w.snap("snes", "Q1")
        self.assertEqual(gems.ready(self.store, self.w.data)[0]["pictures"], {"cover": None, "shot": "snap"})
        (self.w.data / "art" / "snes/snap/Q1.png").unlink()  # forgotten from disk
        self.assertEqual(self.ready(), [])

    def test_your_own_copy_brings_its_own_pictures_and_the_items_article(self):
        self.w.game("snes", "Q1", "Wild Guns", box=False)
        self.w.gem("Wild Guns")
        self.store.run("INSERT INTO items(qid, label, enwiki, fetched_at) VALUES('Q1', 'Wild Guns', 'Wild Guns (game)', 0)")
        self.w.article("Wild Guns (game)", "<p>A game.</p>")  # the item's title, moved since the catalogue
        key = self.w.own("snes", "Q1", cover="images/wg.png", screenshots='["images/wg-1.png"]')
        rows = gems.ready(self.store, self.w.data)
        self.assertEqual([(r["key"], r["pictures"]) for r in rows], [(key, {"cover": "library", "shot": "library"})])

    def test_your_copys_fetched_pictures_count(self):
        self.w.game("snes", "Q1", "Wild Guns", box=False)
        self.w.gem("Wild Guns")
        self.w.article("Wild Guns", "<p>A game.</p>")
        key = self.w.own("snes", "Q1")  # no scraper cover or screenshots
        self.assertEqual(self.ready(), [])
        for kind in ("box", "title"):
            rel = f"snes/{kind}/mine.png"
            (self.w.data / "art" / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.w.data / "art" / rel).write_bytes(PNG)
            self.store.run("INSERT INTO art(key, kind, file, tried_at) VALUES(?,?,?,?)", (key, kind, rel, 0))
        self.assertEqual(gems.ready(self.store, self.w.data)[0]["pictures"], {"cover": "own-box", "shot": "own-title"})
        self.assertEqual(gems.to_warm(self.store, self.w.data), [])

    def test_a_game_marked_not_interested_is_never_ready(self):
        self.w.ready_gem("snes", "Q1", "Wild Guns")
        self.assertEqual(self.ready(), [("snes", "Q1")])
        self.store.run("INSERT INTO not_interested(qid, at) VALUES('Q1', 0)")
        self.assertEqual(self.ready(), [])


class DrawTest(unittest.TestCase):
    def rows(self):
        out = [{"system": "snes", "qid": f"Qs{i}", "title": f"S{i}", "shown": None} for i in range(40)]
        out.append({"system": "zxspectrum", "qid": "Qz", "title": "Z", "shown": None})
        return out

    def test_a_system_is_drawn_first_then_a_gem(self):
        firsts = [gems.draw(self.rows(), 1, random.Random(n))[0]["system"] for n in range(400)]
        # One Spectrum gem against forty SNES ones still comes up about half the time.
        self.assertGreater(firsts.count("zxspectrum"), 150)

    def test_each_game_once_and_unshown_first(self):
        rows = [{"system": "snes", "qid": "Q1", "title": "A", "shown": 5},
                {"system": "megadrive", "qid": "Q1", "title": "A", "shown": 5},
                {"system": "nes", "qid": "Q2", "title": "B", "shown": None},
                {"system": "gb", "qid": "Q3", "title": "C", "shown": 9}]
        for n in range(20):
            drawn = gems.draw(rows, 10, random.Random(n))
            self.assertEqual(drawn[0]["qid"], "Q2")
            self.assertEqual(sorted(r["qid"] for r in drawn), ["Q1", "Q2", "Q3"])

    def test_only_ready_gems_are_drawn(self):
        w = World(self)
        w.ready_gem("snes", "Q1", "Wild Guns")
        w.game("snes", "Q2", "Metal Warriors")
        w.gem("Metal Warriors")  # no article, no picture
        w.game("nes", "Q3", "Little Samson")
        w.gem("Little Samson")
        w.article("Little Samson")  # no picture
        for n in range(10):
            self.assertEqual([r["qid"] for r in gems.draw(gems.ready(w.store, w.data), rng=random.Random(n))], ["Q1"])


class WarmTest(unittest.TestCase):
    def setUp(self):
        self.w = World(self)
        self.store = self.w.store
        self.fetched = []

    def pictures(self, system, qid, key):
        self.fetched.append((system, qid))
        self.w.cover(system, qid)

    def test_three_are_kept_ready_ahead_and_each_one_shown_asks_for_one_more(self):
        titles = [f"Gem {i}" for i in range(6)]
        for i, t in enumerate(titles):
            self.w.game("snes", f"Q{i}", t)
            self.w.gem(t)
        fake = FakeWiki({t: f"{t} is a game. It has a cult following." for t in titles},
                        {f"Q{i}": t for i, t in enumerate(titles)})
        report = gems.warm(self.store, fake, self.pictures, self.w.data)
        self.assertEqual(report, {"warmed": 3, "ready": 3})
        self.assertEqual(len(self.fetched), 3)
        self.assertEqual(len(gems.ready(self.store, self.w.data)), 3)
        self.assertEqual(gems.warm(self.store, fake, self.pictures, self.w.data), {"warmed": 0, "ready": 0})
        shown = gems.ready(self.store, self.w.data)[0]["title"]
        gems.shown(self.store, shown)
        self.assertEqual(gems.warm(self.store, fake, self.pictures, self.w.data), {"warmed": 1, "ready": 1})

    def test_a_gem_is_read_once_and_never_checked_again_here(self):
        self.w.game("snes", "Q1", "Wild Guns")
        self.w.gem("Wild Guns")
        fake = FakeWiki({"Wild Guns": "Wild Guns is a game."}, {"Q1": "Wild Guns"})
        self.assertEqual(gems.warm(self.store, fake, lambda s, q, k: None, self.w.data), {"warmed": 1, "ready": 0})
        self.assertEqual(fake.asked, [("facts", "Q1"), ("article", "Wild Guns")])
        # Its pictures are still to come, so it is warmed again; what was read is not asked for,
        # however old it is.
        self.store.run("UPDATE items SET fetched_at = 0")
        self.store.run("UPDATE articles SET checked_at = 0")
        self.assertEqual(gems.warm(self.store, fake, self.pictures, self.w.data), {"warmed": 1, "ready": 1})
        self.assertEqual(fake.asked, [("facts", "Q1"), ("article", "Wild Guns")])
        self.assertEqual(gems.to_warm(self.store, self.w.data), [])

    def test_a_gem_with_nothing_left_to_read_or_fetch_is_not_warmed(self):
        self.w.game("snes", "Q1", "Wild Guns")
        self.w.gem("Wild Guns")
        self.w.game("snes", "Q2", "Metal Warriors")
        self.w.gem("Metal Warriors")
        fake = FakeWiki({"Wild Guns": ""}, {"Q1": "Wild Guns", "Q2": "Metal Warriors"})  # no lead; no article
        self.assertEqual(gems.warm(self.store, fake, self.pictures, self.w.data), {"warmed": 2, "ready": 0})
        self.assertEqual(self.fetched, [])  # no pictures for a gem that can't show
        # Metal Warriors' article failed: it waits as the history sync's would.
        self.assertTrue(history.failed_recently(self.store, "article", "Metal Warriors"))
        self.assertEqual(gems.to_warm(self.store, self.w.data), [])

    def test_no_more_than_the_days_share(self):
        for i in range(30):
            self.w.game("snes", f"Q{i}", f"Gem {i}")
            self.w.gem(f"Gem {i}")
        self.store.run("UPDATE gems SET warmed = ? WHERE title IN (SELECT title FROM gems LIMIT 19)",
                       (time.time() - 3600,))
        self.store.run("UPDATE gems SET warmed = ? WHERE title IN (SELECT title FROM gems WHERE warmed IS NULL "
                       "LIMIT 5)", (time.time() - 40 * DAY,))
        self.assertEqual(len(gems.to_warm(self.store, self.w.data)), 1)  # 19 today: one more at most

    def test_a_gem_with_nowhere_to_get_a_picture_is_not_warmed(self):
        self.w.game("snes", "Q1", "Wild Guns", box=False)
        self.w.gem("Wild Guns")
        self.assertEqual(gems.to_warm(self.store, self.w.data), [])

    def test_a_stop_ends_the_round(self):
        self.w.game("snes", "Q1", "Wild Guns")
        self.w.gem("Wild Guns")
        stop = threading.Event()
        stop.set()
        with self.assertRaises(wclient.Stopped):
            gems.warm(self.store, FakeWiki({}, {}), self.pictures, self.w.data, stop=stop)
        self.assertIsNone(self.store.one("SELECT warmed FROM gems")["warmed"])  # tried again next round

    def test_warming_moves_no_rank(self):
        # Two systems of ranked games; the library has a few. The gem is a game you don't have.
        for sid in ("snes", "nes"):
            for i in range(40):
                self.w.game(sid, f"Q{sid}{i}", f"{sid} {i}", links=40 - i)
        for i in range(0, 40, 4):
            self.w.own("snes", f"Qsnes{i}")
        gem = "snes 30"
        self.w.gem(gem)
        ranking.rerank(self.store)
        before = self.store.all("SELECT system, qid, score, rank, stamp FROM ranks ORDER BY system, qid")
        # Its article would make it famous and infamous, if it counted.
        fake = FakeWiki({gem: "It is one of the worst video games of all time. It has a cult following."},
                        {"Qsnes30": gem})
        self.assertEqual(gems.warm(self.store, fake, self.pictures, self.w.data)["ready"], 1)
        self.assertTrue(self.store.one("SELECT 1 AS x FROM articles WHERE title=?", (gem,)))
        ranking.rerank(self.store)
        self.assertEqual(self.store.all("SELECT system, qid, score, rank, stamp FROM ranks ORDER BY system, qid"),
                         before)


class ServiceTest(unittest.TestCase):
    """The band's API, and its work in the background: held by Stop for now like the rest."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Config(data=Path(self.tmp.name) / "data", port=0)
        self.svc = Service(self.cfg)
        self.store = self.svc.store
        self.store.set_setting("setup_done", True)
        self.store.set_setting("contact", "ops@example.org")
        self.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('snes', ?, 1)", (time.time(),))
        self.w = World(self)
        self.w.store, self.w.data = self.store, self.cfg.data
        self.titles = ["Wild Guns", "Metal Warriors", "Hagane: The Final Conflict", "Sutte Hakkun"]
        for i, t in enumerate(self.titles):
            self.w.game("snes", f"Q{i}", t)
        self.fake = FakeWiki({t: f"{t} is a 1995 game. It gained a cult following." for t in self.titles},
                             {f"Q{i}": t for i, t in enumerate(self.titles)})
        self.fake.pages = [{"query": {"search": [{"title": t, "snippet": ""} for t in self.titles]}}]
        self.fake.gate = wclient.Gate()
        self.svc.client = lambda: self.fake
        self.svc.boxart_bytes = lambda url: PNG
        self.clock = Clock()  # each picture waits art.PACE on this clock, not the test's
        self.svc.github = boxart.Gate(clock=self.clock, sleep=self.clock.sleep)
        self.addCleanup(self.wait)  # before the folder goes: a round a test started may still be writing

    def wait(self, timeout=5.0):
        deadline = time.monotonic() + timeout
        while self.svc.jobs.busy("gems"):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)

    def test_hidden_when_none_are_ready(self):
        self.store.set_setting("contact", "")  # nothing starts in the background either
        self.assertEqual(self.svc.gems(), {"gems": []})
        self.w.gem("Wild Guns")
        self.w.article("Wild Guns")  # an article, but no picture yet
        self.assertEqual(self.svc.gems(), {"gems": []})

    def test_the_band_gets_ready_gems_with_pictures_story_and_why(self):
        self.svc.warm_gems()
        self.wait()
        self.assertEqual(len(self.fake.requests), 1)  # the search
        out = self.svc.gems()["gems"]
        self.assertEqual(len(out), 3)  # three warmed ahead
        g = out[0]
        self.assertEqual(g["why"], "It gained a cult following.")
        self.assertEqual(g["lead"], f"{g['wiki']} is a 1995 game.")  # the why isn't told twice
        self.assertTrue(g["cover"].startswith(f"/media/box?system=snes&qid={g['qid']}&v="))
        self.assertTrue(g["shot"].startswith(f"/media/item?system=snes&qid={g['qid']}&i=snap&v="))
        self.assertEqual(g["shots"], [g["shot"]])  # the wall: the fetched screens on disk, the snap first
        self.assertIsNone(g["key"])
        self.assertTrue(g["wiki_url"].endswith("oldid=77"))
        self.assertTrue(self.svc.item_picture("snes", g["qid"], "snap"))  # served from disk, as the URL asks
        # Showing one asked for one more.
        self.wait()
        self.assertEqual(len(gems.ready(self.store, self.cfg.data)), 4)

    def test_your_copy_shows_its_own_fetched_pictures_and_another_marks_the_gems_title(self):
        self.store.set_setting("contact", "")  # nothing in the background
        self.w.gem("Wild Guns")
        self.store.run("INSERT INTO items(qid, label, enwiki, fetched_at) VALUES('Q0', 'Wild Guns', 'Wild Guns (game)', 0)")
        self.w.article("Wild Guns (game)", "<p>A game. It has a cult following.</p>")  # moved since the search
        key = self.w.own("snes", "Q0")
        for kind in ("box", "snap"):
            rel = f"snes/{kind}/mine.png"
            (self.cfg.data / "art" / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.cfg.data / "art" / rel).write_bytes(PNG)
            self.store.run("INSERT INTO art(key, kind, file, tried_at) VALUES(?,?,?,?)", (key, kind, rel, 0))
        g = self.svc.gems()["gems"][0]
        q = __import__("urllib.parse").parse.quote(key, safe="")
        self.assertTrue(g["cover"].startswith(f"/media?key={q}&v=") and g["cover"].endswith("&i=box"))
        self.assertTrue(g["shot"].endswith("&i=snap"))
        self.assertEqual(g["shots"], [g["shot"]])  # the wide band's wall: only the snap is on disk
        self.assertEqual(g["story"], ["A game. It has a cult following."])  # the Booklet's columns
        self.assertEqual(self.svc.media(key, "snap"), self.cfg.data / "art" / "snes/snap/mine.png")
        self.assertEqual((g["wiki"], g["title"]), ("Wild Guns (game)", "Wild Guns"))
        self.store.run("UPDATE gems SET shown = NULL")
        self.svc.gem_seen(g["title"])
        self.assertIsNotNone(self.store.one("SELECT shown FROM gems")["shown"])

    def test_every_picture_in_a_warm_waits_its_turn(self):
        starts = []

        def fetch(url):
            starts.append(self.clock())
            return PNG if "Named_Boxarts" in url else None  # no snap, no title
        self.svc.boxart_bytes = fetch
        self.svc._gem_pictures("snes", "Q0")
        self.assertEqual(len(starts), 3)  # the cover, the snap, the title screen
        self.assertTrue(all(b - a >= art.PACE for a, b in zip(starts, starts[1:])), starts)

    def test_your_copy_fetches_as_the_library_does_and_picture_kinds_holds(self):
        key = self.w.own("snes", "Q0")
        self.store.set_setting("picture_kinds", [])
        asked = []
        self.svc.boxart_bytes = lambda url: asked.append(url) or PNG
        self.svc._gem_pictures("snes", "Q0", key)
        self.assertEqual(asked, [])
        self.store.set_setting("picture_kinds", ["box", "snap"])
        self.svc._gem_pictures("snes", "Q0", key)
        self.assertEqual({r["kind"] for r in self.store.all("SELECT kind FROM art WHERE key=? AND file IS NOT NULL",
                                                           (key,))}, {"box", "snap"})
        self.assertIsNone(self.store.one("SELECT 1 AS x FROM art WHERE key LIKE 'item:%'"))

    def test_forgetting_pictures_stops_a_round_and_lets_gems_warm_again(self):
        go = threading.Event()
        search = self.fake.json

        def slow(url, params=None, **kw):
            go.wait(5)
            return search(url, params, **kw)
        self.fake.json = slow
        job = self.svc.warm_gems()
        forgetting = threading.Thread(target=self.svc.forget_pictures)
        forgetting.start()
        deadline = time.monotonic() + 5
        while not job.stop.is_set():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.svc._warm_gems_soon()  # nothing new starts while pictures are forgotten
        go.set()
        forgetting.join(10)
        self.wait()
        self.fake.json = search
        self.store.run("UPDATE gems SET warmed = 1")
        self.svc.warm_gems()
        self.wait()
        self.assertEqual(len(gems.ready(self.store, self.cfg.data)), 3)
        self.svc.forget_pictures()
        self.assertEqual(gems.ready(self.store, self.cfg.data), [])
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM gems WHERE warmed IS NOT NULL")["n"], 0)
        self.assertEqual(len(gems.to_warm(self.store, self.cfg.data)), 3)

    def test_resume_starts_the_round_only_as_the_schedule_would(self):
        self.w.gem("Wild Guns")
        self.svc.stop_background()
        self.svc._held.add("gems")
        self.store.set_setting("auto_history", False)
        self.svc.resume_background()
        self.assertFalse(self.svc.jobs.busy("gems"))
        self.store.set_setting("auto_history", True)
        self.svc.stop_background()
        self.svc._held.add("gems")
        self.svc.resume_background()
        self.wait()
        self.assertEqual(len(gems.ready(self.store, self.cfg.data)), 3)

    def test_another_marks_the_gem_shown(self):
        self.w.gem("Wild Guns")
        self.svc.gem_seen("Wild Guns")
        self.assertIsNotNone(self.store.one("SELECT shown FROM gems")["shown"])

    def test_the_hold_while_stopped(self):
        self.w.gem("Wild Guns")
        self.svc.stop_background()
        self.svc._warm_gems_soon()
        self.assertFalse(self.svc.jobs.busy("gems"))
        with self.assertRaises(app.Paused):
            self.svc.warm_gems()
        self.svc._last = {"scan": time.time(), "retry": time.time(), "art": time.time(), "gems": 0.0}
        self.svc._tick()
        self.assertFalse(self.svc.jobs.busy("gems"))
        self.assertEqual(self.fake.requests, [])
        # A running round stops at once and comes back on resume.
        self.svc.resume_background()
        go = threading.Event()
        search = self.fake.json

        def slow(url, params=None, **kw):
            go.wait(5)
            return search(url, params, **kw)
        self.fake.json = slow
        job = self.svc.warm_gems()
        self.svc.stop_background()
        self.assertTrue(job.stop.is_set())
        go.set()
        self.wait()
        self.assertIn("gems", self.svc._held)
        self.assertEqual(gems.ready(self.store, self.cfg.data), [])
        self.fake.json = search
        self.svc.resume_background()
        self.wait()
        self.assertEqual(len(gems.ready(self.store, self.cfg.data)), 3)

    def test_the_schedule_starts_the_round_when_it_is_due(self):
        self.svc._last = {"scan": time.time(), "retry": time.time(), "art": time.time(), "gems": 0.0,
                          "machines": time.time()}  # not the hourly history reads (engines.py would be due)
        self.svc._tick()
        self.wait()
        self.assertEqual(len(gems.ready(self.store, self.cfg.data)), 3)
        self.svc._last["gems"] = 0.0
        self.svc._tick()  # nothing due: no job, no request
        self.assertFalse(self.svc.jobs.busy("gems"))
        self.assertEqual(len(self.fake.requests), 1)

    def test_nothing_runs_before_setup_or_with_the_sync_switched_off(self):
        for key, value in (("setup_done", False), ("auto_history", False)):
            self.store.set_setting("setup_done", True)
            self.store.set_setting("auto_history", True)
            self.store.set_setting(key, value)
            self.svc._warm_gems_soon()
            self.assertFalse(self.svc.jobs.busy("gems"), key)


class PageTest(unittest.TestCase):
    JS = Path(app.__file__).parent / "web" / "static" / "app.js"

    def test_no_band_at_all_when_none_are_ready(self):
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        src = self.JS.read_text()
        i = src.index("function hiddenGems(")
        piece = src[i:src.index("\n}\n", i) + 3]
        out = subprocess.run(["node", "-e", piece + "console.log(JSON.stringify([hiddenGems([]), hiddenGems(null)]));"],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), [[], []])


if __name__ == "__main__":
    unittest.main()
