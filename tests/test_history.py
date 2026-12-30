import datetime
import sqlite3
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

from linernotes import boxart, corrections, history, names, systems
from linernotes.store import SCHEMA, Store
from linernotes.wiki import client

NOW = 1_000_000_000.0
OLD = NOW - 30 * history.DAY  # added long before this week


class ReadingOrderTest(unittest.TestCase):
    """Which Wikipedia articles a sync reads first."""

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)
        self.n = 0

    def game(self, system, qid, links, title=None, added=OLD, on_device=False,
             in_catalog=True, opened=None):
        """One library file matched to `qid`, whose article is `title`."""
        self.n += 1
        key = f"lib/{system}/{self.n}"
        title = title or f"{system} {qid}"
        s = self.store
        s.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
              "VALUES(?,?,?,?,?,?,?,?,?)", (key, "lib", system, system, str(self.n), title, title, added, added))
        s.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?,?,'title',?)", (key, qid, NOW))
        if in_catalog:
            s.run("INSERT OR REPLACE INTO catalog(system, qid, label, enwiki, links) VALUES(?,?,?,?,?)",
                  (system, qid, title, title, links))
        s.run("INSERT OR REPLACE INTO items(qid, label, enwiki, fetched_at) VALUES(?,?,?,?)",
              (qid, title, title, NOW))
        if opened is not None:
            s.run("INSERT INTO opened(key, at) VALUES(?,?)", (key, opened))
        if on_device:
            s.run("INSERT INTO device_files(device_id, system, path, game_key) VALUES(1,?,?,?)",
                  (system, str(self.n), key))
        return title

    def system(self, system, count, start=1):
        """`count` games, the first the best known; returns their titles in that order."""
        return [self.game(system, f"Q{system}{i}", links=100 - i) for i in range(start, start + count)]

    def order(self):
        return history.wanted_titles(self.store, now=NOW)

    def headliners(self, system):
        # Bands 0 and 2 are the headliners of chosen and other systems.
        return {r["title"] for r in history.reading_order(self.store, now=NOW)
                if r["system"] == system and r["band"] in (0, 2)}

    def test_headliners_of_every_system_come_before_the_rest(self):
        nes = self.system("nes", 20)  # top 15%: three games
        gb = self.system("gb", 6)     # top 15%: one game
        order = self.order()
        self.assertEqual(len(order), 26)
        self.assertEqual(order[:4], [nes[0], gb[0], nes[1], nes[2]])

    def test_systems_keep_pace_with_each_other(self):
        nes = self.system("nes", 20)
        gb = self.system("gb", 6)
        rest = self.order()[4:]
        self.assertEqual([t for t in rest if t in nes], nes[3:])
        self.assertEqual([t for t in rest if t in gb], gb[1:])
        # Each system moves through its own list at the same pace, so the
        # smaller one is neither done at once nor left for last.
        self.assertEqual(rest[:3], [nes[3], gb[1], nes[4]])
        self.assertLess(rest.index(gb[-1]), rest.index(nes[-3]))
        self.assertGreater(rest.index(gb[-1]), rest.index(nes[-4]))

    def test_ties_do_not_swell_the_headliners(self):
        famous = [self.game("nes", f"Qf{i}", links=10 + i) for i in range(25)]
        for i in range(75):
            self.game("nes", f"Qtwo{i:02}", links=2)
        for i in range(100):
            self.game("nes", f"Qone{i:03}", links=1)
        self.assertEqual(len(self.headliners("nes")), 30)  # 15% of 200
        self.assertTrue(set(famous) <= self.headliners("nes"))

    def test_first_systems_go_before_all_others(self):
        nes = self.system("nes", 20)
        gb = self.system("gb", 6)
        self.store.set_setting("first_systems", ["gb"])
        self.assertEqual(self.order()[:6], gb)
        self.assertEqual(self.order()[6:9], nes[:3])

    def test_a_game_on_a_handheld_or_added_since_is_a_headliner(self):
        nes = self.system("nes", 20)
        carried = self.game("nes", "Qcarried", links=1, on_device=True)
        new = self.game("nes", "Qnew", links=1, added=NOW - history.DAY)
        # 22 games now, so the top 15% by fame is four of them.
        self.assertEqual(self.headliners("nes"), set(nes[:4] + [carried, new]))

    def test_a_game_opened_this_month_is_a_headliner(self):
        nes = self.system("nes", 20)
        looked_at = self.game("nes", "Qlooked", links=1, opened=NOW - 29 * history.DAY)
        self.game("nes", "Qlong_ago", links=1, opened=NOW - 31 * history.DAY)
        # 22 games now, so the top 15% by fame is four of them.
        self.assertEqual(self.headliners("nes"), set(nes[:4] + [looked_at]))
        self.assertLess(self.order().index(looked_at), self.order().index(nes[4]))

    def test_a_library_copied_in_this_week_still_reads_famous_games_first(self):
        # The first read dates games by their files, and a fresh copy's
        # files are all from this week.
        week = NOW - 3600
        nes = [self.game("nes", f"Qn{i:02}", links=100 - i, added=week) for i in range(40)]
        gb = [self.game("gb", f"Qg{i}", links=100 - i, added=week) for i in range(4)]
        self.assertEqual(self.headliners("nes"), set(nes[:6]))
        self.assertEqual(set(self.order()[:7]), set(nes[:6] + gb[:1]))

    def test_a_system_folder_copied_in_this_week_is_not_all_new(self):
        old = self.system("nes", 20)
        week = NOW - 3 * history.DAY
        fresh = [self.game("gb", f"Qg{i:02}", links=100 - i, added=week) for i in range(40)]
        self.assertEqual(self.headliners("gb"), set(fresh[:6]))
        order = self.order()
        self.assertLess(order.index(old[3]), order.index(fresh[-1]))
        # A game that arrives after the folder was first read is new.
        later = self.game("gb", "Qlater", links=1, added=NOW - 3600)
        self.assertIn(later, self.headliners("gb"))

    def test_a_handheld_holding_a_whole_system_does_not_jump_the_queue(self):
        nes = self.system("nes", 40)
        gb = [self.game("gb", f"Qg{i}", links=100 - i, on_device=True) for i in range(4)]
        self.assertEqual(self.headliners("gb"), set(gb))
        order = self.order()
        self.assertLess(order.index(nes[5]), order.index(gb[-1]))

    def test_arcade_sets_of_one_game_ask_for_one_article(self):
        for i in range(5):
            self.game("arcade", "Q1", links=40, title="Galaga")
        self.game("arcade", "Q2", links=5, title="Bosconian")
        self.game("nes", "Q1", links=40, title="Galaga")  # the same item on another system
        self.assertEqual(self.order(), ["Galaga", "Bosconian"])

    def test_arcade_sets_count_as_one_game_for_fame(self):
        for i in range(30):
            self.game("arcade", "Q1", links=50, title="Galaga")
        others = [self.game("arcade", f"Q{i}", links=20 - i) for i in range(2, 12)]
        # 11 games, not 40 files: two headliners.
        self.assertEqual(self.headliners("arcade"), {"Galaga", others[0]})

    def test_without_sitelinks_nothing_is_a_headliner(self):
        # A catalogue read before sitelinks were stored has 0 for every game.
        psx = self.system("psx", 20)
        a = self.game("nes", "Qa", links=0, title="A")
        b = self.game("gb", "Qb", links=0, title="B")
        pinned = self.game("nes", "Qp", links=0, title="Pinned", in_catalog=False)
        self.assertEqual(self.headliners("nes") | self.headliners("gb"), set())
        self.assertEqual(self.order()[:5], psx[:3] + [a, b])
        self.assertGreater(self.order().index(pinned), self.order().index(a))

    def test_a_game_the_catalogue_lacks_comes_last_in_its_system(self):
        nes = self.system("nes", 3)
        pinned = self.game("nes", "Qpinned", links=0, title="Pinned", in_catalog=False)
        self.assertEqual(self.order(), nes + [pinned])

    def test_system_order(self):
        self.system("nes", 3)
        self.system("gb", 5)
        self.assertEqual(history.system_order(self.store, ["nes", "gb", "psx"]), ["gb", "nes", "psx"])
        self.store.set_setting("first_systems", ["psx", "nes", "snes"])
        self.assertEqual(history.system_order(self.store, ["nes", "gb", "psx"]), ["psx", "nes", "gb"])

    def test_sync_reads_catalogues_in_system_order(self):
        self.system("nes", 5)
        self.system("gb", 3)
        self.assertEqual(self.catalogues_read(), ["nes", "gb"])
        self.store.set_setting("first_systems", ["gb"])
        self.store.run("UPDATE catalog_state SET fetched_at = 0")
        self.assertEqual(self.catalogues_read(), ["gb", "nes"])

    def catalogues_read(self):
        asked = []

        class Wiki:
            def json(self, url, params=None, data=None, retry=None):
                if "query" in params:
                    asked.extend(sid for sid in ("nes", "gb") if all(
                        f"wd:{q} " in params["query"] for q in systems.get(sid).platforms))
                    return {"results": {"bindings": []}}
                return {"entities": {}}

        history.sync(self.store, Wiki())
        return asked



