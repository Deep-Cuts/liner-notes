import json
import tempfile
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import boxart, history, library
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.wiki import wikidata
from test_app import FakeWiki, claim
from test_library import make_library

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32 + b"\0\0\0\0IEND\xaeB`\x82"


class ParseTest(unittest.TestCase):
    def test_no_intro_names_only(self):
        self.assertEqual(boxart.parse("Tin Knight II (USA, Europe) (Rev 1).png"),
                         {"title": "Tin Knight II", "regions": ["USA", "Europe"], "tags": ["Rev 1"]})
        for skip in ("Tin Knight (1990-01-17)(Acme)(JP)[b].png",  # TOSEC
                     "Tin Knight (USA) [b].png",
                     "Tin Knight (USA) (Proto).png",
                     "Tin Knight (USA) (Beta 2).png",
                     "Tin Knight (Asia) (Unl).png",
                     "Tin Knight (World) (Aftermarket) (Homebrew).png",
                     "Tin Knight.png"):
            self.assertIsNone(boxart.parse(skip), skip)

    def test_catalogue_reads_rank_and_kind(self):
        class Client:
            def json(self, url, params=None, retry=None):
                return {"results": {"bindings": [
                    {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "label": {"value": "Lantern Moth"},
                     "names": {"value": "LM\u001fLantern Moth"}, "sitelinks": {"value": "12"}},
                    {"item": {"value": "http://www.wikidata.org/entity/Q2"}, "names": {"value": "Moth Hack"},
                     "kind": {"value": "http://www.wikidata.org/entity/Q64139617"}}]}}
        items = wikidata.catalog(Client(), ["Q186437"])
        self.assertEqual(items[0]["names"], ["Lantern Moth", "LM"])  # the label leads, whatever order aliases come in
        self.assertEqual((items[0]["links"], items[0]["kind"]), (12, ""))
        self.assertEqual((items[1]["links"], items[1]["kind"]), (0, "hack"))

    def test_assign_prefers_usa_and_marks_japan_only(self):
        catalog = [{"qid": "Q1", "names": ["Tin Knight II"], "year": 1991},
                   {"qid": "Q2", "names": ["Hollow Family"], "year": 1992},
                   {"qid": "Q3", "names": ["Blockfall"], "year": 1989}]
        got = boxart.assign(catalog, [
            ("Repo", "Tin Knight II (Japan).png"), ("Repo", "Tin Knight II (USA).png"),
            ("Repo", "Tin Knight II (Europe).png"), ("Repo", "Hollow Family (Japan).png"),
            ("Repo", "Hollow Family (Japan) (Rev 1).png"), ("Repo", "Blockfall (USA) (Proto).png")])
        self.assertEqual(got["Q1"], {"repo": "Repo", "name": "Tin Knight II (USA).png", "japan": False,
                                     "regions": {"Japan": ("Repo", "Tin Knight II (Japan).png"),
                                                 "USA": ("Repo", "Tin Knight II (USA).png"),
                                                 "Europe": ("Repo", "Tin Knight II (Europe).png")}})
        self.assertEqual(got["Q2"], {"repo": "Repo", "name": "Hollow Family (Japan).png", "japan": True,
                                     "regions": {}})  # one cover: nothing to set side by side
        self.assertNotIn("Q3", got)  # only a prototype


class MissingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        library.save(self.svc.store, "lib", root / "lib")
        history.sync(self.svc.store, FakeWiki(), ["gb"])  # owns Q100 and Q200
        st = self.svc.store
        for qid, label, links, kind in (("Q301", "Lantern Moth", 30, ""), ("Q302", "Tin Knight", 5, ""),
                                        ("Q303", "Moth Hack", 50, "hack"), ("Q304", "Hollow Family", 9, "")):
            st.run("INSERT INTO catalog(system, qid, label, aliases, year, enwiki, links, kind) "
                   "VALUES('gb', ?, ?, ?, 1990, NULL, ?, ?)", (qid, label, json.dumps([label]), links, kind))
        self.fetched = []

        def fetch(url):
            self.fetched.append(url)
            return {"tree": [{"path": n, "type": "blob"} for n in (
                "Lantern Moth (USA).png", "Hollow Family (Japan).png", "Moth Hack (USA).png")]}
        self.svc.boxart_fetch = fetch
        self.svc.boxart_bytes = lambda url: self.fetched.append(url) or PNG

    def tearDown(self):
        self.tmp.cleanup()

    def names(self, **kw):
        return [g["name"] for g in self.svc.missing("gb", **kw)["games"]]

    def test_best_known_first_without_hacks_or_japan_only(self):
        self.assertEqual(self.svc.refresh_boxart(["gb"]), {"gb": 3})
        self.assertEqual(self.names(), ["Lantern Moth", "Tin Knight"])
        self.assertEqual(self.names(covers_only=True), ["Lantern Moth"])
        self.assertEqual(self.svc.missing_counts()["gb"], 2)
        self.svc.update_settings({"other_languages": True})
        self.assertEqual(self.names(), ["Lantern Moth", "Hollow Family", "Tin Knight"])
        self.assertEqual(self.names(sort="name"), ["Hollow Family", "Lantern Moth", "Tin Knight"])
        self.assertEqual(self.svc.refresh_boxart(["gb"]), {"gb": 3})  # a month apart: no second call
        self.assertEqual(len(self.fetched), 1)

    def test_a_second_repository_without_box_art_is_skipped(self):
        import urllib.error
        from unittest import mock
        fetch = self.svc.boxart_fetch

        def jaguar_cd(url):
            if "Second" in url:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return fetch(url)
        with mock.patch.dict(boxart.REPOS, {"gb": ("Nintendo_-_Game_Boy", "Second")}):
            self.assertEqual(boxart.refresh(self.svc.store, "gb", jaguar_cd), 3)

    def test_systems_take_turns_and_can_be_switched_off(self):
        self.svc.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('nes', 1, 1)")
        self.svc.store.run("INSERT INTO catalog(system, qid, label, aliases, links) "
                           "VALUES('nes', 'Q401', 'Orbit Relay', '[\"Orbit Relay\"]', 3)")
        every = lambda **kw: [g["name"] for g in self.svc.missing(**kw)["games"]]
        self.assertEqual(every(), ["Lantern Moth", "Orbit Relay", "Hollow Family", "Tin Knight"])
        self.assertEqual(every(sort="known"), ["Lantern Moth", "Hollow Family", "Tin Knight", "Orbit Relay"])
        self.svc.update_settings({"suggest": {"gb": False}})
        self.assertEqual(every(), ["Orbit Relay"])
        self.assertEqual(self.names(), ["Lantern Moth", "Hollow Family", "Tin Knight"])  # its own page lists all
        self.assertEqual({x["id"]: x["on"] for x in self.svc.settings()["suggest_systems"]}, {"gb": False, "nes": True})
        self.svc.update_settings({"suggest": {"gb": True, "nope": False}})
        self.assertEqual(self.svc.store.setting("quiet_systems"), [])

    def test_not_interested_and_back(self):
        self.svc.not_interested("Q301")
        self.assertEqual(self.names(), ["Hollow Family", "Tin Knight"])  # no box art read yet: nothing is Japan-only
        self.assertEqual(self.svc.settings()["not_interested"], 1)
        self.svc.update_settings({"clear_not_interested": True})
        self.assertEqual(self.names()[0], "Lantern Moth")
        with self.assertRaises(ValueError):
            self.svc.not_interested("../etc")

    def test_cover_is_fetched_once_and_kept(self):
        self.svc.refresh_boxart(["gb"])
        card = self.svc.missing("gb")["games"][0]
        self.assertEqual(card["box"], boxart.version("Lantern Moth (USA).png"))
        p = self.svc.boxart_image("gb", "Q301")
        self.assertEqual(p.read_bytes(), PNG)
        self.assertEqual(self.fetched[-1], "https://raw.githubusercontent.com/libretro-thumbnails/"
                         "Nintendo_-_Game_Boy/master/Named_Boxarts/Lantern%20Moth%20%28USA%29.png")
        self.assertEqual(self.svc.boxart_image("gb", "Q301"), p)
        self.assertEqual(len(self.fetched), 2)  # the list, then one picture
        self.assertIsNone(self.svc.boxart_image("gb", "Q302"))  # no cover known
        self.assertIsNone(self.svc.boxart_image("gb", "x/../../etc"))

    def test_covers_around_the_world(self):
        fetch = self.svc.boxart_fetch

        def more(url):
            doc = fetch(url)
            doc["tree"] += [{"path": "Lantern Moth (Japan).png", "type": "blob"},
                            {"path": "Lantern Moth - Hikari no Ga (Japan) (Rev 1).png", "type": "blob"}]
            return doc
        self.svc.boxart_fetch = more
        self.svc.refresh_boxart(["gb"])
        self.assertEqual(boxart.regions(self.svc.store, "gb", "Q301"),
                         [{"region": "Japan", "title": "Lantern Moth"}, {"region": "USA", "title": "Lantern Moth"}])
        self.assertEqual(boxart.regions(self.svc.store, "gb", "Q304"), [])  # Japan alone
        key = "lib/gb/Comet Garden (World).gb"
        self.svc.store.run("UPDATE matches SET qid = 'Q301' WHERE key = ?", (key,))
        c = self.svc.covers(key)
        self.assertEqual([r["region"] for r in c["regions"]], ["Japan", "USA"])
        self.assertEqual(c["regions"][0]["url"], "/media/box?system=gb&qid=Q301&region=Japan")
        p = self.svc.boxart_image("gb", "Q301", "Japan")
        self.assertEqual(p.read_bytes(), PNG)
        self.assertTrue(self.fetched[-1].endswith("Named_Boxarts/Lantern%20Moth%20%28Japan%29.png"))
        self.assertNotEqual(p, self.svc.boxart_image("gb", "Q301"))  # kept apart from the cover the page leads with
        self.assertIsNone(self.svc.boxart_image("gb", "Q301", "Mars"))
        self.assertEqual(self.svc.covers("lib/gb/nope.gb"), {"regions": []})

    def test_an_older_database_lists_the_names_again_for_the_regions(self):
        from linernotes.store import Store
        st = self.svc.store
        st.run("INSERT OR REPLACE INTO boxart_state(system, fetched_at, count) VALUES('gb', 99, 3)")
        st.run("DROP TABLE boxart_regions")
        Store(st.path)
        self.assertEqual(st.one("SELECT fetched_at FROM boxart_state WHERE system = 'gb'")["fetched_at"], 0)

    def test_cover_through_symlinks(self):
        self.svc.refresh_boxart(["gb"])
        links = {"USA": b"Lantern Moth (Europe).png\n", "Europe": b"../Named_Boxarts/Lantern Moth (World).png"}
        self.svc.boxart_bytes = lambda url: self.fetched.append(url) or next(
            (v for k, v in links.items() if f"%28{k}%29" in url), PNG)
        self.assertEqual(self.svc.boxart_image("gb", "Q301").read_bytes(), PNG)
        self.assertTrue(self.fetched[-1].endswith("/master/Named_Boxarts/Lantern%20Moth%20%28World%29.png"))

    def test_a_missing_cover_is_remembered(self):
        import urllib.error
        self.svc.refresh_boxart(["gb"])

        def gone(url):
            self.fetched.append(url)
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        self.svc.boxart_bytes = gone
        self.assertIsNone(self.svc.boxart_image("gb", "Q301"))
        self.assertIsNone(self.svc.boxart_image("gb", "Q301"))
        self.assertEqual(len(self.fetched), 2)  # the list, then one try
        self.svc.boxart_bytes = lambda url: self.fetched.append(url) or b"../../../etc/passwd"
        self.assertIsNone(self.svc.boxart_image("gb", "Q304"))  # a link out of the repository

    def test_requests_show_on_the_card(self):
        st = self.svc.store
        st.run("INSERT INTO requests(system, title, qid, state, progress, created_at, updated_at) "
               "VALUES('gb', 'Lantern Moth', 'Q301', 'downloading', 42, 0, 0)")
        card = self.svc.missing("gb")["games"][0]
        self.assertEqual(card["request"], {"id": 1, "state": "wanted", "progress": 42, "detail": ""})  # no plugin
        claim(self.svc, {"downloading": "downloading"})
        card = self.svc.missing("gb")["games"][0]
        self.assertEqual(card["request"], {"id": 1, "state": "downloading", "progress": 42, "detail": "",
                                           "label": "downloading"})
        home = self.svc.home()
        self.assertEqual(home["missing"]["total"], 3)


if __name__ == "__main__":
    unittest.main()