class CatalogDaysTest(unittest.TestCase):
    """Release days in the catalogue, and the games released on a given day."""

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)

    def add(self, system, qid, released, links, kind="", label=None):
        self.store.run("INSERT INTO catalog(system, qid, label, year, released, links, kind) "
                       "VALUES(?,?,?,?,?,?,?)",
                       (system, qid, label or qid, int(released[:4]) if released else None,
                        released, links, kind))

    def on_day(self, month, day, **kw):
        return [r["qid"] for r in history.catalog_on_day(self.store, month, day, **kw)]

    def test_refresh_catalog_stores_the_release_day(self):
        class Wiki:
            def json(self, url, params=None, data=None, retry=None):
                return {"results": {"bindings": [
                    {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "label": {"value": "Day"},
                     "year": {"value": "1986"}, "dates": {"value": "1986-02-21/11"}},
                    {"item": {"value": "http://www.wikidata.org/entity/Q2"}, "label": {"value": "Year"},
                     "year": {"value": "1987"}, "dates": {"value": "1987-01-01/9"}},
                ]}}
        history.refresh_catalog(self.store, Wiki(), "nes")
        rows = {r["qid"]: r["released"] for r in self.store.all("SELECT qid, released FROM catalog")}
        self.assertEqual(rows, {"Q1": "1986-02-21", "Q2": ""})

    def test_an_empty_answer_leaves_the_catalogue_there(self):
        self.add("nes", "Q1", "1985-09-13", 80)
        self.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('nes', 5, 1)")

        class Wiki:
            def json(self, *a, **kw):
                return {"results": {"bindings": []}}
        with self.assertRaises(client.WikiError):
            history.refresh_catalog(self.store, Wiki(), "nes", since=9)
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM catalog")["n"], 1)

    def test_articles_kept_with_a_boxs_title_are_mended_once(self):
        self.store.run("INSERT INTO articles(title, lead, sections, words, fetched_at, checked_at) VALUES('A', ?, ?, 9, 1, 1)",
                       ("<p>A game.</p>", '[{"title": "Reception", "level": 2, "html": "<p>Reception <p>Warm.</p>"}]'))
        history.settle_articles(self.store)
        a = self.store.one("SELECT * FROM articles")
        self.assertEqual((a["sections"], a["words"]), ('[{"title": "Reception", "level": 2, "html": "<p>Warm.</p>"}]', 3))

    def test_a_match_that_says_the_same_is_not_written_again(self):
        self.add("nes", "Q1", "1985-09-13", 80, label="Comet Garden")
        self.store.run("UPDATE catalog SET aliases='[\"Comet Garden\"]'")
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                       "VALUES('k', 'lib', 'nes', 'nes', 'k', 'Comet Garden', 'comet garden', 1, 1)")
        history.match_system(self.store, "nes")
        self.store.run("UPDATE matches SET matched_at=1")
        history.match_system(self.store, "nes")
        self.assertEqual(self.store.one("SELECT qid, matched_at FROM matches"), {"qid": "Q1", "matched_at": 1.0})

    def test_a_file_that_matched_nothing_is_tried_again_when_the_names_move(self):
        class Wiki:
            name = "Comet Garden DX"

            def json(self, url, params=None, data=None, retry=None):
                if "?places" in params.get("query", "") or "?hidden" in params.get("query", ""):
                    return {"results": {"bindings": []}}
                if "query" in params:
                    return {"results": {"bindings": [
                        {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "label": {"value": self.name},
                         "year": {"value": "1985"}, "dates": {"value": "1985-06-14/11"}}]}}
                return {"entities": {}}
        wiki = Wiki()
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                       "VALUES('k', 'lib', 'nes', 'nes', 'k', 'Orbit', 'orbit', 1, 1)")

        def matched():
            history.sync(self.store, wiki, ["nes"])
            return self.store.one("SELECT qid FROM matches")["qid"]
        self.assertIsNone(matched())
        c = corrections.save(self.store, "nes", "name", "Q1", "Orbit")["correction"]
        self.assertEqual(matched(), "Q1")
        corrections.undo(self.store, c["id"])
        self.assertIsNone(matched())
        # A line of a file imported keeps its own day, which may be before that of one you made since.
        day = lambda back: time.strftime("%Y-%m-%d", time.gmtime(time.time() - back * 86400))
        line = lambda name, back: "\t".join(["nes", "name", "Q1", name, "", "", day(back)])
        corrections.save(self.store, "nes", "year", "Q1", "1986")
        for name, back in (("Garden", 30), ("Orbit", 20)):
            corrections.import_text(self.store, corrections.LIST_HEADER + "\n" + line(name, back) + "\n")
            self.assertEqual(matched(), {"Garden": None, "Orbit": "Q1"}[name])
        corrections.undo(self.store, self.store.one("SELECT id FROM corrections WHERE kind = 'name'")["id"])
        self.assertIsNone(matched())
        wiki.name = "Orbit"
        self.store.run("UPDATE catalog_state SET reread = 1")  # an update asks for more of it, and its age stays
        self.assertEqual(matched(), "Q1")

    def test_on_day_ranks_by_fame_then_age_then_name(self):
        self.add("nes", "Q1", "1985-09-13", links=80, label="Super Mario Bros.")
        self.add("arcade", "Q1", "1985-09-13", links=80, label="Super Mario Bros.")
        self.add("snes", "Q2", "1993-09-13", links=40, label="Aero the Acro-Bat")
        # Three with 5 links: the oldest first, then by name. Their qids sort
        # the other way round from both.
        self.add("gb", "Q3", "1990-09-13", links=5, label="Zoda's Revenge")
        self.add("nes", "Q4", "1990-09-13", links=5, label="Mighty Final Fight")
        self.add("nes", "Q5", "1987-09-13", links=5, label="Wizards & Warriors")
        rows = history.catalog_on_day(self.store, 9, 13)
        self.assertEqual([(r["qid"], r["released"]) for r in rows],
                         [("Q1", "1985-09-13"), ("Q2", "1993-09-13"), ("Q5", "1987-09-13"),
                          ("Q4", "1990-09-13"), ("Q3", "1990-09-13")])
        self.assertEqual(rows[0], {"qid": "Q1", "label": "Super Mario Bros.", "released": "1985-09-13",
                                   "year": 1985, "enwiki": None, "links": 80, "systems": ["arcade", "nes"]})
        self.assertEqual(self.on_day(9, 13, limit=2), ["Q1", "Q2"])
        self.assertEqual(self.on_day(9, 13, limit=0), [])

    def test_on_day_leaves_out_what_is_not_a_release_and_other_days(self):
        self.add("nes", "Qgame", "1985-09-13", links=1)
        for kind in ("hack", "homebrew", "bootleg", "unreleased", "accessory"):
            self.add("nes", f"Q{kind}", "1990-09-13", links=99, kind=kind)
        self.add("nes", "Qother_day", "1985-09-14", links=99)
        self.add("nes", "Qother_month", "1985-10-13", links=99)
        self.add("nes", "Qno_day", "", links=99)
        self.assertEqual(self.on_day(9, 13), ["Qgame"])

    def test_on_day_takes_every_real_day(self):
        self.add("nes", "Q31", "1991-10-31", links=1)
        self.add("nes", "Q1", "1991-01-01", links=1)
        self.assertEqual(self.on_day(10, 31), ["Q31"])
        self.assertEqual(self.on_day(1, 1), ["Q1"])
        for month, day in ((0, 1), (13, 1), (1, 0), (1, 32), (4, 31), (2, 30)):
            with self.assertRaises(ValueError, msg=(month, day)):
                history.catalog_on_day(self.store, month, day)

    def test_29_february_shows_on_28_february_in_other_years(self):
        self.add("nes", "Qleap", "1992-02-29", links=9)
        self.add("nes", "Q28", "1993-02-28", links=1)
        self.assertEqual(self.on_day(2, 29), ["Qleap"])
        self.assertEqual(self.on_day(2, 28), ["Q28"])
        self.assertEqual(self.on_day(2, 28, year=2024), ["Q28"])
        self.assertEqual(self.on_day(2, 28, year=2026), ["Qleap", "Q28"])
        self.assertEqual(self.on_day(3, 1, year=2026), [])



def local(day: str, hour: int = 12) -> float:
    """A moment on that day in the server's time zone."""
    d = datetime.date.fromisoformat(day)
    return time.mktime((d.year, d.month, d.day, hour, 0, 0, 0, 0, -1))


def days_from_today(n: int) -> datetime.date:
    return datetime.date.fromisoformat(client._day(time.time())) + datetime.timedelta(days=n)


class DayWiki:
    """Wikidata and Wikipedia for a sync: a catalogue of `games` ((qid, label, released, links)),
    credits for any item with its label as its article, and the same article for every title.
    Notes each request in `asked`, in order."""

    FIX = Path(__file__).parent / "fixtures" / "tennis-for-two.html"

    def __init__(self, games):
        self.games = games
        self.asked = []

    def json(self, url, params=None, data=None, retry=None):
        if "query.wikidata.org" in url and ("?places" in params["query"] or "?hidden" in params["query"]):
            return {"results": {"bindings": []}}  # the catalogue's other names and hidden games: part of its read
        if "query.wikidata.org" in url:
            self.asked.append(("catalogue",))
            return {"results": {"bindings": [
                {"item": {"value": f"http://www.wikidata.org/entity/{q}"}, "label": {"value": label},
                 "year": {"value": released[:4]}, "dates": {"value": f"{released}/11"},
                 "article": {"value": f"https://en.wikipedia.org/wiki/{label.replace(' ', '_')}"},
                 "sitelinks": {"value": str(links)}} for q, label, released, links in self.games]}}
        if params.get("action") == "wbgetentities":
            ids = params["ids"].split("|")
            self.asked.append(("credits", ids))
            names = {q: label for q, label, *_ in self.games}
            return {"entities": {q: {"id": q, "labels": {"en": {"value": names.get(q, q)}},
                                     "sitelinks": {"enwiki": {"title": names.get(q, q)}}, "claims": {}}
                                 for q in ids}}
        if params.get("action") == "query":
            titles = params["titles"].split("|")
            self.asked.append(("revisions", titles))
            return {"query": {"pages": [{"title": t, "lastrevid": 1} for t in titles]}}
        raise AssertionError(url)

    def get(self, url, params=None, accept=None, data=None):
        title = urllib.parse.unquote(url.rsplit("/page/", 1)[1].rsplit("/html", 1)[0]).replace("_", " ")
        self.asked.append(("article", title))
        return self.FIX.read_bytes(), {"content-revision-id": "1"}


class OnThisDayTest(unittest.TestCase):
    """The games released today and the next two days, read before the rest, every day."""

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)

    def add(self, qid, released, links, system="nes", label=None):
        self.store.run("INSERT INTO catalog(system, qid, label, year, released, links, enwiki) "
                       "VALUES(?,?,?,?,?,?,?)", (system, qid, label or qid, int(released[:4]), released, links,
                                                 label or qid))

    def days(self, now):
        return sorted({r["day"] for r in history.on_this_day(self.store, now)})

    def test_the_window_is_today_and_the_next_two_days(self):
        self.assertEqual([d.isoformat() for d in history.today_window(local("2026-06-10"))],
                         ["2026-06-10", "2026-06-11", "2026-06-12"])
        # Midnight in the server's time zone, the boundary the Wikimedia ceiling counts by.
        self.assertEqual(history.today_window(local("2026-06-10", hour=0))[0].isoformat(), "2026-06-10")
        self.assertEqual(history.today_window(local("2026-06-09", hour=23))[0].isoformat(), "2026-06-09")
        self.assertEqual(history.today_window(local("2026-06-10"))[0].isoformat(),
                         client._day(local("2026-06-10")))

    def test_the_window_wraps_the_year(self):
        for day, qid in (("1985-12-30", "Qdec30"), ("1991-12-31", "Qdec31"), ("1990-01-01", "Qjan1"),
                         ("1993-01-02", "Qjan2"), ("1994-01-03", "Qjan3")):
            self.add(qid, day, links=5)
        rows = history.on_this_day(self.store, local("2026-12-31"))
        self.assertEqual([(r["qid"], r["day"]) for r in rows],
                         [("Qdec31", "2026-12-31"), ("Qjan1", "2027-01-01"), ("Qjan2", "2027-01-02")])

    def test_29_february_has_a_day_every_year(self):
        self.add("Qleap", "1992-02-29", links=9)
        self.add("Q28", "1993-02-28", links=1)
        self.add("Qmar1", "1994-03-01", links=1)
        # Not a leap year: the 29th's games come with the 28th's.
        rows = history.on_this_day(self.store, local("2027-02-27"))
        self.assertEqual([(r["qid"], r["day"]) for r in rows],
                         [("Qleap", "2027-02-28"), ("Q28", "2027-02-28"), ("Qmar1", "2027-03-01")])
        # A leap year: the 29th is a day of its own.
        rows = history.on_this_day(self.store, local("2028-02-28"))
        self.assertEqual([(r["qid"], r["day"]) for r in rows],
                         [("Q28", "2028-02-28"), ("Qleap", "2028-02-29"), ("Qmar1", "2028-03-01")])
        self.assertEqual([r["qid"] for r in history.on_this_day(self.store, local("2027-03-01"))], ["Qmar1"])

    def test_each_day_keeps_its_best_known_games_up_to_the_cap(self):
        n = history.TODAY_GAMES + 10
        for i in range(n):
            self.add(f"Qa{i}", "1990-06-10", links=i)  # today
            self.add(f"Qb{i}", "1990-06-11", links=100 + i)  # tomorrow: better known, still after today
        self.add("Qa0", "1990-06-10", links=0, system="gb")  # on two systems: one game
        rows = history.on_this_day(self.store, local("2026-06-10"))
        self.assertEqual(len(rows), 2 * history.TODAY_GAMES)
        today = [r["qid"] for r in rows if r["day"] == "2026-06-10"]
        self.assertEqual(rows[:history.TODAY_GAMES], [r for r in rows if r["day"] == "2026-06-10"])
        self.assertEqual(today, [f"Qa{i}" for i in range(n - 1, n - 1 - history.TODAY_GAMES, -1)])
        self.assertEqual(history.TODAY_GAMES, 40)

    def library(self, *games):
        """Library games on the NES, each pinned to its item."""
        for n, qid in enumerate(games):
            key = f"lib/nes/{n}"
            self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, "
                           "seen_at) VALUES(?, 'lib', 'nes', 'nes', ?, ?, ?, 1, 1)", (key, str(n), qid, qid))
            history.pin(self.store, key, qid)

    def test_the_first_sync_reads_the_games_on_this_day_before_the_rest(self):
        # Pin a mid-month date so month-end / Jan 1 never triggers wikidata.release_day's placeholder filter.
        today, tomorrow, later, elsewhen = "1992-06-10", "1992-06-11", "1992-06-13", "1992-06-20"
        wiki = DayWiki([("Q1", "Owned", elsewhen, 99), ("Q2", "Today", today, 50),
                        ("Q3", "Tomorrow", tomorrow, 90), ("Q4", "Faint", today, 10), ("Q5", "Later", later, 99)])
        self.library("Q1")
        read = []
        with mock.patch("time.time", return_value=local("2026-06-10")):
            history.sync(self.store, wiki, then=lambda: read.append(len(wiki.asked)))
        self.assertEqual(wiki.asked, [
            ("catalogue",),
            ("credits", ["Q2", "Q4", "Q3"]),  # one batch, today's first, best known first
            ("article", "Today"), ("article", "Faint"), ("article", "Tomorrow"),
            ("credits", ["Q1"]), ("article", "Owned")])  # then the library, in its fame order
        self.assertEqual(read, [5])  # the pictures are asked for once these are read
        # A game you don't have keeps what was read, as an opened page does.
        self.assertTrue(self.store.one("SELECT 1 AS x FROM articles WHERE title = 'Tomorrow'"))

    def test_the_places_go_to_games_discover_can_show(self):
        today = local("2026-06-10")
        for i in range(history.TODAY_GAMES + 5):
            self.add(f"Q{1000 + i}", "1990-06-10", links=1000 - i, system="arcade")
        self.add("Q1", "1990-06-10", links=5)
        self.add("Q2", "1990-06-10", links=900)
        self.add("Q3", "1990-06-10", links=800)
        self.add("Q3", "1990-06-10", links=800, system="snes")  # Japan-only on the NES alone
        self.add("Q4", "1990-06-10", links=700)
        s = self.store
        s.set_setting("quiet_systems", ["arcade"])
        s.run("INSERT INTO not_interested(qid, at) VALUES('Q2', 0)")
        s.many("INSERT INTO boxart(system, qid, repo, name, japan) VALUES(?, ?, 'r', 'n.png', ?)",
               [("nes", "Q3", 1), ("snes", "Q3", 0), ("nes", "Q4", 1)])
        self.library("Q1003")  # a game you have counts, whatever its system's switch says
        rows = {r["qid"]: r for r in history.on_this_day(s, today)}
        self.assertEqual(sorted(rows), ["Q1", "Q1003", "Q3"])
        self.assertEqual(rows["Q3"]["systems"], ["snes"])  # its pictures come from where it shows
        self.assertEqual(rows["Q1003"]["systems"], ["arcade"])
        s.set_setting("other_languages", True)
        self.assertIn("Q4", [r["qid"] for r in history.on_this_day(s, today)])
        # The cap counts only games that pass: switch the arcade back on and it fills the day.
        s.set_setting("quiet_systems", [])
        rows = history.on_this_day(s, today)
        self.assertEqual(len(rows), history.TODAY_GAMES)
        self.assertNotIn("Q2", [r["qid"] for r in rows])

    def test_a_dead_article_is_asked_for_once_a_window(self):
        today = f"1992-{days_from_today(0):%m-%d}"
        wiki = DayWiki([("Q2", "Today", today, 50)])
        self.add("Q2", today, 50, label="Today")

        def dead(url, params=None, accept=None, data=None):
            wiki.asked.append(("article", "Today"))
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        wiki.get = dead
        history.read_on_this_day(self.store, wiki)
        self.assertEqual(wiki.asked, [("credits", ["Q2"]), ("article", "Today")])
        # A day on, the day-1 retry is due, but the window has tried it: no request, nothing due.
        self.store.run("UPDATE wiki_failures SET retry_at = retry_at - ?", (history.DAY + 1,))
        self.assertTrue(history.failed_recently(self.store, "article", "Today") is False)
        self.assertFalse(history.on_this_day_due(self.store))
        history.read_on_this_day(self.store, wiki)
        self.assertEqual(len(wiki.asked), 2)
        # Once the window has passed, it may be asked again (next year, as its day comes round).
        self.store.run("UPDATE wiki_failures SET retry_at = retry_at - ?", (3 * history.DAY,))
        self.assertTrue(history.on_this_day_due(self.store))

    def test_trouble_starting_the_pictures_does_not_stop_the_sync(self):
        today = "1992-06-10"
        wiki = DayWiki([("Q1", "Owned", "1990-01-01", 99),
                        ("Q2", "Today", today, 50)])
        self.library("Q1")

        def broken():
            raise RuntimeError("no art lane")
        with mock.patch("time.time", return_value=local("2026-06-10")):
            report = history.sync(self.store, wiki, then=broken)
        self.assertEqual(report["articles"]["fetched"], 1)  # the library's article, read after
        self.assertTrue(any("no art lane" in e["message"] for e in self.store.events()))

    def test_what_is_fresh_is_not_read_again(self):
        today = f"1992-{days_from_today(0):%m-%d}"
        wiki = DayWiki([("Q2", "Today", today, 50), ("Q4", "Faint", today, 10)])
        self.add("Q2", today, 50, label="Today")
        self.add("Q4", today, 10, label="Faint")
        self.assertTrue(history.on_this_day_due(self.store))
        history.read_on_this_day(self.store, wiki)
        self.assertEqual(len(wiki.asked), 3)
        self.assertFalse(history.on_this_day_due(self.store))
        wiki.asked.clear()
        self.assertEqual(history.read_on_this_day(self.store, wiki), {"facts": 0, "articles": {
            "new": 0, "changed": 0, "fetched": 0, "failed": 0}})
        self.assertEqual(wiki.asked, [])
        # A year on, still nothing: what was read is read again only on a refresh.
        self.store.run("UPDATE articles SET checked_at = ?", (time.time() - 365 * history.DAY,))
        self.store.run("UPDATE items SET fetched_at = ?", (time.time() - 365 * history.DAY,))
        self.assertFalse(history.on_this_day_due(self.store))
        history.read_on_this_day(self.store, wiki)
        self.assertEqual(wiki.asked, [])

    def test_nothing_on_these_days_asks_nothing(self):
        wiki = DayWiki([])
        self.add("Q6", f"1992-{days_from_today(5):%m-%d}", 50)
        self.assertFalse(history.on_this_day_due(self.store))
        self.assertEqual(history.read_on_this_day(self.store, wiki), {"facts": 0, "articles": {}})
        self.assertEqual(wiki.asked, [])


class CatalogDaysMigrationTest(unittest.TestCase):
    """An install from before release days reads each catalogue again, once,
    without its box art being listed again."""

    WEEK_AGO = time.time() - 7 * history.DAY
    OLD_ROWS = f"""
        INSERT INTO catalog(system, qid, label, year, links) VALUES('nes', 'Q1', 'Old', 1985, 7);
        INSERT INTO catalog_state VALUES('nes', {WEEK_AGO}, 1), ('gb', {WEEK_AGO}, 0);
        INSERT INTO boxart_state VALUES('nes', {WEEK_AGO + 60}, 1);
        INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at)
            VALUES('lib/nes/a', 'lib', 'nes', 'nes', 'a', 'A', 'A', 1, 1),
                  ('lib/gb/b', 'lib', 'gb', 'gb', 'b', 'B', 'B', 1, 1);
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "liner-notes.db"
        # The schema as it was before release days.
        old = SCHEMA
        for table, column in (("catalog", "released"), ("catalog_state", "reread")):
            start = old.index(f"CREATE TABLE IF NOT EXISTS {table} (")
            line = old.index(f"    {column} ", start)
            old = old[:line].rstrip().rstrip(",") + "\n" + old[old.index("\n", line) + 1:]
        db = sqlite3.connect(self.path)
        db.executescript(old + self.OLD_ROWS)
        self.assertNotIn("released", {r[1] for r in db.execute("PRAGMA table_info(catalog)")})
        self.assertNotIn("reread", {r[1] for r in db.execute("PRAGMA table_info(catalog_state)")})
        db.close()

    def catalogues_read(self, store):
        asked = []

        class Wiki:
            def json(self, url, params=None, data=None, retry=None):
                if "query" in params and ("?places" in params["query"] or "?hidden" in params["query"]):
                    return {"results": {"bindings": []}}
                if "query" in params:
                    asked.extend(sid for sid in ("nes", "gb") if all(
                        f"wd:{q} " in params["query"] for q in systems.get(sid).platforms))
                    return {"results": {"bindings": [
                        {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "label": {"value": "Old"},
                         "year": {"value": "1985"}, "dates": {"value": "1985-06-14/11"}}]}}
                return {"entities": {}}
        history.sync(store, Wiki())
        return sorted(asked)

    def state(self, store):
        return {r["system"]: (r["fetched_at"], r["reread"]) for r in store.all("SELECT * FROM catalog_state")}

    def test_the_column_is_added_and_the_old_rows_kept(self):
        store = Store(self.path)
        row = store.one("SELECT label, year, links, released FROM catalog WHERE qid='Q1'")
        self.assertEqual(row, {"label": "Old", "year": 1985, "links": 7, "released": ""})

    def test_every_catalogue_is_read_again_once(self):
        store = Store(self.path)
        self.assertEqual(self.state(store), {"nes": (self.WEEK_AGO, 1), "gb": (self.WEEK_AGO, 1)})
        self.assertEqual(self.catalogues_read(store), ["gb", "nes"])
        self.assertEqual(store.one("SELECT released FROM catalog WHERE system='nes'")["released"], "1985-06-14")
        # The read keeps each catalogue's age, so the monthly read stays due when it was.
        self.assertEqual(self.state(store), {"nes": (self.WEEK_AGO, 0), "gb": (self.WEEK_AGO, 0)})
        # Opening the database again marks nothing, and the next sync reads nothing.
        store = Store(self.path)
        self.assertEqual(self.state(store), {"nes": (self.WEEK_AGO, 0), "gb": (self.WEEK_AGO, 0)})
        self.assertEqual(self.catalogues_read(store), [])

    def test_a_new_catalogue_query_reads_each_again_once(self):
        store = Store(self.path)
        self.catalogues_read(store)
        history.settle_catalogues(store)  # read by the query before CATALOG_READING
        self.assertEqual(self.state(store), {"nes": (self.WEEK_AGO, 1), "gb": (self.WEEK_AGO, 1)})
        self.assertEqual(self.catalogues_read(store), ["gb", "nes"])
        self.assertEqual(self.state(store), {"nes": (self.WEEK_AGO, 0), "gb": (self.WEEK_AGO, 0)})  # ages kept
        history.settle_catalogues(store)
        self.assertEqual(self.catalogues_read(store), [])  # once

    def test_the_read_again_does_not_list_box_art_again(self):
        store = Store(self.path)
        self.catalogues_read(store)

        def fetch(*a, **kw):
            raise AssertionError("box art listed again")
        self.assertEqual(boxart.refresh(store, "nes", fetch=fetch), 1)

    def test_a_catalogue_due_anyway_counts_the_read_as_its_monthly_one(self):
        store = Store(self.path)
        store.run("UPDATE catalog_state SET fetched_at = 0 WHERE system = 'gb'")
        before = time.time()
        self.catalogues_read(store)
        state = self.state(store)
        self.assertEqual(state["nes"], (self.WEEK_AGO, 0))
        self.assertGreaterEqual(state["gb"][0], before)
        self.assertEqual(state["gb"][1], 0)

    def test_marking_and_column_are_committed_together(self):
        real = sqlite3.connect

        def failing_at(fragment):
            class Failing(sqlite3.Connection):
                def execute(self, sql, *args):
                    if fragment in sql:
                        raise sqlite3.OperationalError("disk I/O error")
                    return super().execute(sql, *args)
            return lambda *a, **kw: real(*a, factory=Failing, **kw)

        for fragment in ("SET reread = 1", "ADD COLUMN released"):
            with mock.patch("linernotes.store.sqlite3.connect", failing_at(fragment)):
                with self.assertRaises(sqlite3.OperationalError):
                    Store(self.path)
            db = real(self.path)
            self.assertNotIn("released", {r[1] for r in db.execute("PRAGMA table_info(catalog)")}, fragment)
            db.close()
        store = Store(self.path)
        self.assertEqual(self.state(store), {"nes": (self.WEEK_AGO, 1), "gb": (self.WEEK_AGO, 1)})

    def test_a_new_database_has_nothing_to_read_again(self):
        path = self.path.with_name("new.db")
        store = Store(path)
        store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('nes', ?, 0)", (self.WEEK_AGO,))
        store = Store(path)
        self.assertEqual(self.state(store), {"nes": (self.WEEK_AGO, 0)})


class CatalogNamesMigrationTest(unittest.TestCase):
    """An install from before the catalogue's other names reads each catalogue again, once, and
    joins libretro-database's names to it again."""

    WEEK_AGO = time.time() - 7 * history.DAY

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "liner-notes.db"
        old = SCHEMA
        for column in ("others", "places"):
            start = old.index("CREATE TABLE IF NOT EXISTS catalog (")
            line = old.index(f"    {column} ", start)
            old = old[:line] + old[old.index("\n", line) + 1:]
        db = sqlite3.connect(self.path)
        db.executescript(old + f"""
            INSERT INTO catalog(system, qid, label, year) VALUES('nes', 'Q1', 'Old', 1985);
            INSERT INTO catalog_state VALUES('nes', {self.WEEK_AGO}, 1, 0);
            INSERT INTO known_state VALUES('nes', {self.WEEK_AGO}, 0, {self.WEEK_AGO + 60});
            INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at)
                VALUES('lib/nes/a', 'lib', 'nes', 'nes', 'a', 'A', 'A', 1, 1);
        """)
        self.assertNotIn("others", {r[1] for r in db.execute("PRAGMA table_info(catalog)")})
        db.close()

    def test_read_again_and_joined_again(self):
        store = Store(self.path)
        self.assertEqual(store.one("SELECT reread FROM catalog_state")["reread"], 1)
        self.assertFalse(names.due(store, "nes"))  # the names wait for the catalogue

        class Wiki:
            def json(self, url, params=None, data=None, retry=None):
                if "query" not in params:
                    return {"entities": {}}
                if "?places" in params["query"]:
                    return {"results": {"bindings": [
                        {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "others": {"value": "Vieux"}},
                        {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "places": {"value": "Q17"}}]}}
                return {"results": {"bindings": [
                    {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "label": {"value": "Old"},
                     "year": {"value": "1985"}}]}}
        history.sync(store, Wiki(), ["nes"])
        row = store.one("SELECT others, places FROM catalog WHERE qid = 'Q1'")
        self.assertEqual(row, {"others": '["Vieux"]', "places": "Q17"})
        self.assertEqual(store.one("SELECT fetched_at, reread FROM catalog_state"),
                         {"fetched_at": self.WEEK_AGO, "reread": 0})  # its age kept
        self.assertTrue(names.due(store, "nes"))  # joined again, by the new names
        self.assertEqual(Store(self.path).one("SELECT reread FROM catalog_state")["reread"], 0)  # once


class FakeStop:
    """A job's stop event that records its waits instead of sleeping."""

    def __init__(self, stop_after: int | None = None):
        self.waits = []
        self.stop_after = stop_after

    def is_set(self):
        return self.stop_after is not None and len(self.waits) >= self.stop_after

    def wait(self, seconds):
        self.waits.append(seconds)
        return self.is_set()


class DailyCeilingTest(unittest.TestCase):
    """A sync that uses up the day's requests waits for the next day and goes on."""

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                       "VALUES('lib/gb/a', 'lib', 'gb', 'gb', 'a', 'A', 'A', 1, 1)")

    def wiki(self, spent: int):
        """Answers like an empty catalogue, after refusing `spent` times for the day."""
        test = self

        class Wiki:
            asked = 0

            def json(self, url, params=None, data=None, retry=None):
                Wiki.asked += 1
                if Wiki.asked <= spent:
                    raise client.Spent("daily limit", time.time() + 3600)
                return {"results": {"bindings": []}}
        return Wiki()

    def test_the_sync_waits_for_tomorrow_then_goes_on(self):
        stop = FakeStop()
        wiki = self.wiki(spent=1)
        report = history.sync(self.store, wiki, ["gb"], stop=stop)
        self.assertEqual(report["systems"]["gb"]["catalogue"], 0)
        self.assertEqual(len(stop.waits), 1)
        self.assertAlmostEqual(stop.waits[0], 3600, delta=60)
        self.assertEqual(wiki.asked, 2)
        self.assertIn("daily limit", self.store.events()[0]["message"])

    def test_stopping_while_it_waits_ends_the_sync(self):
        with self.assertRaises(history.Stopped):
            history.sync(self.store, self.wiki(spent=5), ["gb"], stop=FakeStop(stop_after=1))

    def test_a_forced_sync_does_not_read_its_catalogues_again_after_the_wait(self):
        self.store.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
                       "VALUES('lib/nes/b', 'lib', 'nes', 'nes', 'b', 'B', 'B', 1, 1), "
                       "('lib/nes/c', 'lib', 'nes', 'nes', 'c', 'C', 'C', 1, 1)")
        asked = []

        class Wiki:
            def json(self, url, params=None, data=None, retry=None):
                sid = next(s for s in ("nes", "gb") if all(
                    f"wd:{q} " in params["query"] for q in systems.get(s).platforms))
                asked.append(sid)
                if asked == ["nes", "gb"]:  # the day ends at the second catalogue
                    raise client.Spent("daily limit", time.time() + 3600)
                return {"results": {"bindings": []}}
        history.sync(self.store, Wiki(), ["nes", "gb"], stop=FakeStop(), force_catalog=True)
        self.assertEqual(asked, ["nes", "gb", "gb"])

    def test_without_a_stop_event_it_says_so_instead(self):
        with self.assertRaises(client.Spent):
            history.sync(self.store, self.wiki(spent=1), ["gb"])


class Wiki:
    """Wikidata and Wikipedia as history.py reads them, counting each kind of request."""

    def __init__(self, revs=None):
        self.asked = {"catalog": [], "describe": [], "revisions": [], "fetch": []}
        self.revs = revs or {}  # title -> revision Wikipedia has now

    def patch(self, test):
        for mod, name, fn in ((history.wikidata, "catalog", self.catalog), (history.wikidata, "describe", self.describe),
                              (history.wikipedia, "revisions", self.revisions), (history.wikipedia, "fetch", self.fetch)):
            p = mock.patch.object(mod, name, fn)
            p.start()
            test.addCleanup(p.stop)
        return self

    def catalog(self, client, platforms):
        self.asked["catalog"].append(next(s for s in ("nes", "gb") if set(platforms) == set(systems.get(s).platforms)))
        return []

    def describe(self, client, qids, known=frozenset()):
        self.asked["describe"].extend(qids)
        return ({q: {"label": q, "description": "", "enwiki": f"Article {q}", "facts": {}, "identifiers": {}}
                 for q in qids}, {})

    def revisions(self, client, titles):
        self.asked["revisions"].extend(titles)
        return {t: self.revs.get(t, 1) for t in titles}

    def fetch(self, client, title):
        self.asked["fetch"].append(title)
        return {"revid": self.revs.get(title, 1), "lead": "", "sections": [], "words": 1}


class ReadOnceTest(unittest.TestCase):
    """The sync reads only what was never read; a refresh reads again what it covers."""

    LONG_AGO = time.time() - 400 * history.DAY

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store._memory.close)
        self.wiki = Wiki().patch(self)
        self.n = 0

    def game(self, system, qid, read=True):
        """A library game matched to `qid`; `read`: its credits, article and catalogue long ago."""
        self.n += 1
        s = self.store
        key = f"lib/{system}/{self.n}"
        s.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at) "
              "VALUES(?,?,?,?,?,?,?,?,?)", (key, "lib", system, system, str(self.n), qid, qid, 1, 1))
        s.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?,?,'pinned',1)", (key, qid))
        s.run("INSERT OR REPLACE INTO catalog(system, qid, label, aliases, enwiki) VALUES(?,?,?,'[]',?)",
              (system, qid, qid, f"Article {qid}"))
        s.run("INSERT OR REPLACE INTO catalog_state(system, fetched_at, count, reread) VALUES(?,?,1,0)",
              (system, self.LONG_AGO))
        if read:
            self.read(qid)
        return key

    def read(self, qid, at=None):
        at = at or self.LONG_AGO
        self.store.run("INSERT OR REPLACE INTO items(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,'{}',?)",
                       (qid, qid, f"Article {qid}", at))
        self.store.run("INSERT OR REPLACE INTO articles(title, revid, fetched_at, checked_at) VALUES(?,1,?,?)",
                       (f"Article {qid}", at, at))

    def test_the_sync_reads_nothing_again_however_old(self):
        self.game("nes", "Q1")
        self.game("gb", "Q2")
        report = history.sync(self.store, object())
        self.assertEqual(self.wiki.asked, {"catalog": [], "describe": [], "revisions": [], "fetch": []})
        self.assertEqual(report["articles"], {"new": 0, "changed": 0, "fetched": 0, "failed": 0})

    def test_the_sync_reads_new_games_once(self):
        self.game("nes", "Q1")
        self.game("nes", "Q3", read=False)
        history.sync(self.store, object())
        self.assertEqual((self.wiki.asked["describe"], self.wiki.asked["fetch"]), (["Q3"], ["Article Q3"]))
        history.sync(self.store, object())
        self.assertEqual(len(self.wiki.asked["describe"]), 1)

    def test_a_catalogue_never_read_is_read(self):
        self.game("nes", "Q1")
        self.store.run("DELETE FROM catalog_state")
        history.sync(self.store, object())
        self.assertEqual(self.wiki.asked["catalog"], ["nes"])

    def test_opening_a_page_still_reads_an_old_game_again(self):
        self.game("nes", "Q1")
        history.refresh_item(self.store, object(), "Q1")
        self.assertEqual((self.wiki.asked["describe"], self.wiki.asked["revisions"]), (["Q1"], ["Article Q1"]))
        self.assertEqual(self.wiki.asked["fetch"], [])  # unchanged: not downloaded again
        history.refresh_item(self.store, object(), "Q1")  # fresh now
        self.assertEqual(len(self.wiki.asked["describe"]), 1)

    def test_refreshing_one_game_reads_it_whatever_its_age(self):
        self.game("nes", "Q1")
        self.read("Q1", at=time.time() - 60)
        self.wiki.revs["Article Q1"] = 2
        history.refresh_item(self.store, object(), "Q1", since=time.time())
        self.assertEqual(self.wiki.asked["describe"], ["Q1"])
        self.assertEqual(self.wiki.asked["fetch"], ["Article Q1"])  # its revision moved

    def test_refreshing_the_library_reads_credits_and_only_changed_articles(self):
        self.game("nes", "Q1")
        self.game("gb", "Q2")
        self.wiki.revs["Article Q2"] = 5
        report = history.refresh(self.store, object(), "library", time.time())
        self.assertEqual(sorted(self.wiki.asked["describe"]), ["Q1", "Q2"])
        self.assertEqual(sorted(self.wiki.asked["revisions"]), ["Article Q1", "Article Q2"])
        self.assertEqual(self.wiki.asked["fetch"], ["Article Q2"])
        self.assertEqual(self.wiki.asked["catalog"], [])  # the library alone reads no catalogue
        self.assertEqual(report["articles"]["changed"], 1)

    def test_a_system_covers_its_games_and_the_pages_read_for_those_you_dont_have(self):
        self.game("nes", "Q1")
        self.game("gb", "Q2")
        self.store.run("INSERT INTO catalog(system, qid, label, aliases) VALUES('nes', 'Q9', 'Q9', '[]')")
        self.read("Q9")  # a game you don't have, whose page was opened
        self.assertEqual(sorted(history.scope_qids(self.store, "system", "nes")), ["Q1", "Q9"])
        self.assertEqual(sorted(history.scope_qids(self.store, "library")), ["Q1", "Q2"])
        self.assertEqual(sorted(history.scope_qids(self.store, "all")), ["Q1", "Q2", "Q9"])
        history.refresh(self.store, object(), "system", time.time(), "nes")
        self.assertEqual(self.wiki.asked["catalog"], ["nes"])
        self.assertEqual(sorted(self.wiki.asked["describe"]), ["Q1", "Q9"])
        with self.assertRaises(ValueError):
            history.scope_qids(self.store, "everything")

    def test_a_refresh_stopped_part_way_carries_on_from_there(self):
        for i in range(1, 4):
            self.game("nes", f"Q{i}")
        since = time.time()
        self.assertEqual(history.refreshed(self.store, history.scope_qids(self.store, "library"), since), 0)
        self.read("Q2", at=since + 1)  # read again before it stopped
        history.refresh(self.store, object(), "library", since)
        self.assertEqual(sorted(self.wiki.asked["describe"]), ["Q1", "Q3"])
        self.assertEqual(sorted(self.wiki.asked["revisions"]), ["Article Q1", "Article Q3"])
        self.assertEqual(history.refreshed(self.store, history.scope_qids(self.store, "library"), since), 3)

    def test_read_at_is_the_older_of_credits_and_article(self):
        self.assertIsNone(history.read_at(None, None))
        self.assertEqual(history.read_at({"fetched_at": 20}, {"checked_at": 10}), 10)
        self.assertEqual(history.read_at({"fetched_at": 20}, None), 20)


if __name__ == "__main__":
    unittest.main()
