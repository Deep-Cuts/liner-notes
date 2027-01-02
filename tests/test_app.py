import base64
import contextlib
import gzip
import http.client
import io
import json
import re
import shutil
import subprocess
import tempfile
import time
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import app, follow, history, library, plugins, storage
from linernotes.wiki import wikidata
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.web import server
from linernotes.wiki import client as wclient
from test_library import make_library
from test_art import GB, PNG, FakeGitHub, raw
from test_history import DayWiki

FIX = Path(__file__).parent / "fixtures"


def claim(svc, states):
    """A plugin that claims these request states, as a plugin's register would."""
    host = plugins.Host(svc, "fake", Path("."))
    host.requests(states, cancel=lambda r: None, fields=lambda r: {"system": r["system"]})
    svc.plugins.loaded["fake"] = host


class FakeWiki:
    """Answers the three kinds of request a sync makes, from fixtures."""

    def __init__(self):
        self.requests = []

    def json(self, url, params=None, data=None, retry=None):
        self.requests.append((url, params))
        if "query.wikidata.org" in url:
            return {"results": {"bindings": [
                {"item": {"value": "http://www.wikidata.org/entity/Q100"},
                 "names": {"value": "Comet Garden\u001fComet Garden DX"}, "year": {"value": "2019"},
                 "article": {"value": "https://en.wikipedia.org/wiki/Tennis_for_Two"}},
                {"item": {"value": "http://www.wikidata.org/entity/Q200"},
                 "names": {"value": "The Orbit"}, "year": {"value": "1990"}}]}}
        if params.get("action") == "wbgetentities":
            ents = {}
            for q in params["ids"].split("|"):
                ents[q] = {"id": q, "labels": {"en": {"value": f"Label {q}"}},
                           "sitelinks": {"enwiki": {"title": "Tennis for Two"}} if q == "Q100" else {},
                           "claims": {"P287": [{"rank": "normal", "mainsnak": {"datavalue": {
                               "type": "wikibase-entityid", "value": {"id": "Q7"}}}}]} if q == "Q100" else {}}
            return {"entities": ents}
        if params.get("action") == "query":
            return {"query": {"pages": [{"title": t, "lastrevid": 1369467010}
                                        for t in params["titles"].split("|")]}}
        raise AssertionError(url)

    def get(self, url, params=None, accept=None, data=None):
        self.requests.append((url, params))
        return (FIX / "tennis-for-two.html").read_bytes(), {"content-revision-id": "1369467010"}


class FakeNow(FakeWiki):
    """A client for reads a person waits on: counts them, and can hold one open."""

    def __init__(self):
        super().__init__()
        self.gate = wclient.Gate()
        self.asked_now = 0
        self.go = threading.Event()
        self.go.set()

    def interactive(self, patience=None):
        self.asked_now += 1
        self.patience = patience
        return self

    def json(self, url, params=None, data=None, retry=None):
        self.go.wait(5)
        return super().json(url, params, data, retry)


class DayNow(DayWiki):
    """DayWiki behind a gate, as the service's client: can hold a request open."""

    def __init__(self, games):
        super().__init__(games)
        self.gate = wclient.Gate()
        self.requests = 0  # the sync's log line counts them
        self.go = threading.Event()
        self.go.set()

    def interactive(self, patience=None):
        return self

    def json(self, url, params=None, data=None, retry=None):
        self.go.wait(5)
        return super().json(url, params, data, retry)


def wait_for(svc, name, timeout=5.0):
    """Wait for the newest job of that name to end."""
    deadline = time.monotonic() + timeout
    while True:
        job = max((j for j in svc.jobs.list() if j["name"] == name), key=lambda j: j["id"], default=None)
        if job and job["state"] not in ("queued", "running"):
            return job
        if time.monotonic() > deadline:
            raise AssertionError(f"{name} did not finish")
        time.sleep(0.01)


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0)
        self.svc = Service(self.cfg)
        library.save(self.svc.store, "lib", root / "lib")

    def tearDown(self):
        self.tmp.cleanup()

    def sync(self):
        fake = FakeWiki()
        report = history.sync(self.svc.store, fake, ["gb"])
        return fake, report

    def test_cards_say_which_devices_hold_a_game(self):
        key = "lib/gb/Comet Garden (World).gb"
        for name in ("Pocket", "Shelf"):
            d = self.svc.save_device({"name": name, "host": "192.0.2.10"})
            self.svc.store.run("INSERT INTO device_files(device_id, system, path, folder, game_key) "
                               "VALUES(?, 'gb', 'Comet Garden (World).gb', 'gb', ?)", (d["id"], key))
        cards = {c["key"]: c for c in self.svc.games(system="gb")["games"]}
        self.assertEqual(cards[key]["on"], 2)
        self.assertEqual(sorted(cards[key]["on_names"].split(", ")), ["Pocket", "Shelf"])
        self.assertEqual(cards["lib/gb/Orbit, The (USA).gb"]["on"], 0)
        # The on-devices page: any device, or one.
        self.assertEqual([c["key"] for c in self.svc.games(device="all")["games"]], [key])
        self.assertEqual(self.svc.games(device=str(d["id"]))["total"], 1)
        self.assertEqual(self.svc.games(device="999")["total"], 0)
        summary = self.svc.home()["on_devices"]
        self.assertEqual(summary["games"], 1)
        self.assertEqual([x["games"] for x in summary["devices"]], [1, 1])

    def test_scan_finds_games_on_a_second_card_and_removes_them_there(self):
        key = "lib/gb/Comet Garden (World).gb"
        d = self.svc.save_device({"name": "Pocket", "host": "192.0.2.10"})
        removed = []

        class Fake:
            def scan(self, device):
                return [{"folder": "gb", "path": "Comet Garden (World).gb", "dir": False, "size": 1,
                         "root": "/media/NO_LABEL/roms"},
                        {"folder": "gb", "path": "Orbit, The (USA).gb", "dir": False, "size": 1,
                         "root": "/media/NO_LABEL/roms"},
                        {"folder": "gb", "path": "Orbit, The (USA).gb", "dir": False, "size": 1,
                         "root": ""}]

            def remove(self, device, *args, **kw):
                removed.append(kw["root"])

            def disconnect(self, device):
                pass
        self.svc.knulli = Fake()
        self.svc.scan_device(d["id"])
        wait_for(self.svc, f"scan:{d['id']}")
        rows = {r["path"]: r["root"] for r in self.svc.store.all("SELECT path, root FROM device_files")}
        # On both cards: kept as the one in the device's own ROM folder.
        self.assertEqual(rows, {"Comet Garden (World).gb": "/media/NO_LABEL/roms",
                                "Orbit, The (USA).gb": ""})
        self.assertEqual(self.svc.games(device=str(d["id"]))["total"], 2)
        self.svc.remove_from_device(key, d["id"])
        wait_for(self.svc, f"remove:{d['id']}:{key}")
        self.assertEqual(removed, ["/media/NO_LABEL/roms"])

    def test_a_sync_that_found_nothing_ranks_nothing_again(self):
        ranked = []
        real = self.svc.rerank
        self.svc.rerank = lambda *a, **kw: ranked.append(1) or real(*a, **kw)
        self.sync()
        self.svc.settle_ranks()
        self.svc.settle_ranks()
        self.assertEqual(len(ranked), 1)
        library.save(self.svc.store, "lib", Path(self.tmp.name) / "lib")
        self.svc.settle_ranks()
        self.assertEqual(len(ranked), 1)  # the same files
        (Path(self.tmp.name) / "lib" / "gb" / "Lantern Moth (USA).gb").write_bytes(b"\0" * 64)
        library.save(self.svc.store, "lib", Path(self.tmp.name) / "lib")
        self.svc.settle_ranks()
        self.assertEqual(len(ranked), 2)
        follow.set_picked(self.svc.store, ["snes"])  # with no library, the games of these are ranked
        self.svc.settle_ranks()
        self.assertEqual(len(ranked), 3)
        self.svc.store.run("INSERT OR REPLACE INTO boxart_state(system, fetched_at, count) VALUES('gb', 5, 1)")
        self.svc.settle_ranks()  # covers from one country make an import
        self.assertEqual(len(ranked), 4)

    def test_devices_count_games_on_each_card(self):
        d = self.svc.save_device({"name": "Pocket", "host": "192.0.2.10"})
        self.svc.save_card({"id": "353154b245d0250f", "name": "oldies bonus card"})
        disks = [{"path": "/userdata/roms", "main": True, "size": 10, "used": 1, "free": 9, "card": None},
                 {"path": "/media/NO_LABEL", "main": False, "size": 10, "used": 9, "free": 1,
                  "card": {"id": "353154b245d0250f", "name": "oldies bonus card", "hue": 140, "capacity": 0}}]
        self.svc.store.run("UPDATE devices SET status=? WHERE id=?",
                           (json.dumps({"online": True, "disks": disks}), d["id"]))
        self.svc.store.many("INSERT INTO device_files(device_id, system, path, folder, root) VALUES(?,?,?,?,?)",
                            [(d["id"], "gb", "a.gb", "gb", ""), (d["id"], "gb", "b.gb", "gb", "/media/NO_LABEL/roms"),
                             (d["id"], "nes", "c.nes", "nes", "/media/NO_LABEL/roms")])
        got = next(x for x in self.svc.devices() if x["id"] == d["id"])["status"]["disks"]
        self.assertEqual([(x["games"], x["known"]) for x in got], [(1, False), (2, True)])

    def test_cards_carry_a_rank_and_stamp_only_when_matched(self):
        st = self.svc.store
        key = "lib/gb/Comet Garden (World).gb"
        st.many("INSERT INTO catalog(system, qid, label, links) VALUES('gb', ?, ?, ?)",
                [(f"Q{i}", f"Game {i}", i) for i in range(1, 41)])
        history.pin(st, key, "Q40")
        st.run("INSERT INTO items(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,?,?)",
               ("Q40", "Comet Garden", "", json.dumps({"facts": {"P577": [
                   {"date": "1985-05-01", "platform": "Q192851"},
                   {"date": "1990-05-01", "platform": "Q186437"}]}}), time.time()))
        self.svc.rerank()
        cards = {c["key"]: c for c in self.svc.games(system="gb")["games"]}
        comet = cards[key]
        self.assertEqual((comet["rank"], comet["rank_label"]), (5, "V Canon"))
        self.assertEqual((comet["stamp"], comet["stamp_label"]), ("port", "Port"))
        self.assertEqual(comet["stamp_reason"], "earlier 1985 arcade release")
        orbit = cards["lib/gb/Orbit, The (USA).gb"]  # no Wikidata match: no crest, no stamp
        self.assertIsNone(orbit["rank"])
        self.assertIsNone(orbit["stamp"])
        # Filters and the rank order.
        self.assertEqual([c["key"] for c in self.svc.games(stamp="port")["games"]], [key])
        self.assertEqual(self.svc.games(stamp="cult")["total"], 0)
        self.assertEqual(self.svc.games(system="gb", sort="rank")["games"][0]["key"], key)
        self.assertEqual(self.svc.games(tier=5)["total"], 1)
        # Games you don't have carry them too, and the best ranked come first.
        want = self.svc.missing("gb", sort="rank")["games"]
        self.assertEqual(want[0]["qid"], "Q39")
        self.assertEqual(want[0]["rank"], 5)
        # The game page explains them, and a stamp can be chosen by hand.
        g = self.svc.game(key)
        self.assertTrue(g["rank_reason"].startswith("Ranked V (Canon) for Game Boy"))
        self.assertIsNone(g["stamp_chosen"])
        self.svc.set_stamp(key, "cult")
        self.assertEqual((self.svc.game(key)["stamp"], self.svc.game(key)["stamp_chosen"]), ("cult", "cult"))
        self.svc.set_stamp(key, "none")
        self.assertIsNone(self.svc.game(key)["stamp"])
        self.svc.set_stamp(key, "auto")
        self.assertEqual(self.svc.game(key)["stamp"], "port")
        with self.assertRaises(ValueError):
            self.svc.set_stamp(key, "gold")
        history.pin(st, "lib/gb/Orbit, The (USA).gb", None)
        with self.assertRaises(ValueError):
            self.svc.set_stamp("lib/gb/Orbit, The (USA).gb", "cult")

    def test_device_password_is_kept_and_never_shown(self):
        d = self.svc.save_device({"name": "Pocket", "host": "192.0.2.10", "password": "linux"})
        row = lambda: self.svc.store.one("SELECT password FROM devices WHERE id=?", (d["id"],))["password"]
        self.assertEqual(row(), "linux")
        listed = self.svc.devices()[0]
        self.assertNotIn("password", listed)
        self.assertTrue(listed["has_password"])
        # Saving the form again with the field empty keeps it.
        self.svc.save_device({"name": "Pocket 2", "host": "192.0.2.10", "password": ""}, d["id"])
        self.assertEqual(row(), "linux")
        self.svc.save_device({"name": "Pocket", "host": "192.0.2.10", "password": "new"}, d["id"])
        self.assertEqual(row(), "new")
        self.svc.save_device({"name": "Pocket", "host": "192.0.2.10", "forget_password": "on"}, d["id"])
        self.assertEqual(row(), "")
        self.assertFalse(self.svc.devices()[0]["has_password"])
        with self.assertRaises(ValueError):
            self.svc.save_device({"name": "P", "host": "192.0.2.10", "password": "a\nb"})

    def test_sync_then_game_page(self):
        fake, report = self.sync()
        self.assertEqual(report["systems"]["gb"]["matched"], 2)
        self.assertEqual(report["articles"]["fetched"], 1)
        g = self.svc.game("lib/gb/Comet Garden (World).gb")
        self.assertEqual(g["match"]["qid"], "Q100")
        self.assertEqual(g["article"]["title"], "Tennis for Two")
        self.assertEqual(g["article"]["revid"], 1369467010)
        self.assertEqual(g["facts"][0]["label"], "Designed by")
        self.assertTrue(any(l["label"] == "Wikipedia" for l in g["links"]))
        home = self.svc.home()
        self.assertNotIn("heroes", home)
        card = next(g for s in home["shelves"] for g in s["games"] if g["name"] == "Comet Garden")
        self.assertEqual(card["short"], "GB")
        self.assertIn("developer", card)
        self.assertIn("blurb", card)
        self.assertEqual(home["systems"][0]["id"], "gb")  # the most games first
        b = self.svc.badges()
        self.assertEqual({k: b[k] for k in ("requests", "devices", "setup")},
                         {"requests": 0, "devices": 0, "setup": True})  # a new install

    def test_home_shelves_show_a_game_on_two_systems_once(self):
        st = self.svc.store
        row = st.one("SELECT * FROM games WHERE name='Comet Garden'")
        row.update(key="lib/nes/Comet Garden (USA).nes", folder="nes", system="nes",
                   path="Comet Garden (USA).nes", name="Comet garden")
        st.run(f"INSERT INTO games ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
               tuple(row.values()))
        recent = next(s for s in self.svc.home()["shelves"] if s["id"] == "recent")["games"]
        comets = [g for g in recent if g["name"].lower() == "comet garden"]
        self.assertEqual(len(comets), 1)
        self.assertEqual(len(comets[0]["also"]), 1)
        self.assertNotIn(comets[0]["system_name"], comets[0]["also"])
        self.assertEqual([g["also"] for g in recent if g is not comets[0]], [[]] * (len(recent) - 1))

    def test_game_page_says_what_has_been_read(self):
        key = "lib/gb/Comet Garden (World).gb"
        store = self.svc.store
        g = self.svc.game(key)
        self.assertEqual(g["history"], {"matched": False, "facts_fetched": False,
                                        "article_fetched": False, "article_failed": False, "read_at": None})
        self.assertIsNone(g["match"]["enwiki"])
        # Matched from the catalogue, credits not read yet: the catalogue knows the article.
        store.run("INSERT INTO catalog(system, qid, label, enwiki) VALUES('gb', 'Q100', 'Comet Garden', 'Comet Garden')")
        history.pin(store, key, "Q100")
        g = self.svc.game(key)
        self.assertTrue(g["history"]["matched"])
        self.assertFalse(g["history"]["facts_fetched"])
        self.assertEqual(g["match"]["enwiki"], "Comet Garden")
        # Credits read, article not yet.
        store.run("INSERT INTO items(qid, label, description, enwiki, facts, fetched_at) VALUES(?,?,?,?,?,?)",
                  ("Q100", "Comet Garden", "2019 video game", "Comet Garden", "{}", time.time()))
        g = self.svc.game(key)
        self.assertTrue(g["history"]["facts_fetched"])
        self.assertFalse(g["history"]["article_fetched"])
        self.assertEqual(g["match"]["enwiki"], "Comet Garden")
        history.record_failure(store, "article", "Comet Garden", RuntimeError("timeout"))
        self.assertTrue(self.svc.game(key)["history"]["article_failed"])

    def reading_now(self):
        """Matched, nothing read yet, a contact set, and a fake Wikimedia behind the gate."""
        key = "lib/gb/Comet Garden (World).gb"
        self.svc.store.set_setting("contact", "ops@example.org")
        history.pin(self.svc.store, key, "Q100")
        fake = FakeNow()
        self.svc.client = lambda: fake
        return key, fake

    def test_opening_a_game_reads_its_history_once(self):
        key, fake = self.reading_now()
        fake.go.clear()  # keep the read going while the page is opened again
        self.assertTrue(self.svc.game(key)["fetching"])
        self.assertTrue(self.svc.game(key)["fetching"])
        self.assertEqual(len([j for j in self.svc.jobs.list() if j["key"] == "qid:Q100"]), 1)
        job = next(j for j in self.svc.jobs.list() if j["key"] == "qid:Q100")
        self.assertEqual(job["lane"], "wiki-now")
        fake.go.set()
        self.assertEqual(wait_for(self.svc, job["name"])["state"], "done")
        g = self.svc.game(key)
        self.assertFalse(g["fetching"])
        self.assertEqual(g["article"]["title"], "Tennis for Two")
        # The open is remembered, so the next sync reads this game early.
        self.assertTrue(self.svc.store.one("SELECT 1 AS x FROM opened WHERE key=?", (key,)))
        self.assertEqual(fake.asked_now, 1)
        self.assertEqual(len(self.svc.jobs.list()), 1)

    def test_pages_loaded_at_once_share_one_read(self):
        key, fake = self.reading_now()
        fake.go.clear()
        start = threading.Barrier(8)
        seen = []

        def load():
            start.wait(5)
            seen.append(self.svc.game(key)["fetching"])
        threads = [threading.Thread(target=load) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(seen, [True] * 8)
        self.assertEqual([j["name"] for j in self.svc.jobs.list()], ["open:qid:Q100"])
        fake.go.set()
        wait_for(self.svc, "open:qid:Q100")

    def test_pages_left_behind_are_not_read(self):
        key, fake = self.reading_now()
        others = [r["key"] for r in self.svc.store.all(
            "SELECT key FROM games WHERE key<>? ORDER BY key LIMIT 2", (key,))]
        for n, k in enumerate(others):
            history.pin(self.svc.store, k, f"Q{300 + n}")
        fake.go.clear()  # the first read is still going while the person moves on
        with mock.patch.object(app, "OPEN_QUEUED", 1):
            self.assertTrue(self.svc.game(key)["fetching"])
            deadline = time.monotonic() + 5
            while self.svc.jobs.get(self.svc.jobs.pending("qid:Q100", "wiki-now").id).state != "running":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.005)
            for k in others:
                self.assertTrue(self.svc.game(k)["fetching"])
        left, current = others
        self.assertIsNone(self.svc.jobs.pending("qid:Q300", "wiki-now"))  # dropped
        self.assertIsNotNone(self.svc.jobs.pending("qid:Q301", "wiki-now"))
        fake.go.set()
        self.assertEqual(wait_for(self.svc, "open:qid:Q301")["state"], "done")
        self.assertEqual(wait_for(self.svc, "open:qid:Q300")["state"], "stopped")
        # Back on the page that was dropped, it reads after all.
        self.assertTrue(self.svc.game(left)["fetching"])
        wait_for(self.svc, "open:qid:Q300")

    def test_a_read_that_found_nothing_is_not_asked_again_at_once(self):
        key, fake = self.reading_now()
        fake.json = lambda *a, **k: (_ for _ in ()).throw(history.WikiError("HTTP 500"))
        self.assertTrue(self.svc.game(key)["fetching"])
        wait_for(self.svc, "open:qid:Q100")
        self.assertIsNone(self.svc.game(key)["article"])
        self.assertFalse(self.svc.game(key)["fetching"])  # the refresh after it asks nothing
        self.assertEqual(len(self.svc.jobs.list()), 1)

    def test_nothing_is_read_for_a_game_that_needs_nothing(self):
        key, fake = self.reading_now()
        orbit = "lib/gb/Orbit, The (USA).gb"
        history.sync(self.svc.store, FakeWiki(), ["gb"])
        self.assertFalse(self.svc.game(key)["fetching"])  # credits and article are fresh
        self.assertFalse(self.svc.game(orbit)["fetching"])  # fresh credits, no article to read
        history.pin(self.svc.store, orbit, None)
        self.svc.store.run("DELETE FROM items")
        self.assertFalse(self.svc.game(orbit)["fetching"])  # not matched
        fake.gate.close(60, "Wikimedia asked Liner Notes to wait 1 minutes.")
        self.assertFalse(self.svc.game(key)["fetching"])  # the gate is closed: not now
        self.assertEqual(self.svc.jobs.list(), [])
        self.assertEqual(fake.asked_now, 0)

    # -- games you don't have ------------------------------------------------------------------------

    def catalogue(self):
        """Wikidata's Game Boy list: Q100 (whose article is Tennis for Two) and Q200, neither matched yet."""
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases, year, enwiki, links) "
               "VALUES('gb', 'Q100', 'Comet Garden', '[]', 2019, 'Tennis for Two', 12)")
        st.run("INSERT INTO catalog(system, qid, label, aliases, year, links) VALUES('gb', 'Q200', 'The Orbit', '[]', 1990, 3)")
        st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 2)", (time.time(),))

    def reading_items(self):
        """The catalogue, a contact, and a fake Wikimedia behind the gate."""
        self.catalogue()
        self.svc.store.set_setting("contact", "ops@example.org")
        fake = FakeNow()
        self.svc.client = lambda: fake
        return fake

    def test_a_game_you_dont_have_has_a_page(self):
        self.catalogue()
        st = self.svc.store
        g = self.svc.item("gb", "Q200", open_=True)
        self.assertEqual((g["name"], g["year"], g["system_name"], g["qid"]), ("The Orbit", 1990, "Game Boy", "Q200"))
        self.assertEqual(g["history"], {"matched": True, "facts_fetched": False, "article_fetched": False,
                                        "article_failed": False, "read_at": None})
        self.assertIsNone(g["article"])
        self.assertFalse(g["fetching"])  # no contact: nothing is read
        self.assertEqual((g["box"], g["fill"], g["elsewhere"], g["request"]), ("", [], [], None))
        self.assertIn("The Cutting Room Floor", [l["label"] for l in g["further"]["searches"]])
        # Before its article is read, the catalogue's title still leads to it.
        self.assertEqual(self.svc.item("gb", "Q100")["links"][0],
                         {"label": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Tennis_for_Two"})
        # Credits and the article, once read, as a game's page has them.
        history.refresh_item(st, FakeWiki(), "Q100")
        g = self.svc.item("gb", "Q100")
        self.assertEqual(g["name"], "Label Q100")
        self.assertEqual(g["article"]["title"], "Tennis for Two")
        self.assertEqual(g["article"]["revid"], 1369467010)
        self.assertEqual(g["facts"][0]["label"], "Designed by")
        self.assertEqual([l["label"] for l in g["links"]][:2], ["Wikipedia", "Wikidata"])
        self.assertTrue(g["history"]["article_fetched"])
        # Not on this system's list, not a Wikidata id, not a system: no page.
        self.assertIsNone(self.svc.item("gb", "Q300"))
        self.assertIsNone(self.svc.item("gb", "Q1; DROP"))
        self.assertIsNone(self.svc.item("nope", "Q100"))

    def test_a_game_you_dont_have_shows_its_own_systems_request(self):
        self.catalogue()
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases) VALUES('nes', 'Q100', 'Comet Garden', '[]')")
        ask = "INSERT INTO requests(system, title, qid, state, progress, detail, created_at, updated_at) " \
              "VALUES(?, 'Comet Garden', 'Q100', ?, ?, ?, 0, 0)"
        st.run(ask, ("nes", "downloading", 40, "Downloading"))
        st.run(ask, ("gb", "choose", 100, "2 games came in that download: pick one."))
        st.run(ask, ("gb", "cancelled", 0, "Cancelled"))  # the last one, but cancelled: it doesn't count
        claim(self.svc, {"downloading": "downloading", "choose": "pick a file"})  # a plugin's states
        r = self.svc.item("nes", "Q100")["request"]
        self.assertEqual({k: r[k] for k in ("state", "progress", "detail", "label", "ext")},
                         {"state": "downloading", "progress": 40, "detail": "Downloading", "label": "downloading",
                          "ext": {"fake": {"system": "nes"}}})
        self.assertEqual(self.svc.item("gb", "Q100")["request"]["state"], "choose")
        self.assertEqual(self.svc.item_request("gb", "Q100")["request"]["state"], "choose")
        self.assertIsNone(self.svc.item_request("snes", "Q100")["request"])
        # Past the hundred the Requests page lists, it is still found.
        st.many(ask, [("snes", "done", 100, "") for _ in range(120)])
        self.assertEqual(self.svc.item_request("nes", "Q100")["request"]["progress"], 40)
        with self.assertRaises(KeyError):
            self.svc.item_request("gb", "100")

    def test_a_game_you_have_sends_its_page_to_the_games(self):
        self.catalogue()
        st = self.svc.store
        comet = "lib/gb/Comet Garden (World).gb"
        history.pin(st, comet, "Q100")
        self.assertEqual(self.svc.item("gb", "Q100"), {"owned": comet})
        # On another system it is still one you don't have here, and the page says where it is:
        # once per system, however many copies there are.
        st.run("INSERT INTO catalog(system, qid, label, aliases) VALUES('nes', 'Q100', 'Comet Garden', '[]')")
        history.pin(st, "lib/gb/Orbit, The (USA).gb", "Q100")
        g = self.svc.item("nes", "Q100")
        self.assertEqual(g["elsewhere"], [{"key": comet, "name": "Comet Garden", "system": "gb",
                                           "system_name": "Game Boy"}])
        # A hidden game is not one you have.
        st.run("UPDATE games SET hidden=1 WHERE system='gb'")
        self.assertEqual(self.svc.item("gb", "Q100")["qid"], "Q100")
        self.assertEqual(self.svc.item("nes", "Q100")["elsewhere"], [])

    def test_opening_a_game_you_dont_have_reads_its_history_once(self):
        fake = self.reading_items()
        fake.go.clear()  # keep the read going while the page is opened again
        self.assertTrue(self.svc.item("gb", "Q100", open_=True)["fetching"])
        self.assertTrue(self.svc.item("gb", "Q100", open_=True)["fetching"])  # the pending check: no second read
        jobs = self.svc.jobs.list()
        self.assertEqual([(j["name"], j["lane"], j["key"]) for j in jobs],
                         [("open:qid:Q100", "wiki-now", "qid:Q100")])
        fake.go.set()
        self.assertEqual(wait_for(self.svc, "open:qid:Q100")["state"], "done")
        g = self.svc.item("gb", "Q100", open_=True)
        self.assertFalse(g["fetching"])  # fresh now: nothing more to read
        self.assertEqual(g["article"]["title"], "Tennis for Two")
        self.assertEqual(g["name"], "Label Q100")
        self.assertEqual(fake.asked_now, 1)
        self.assertEqual(len(self.svc.jobs.list()), 1)
        # It is not a library game: nothing is marked opened for the sync, which reads only the library.
        self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM opened"))

    def test_a_look_that_is_not_the_page_reads_nothing(self):
        fake = self.reading_items()
        fake.go.clear()
        with mock.patch.object(app, "OPEN_QUEUED", 1):
            comet = "lib/gb/Comet Garden (World).gb"
            history.pin(self.svc.store, comet, "Q300")
            self.assertTrue(self.svc.game(comet)["fetching"])  # a page someone opened
            for qid in ("Q100", "Q200"):  # previews on cards
                self.assertFalse(self.svc.item("gb", qid)["fetching"])
        self.assertEqual([j["name"] for j in self.svc.jobs.list()], ["open:qid:Q300"])  # not pushed out
        # A preview still says when the page's own read is under way.
        self.assertTrue(self.svc.item("gb", "Q100", open_=True)["fetching"])
        self.assertTrue(self.svc.item("gb", "Q100")["fetching"])
        fake.go.set()
        wait_for(self.svc, "open:qid:Q100")
        self.assertEqual(fake.asked_now, 2)

    def test_one_item_is_read_once_on_every_system_and_page(self):
        fake = self.reading_items()
        st = self.svc.store
        for sid in ("nes", "snes", "gba"):
            st.run("INSERT INTO catalog(system, qid, label, aliases, enwiki) "
                   "VALUES(?, 'Q100', 'Comet Garden', '[]', 'Tennis for Two')", (sid,))
        fake.go.clear()  # the first read is still going while the same item is opened elsewhere
        for sid in ("gb", "nes", "snes", "gba"):
            self.assertTrue(self.svc.item(sid, "Q100", open_=True)["fetching"])
        history.pin(st, "lib/gb/Orbit, The (USA).gb", "Q100")  # and a game in the library is that item
        self.assertTrue(self.svc.game("lib/gb/Orbit, The (USA).gb")["fetching"])
        self.assertEqual([j["name"] for j in self.svc.jobs.list()], ["open:qid:Q100"])
        fake.go.set()
        wait_for(self.svc, "open:qid:Q100")
        self.assertEqual(fake.asked_now, 1)
        self.assertEqual(sum(1 for _u, p in fake.requests if p and p.get("action") == "wbgetentities"), 2)
        # A read queued for an item that is fresh by the time it runs asks Wikimedia nothing.
        asked = len(fake.requests)
        history.refresh_item(st, fake, "Q100")
        self.assertEqual(len(fake.requests), asked)

    def test_a_game_you_dont_have_that_read_nothing_is_not_asked_again_at_once(self):
        fake = self.reading_items()
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases, links) VALUES('nes', 'Q200', 'The Orbit', '[]', 3)")
        fake.json = lambda *a, **k: (_ for _ in ()).throw(history.WikiError("HTTP 500"))
        self.assertTrue(self.svc.item("gb", "Q200", open_=True)["fetching"])
        wait_for(self.svc, "open:qid:Q200")
        self.assertFalse(self.svc.item("gb", "Q200", open_=True)["fetching"])  # 15 minutes before it asks again
        self.assertFalse(self.svc.item("nes", "Q200", open_=True)["fetching"])  # on any system
        self.assertEqual(len(self.svc.jobs.list()), 1)
        fake.gate.close(60, "Wikimedia asked Liner Notes to wait 1 minutes.")
        self.assertFalse(self.svc.item("gb", "Q100", open_=True)["fetching"])  # the gate is closed: not now
        self.assertEqual(len(self.svc.jobs.list()), 1)

    def test_the_jobs_line_says_why_a_sync_waits(self):
        key, fake = self.reading_now()
        in_boxart, boxart_done = threading.Event(), threading.Event()

        def boxart_fetch(url):
            in_boxart.set()
            boxart_done.wait(5)
            raise OSError("no network in tests")
        self.svc.boxart_fetch = boxart_fetch
        fake.go.clear()  # the sync's first request is out
        fake.gate.hold(background=600, why="Wikimedia asked for a pause")
        job = self.svc.sync_history(["gb"])
        deadline = time.monotonic() + 5
        while self.svc.jobs.get(job.id).state != "running":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)
        row = self.svc.jobs.get(job.id).view()
        self.assertEqual(row["pause"], "Wikimedia asked for a pause")
        # The time goes out as a moment, for the page to write in the reader's time zone.
        self.assertAlmostEqual(row["pause_until"], time.time() + 600, delta=5)
        fake.go.set()
        # Box art comes from GitHub: not held by Wikimedia's pause, nor by the day's limit.
        fake.gate.day, fake.gate.spent = wclient._day(time.time()), fake.gate.ceiling
        self.assertTrue(in_boxart.wait(5))
        row = self.svc.jobs.get(job.id).view()
        self.assertEqual((row["state"], row["pause"], row["pause_until"]), ("running", "", None))
        boxart_done.set()
        self.assertEqual(wait_for(self.svc, "history")["pause"], "")

    def test_the_client_keeps_its_count_in_the_store(self):
        self.svc.store.set_setting("contact", "ops@example.org")
        self.svc.store.set_setting(wclient.BUDGET_KEY, {"day": "2026-12-11", "spent": 7, "slow_until": 5.0})
        gate = wclient.Gate()
        with mock.patch.object(wclient, "GATE", gate):
            self.svc.client()
        self.assertIs(gate.store, self.svc.store)
        self.assertEqual((gate.day, gate.spent, gate.slow_until), ("2026-12-11", 7, 5.0))

    def test_a_send_to_a_handheld_is_not_a_read(self):
        key, fake = self.reading_now()
        history.sync(self.svc.store, FakeWiki(), ["gb"])  # nothing left to read
        sending = threading.Event()
        self.svc.jobs.submit("device", "transfer:1", "Sending", lambda job: sending.wait(5), key=key)
        self.assertFalse(self.svc.game(key)["fetching"])
        sending.set()
        wait_for(self.svc, "transfer:1")

    def test_a_page_says_so_while_its_pin_is_read(self):
        key, fake = self.reading_now()
        history.sync(self.svc.store, FakeWiki(), ["gb"])  # nothing left to read
        # The pin finds nothing stale and ends at once: hold the lane so it is still queued
        # when the page asks, whatever the machine's speed.
        hold = threading.Event()
        self.svc.jobs.submit(app.NOW_LANE, "hold", "Holding the lane", lambda job: hold.wait(5))
        self.svc.pin(key, "Q100")  # queued to read at once, as a pin always is
        self.assertTrue(self.svc.game(key)["fetching"])  # so the page refreshes when it ends
        hold.set()
        wait_for(self.svc, f"pin:{key}")
        self.assertFalse(self.svc.game(key)["fetching"])

    def test_a_pin_does_not_wait_behind_a_sync(self):
        key, fake = self.reading_now()
        sync_out = threading.Event()
        self.svc.jobs.submit("wiki", "history", "Gathering history", lambda job: sync_out.wait(5))
        self.svc.pin(key, "Q100")
        pin = wait_for(self.svc, f"pin:{key}")
        self.assertEqual((pin["state"], pin["lane"], pin["key"]), ("done", "wiki-now", key))
        self.assertTrue(self.svc.jobs.busy("wiki"))  # the sync is still going
        self.assertEqual(fake.asked_now, 1)
        sync_out.set()
        wait_for(self.svc, "history")  # its last write must land before the folder goes

    def test_searches_are_interactive(self):
        key, fake = self.reading_now()
        fake.json = lambda url, params=None, **k: {"search": [{"id": "Q100", "label": "Comet Garden"}]}
        self.assertEqual(self.svc.candidates(key, "comet")[0]["qid"], "Q100")
        self.assertEqual(fake.asked_now, 1)
        self.assertEqual(fake.patience, wclient.PATIENCE)  # it never holds the page's request long

    # -- stop for now ----------------------------------------------------------------------------------

    # -- refreshing by hand ---------------------------------------------------------------------------

    def miss(self, key, kind="snap", tried_at=None):
        self.svc.store.run("INSERT OR REPLACE INTO art(key, kind, file, via, tried_at, retry_at, tries, error) "
                           "VALUES(?,?,NULL,'',?,0,0,'')", (key, kind, tried_at or time.time() - 60))

    def misses(self, before=None):
        """Keys with a picture libretro lacked; with before, only misses recorded before then."""
        sql, args = "SELECT key FROM art WHERE file IS NULL", ()
        if before is not None:
            sql, args = sql + " AND tried_at < ?", (before,)
        return sorted(r["key"] for r in self.svc.store.all(sql, args))

    def test_each_refresh_says_when_it_last_ran_to_its_end(self):
        key, fake = self.reading_now()
        self.svc.boxart_fetch = lambda url: {"tree": []}
        history.sync(self.svc.store, FakeWiki(), ["gb"])
        st = self.svc.refresh_state()
        self.assertEqual(st["library"], {"at": None, "began": None, "running": False})
        self.assertIn("gb", st["systems"])
        cover = self.cfg.data / "boxart" / "gb" / "Q200-0.miss"
        cover.parent.mkdir(parents=True)
        cover.write_bytes(b"")
        self.miss(key)
        self.miss("item:gb/Q200")
        self.miss("lib/psx/Other Game")  # another system's (or a game since gone)
        before = time.time()
        self.svc.refresh("system", system="gb")
        self.assertEqual(wait_for(self.svc, "refresh:system:gb")["state"], "done")
        st = self.svc.refresh_state()
        self.assertGreaterEqual(st["systems"]["gb"]["at"], before)
        self.assertIsNone(st["systems"]["gb"]["began"])
        self.assertIsNone(st["library"]["at"])  # a system is not the library
        self.assertIsNone(st["all"]["at"])
        # Its games' pictures libretro lacked, and its covers, are asked for again; other systems' stay.
        self.assertEqual(self.misses(), ["lib/psx/Other Game"])
        self.assertFalse(cover.exists())
        self.assertTrue(any(e["message"].startswith("Refreshed Game Boy") for e in self.svc.store.events(20)))
        # Everything also counts for the library and every system.
        before = time.time()
        self.svc.refresh("all")
        self.assertEqual(wait_for(self.svc, "refresh:all")["state"], "done")
        st = self.svc.refresh_state()
        self.assertEqual(st["library"]["at"], st["all"]["at"])
        self.assertEqual(st["systems"]["gb"]["at"], st["all"]["at"])
        # Every miss from before is forgotten. The picture fill the refresh starts may
        # ask again and record a fresh one (a psx game libretro lacks), so those don't count.
        self.assertEqual(self.misses(before), [])
        with self.assertRaises(ValueError):
            self.svc.refresh("system", system="saturn")  # not in the library
        with self.assertRaises(ValueError):
            self.svc.refresh("everything")

    def test_the_library_refresh_leaves_games_you_dont_have_alone(self):
        key, fake = self.reading_now()
        history.sync(self.svc.store, FakeWiki(), ["gb"])
        self.miss(key)
        self.miss("item:gb/Q200")
        began = time.time()
        self.svc.refresh("library")
        self.assertEqual(wait_for(self.svc, "refresh:library")["state"], "done")
        # The picture fill the refresh starts records misses of its own as it goes.
        self.assertEqual(self.misses(before=began), ["item:gb/Q200"])
        self.assertIsNotNone(self.svc.refresh_state()["library"]["at"])

    def test_a_refresh_stopped_part_way_carries_on_from_there(self):
        key, fake = self.reading_now()
        history.sync(self.svc.store, FakeWiki(), ["gb"])
        fake.go.clear()  # the refresh's first request waits here
        job = self.svc.refresh("library")
        deadline = time.monotonic() + 5
        while self.svc.jobs.get(job["id"]).state != "running":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)
        time.sleep(0.05)
        self.svc.stop_background()
        fake.go.set()
        self.assertEqual(wait_for(self.svc, "refresh:library")["state"], "stopped")
        st = self.svc.refresh_state()["library"]
        self.assertIsNone(st["at"])
        began = st["began"]
        self.assertIsNotNone(began)
        self.assertLess(st["done"], st["of"])  # "N of M games" read again so far
        with self.assertRaises(app.Paused):
            self.svc.refresh("library")
        self.svc.resume_background()
        self.assertEqual(self.svc.jobs.busy("wiki"), False)  # a refresh is not started again on its own
        self.svc.refresh("library")
        self.assertEqual(wait_for(self.svc, "refresh:library")["state"], "done")
        self.assertEqual(self.svc.refresh_state()["library"]["at"], began)  # dated from when it began

    def test_a_refresh_begun_long_ago_starts_afresh(self):
        self.reading_now()
        history.sync(self.svc.store, FakeWiki(), ["gb"])
        self.svc._stamp("library", began=time.time() - 30 * 86400)
        began = time.time()
        self.svc.refresh("library")
        self.assertEqual(wait_for(self.svc, "refresh:library")["state"], "done")
        self.assertGreaterEqual(self.svc.refresh_state()["library"]["at"], began)

    def test_refreshing_one_game_from_its_page(self):
        key, fake = self.reading_now()
        history.sync(self.svc.store, FakeWiki(), ["gb"])
        read = self.svc.game(key)["history"]["read_at"]
        self.assertIsNotNone(read)
        self.miss(key)
        self.assertEqual(self.svc.refresh("game", key=key), {"reading": True, "pictures": 1})
        self.assertEqual(wait_for(self.svc, "refresh:qid:Q100")["state"], "done")
        self.assertGreater(self.svc.game(key)["history"]["read_at"], read)
        self.assertEqual(fake.asked_now, 1)
        # A game you don't have, from its page; and one that isn't a game at all.
        self.miss("item:gb/Q200")
        self.assertEqual(self.svc.refresh("item", system="gb", qid="Q200"), {"reading": True, "pictures": 1})
        self.assertEqual(wait_for(self.svc, "refresh:qid:Q200")["state"], "done")
        with self.assertRaises(KeyError):
            self.svc.refresh("game", key="lib/gb/nothing.gb")
        with self.assertRaises(KeyError):
            self.svc.refresh("item", system="gb", qid="nope")

    def test_stop_for_now_stops_the_sync_but_not_what_a_person_waits_on(self):
        key, fake = self.reading_now()
        self.svc.boxart_fetch = lambda url: {"tree": []}
        fake.go.clear()  # the sync's first request waits here
        sync = self.svc.sync_history()
        deadline = time.monotonic() + 5
        while sync.state != "running":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)
        self.assertEqual(self.svc.stop_background(), {"stopped": True})
        self.assertTrue(sync.stop.is_set())
        fake.go.set()
        self.assertEqual(wait_for(self.svc, "history")["state"], "stopped")
        self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM articles"))  # it stopped before them
        with self.assertRaises(app.Paused):
            self.svc.sync_history()
        # A page, a pin and a search still read.
        self.assertTrue(self.svc.game(key)["fetching"])
        self.assertEqual(wait_for(self.svc, "open:qid:Q100")["state"], "done")
        self.assertEqual(self.svc.game(key)["article"]["title"], "Tennis for Two")
        self.svc.pin(key, "Q100")
        self.assertEqual(wait_for(self.svc, f"pin:{key}")["state"], "done")
        fake.json = lambda url, params=None, **k: {"search": [{"id": "Q100", "label": "Comet Garden"}]}
        self.assertEqual(self.svc.candidates(key, "comet")[0]["qid"], "Q100")
        self.assertTrue(any("Stopped reading" in e["message"] for e in self.svc.store.events(20)))
        # Resume starts the stopped sync again.
        self.svc.client = lambda: FakeNow()
        self.assertEqual(self.svc.resume_background(), {"stopped": False})
        self.assertEqual(wait_for(self.svc, "history")["state"], "done")

    def test_stop_for_now_stops_every_background_reading_and_resume_starts_it_again(self):
        self.svc.store.set_setting("contact", "ops@example.org")
        self.svc.store.set_setting("setup_done", True)
        self.svc.client = lambda: FakeNow()
        going, ran = threading.Event(), []

        def read(store, client, stop=None, progress=None):  # finishes what it is at before it stops
            ran.append(1)
            if len(ran) == 1:
                stop.wait(5)
                going.wait(5)
            return {}
        for name in ("years", "machines", "engines", "studios"):
            going.clear()
            ran.clear()
            with mock.patch.object(getattr(app, name), "read", read), \
                    mock.patch.object(getattr(app, name), "due", lambda *a, **k: True):
                first = getattr(self.svc, f"read_{name}")()
                deadline = time.monotonic() + 5
                while not ran:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.005)
                self.svc.stop_background()
                self.assertTrue(first.stop.is_set(), name)
                self.svc.resume_background()  # soon after: the first is still at its last request
                going.set()
                while self.svc.jobs.busy(name):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.005)
            self.assertEqual(len([j for j in self.svc.jobs.list() if j["name"] == name]), 2, name)

    def test_a_clock_set_back_does_not_put_off_the_schedule(self):
        now = time.time()
        self.svc._last = {"scan": now + 3 * 86400 - 7 * 3600, "retry": now, "art": now, "tick": now + 3 * 86400}
        scans = []
        self.svc.scan_library = lambda: scans.append(1)
        self.svc._tick()  # seven hours since the last read, by a clock that ran three days ahead
        self.assertEqual(scans, [1])

    def test_reading_counts_what_has_been_read_and_fetched(self):
        r = self.svc.reading()
        shown = self.svc.store.one("SELECT COUNT(*) AS n FROM games WHERE hidden = 0")["n"]
        self.assertEqual((r["games"], r["credits"], r["articles"], r["stopped"]), (shown, 0, 0, False))
        self.assertEqual((r["pictures"], r["covers"]), ({"count": 0, "bytes": 0}, {"count": 0, "bytes": 0}))
        self.assertIn({"id": "gb", "name": "Game Boy"}, r["systems"])
        self.sync()
        for folder, size in (("art/gb/snap", 5), ("boxart/gb", 7)):
            (self.cfg.data / folder).mkdir(parents=True)
            (self.cfg.data / folder / "x.png").write_bytes(b"\0" * size)
            (self.cfg.data / folder / "x.miss").write_bytes(b"")
        self.svc.stop_background()
        self.svc._disk_changed()  # as a picture saved through Liner Notes does
        r = self.svc.reading()
        self.assertEqual((r["credits"], r["articles"], r["stopped"]), (1, 1, True))  # Comet Garden, as Q100
        self.assertEqual((r["pictures"], r["covers"]), ({"count": 1, "bytes": 5}, {"count": 1, "bytes": 7}))

    def test_reading_counts_the_days_background_requests(self):
        self.assertEqual(self.svc.reading()["requests"], {"today": 0, "ceiling": wclient.DAILY_CEILING})
        today = wclient._day(time.time())
        self.svc.store.set_setting(wclient.BUDGET_KEY, {"day": today, "spent": 42})
        self.assertEqual(self.svc.reading()["requests"]["today"], 42)  # kept by the last run
        self.svc.store.set_setting(wclient.BUDGET_KEY, {"day": "2000-01-01", "spent": 42})
        self.assertEqual(self.svc.reading()["requests"]["today"], 0)  # another day's
        self.svc.store.set_setting("contact", "ops@example.org")
        gate = wclient.Gate()
        gate.day, gate.spent = today, 9
        with mock.patch.object(wclient, "GATE", gate):
            self.svc.client()
        self.assertEqual(self.svc.reading()["requests"]["today"], 9)  # the gate's own, once it is up

    def test_stop_for_now_stops_a_sync_waiting_for_tomorrow(self):
        key, fake = self.reading_now()
        self.svc.boxart_fetch = lambda url: {"tree": []}
        asked = []

        def spent(*a, **k):
            asked.append(1)
            raise wclient.Spent("daily limit", time.time() + 3600)
        fake.json = spent

        def waiting(n):
            deadline = time.monotonic() + 5
            while len(asked) < n:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.005)
        job = self.svc.sync_history(["gb"])
        waiting(1)  # the day's requests are used up: it waits for tomorrow inside its job
        self.assertEqual(self.svc.jobs.get(job.id).state, "running")
        self.svc.stop_background()
        self.assertEqual(wait_for(self.svc, "history", timeout=2)["state"], "stopped")
        # Resume starts it again; it asks once, finds the day still used up and waits again.
        self.svc.resume_background()
        waiting(2)
        again = max((j for j in self.svc.jobs.list() if j["name"] == "history"), key=lambda j: j["id"])
        self.assertNotEqual(again["id"], job.id)
        self.assertEqual(again["state"], "running")
        self.assertEqual(len(asked), 2)
        self.svc.stop_background()
        self.assertEqual(wait_for(self.svc, "history", timeout=2)["state"], "stopped")

    def test_the_sync_hands_its_stop_event_to_the_client(self):
        self.svc.store.set_setting("contact", "ops@example.org")
        self.svc.client = lambda: FakeNow()
        seen = []

        def sync(store, client, systems_, stop=None, **kw):
            seen.append((getattr(wclient._local, "stop", None), stop))
            return {"systems": {}, "facts": 0, "articles": {}}
        with mock.patch.object(history, "sync", sync):
            job = self.svc.sync_history()
            self.assertEqual(wait_for(self.svc, "history")["state"], "done")
        self.assertEqual(seen, [(job.stop, job.stop)])
        self.assertIsNone(getattr(wclient._local, "stop", None))  # nowhere else

    def test_a_stop_during_resume_keeps_the_sync_for_the_next_resume(self):
        self.svc.store.set_setting("contact", "ops@example.org")
        self.svc.boxart_fetch = lambda url: {"tree": []}
        self.svc.client = lambda: FakeNow()
        self.svc.stop_background()
        self.svc._held.add("history")  # a sync the stop put off
        events = len(self.svc.store.events(100))
        start, stopper = self.svc.sync_history, []

        def stop_in_the_gap(*a, **k):
            # Resume is starting the sync: a Stop from another request lands right now.
            if not stopper:
                stopper.append(threading.Thread(target=self.svc.stop_background))
                stopper[0].start()
                stopper[0].join(0.2)
            return start(*a, **k)
        self.svc.sync_history = stop_in_the_gap
        self.svc.resume_background()
        stopper[0].join(5)
        self.assertTrue(self.svc.paused)
        self.assertEqual(self.svc._held, {"history"})  # not lost: the next resume starts it
        self.svc.sync_history = start
        self.svc.resume_background()
        self.assertEqual(wait_for(self.svc, "history")["state"], "done")
        # A resume with nothing stopped says nothing.
        events = len(self.svc.store.events(100))
        self.svc.resume_background()
        self.assertEqual(len(self.svc.store.events(100)), events)

    def test_resume_starts_nothing_setup_still_holds(self):
        self.svc.store.set_setting("setup_done", False)  # a new install, its welcome not finished
        self.svc.store.set_setting("contact", "ops@example.org")
        self.svc.client = lambda: FakeNow()
        self.svc.stop_background()
        self.svc._last = {"scan": 0.0, "retry": time.time(), "art": 0.0}
        self.svc._tick()
        self.assertEqual(wait_for(self.svc, "scan")["state"], "done")
        self.assertEqual(self.svc._held, set())  # setup holds these, not the stop
        self.svc.resume_background()
        self.assertEqual([j["name"] for j in self.svc.jobs.list()], ["scan"])
        self.assertFalse(self.svc.paused)

    def test_the_schedule_holds_off_while_stopped_and_a_restart_clears_it(self):
        self.svc.store.set_setting("setup_done", True)  # setup's own hold is another test's
        self.svc.store.set_setting("contact", "ops@example.org")
        self.svc.boxart_fetch = lambda url: {"tree": []}
        self.svc.client = lambda: FakeNow()
        self.svc.stop_background()
        self.svc._last = {"scan": 0.0, "retry": time.time(), "art": time.time()}
        self.svc._tick()  # the library is read again, which a sync would follow
        self.assertEqual(wait_for(self.svc, "scan")["state"], "done")
        self.assertEqual([j["name"] for j in self.svc.jobs.list()], ["scan"])  # no sync
        again = Service(self.cfg)
        self.assertFalse(again.paused)
        self.assertTrue(self.svc.paused)
        self.svc.resume_background()  # the sync the schedule held off comes now
        self.assertEqual(wait_for(self.svc, "history")["state"], "done")
        self.assertTrue(self.svc.store.one("SELECT 1 AS x FROM articles"))

    def test_game_page_links_the_library(self):
        store = self.svc.store
        comet, orbit = "lib/gb/Comet Garden (World).gb", "lib/gb/Orbit, The (USA).gb"
        # The same game on another system, by Wikidata item and by name.
        now = time.time()
        # A same-name game matched to another item, or released years apart, is a different game.
        store.run("UPDATE games SET year=2019 WHERE key=?", (comet,))
        for k, system, name, year in [("lib/nes/Comet Garden.nes", "nes", "Comet Garden", None),
                                      ("lib/gba/Comet Garden.gba", "gba", "Someone's Comet Garden", 2020),
                                      ("lib/snes/Comet Garden 2.sfc", "snes", "Comet Garden 2", None),
                                      ("lib/md/Comet Garden.md", "md", "Comet Garden", None),
                                      ("lib/c64/Comet Garden.d64", "c64", "Comet Garden", 1985)]:
            store.run("""INSERT INTO games(key, library, folder, system, path, name, sort_name, year, added_at, seen_at)
                         VALUES(?, 'lib', ?, ?, ?, ?, ?, ?, ?, ?)""", (k, system, system, k, name, name.lower(), year, now, now))
        history.pin(store, comet, "Q100")
        history.pin(store, "lib/nes/Comet Garden.nes", "Q100")
        history.pin(store, "lib/md/Comet Garden.md", "Q300")
        history.pin(store, orbit, "Q200")
        also = [a["key"] for a in self.svc.game(comet)["also"]]
        self.assertEqual(sorted(also), ["lib/gba/Comet Garden.gba", "lib/nes/Comet Garden.nes"])
        # Facts: a sequel in the library gets its key, a publisher named twice is listed once,
        # and a release on this game's own system is marked.
        facts = {"facts": {"P156": [{"id": "Q200"}], "P123": [{"id": "Q9"}, {"id": "Q9"}],
                           "P577": [{"date": "2019", "platform": "Q186437"},
                                    {"date": "2020", "platform": "Q172742"}]},
                 "identifiers": {}}
        store.run("INSERT INTO items(qid, label, description, enwiki, facts, fetched_at) VALUES(?,?,?,?,?,?)",
                  ("Q100", "Comet Garden", "", None, json.dumps(facts), now))
        g = self.svc.game(comet)
        by = {f["prop"]: f["values"] for f in g["facts"]}
        self.assertEqual(by["P156"][0]["key"], orbit)
        self.assertEqual(len(by["P123"]), 1)
        self.assertNotIn("key", by["P123"][0])
        self.assertEqual([r["here"] for r in g["releases"]], [True, False])
        self.assertEqual(g["releases"][0]["platform_qid"], "Q186437")
        self.assertEqual([l["label"] for l in g["links"]], ["Wikidata"])
        searches = [l["label"] for l in g["further"]["searches"]]
        self.assertIn("MobyGames", searches)
        self.assertNotIn("Spectrum Computing", searches)

    def test_go_further_on_a_game_page(self):
        store = self.svc.store
        now = time.time()
        key = "lib/c64/Comet Garden.d64"
        store.run("""INSERT INTO games(key, library, folder, system, path, name, sort_name, year, added_at, seen_at)
                     VALUES(?, 'lib', 'c64', 'c64', ?, 'Comet Garden', 'comet garden', 1985, ?, ?)""", (key, key, now, now))
        history.pin(store, key, "Q100")
        data = {"facts": {}, "identifiers": {"P4816": "172", "P4671": "3258", "P11688": "89701",
                                             "P12652": "f3n", "P4769": "1"},
                "identifiers_on": {"P4769": {"Q99775": "200275", "Q186437": "1"}},
                "identifiers_read": wikidata.IDENTIFIERS_READ}
        store.run("INSERT INTO items(qid, label, description, enwiki, facts, fetched_at) VALUES(?,?,?,?,?,?)",
                  ("Q100", "Comet Garden", "", None, json.dumps(data), now))
        g = self.svc.game(key)
        sites = {s["label"]: s for gr in g["further"]["groups"] for s in gr["sites"]}
        # Lemon 64 on a C64 game, never Hall of Light (an Amiga site), never My Abandonware.
        self.assertEqual(sites["Lemon 64"]["url"], "https://www.lemon64.com/?game_id=172")
        self.assertNotIn("Hall of Light", sites)
        self.assertNotIn("My Abandonware", sites)
        self.assertTrue(sites["Lemon 64"]["about"])
        # GameFAQs' page for the C64 (Q99775), not the Game Boy's.
        self.assertEqual(sites["GameFAQs"]["url"], "https://gamefaqs.gamespot.com/-/200275-")
        # MobyGames has an id, so no search for it; The Cutting Room Floor's search stays.
        self.assertEqual([s["label"] for s in g["further"]["searches"]], ["The Cutting Room Floor"])
        # A page whose credits were read before these ids were kept reads them again on open.
        stale = {**data, "identifiers_read": 1}
        store.run("UPDATE items SET facts = ? WHERE qid = 'Q100'", (json.dumps(stale),))
        self.assertTrue(history.facts_due(store.one("SELECT * FROM items WHERE qid = 'Q100'")))
        self.assertFalse(history.facts_due(store.one("SELECT * FROM items WHERE qid = 'Q100'") | {"facts": json.dumps(data)}))

    def test_second_sync_asks_for_nothing_new(self):
        self.sync()
        fake, report = self.sync()
        self.assertEqual(report["articles"]["fetched"], 0)
        self.assertEqual(fake.requests, [])

    def test_a_failed_article_is_not_fetched_again_tomorrow(self):
        fake = FakeWiki()
        fake.get = lambda *a, **k: (_ for _ in ()).throw(history.WikiError("HTTP 500"))
        report = history.sync(self.svc.store, fake, ["gb"])
        self.assertEqual(report["articles"]["failed"], 1)
        again = FakeWiki()
        report = history.sync(self.svc.store, again, ["gb"])
        self.assertEqual(report["articles"]["fetched"], 0)
        self.assertEqual(again.requests, [])

    def test_unavailable_stops_the_sync(self):
        fake = FakeWiki()
        fake.get = lambda *a, **k: (_ for _ in ()).throw(history.Unavailable("closed"))
        with self.assertRaises(history.Unavailable):
            history.sync(self.svc.store, fake, ["gb"])

    def test_pins_survive_matching(self):
        self.sync()
        key = "lib/gb/Comet Garden (World).gb"
        self.svc.pin(key, None)
        history.match_system(self.svc.store, "gb")
        self.assertIsNone(self.svc.game(key)["match"]["qid"])
        with self.assertRaises(ValueError):
            self.svc.pin(key, "Q1; DROP TABLE")

    def test_media_stays_inside_the_library(self):
        key = "lib/gb/Comet Garden (World).gb"
        self.assertIsNotNone(self.svc.media(key, "cover"))
        self.assertIsNone(self.svc.media(key, "9"))
        self.svc.store.run("UPDATE games SET cover='../../../../etc/passwd' WHERE key=?", (key,))
        self.assertIsNone(self.svc.media(key, "cover"))

    def test_a_send_stopped_from_the_jobs_list_is_not_left_sending(self):
        from linernotes import devices
        did = self.svc.store.insert(
            "INSERT INTO devices(name, host, added_at) VALUES('Pocket', '192.0.2.10', 0)")

        class Stopped:
            def send(self, *a, **kw):
                raise devices.Cancelled("stopped")
        self.svc.knulli = Stopped()
        key = self.svc.store.one("SELECT key FROM games LIMIT 1")["key"]
        tid = self.svc.send(key, did)["id"]
        for _ in range(100):
            t = self.svc.store.one("SELECT state, detail FROM transfers WHERE id=?", (tid,))
            if t["state"] not in ("queued", "sending"):
                break
            time.sleep(0.05)
        self.assertEqual((t["state"], t["detail"]), ("failed", "Cancelled"))

    def add_game(self, name, system="zxspectrum", qid=None, enwiki=None, facts=None, shots="[]",
                 year=None):
        key = f"lib/{system}/{name} ({system}, {qid})"
        self.svc.store.run(
            "INSERT INTO games(key, library, folder, system, path, name, sort_name, screenshots, year, "
            "added_at, seen_at) VALUES(?, 'lib', ?, ?, ?, ?, ?, ?, ?, 0, 0)",
            (key, system, system, key, name, library.sort_key(name), shots, year))
        if qid:
            self.svc.store.run("INSERT OR REPLACE INTO matches(key, qid, method, matched_at) "
                               "VALUES(?, ?, 'title', 0)", (key, qid))
            self.svc.store.run(
                "INSERT OR REPLACE INTO items(qid, label, enwiki, facts, fetched_at) VALUES(?,?,?,?,0)",
                (qid, name, enwiki, json.dumps({"facts": facts or {}, "identifiers": {}})))
        return key

    def names(self, **kw):
        return [(g["name"], g["system"]) for g in self.svc.games(**kw)["games"]]

    def test_search_puts_the_exact_title_first(self):
        self.add_game("Super Tetris")
        self.add_game("Mega Tetris", qid="Q5", enwiki="Mega Tetris")
        self.add_game("Tetris 2")
        self.add_game("Tetris")
        self.add_game("Tetris", system="gb", qid="Q1", enwiki="Tetris (Game Boy video game)")
        self.add_game("The Tetris Story")
        self.assertEqual(self.names(q="tetris"), [
            ("Tetris", "gb"), ("Tetris", "zxspectrum"),          # the title itself, the one with a history first
            ("Tetris 2", "zxspectrum"), ("The Tetris Story", "zxspectrum"),  # starts with it (less "The")
            ("Mega Tetris", "zxspectrum"),                        # has a history
            ("Super Tetris", "zxspectrum")])
        # Asked to, it still sorts by name.
        self.assertEqual(self.names(q="tetris", sort="name")[0], ("Mega Tetris", "zxspectrum"))

    def test_search_finds_games_by_who_made_them(self):
        self.add_game("Gradius III", system="snes", qid="Q10",
                      facts={"P86": [{"id": "Q20"}], "P178": [{"id": "Q30"}], "P400": [{"id": "Q40"}]})
        self.add_game("Parodius", system="snes", qid="Q11", facts={"P123": [{"id": "Q30"}]})
        self.add_game("Unrelated", system="snes", qid="Q12", facts={"P400": [{"id": "Q40"}]})
        self.svc.store.many("INSERT INTO labels(qid, label, fetched_at) VALUES(?, ?, 0)",
                            [("Q20", "Miki Higashino"), ("Q30", "Konami"), ("Q40", "Super Nintendo")])
        self.assertEqual(self.names(q="Higashino"), [("Gradius III", "snes")])
        self.assertEqual(self.names(q="miki higashino"), [("Gradius III", "snes")])
        self.assertEqual(sorted(self.names(q="konami")), [("Gradius III", "snes"), ("Parodius", "snes")])
        # A platform is not a credit.
        self.assertEqual(self.names(q="Super Nintendo"), [])

    def test_search_reads_past_accents_and_numerals(self):
        self.add_game("Pokémon Blue Version", system="gb")
        self.add_game("Pokemon Yellow", system="gb")
        self.add_game("Final Fantasy VII", system="psx")
        self.add_game("Final Fantasy VIII", system="psx")
        for q in ("pokemon", "pokémon", "POKÉMON"):
            self.assertEqual(len(self.names(q=q)), 2, q)
        self.assertEqual(self.names(q="final fantasy 7"), [("Final Fantasy VII", "psx")])
        self.assertEqual(self.names(q="final fantasy vii")[0], ("Final Fantasy VII", "psx"))

    def test_a_search_reads_percent_and_underscore_as_written(self):
        for n, name in enumerate(("100% Dynamite", "1001 Moths", "Up_Down", "Updown")):
            self.svc.store.run("""INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at)
                                  VALUES(?, 'lib', 'nes', 'nes', ?, ?, ?, 0, 0)""", (f"lib/nes/{n}.nes", f"{n}.nes", name, name.lower()))
        self.svc.store.run("INSERT INTO catalog(system, qid, label, aliases, dumped) VALUES('nes', 'Q9', 'Wren 50%', '[]', 1), "
                           "('nes', 'Q10', 'Wren 500', '[]', 1)")
        names = lambda q: sorted(g["name"] for g in self.svc.games(q=q)["games"])
        self.assertEqual(names("0%"), ["100% Dynamite"])
        self.assertEqual(names("p_d"), ["Up_Down"])
        self.assertEqual(names("___"), [])
        self.assertEqual([g["qid"] for g in self.svc.missing("nes", "n 50%")["games"]], ["Q9"])

    def test_a_search_that_finds_nothing_says_what_was_meant(self):
        self.add_game("Super Mario Bros.", system="nes")
        self.add_game("Super Mario Bros. 3", system="nes")
        self.add_game("Commando", qid="Q10", facts={"P86": [{"id": "Q20"}]})
        self.svc.store.run("INSERT INTO labels(qid, label, fetched_at) VALUES('Q20', 'Rob Hubbard', 0)")
        self.assertEqual(self.svc.games(q="super maro bros")["meant"], "Super Mario Bros.")
        self.assertEqual(self.svc.games(q="rob hubard")["meant"], "Rob Hubbard")
        self.assertNotIn("meant", self.svc.games(q="super mario bros"))
        self.assertNotIn("meant", self.svc.games(q="qqzzxy"))
        # Only what this list holds: the Spectrum has no Mario to suggest.
        self.assertNotIn("meant", self.svc.games(q="super maro bros", system="zxspectrum"))

    def test_a_years_games_are_filtered_and_lead_with_the_best_known(self):
        self.add_game("Aardvark", year=1987)
        self.add_game("Zelda II", system="nes", year=1987, qid="Q1")
        self.add_game("Zelda II: The Adventure of Link", system="nes", year=1987, qid="Q1")
        self.add_game("Later", year=1989)
        self.svc.store.run("INSERT INTO catalog(system, qid, label, links) VALUES('nes', 'Q1', 'Zelda II', 40)")
        self.assertEqual(self.svc.games(year=1987, sort="known")["games"][0]["system"], "nes")
        self.assertEqual(self.svc.games(year=1987)["total"], 3)
        self.assertEqual(self.svc.games(year=1987, to=1989)["total"], 4)
        best = self.svc.year(1987, best=1)
        self.assertEqual(([g["system"] for g in best["games"]], best["total"]), (["nes"], 3))
        self.assertEqual(len(self.svc.year(1987, best=9)["games"]), 2)  # a game once

    def test_the_best_known_row_shows_each_game_by_its_own_name(self):
        for name, qid in (("3D Pac-Man", "Q1"), ("Pac-Man", "Q1"), ("Piranha", "Q2"), ("Space Taxi", "Q3")):
            self.add_game(name, system="c64", qid=qid)
        self.svc.store.run("UPDATE items SET label = 'Pac-Man' WHERE qid = 'Q1'")
        self.svc.store.run("UPDATE items SET label = 'Galaxian' WHERE qid = 'Q2'")
        self.svc.store.many("INSERT INTO catalog(system, qid, label, links) VALUES('c64', ?, ?, ?)",
                            [("Q1", "Pac-Man", 90), ("Q2", "Galaxian", 50), ("Q3", "Space Taxi", 5)])
        # One Pac-Man, and a clone under a name of its own after the games people know.
        self.assertEqual([g["name"] for g in self.svc.best_known("c64")["games"]], ["Pac-Man", "Space Taxi", "Piranha"])

    def test_filters_and_the_letter_index(self):
        self.add_game("Alpha", shots='["a.png"]')
        self.add_game("Beta", qid="Q2")
        self.add_game("Bravo", qid="Q3", facts={"P170": [{"id": "Q9"}]})
        self.add_game("1942")
        zx = dict(system="zxspectrum")
        self.assertEqual(self.names(shots=True, **zx), [("Alpha", "zxspectrum")])
        self.assertEqual(self.names(matched=True, **zx), [("Beta", "zxspectrum"), ("Bravo", "zxspectrum")])
        self.assertEqual(self.names(credits=True, **zx), [("Bravo", "zxspectrum")])
        d = self.svc.games(letter="b", letters=True, **zx)
        self.assertEqual([g["name"] for g in d["games"]], ["Beta", "Bravo"])
        self.assertEqual(d["total"], 2)
        self.assertEqual(d["letters"], ["A", "B", "#"])
        self.assertEqual(self.names(letter="#", **zx), [("1942", "zxspectrum")])
        self.assertNotIn("letters", self.svc.games(**zx))

    def test_games_that_tie_are_each_on_one_page_whatever_the_sort(self):
        st = self.svc.store
        for i, sid in enumerate(("nes", "snes", "gba", "c64", "psx", "amiga", "msx")):
            st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, year, added_at, seen_at) "
                   "VALUES(?, 'lib', ?, ?, 'Tie', 'Tie', 'tie', 1990, 5, 5)", (f"lib/{sid}/{(i * 5) % 7}", sid, sid))
        for sort in ("", "name", "year", "added", "rank", "known", "notes"):
            every = [g["key"] for g in self.svc.games(sort=sort)["games"]]
            paged = [g["key"] for i in range(0, len(every), 2) for g in self.svc.games(sort=sort, offset=i, limit=2)["games"]]
            self.assertEqual(paged, every, sort)
            self.assertEqual(len(set(paged)), self.svc.games(sort=sort)["total"])

    def test_a_run_of_quiet_years_loads_together(self):
        self.add_game("Early", year=1972)
        self.add_game("Later", year=1975)
        self.add_game("Outside", year=1976)
        self.assertEqual([g["name"] for g in self.svc.year(1972, 1975)["games"]], ["Early", "Later"])
        self.assertEqual([g["name"] for g in self.svc.year(1972)["games"]], ["Early"])

    def test_a_send_names_its_game_in_the_jobs_list(self):
        did = self.svc.store.insert(
            "INSERT INTO devices(name, host, added_at) VALUES('Pocket', '192.0.2.10', 0)")

        class Done:
            def send(self, *a, **kw):
                return 64
        self.svc.knulli = Done()
        key = "lib/gb/Comet Garden (World).gb"
        tid = self.svc.send(key, did)["id"]
        job = next(j for j in self.svc.jobs.list() if j["name"] == f"transfer:{tid}")
        self.assertEqual(job["key"], key)
        wait_for(self.svc, f"transfer:{tid}")  # or tearDown races its last write

    # -- on this day ---------------------------------------------------------------------------------

    def on_this_day(self, n=3):
        """A contact, setup done, and `n` Game Boy games you don't have that came out on this day,
        all equally well known, with Wikimedia (DayNow) behind the gate. GitHub has nothing."""
        st = self.svc.store
        st.set_setting("contact", "ops@example.org")
        st.set_setting("setup_done", True)
        today = f"1992-{time.strftime('%m-%d')}"
        games = [(f"Q{900 + i}", f"Day Game {i}", today, 20) for i in range(n)]
        st.many("INSERT INTO catalog(system, qid, label, aliases, year, released, links, enwiki) "
                "VALUES('gb', ?, ?, '[]', 1992, ?, ?, ?)", [(q, l, r, k, l) for q, l, r, k in games])
        wiki = DayNow(games)
        self.svc.client = lambda: wiki
        self.svc.boxart_fetch = lambda url: {"tree": []}
        self.svc.boxart_bytes = lambda url: (_ for _ in ()).throw(
            urllib.error.HTTPError(url, 404, "Not Found", {}, None))
        return wiki

    def ticks(self, day):
        """The schedule's clocks as of a tick on `day`, with nothing else due."""
        now = time.time()
        self.svc._last = {"scan": now, "retry": now, "art": now, "machines": now, "day": day}

    def test_the_first_sync_reads_and_pictures_the_games_on_this_day_first(self):
        with mock.patch.object(history, "_day", return_value="2026-06-10"):
            self.on_this_day(n=0)
            today = "1992-06-10"
            elsewhen = "1990-03-15"
            wiki = DayNow([("Q100", "Comet Garden", elsewhen, 50), ("Q901", "Day Game", today, 10)])
            self.svc.client = lambda: wiki
            names = []
            self.svc.boxart_fetch = lambda url: names.append(url) or {"tree": [
                {"path": "Day Game (USA).png", "type": "blob"}, {"path": "Comet Garden (World).png", "type": "blob"}]}
            github = FakeGitHub([(GB, f"Named_{k}/Day Game (USA).png", PNG) for k in ("Boxarts", "Titles", "Snaps")])
            self.svc.boxart_bytes = github
            self.svc.github = app.boxart.Gate(sleep=lambda s: None)
            self.svc.store.run("UPDATE games SET screenshots = '[]'")  # the library wants pictures too
            self.svc.sync_history(["gb"])
            self.assertEqual(wait_for(self.svc, "history")["state"], "done")
            self.assertEqual(wait_for(self.svc, "pictures")["state"], "done")
            # Wikimedia: the catalogue, then the day's game, then the library.
            self.assertEqual(wiki.asked, [("catalogue",), ("credits", ["Q901"]), ("article", "Day Game"),
                                          ("credits", ["Q100"]), ("article", "Comet Garden")])
            # GitHub: the cover names, then the day's game's three pictures, then the library's.
            self.assertTrue(names)
            pictures = [urllib.parse.unquote(u).rsplit("/", 2)[-2:] for u in github.urls]
            self.assertEqual(pictures[:3], [["Named_Boxarts", "Day Game (USA).png"],
                                            ["Named_Titles", "Day Game (USA).png"],
                                            ["Named_Snaps", "Day Game (USA).png"]])
            self.assertTrue(any("Comet Garden" in name for _, name in pictures[3:]), pictures)
            self.assertEqual(self.svc.item("gb", "Q901")["fill"], ["title", "snap"])

    def test_the_daily_job_comes_at_the_first_tick_after_midnight(self):
        wiki = self.on_this_day()
        self.ticks(wclient._day(time.time()))
        self.svc._tick()
        self.assertEqual(self.svc.jobs.list(), [])  # the same day: nothing
        self.ticks("2000-01-01")  # the last tick was yesterday
        self.svc._tick()
        job = wait_for(self.svc, "today")
        self.assertEqual((job["lane"], job["state"]), ("wiki", "done"))
        self.assertEqual(wiki.asked, [("credits", ["Q900", "Q901", "Q902"]), ("article", "Day Game 0"),
                                      ("article", "Day Game 1"), ("article", "Day Game 2")])
        self.assertEqual(self.svc._last["day"], wclient._day(time.time()))
        self.svc._tick()
        self.assertEqual(len(self.svc.jobs.list()), 1)  # once a day
        # The next day starts nothing when all of it was read.
        self.ticks("2000-01-02")
        self.svc._tick()
        self.assertEqual(len(self.svc.jobs.list()), 1)
        self.assertEqual(len(wiki.asked), 4)
        # Nor before setup is finished.
        self.svc.store.run("DELETE FROM items")
        self.svc.store.set_setting("setup_done", False)
        self.ticks("2000-01-03")
        self.svc._tick()
        self.assertEqual(len(self.svc.jobs.list()), 1)

    def test_the_daily_job_runs_with_reading_after_library_reads_off(self):
        wiki = self.on_this_day()
        self.svc.update_settings({"auto_history": False})
        self.svc.stop_background()
        self.ticks("2000-01-01")
        self.svc._tick()
        self.assertEqual((self.svc.jobs.list(), self.svc._held, wiki.asked), ([], {"today"}, []))  # held
        self.svc.resume_background()
        self.assertEqual(wait_for(self.svc, "today")["state"], "done")
        self.assertEqual(len(wiki.asked), 4)
        self.svc.store.run("DELETE FROM items")
        self.ticks("2000-01-02")
        self.svc._tick()
        self.assertEqual(wait_for(self.svc, "today")["state"], "done")
        self.assertEqual(len(wiki.asked), 5)  # the credits again, the articles already here

    def test_the_daily_job_runs_after_a_start(self):
        self.on_this_day()
        self.svc._stop.set()
        self.svc._schedule()  # sets the clocks, then stops at once
        self.svc._last.update(scan=time.time(), retry=time.time())
        self.svc._tick()
        self.assertEqual(wait_for(self.svc, "today")["state"], "done")

    def test_stop_for_now_holds_the_daily_job(self):
        wiki = self.on_this_day()
        self.svc.stop_background()
        self.ticks("2000-01-01")
        self.svc._tick()
        self.assertEqual(self.svc.jobs.list(), [])
        self.assertEqual((self.svc._held, wiki.asked), ({"today"}, []))
        with self.assertRaises(app.Paused):
            self.svc.read_today()
        self.svc.resume_background()  # it comes now
        self.assertEqual(wait_for(self.svc, "today")["state"], "done")
        self.assertEqual(len(wiki.asked), 4)
        # One under way stops at its next step, and comes back with the next resume.
        self.svc.store.run("DELETE FROM items")
        wiki.go.clear()
        job = self.svc.read_today()
        deadline = time.monotonic() + 5
        while job.state != "running":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)
        self.svc.stop_background()
        wiki.go.set()
        self.assertEqual(wait_for(self.svc, "today")["state"], "stopped")
        self.assertEqual(self.svc._held, {"today"})
        self.svc.resume_background()
        self.assertEqual(wait_for(self.svc, "today")["state"], "done")
        self.assertTrue(self.svc.store.one("SELECT 1 AS x FROM items WHERE qid = 'Q902'"))

    def test_reading_the_games_on_this_day_moves_no_rank(self):
        st = self.svc.store
        st.many("INSERT INTO catalog(system, qid, label, aliases, year, links) VALUES('gb', ?, ?, '[]', 1990, ?)",
                [(f"Q{i}", f"Game {i}", i) for i in range(1, 41)])
        history.pin(st, "lib/gb/Comet Garden (World).gb", "Q40")
        self.on_this_day(n=12)
        self.svc.rerank()
        ranks = "SELECT system, qid, rank, score, stamp, rank_reason, stamp_reason FROM ranks ORDER BY system, qid"
        before = st.all(ranks)
        self.assertTrue([r for r in before if r["qid"] == "Q905"])  # the day's games are ranked too
        self.svc.read_today()
        self.assertEqual(wait_for(self.svc, "today")["state"], "done")
        self.assertEqual(st.one("SELECT COUNT(*) AS n FROM articles WHERE title LIKE 'Day Game %'")["n"], 12)
        self.svc.rerank()
        self.assertEqual(st.all(ranks), before)

    def test_settings_validate(self):
        with self.assertRaises(ValueError):
            self.svc.update_settings({"discord": "https://evil.example/hook"})
        s = self.svc.update_settings({"contact": "ops@example.org", "interval": 0.1})
        self.assertEqual(s["contact"], "ops@example.org")
        self.assertEqual(s["interval"], 0.5)
        with self.assertRaises(ValueError):
            self.svc.update_settings({"first_systems": ["gb", "no-such-system"]})
        s = self.svc.update_settings({"first_systems": ["snes", "gb", "snes"]})
        self.assertEqual(s["first_systems"], ["snes", "gb"])


class CommandLineTest(unittest.TestCase):
    def test_a_sync_from_the_command_line_says_why_it_waits(self):
        from linernotes import __main__ as cli
        later = time.time() + 3600

        class Job:
            title, error, result, progress, state = "Gathering history", "", {}, "Reading", "running"
            views = [("", None), ("Wikimedia asked for a pause", later), ("Wikimedia asked for a pause", later),
                     ("", None), ("Today's 10,000 background requests to Wikimedia are used up", later)]

            def view(self):
                why, until = self.views.pop(0)
                if not self.views:
                    self.state = "done"
                return {"pause": why, "pause_until": until}
        err = io.StringIO()
        with mock.patch("time.sleep"), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli._wait(None, Job()), 0)
        clock = time.strftime("%H:%M", time.localtime(later))
        self.assertEqual(err.getvalue().splitlines(), [
            "Reading", f"Wikimedia asked for a pause, back at {clock}",
            f"Today's 10,000 background requests to Wikimedia are used up, back at {clock}"])


class PageScriptTest(unittest.TestCase):
    """What the page fetches on its own carries X-Poll, so it doesn't count as someone using it."""

    JS = Path(app.__file__).parent / "web" / "static" / "app.js"

    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        self.src = self.JS.read_text()

    def piece(self, start):
        """A top-level piece of the script, from `start` to its closing brace."""
        i = self.src.index(start)
        return self.src[i:self.src.index("\n}\n", i) + 3]

    def run_js(self, code):
        prelude = """
const calls = [];
globalThis.fetch = async (path, opts) => {
  calls.push([path, (opts.headers || {})["X-Poll"] || "", (opts.headers || {})["Content-Type"] || ""]);
  return { ok: true, json: async () => ({}) };
};
"""
        src = prelude + self.piece("let polling = null;") + self.piece("async function api(") + code
        out = subprocess.run(["node", "-e", src], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_self_started_fetches_say_so(self):
        calls = self.run_js(self.piece("async function render(") + """
let drawn = 0;
const draw = async () => { await api("/api/game"); await new Promise((r) => setTimeout(r, 1)); await api("/api/jobs"); drawn++; };
(async () => {
  await api("/api/home");
  await api("/api/jobs", undefined, { poll: true });
  await unasked(async () => { await api("/api/requests"); await new Promise((r) => setTimeout(r, 1)); await api("/api/requests"); });
  await api("/api/settings");
  await unasked(() => api("/api/pin", { key: "k" }));
  await render({ quiet: true, poll: true });
  await render();
  console.log(JSON.stringify(calls));
})();
""")
        self.assertEqual(calls, [
            ["/api/home", "0", ""], ["/api/jobs", "1", ""],
            ["/api/requests", "1", ""], ["/api/requests", "1", ""], ["/api/settings", "0", ""],
            ["/api/pin", "1", "application/json"],
            ["/api/game", "1", ""], ["/api/jobs", "1", ""],   # a refresh after a job ended
            ["/api/game", "0", ""], ["/api/jobs", "0", ""]])  # a page someone opened

    def test_a_page_someone_opens_is_not_tagged_by_a_refresh_under_way(self):
        calls = self.run_js(self.piece("async function render(") + """
const draw = async () => { await api("/api/game"); await new Promise((r) => setTimeout(r, 1)); await api("/api/jobs"); };
(async () => {
  const refreshing = render({ quiet: true, poll: true });
  const opened = render();
  await Promise.all([refreshing, opened]);
  console.log(JSON.stringify(calls));
})();
""")
        self.assertEqual([c[1] for c in calls], ["1", "0", "0", "0"])

    def test_every_timer_fetch_is_tagged(self):
        self.assertIn('api("/api/badges", undefined, { poll: true })', self.piece("async function pollBadges("))
        self.assertIn('api("/api/jobs", undefined, { poll: true })', self.piece("async function pollJobs("))
        watch = self.piece("function watchRequests(")
        self.assertIn("unasked(reload)", watch)
        self.assertNotIn("else reload()", watch)
        self.assertIn("poll: true", self.piece("async function refreshInPlace("))
        # Timers re-render only through the tagged refresh.
        self.assertEqual(re.findall(r"setTimeout\((refresh\w*)", self.src), ["refreshUnasked"])
        self.assertIn("refreshUnasked()", self.piece("async function pollJobs("))
        # The pause's time is written by the browser, in the reader's own time zone.
        self.assertIn("fmtClock(j.pause_until)", self.piece("function jobView("))
        self.assertIn("toLocaleTimeString", self.src[self.src.index("const fmtClock"):][:200])
        self.assertNotIn("refresh()", self.piece("async function pollJobs("))

    def node(self, code):
        out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_a_page_knows_its_reads_by_its_wikidata_item(self):
        i = self.src.index("let shownQid = ")
        piece = self.src[i:self.src.index("\n};\n", i) + 4]
        seen = self.node("globalThis.location = { hash: '' };\n" + piece + """
const seen = [];
const look = (hash) => { location.hash = hash; seen.push(gameOnScreen()); };
look("#/item/gb/Q301");
look("#/item/gb/Q301?from=spotlight");  // the router ignores a query, and so does this
look("#/game/lib%2Fgb%2FA%20(USA).gb");  // before the page has loaded: only its own key (its pin)
shownQid = { key: "lib/gb/A (USA).gb", qid: "Q7" };
look("#/game/lib%2Fgb%2FA%20(USA).gb");
look("#/game/lib%2Fgb%2FA%20(USA).gb?x=1");
look("#/game/lib%2Fgb%2FB.gb");  // another game: not the item shown before
look("#/item/gb/d-0123456789ab");  // a dump-only game: only its corrections' rejoin
look("#/missing");
console.log(JSON.stringify(seen));
""")
        # An item page also follows the rejoin its corrections start.
        self.assertEqual(seen, [[app.read_key("Q301"), "rejoin:gb"], [app.read_key("Q301"), "rejoin:gb"],
                                ["lib/gb/A (USA).gb"],
                                ["lib/gb/A (USA).gb", app.read_key("Q7")], ["lib/gb/A (USA).gb", app.read_key("Q7")],
                                ["lib/gb/B.gb"], ["rejoin:gb"], []])
        self.assertIn("keys.includes(j.key)", self.piece("async function pollJobs("))
        # Cards for games you don't have open their page, and keep Request on the hover.
        want = self.piece("function wantCard(")
        self.assertIn('h("a", { href: itemHref(g.system, g.qid) }', want)
        self.assertIn("wantGame(g)", want)  # Request puts it on the list

    def test_a_game_you_have_opens_its_own_page_in_place(self):
        i = self.src.index("route(/^\\/item\\/")
        piece = self.src[i:self.src.index("\n});\n", i) + 5]
        out = self.node("""
let handler = null;
const route = (re, fn) => { handler = fn; };
const asked = [], replaced = [];
globalThis.location = { replace: (to) => replaced.push(to) };
const api = async (path) => { asked.push(path); return { owned: "lib/gb/A (USA).gb" }; };
const gameSkeleton = () => "skeleton";
""" + self.src[self.src.index("const gameHref = "):].split("\n", 1)[0] + "\n" + piece + """
(async () => {
  const view = await handler(["gb", "Q1"]);
  console.log(JSON.stringify({ view, asked, replaced }));
})();
""")
        self.assertEqual(out, {"view": "skeleton", "asked": ["/api/item?system=gb&qid=Q1&open=1"],
                               "replaced": ["#/game/lib%2Fgb%2FA%20(USA).gb"]})

    def test_a_requests_watch_ends_with_its_page_and_waits_for_the_reader(self):
        out = self.node("""
const timers = [];
globalThis.setTimeout = (fn) => { timers.push(fn); return timers.length; };
globalThis.clearTimeout = () => {};
let requestsTimer = null, editingNow = false, refreshed = 0;
const DEV = { list: [] }, ICON = { down: "d", bell: "b", alert: "a", check: "c" };
const svg = (x) => x, $ = () => ({ hidden: true }), editing = () => editingNow;
const refreshInPlace = async () => { refreshed++; }, notInterested = () => "ni", adultToggle = () => null;
const h = (tag, attrs, ...kids) => ({ tag, attrs, kids, isConnected: true, replaceChildren(...k) { this.kids = k; }, append(...k) { this.kids.push(...k); } });
const answers = [], asked = [];
const unasked = async (fn) => fn();
const api = async (path) => { asked.push(path); return { request: answers.shift() }; };
const PLUGINS = new Map();
""" + self.piece("function watchRequests(") + self.piece("function pluginHooks(") + self.piece("function pluginCall(")
            + self.piece("function pluginOne(") + self.piece("function pluginAll(") + self.piece("function requestState(")
            + self.src[self.src.index("const requestBusy = "):].split("\n", 1)[0] + "\n" + self.piece("function itemActions(") + """
const tick = async () => { timers.shift()(); await new Promise((r) => setImmediate(r)); };
const label = (box) => box.kids[0].kids[1];
const log = [];
const note = (box) => log.push([label(box), timers.length, asked.length, refreshed]);
(async () => {
  const box = itemActions({ system: "gb", qid: "Q1", name: "X", request: { state: "working", label: "working on it", progress: 10 } });
  note(box);
  answers.push({ state: "working", label: "working on it", progress: 50 }); await tick(); note(box);
  editingNow = true; answers.push({ state: "done" }); await tick(); note(box);   // busy reader: wait
  editingNow = false; answers.push({ state: "done" }); await tick(); note(box);  // then give way
  PLUGINS.set("p", { requestState: (r) => r.state === "filing" ? { cls: "dl", label: "Filing" } : null });
  const gone = itemActions({ system: "gb", qid: "Q1", name: "X", request: { state: "filing" } });
  gone.isConnected = false; await tick(); note(gone);                            // the page left
  console.log(JSON.stringify({ log, asked: asked[0] }));
})();
""")
        self.assertEqual(out["asked"], "/api/requests/item?system=gb&qid=Q1")
        self.assertEqual(out["log"], [["Working on it", 1, 0, 0], ["Working on it", 1, 1, 0],
                                      ["Working on it", 1, 2, 0], ["Working on it", 0, 3, 1],
                                      ["Filing", 0, 3, 1]])

    def test_a_wanted_game_offers_what_plugins_add(self):
        out = self.node("""
let requestsTimer = null;
const MODE = { request: true };
const DEV = { list: [] }, ICON = { down: "d", bell: "b", alert: "a", check: "c" };
const svg = (x) => x, editing = () => false, refreshInPlace = async () => {}, notInterested = () => "ni", adultToggle = () => null;
const watchRequests = () => {}, toast = () => {}, api = async () => ({});
const busyButton = (attrs, label) => ({ tag: "button", kids: [label] });
const h = (tag, attrs, ...kids) => ({ tag, attrs, kids, isConnected: true,
  replaceChildren(...k) { this.kids = k; }, append(...k) { this.kids.push(...k); } });
const text = (x) => typeof x === "string" ? x : (x.kids || []).flat().map(text).join("");
const PLUGINS = new Map();
globalThis.console.error = () => {};
""" + self.piece("function pluginHooks(") + self.piece("function pluginCall(") + self.piece("function pluginOne(")
            + self.piece("function pluginAll(") + self.piece("function requestState(")
            + self.src[self.src.index("const requestBusy = "):].split("\n", 1)[0] + "\n" + self.piece("function itemActions(") + """
const g = { system: "gb", qid: "Q1", name: "X" };
const labels = (r) => itemActions({ ...g, request: r }).kids.map(text);
const out = { none: labels(null), plain: labels({ id: 4, state: "wanted", detail: "Last try failed: gone" }) };
PLUGINS.set("a", { requestActions: (r, ctx) => ctx.item ? h("button", {}, "Look") : null });
PLUGINS.set("b", { requestActions: () => { throw new Error("broken"); } });  // skipped, never the page
out.plugin = labels({ id: 4, state: "wanted" });
MODE.request = false;  // no library and no plugin acting on requests: nowhere for a request to go
out.nowhere = labels(null);
console.log(JSON.stringify(out));
""")
        self.assertEqual(out, {"none": ["Request", "ni"],
                               "plain": ["bRequested", "Remove request", "Last try failed: gone"],
                               "plugin": ["bRequested", "Look", "Remove request"],
                               "nowhere": ["ni"]})

    def test_a_card_pulled_out_while_it_is_read_is_no_empty_card(self):
        out = self.node(self.piece("async function listCard(") + """
const gone = () => { throw new Error("gone"); };
const list = async (out, bad) => {
  const file = (name) => ({ kind: "file", getFile: async () => (here && name !== bad ? { size: 7 } : gone()) });
  const dir = (kids) => ({ kind: "directory", async *entries() { if (!here) gone(); yield* Object.entries(kids); },
                           getDirectoryHandle: async (n) => kids[n] || gone() });
  let here = true;
  const gb = Object.fromEntries(Array.from({ length: 600 }, (_, i) => [`${i}.gb`, file(`${i}.gb`)]));
  try {
    const got = await listCard(dir({ roms: dir({ gb: dir(gb) }) }), (n, sized) => { if (sized && out) here = false; });
    return [got.length, got.filter((f) => !f[1]).length];
  } catch (e) { return e.message; }
};
(async () => console.log(JSON.stringify([await list(false), await list(false, "3.gb"), await list(true)])))();
""")
        self.assertEqual(out, [[600, 0], [600, 1], "gone"])

    def test_fit_pixels_fills_and_prescales_responsively(self):
        start = self.src.index("const prescaled = new Map();")
        end = self.src.index("\n// poster:", start)
        snippet = self.src[start:end]
        out = self.node("""
globalThis.window = { devicePixelRatio: 1 };
const canvases = [];
const loadedImages = [];
const h = (tag, attrs) => {
  if (tag !== "canvas") throw new Error("unexpected tag " + tag);
  const rec = { width: attrs.width, height: attrs.height, smoothing: true, drawnFrom: null };
  canvases.push(rec);
  return {
    width: attrs.width,
    height: attrs.height,
    getContext: () => ({
      set imageSmoothingEnabled(v) { rec.smoothing = v; },
      drawImage(srcEl, x, y, w, h) { rec.drawnFrom = srcEl.getAttribute ? srcEl.getAttribute("src") : srcEl.src; },
    }),
    toDataURL: () => `data:image/png;mock=${attrs.width}x${attrs.height}`,
  };
};
globalThis.Image = class MockImage {
  constructor() { this.onload = null; this._src = ""; loadedImages.push(this); }
  set src(v) { this._src = v; }
  get src() { return this._src; }
  getAttribute(k) { return k === "src" ? this._src : null; }
};
const makeImg = (src, nw, nh) => {
  let cur = src;
  const classes = new Set(["px"]);
  return {
    naturalWidth: nw,
    naturalHeight: nh,
    dataset: {},
    style: {},
    classList: {
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
    },
    getAttribute(k) { return k === "src" ? cur : null; },
    set src(v) {
      cur = v;
      const m = /^data:image\\/png;mock=(\\d+)x(\\d+)$/.exec(v);
      if (m) { this.naturalWidth = Number(m[1]); this.naturalHeight = Number(m[2]); }
    },
    get src() { return cur; },
  };
};
""" + snippet + """
// 1. 256x240 in 1244x700 stage (dpr=1, fill=false) -> 3x prescale (768x720), no .px, no inline w/h
const i1 = makeImg("/media?f=1", 256, 240);
fitPixels(i1, 1244, 700);
const r1 = {
  px: i1.classList.contains("px"), w: i1.style.width, h: i1.style.height,
  src: i1.src, base: i1.dataset.base, scale: i1.dataset.scale,
  cw: canvases[0].width, ch: canvases[0].height, smooth: canvases[0].smoothing,
};

// 2. 256x240 in 1244x720 stage (exact 3.0x) -> 3x, not 4x
const i2 = makeImg("/media?f=2", 256, 240);
fitPixels(i2, 1244, 720);
const r2 = { scale: i2.dataset.scale, cw: canvases[1].width, ch: canvases[1].height };

// 3. 256x240 in 1244x700 stage at dpr=2 -> 6x (1536x1440)
window.devicePixelRatio = 2;
const i3 = makeImg("/media?f=3", 256, 240);
fitPixels(i3, 1244, 700);
const r3 = { scale: i3.dataset.scale, cw: canvases[2].width, ch: canvases[2].height };
window.devicePixelRatio = 1;

// 4. 256x240 shrunk to 400x225 stage (s < 1) -> restores base URL and clears dataset
fitPixels(i1, 400, 225);
const r4 = { src: i1.src, base: i1.dataset.base || null, scale: i1.dataset.scale || null };

// 5. 256x240 resized from m=2 to m=3 loads true 1x base via Image, and stale async onload is ignored
const i5 = makeImg("/media?f=5", 256, 240);
fitPixels(i5, 800, 450); // s=1.875 -> m=2
const before5 = { scale: i5.dataset.scale, src: i5.src };
fitPixels(i5, 1244, 700); // s=2.917 -> m=3
const orig5 = loadedImages[0];
const drewBeforeLoad = canvases.length;
orig5.onload();
const r5 = {
  beforeScale: before5.scale, origSrc: orig5.src,
  drawnFrom: canvases[drewBeforeLoad].drawnFrom,
  afterScale: i5.dataset.scale, cw: canvases[drewBeforeLoad].width, ch: canvases[drewBeforeLoad].height,
};
// Stale async onload check
const i5s = makeImg("/media?f=5s", 256, 240);
fitPixels(i5s, 800, 450); // m=2
fitPixels(i5s, 1244, 700); // m=3, awaits orig5s.onload
const orig5s = loadedImages[1];
delete i5s.dataset.base; delete i5s.dataset.scale; delete i5s.dataset.wantScale;
i5s.src = "/media?f=other";
orig5s.onload();
const r5stale = { src: i5s.src, scale: i5s.dataset.scale || null };

// 6. 733x540 (> 640px wide): never prescales; clears inline size in stage, sets exact fit in lightbox
const cBefore6 = canvases.length;
const i6 = makeImg("/media?f=6", 733, 540);
i6.style.width = "100px"; i6.style.height = "100px";
fitPixels(i6, 1244, 700, false);
const r6stage = { w: i6.style.width, h: i6.style.height, prescaled: canvases.length - cBefore6 };
fitPixels(i6, 2355, 1210, true);
const r6lb = { w: i6.style.width, h: i6.style.height, prescaled: canvases.length - cBefore6 };

// 7. 256x240 in lightbox (fill=true, 2355x1210) -> width=1291px, height=1210px, scale=6
const i7 = makeImg("/media?f=7", 256, 240);
fitPixels(i7, 2355, 1210, true);
const r7 = { w: i7.style.width, h: i7.style.height, scale: i7.dataset.scale };

// 8. shownSrc returns base URL even after prescaled map evicts older entries past PRESCALE_MAX
const i8 = makeImg("/media?f=evict-me", 256, 240);
fitPixels(i8, 1244, 700);
for (let n = 0; n < PRESCALE_MAX + 5; n++) {
  fitPixels(makeImg(`/media?f=fill-${n}`, 256, 240), 1244, 700);
}
const r8 = { evicted: !prescaled.has("/media?f=evict-me@3"), shown: shownSrc(i8), size: prescaled.size, max: PRESCALE_MAX };

// 9. Zero dimensions are no-ops
const cBefore9 = canvases.length;
const i9a = makeImg("/media?f=9", 256, 240);
fitPixels(i9a, 0, 700);
fitPixels(i9a, 1244, 0);
const i9b = makeImg("/media?f=9b", 0, 240);
fitPixels(i9b, 1244, 700);
const r9 = { canvasesAdded: canvases.length - cBefore9, px9a: i9a.classList.contains("px") };

console.log(JSON.stringify({ r1, r2, r3, r4, r5, r5stale, r6stage, r6lb, r7, r8, r9 }));
""")
        self.assertEqual(out["r1"], {
            "px": False, "w": "", "h": "",
            "src": "data:image/png;mock=768x720", "base": "/media?f=1", "scale": "3",
            "cw": 768, "ch": 720, "smooth": False,
        })
        self.assertEqual(out["r2"], {"scale": "3", "cw": 768, "ch": 720})
        self.assertEqual(out["r3"], {"scale": "6", "cw": 1536, "ch": 1440})
        self.assertEqual(out["r4"], {"src": "/media?f=1", "base": None, "scale": None})
        self.assertEqual(out["r5"], {
            "beforeScale": "2", "origSrc": "/media?f=5", "drawnFrom": "/media?f=5",
            "afterScale": "3", "cw": 768, "ch": 720,
        })
        self.assertEqual(out["r5stale"], {"src": "/media?f=other", "scale": None})
        self.assertEqual(out["r6stage"], {"w": "", "h": "", "prescaled": 0})
        self.assertEqual(out["r6lb"], {"w": "1642px", "h": "1210px", "prescaled": 0})
        self.assertEqual(out["r7"], {"w": "1291px", "h": "1210px", "scale": "6"})
        self.assertEqual(out["r8"], {"evicted": True, "shown": "/media?f=evict-me", "size": 48, "max": 48})
        self.assertEqual(out["r9"], {"canvasesAdded": 0, "px9a": True})


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")],
                          host="127.0.0.1", port=0)
        self.svc = Service(self.cfg)
        library.save(self.svc.store, "lib", root / "lib")
        server.Handler.service = self.svc
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.cfg.password = ""
        self.tmp.cleanup()

    def get(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read(), dict(e.headers)

    def post(self, path, body, headers=None):
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers=h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                raw = e.read()
            try:
                return e.code, json.loads(raw or b"{}")
            except ValueError:
                return e.code, {"error": raw.decode()}

    def test_page_and_api(self):
        status, body, headers = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Liner Notes", body)
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        status, body, _ = self.get("/api/games?system=gb")
        self.assertEqual(json.loads(body)["total"], 2)  # the hidden one stays out

    def test_the_page_is_sent_small_and_only_once(self):
        _, plain, headers = self.get("/static/app.js")
        self.assertNotIn("Content-Encoding", headers)
        status, small, zipped = self.get("/static/app.js", {"Accept-Encoding": "gzip, deflate"})
        self.assertEqual((status, zipped["Content-Encoding"], zipped["Vary"]), (200, "gzip", "Accept-Encoding"))
        self.assertEqual(gzip.decompress(small), plain)
        self.assertLess(len(small), len(plain) / 3)
        self.assertEqual(self.get("/static/app.js", {"Accept-Encoding": "gzip;q=0"})[1], plain)
        # A browser that has this one is told so; one with another gets it.
        status, body, _ = self.get("/static/app.js", {"If-None-Match": headers["ETag"]})
        self.assertEqual((status, body), (304, b""))
        self.assertEqual(self.get("/static/app.js", {"If-None-Match": 'W/"old"'})[0], 200)
        # Answers too: a year of games is a megabyte.
        plain = self.get("/api/settings")[1]
        _, small, zipped = self.get("/api/settings", {"Accept-Encoding": "gzip"})
        self.assertEqual(zipped["Content-Encoding"], "gzip")
        self.assertEqual(json.loads(gzip.decompress(small)), json.loads(plain))

    def test_a_number_nobody_would_ask_for_is_no_error(self):
        huge = "9" * 30
        for path in (f"/api/year?year={huge}", f"/api/games?offset={huge}", "/api/games?offset=\u00b2&limit=x",
                     f"/api/missing?system=gb&offset={huge}", "/api/year?year=x", f"/api/year_review?year={huge}"):
            self.assertEqual(self.get(urllib.parse.quote(path, safe="/?&="))[0], 200, path)

    def test_using_the_page_slows_background_reads(self):
        gate = wclient.Gate()
        # The service's own client's gate, not the module's.
        self.svc._client = wclient.Polite("ops@example.org", gate=gate,
                                          opener=lambda req, timeout: None)
        idle = float("-inf")
        poll = {"X-Poll": "1"}
        # What the page fetches on its own is not someone using it, whatever it asks for.
        for path in ("/api/jobs", "/api/badges", "/api/requests", "/api/home", "/api/game?key=x"):
            self.get(path, poll)
        self.post("/api/not-interested", {"qid": "Q301"}, poll)
        self.get("/")
        self.assertEqual(gate.active_at, idle)
        for path in ("/api/home", "/api/jobs"):  # asked for by a person, even the jobs list
            gate.active_at = idle
            self.get(path, {"X-Poll": "0"})
            self.assertGreater(gate.active_at, time.monotonic() - 5, path)
        gate.active_at = idle
        self.post("/api/not-interested", {"qid": "Q301"})
        self.assertGreater(gate.active_at, time.monotonic() - 5)
        gate.active_at = idle
        self.cfg.password = "a long enough password"
        self.assertEqual(self.get("/api/home")[0], 401)
        self.assertEqual(gate.active_at, idle)  # a stranger is not someone using it

    def test_before_the_first_wikimedia_request_the_shared_gate_is_marked(self):
        gate = wclient.Gate()
        with mock.patch.object(wclient, "GATE", gate):
            self.get("/api/home")
        self.assertGreater(gate.active_at, time.monotonic() - 5)

    def test_another_sites_picture_reads_nothing_over_plain_http(self):
        # To http://<LAN address> a browser doesn't say which site a read comes from.
        browser = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}
        for path in ("/api/item?system=gb&qid=Q301&open=1", "/api/home", "/api/plugins/x/search?q=a"):
            self.assertEqual(self.get(path, browser)[0], 403, path)
        for path in ("/api/home", "/api/games?system=gb"):  # the page itself, https, and no browser at all
            for h in ({**browser, "X-Poll": "0"}, {**browser, "Sec-Fetch-Site": "same-origin"}, {"User-Agent": "curl/8"}):
                self.assertEqual(self.get(path, h)[0], 200, (path, h))
        self.assertEqual(self.get("/api/corrections/export", browser)[0], 200)  # a link on the page
        self.assertEqual(self.get("/api/plugins/x/ui.js", browser)[0], 404)  # a plugin's own file: looked for
        self.assertEqual(self.get("/api/home", {**browser, "X-Poll": "0", "Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_a_file_that_changed_is_never_sent_as_the_one_planned(self):
        f = Path(self.tmp.name) / "game.sfc"
        f.write_bytes(b"R" * 5000)
        entry = storage.Entry(5000, "k", "game", f)
        self.svc.card_source = lambda card, path: entry
        self.assertEqual(self.get("/api/cards/file?id=a&path=b")[:2], (200, b"R" * 5000))
        for now in (6000, 4900):
            f.write_bytes(b"R" * now)
            status, body, _ = self.get("/api/cards/file?id=a&path=b")
            self.assertEqual((status, b"changed" in body), (409, True), now)

        class Short:  # it got shorter while it was read: what came must not look whole
            src = None
            size = 5000

            def open(self):
                return io.BytesIO(b"R" * 4900)
        self.svc.card_source = lambda card, path: Short()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(http.client.IncompleteRead) as short:
            self.get("/api/cards/file?id=a&path=b")
        self.assertEqual(short.exception.partial, b"R" * 4900)

    def test_a_write_that_makes_no_sense_is_refused(self):
        for path, body in (("/api/send", {"key": "a", "device": None}), ("/api/devices/delete", {"id": []}),
                           ("/api/jobs/cancel", {"id": None}), ("/api/transfers/cancel", {"id": 10 ** 30}),
                           ("/api/settings", {"interval": float("inf")})):
            self.assertEqual(self.post(path, body)[0], 400, path)

    def test_static_paths_are_strict(self):
        for p in ("/static/../store.py", "/static/%2e%2e/app.py", "/static/app.js.bak"):
            self.assertEqual(self.get(p)[0], 404, p)
        for p in ("/static/fonts/../app.js", "/static/other/app.js", "/static/fonts/OFL-ibm-plex-sans.txt"):
            self.assertEqual(self.get(p)[0], 404, p)

    def test_fonts_are_served_from_this_site(self):
        status, body, headers = self.get("/static/fonts/ibm-plex-sans-latin-400-normal.woff2")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "font/woff2")
        self.assertEqual(body[:4], b"wOF2")
        self.assertIn("font-src 'self'", headers["Content-Security-Policy"])
        css = self.get("/static/app.css")[1].decode()
        names = re.findall(r"url\(\"?/static/(fonts/[^)\"]+)", css)
        self.assertGreaterEqual(len(names), 3)
        for name in names:
            self.assertEqual(self.get("/static/" + name)[0], 200, name)

    def test_rank_and_stamp_badges_are_served(self):
        names = [f"rank-{i}" for i in range(1, 6)] + [f"stamp-{s}" for s in
                                                      ("cult", "port", "import", "remake", "infamous")]
        for name in names:
            status, body, headers = self.get(f"/static/badges/{name}.png")
            self.assertEqual(status, 200, name)
            self.assertEqual(headers["Content-Type"], "image/png")
            self.assertEqual(body[:4], b"\x89PNG")
            self.assertIn("max-age=86400", headers["Cache-Control"])
        self.assertEqual(self.get("/static/badges/../app.js")[0], 404)

    def test_covers_for_games_you_dont_have(self):
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases) VALUES('gb', 'Q301', 'Lantern Moth', '[]')")
        st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('gb', 'Q301', 'R', 'Lantern Moth (USA).png')")
        png = b"\x89PNG\r\n\x1a\n fake \0\0\0\0IEND\xaeB`\x82"
        self.svc.boxart_bytes = lambda url: png
        status, body, headers = self.get("/media/box?system=gb&qid=Q301&v=1")
        self.assertEqual((status, body), (200, png))
        self.assertIn("immutable", headers["Cache-Control"])
        self.assertEqual(self.get("/media/box?system=gb&qid=Q302")[0], 404)
        self.assertEqual(self.get("/media/box?system=gb&qid=Q301", {"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.post("/api/not-interested", {"qid": "Q301"}), (200, {"ok": True}))
        self.assertEqual(self.svc.missing("gb")["total"], 0)

    def test_pages_and_pictures_for_games_you_dont_have(self):
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases, year) VALUES('gb', 'Q301', 'Lantern Moth', '[]', 1991)")
        st.run("INSERT INTO boxart(system, qid, repo, name) VALUES('gb', 'Q301', 'R', 'Lantern Moth (USA).png')")
        png = b"\x89PNG\r\n\x1a\n fake \0\0\0\0IEND\xaeB`\x82"
        urls = []
        self.svc.boxart_bytes = lambda url: urls.append(url) or png
        status, body, _ = self.get("/api/item?system=gb&qid=Q301")
        page = json.loads(body)
        self.assertEqual((status, page["name"], page["fill"]), (200, "Lantern Moth", ["title", "snap"]))
        status, body, headers = self.get(f"/media/item?system=gb&qid=Q301&i=snap&v={page['art']}")
        self.assertEqual((status, body), (200, png))
        self.assertIn("immutable", headers["Cache-Control"])
        self.assertEqual(urls, ["https://raw.githubusercontent.com/libretro-thumbnails/R/master/"
                                "Named_Snaps/Lantern%20Moth%20%28USA%29.png"])
        self.assertNotEqual(json.loads(self.get("/api/item?system=gb&qid=Q301")[1])["art"], page["art"])
        self.assertEqual(self.get(f"/media/item?system=gb&qid=Q301&i=box&v={page['box']}")[:2], (200, png))
        for bad in ("i=logo", "i=../x", "qid=Q301x&i=snap"):
            self.assertEqual(self.get(f"/media/item?system=gb&qid=Q301&{bad}")[0], 404, bad)
        self.assertEqual(self.get("/media/item?system=gb&qid=Q301&i=snap", {"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.get("/api/item?system=gb&qid=Q302")[0], 404)
        # A game the library has on that system: the page goes to the game's own.
        st.run("INSERT INTO matches(key, qid, method, score, candidates, matched_at) "
               "VALUES('lib/gb/Comet Garden (World).gb', 'Q301', 'pinned', 1, '[]', 0)")
        self.assertEqual(json.loads(self.get("/api/item?system=gb&qid=Q301")[1]),
                         {"owned": "lib/gb/Comet Garden (World).gb"})

    def test_only_the_item_page_itself_reads_from_wikimedia(self):
        st = self.svc.store
        st.run("INSERT INTO catalog(system, qid, label, aliases, enwiki) VALUES('gb', 'Q301', 'Lantern Moth', '[]', 'Lantern Moth')")
        st.set_setting("contact", "ops@example.org")
        fake = FakeNow()
        fake.go.clear()
        self.svc.client = lambda: fake
        for _ in range(3):  # a card's preview, asked again and again
            status, body, _h = self.get("/api/item?system=gb&qid=Q301")
            self.assertEqual((status, json.loads(body)["fetching"]), (200, False))
        self.assertEqual(self.svc.jobs.list(), [])
        self.assertTrue(json.loads(self.get("/api/item?system=gb&qid=Q301&open=1")[1])["fetching"])
        self.assertEqual([j["name"] for j in self.svc.jobs.list()], ["open:qid:Q301"])
        fake.go.set()
        wait_for(self.svc, "open:qid:Q301")
        # How its request is going, looked up by system and item.
        st.run("INSERT INTO requests(system, title, qid, state, progress, created_at, updated_at) "
               "VALUES('gb', 'Lantern Moth', 'Q301', 'downloading', 30, 0, 0)")
        status, body, _h = self.get("/api/requests/item?system=gb&qid=Q301")
        self.assertEqual((status, json.loads(body)["request"]["progress"]), (200, 30))
        self.assertIsNone(json.loads(self.get("/api/requests/item?system=nes&qid=Q301")[1])["request"])
        self.assertEqual(self.get("/api/requests/item?system=gb&qid=x")[0], 404)
        # A request puts the game on the list.
        status, body = self.post("/api/requests", {"system": "gb", "title": "Orbit Relay", "qid": "Q302"})
        self.assertEqual((status, body["state"]), (200, "wanted"))
        self.assertEqual(self.post("/api/requests", {"system": "gb", "title": "Orbit Relay"})[1]["already"], True)
        self.assertEqual(self.post("/api/requests", {"system": "zz", "title": "Orbit Relay"})[0], 400)

    def test_media(self):
        key = urllib.parse.quote("lib/gb/Comet Garden (World).gb")
        status, body, headers = self.get(f"/media?key={key}&i=cover")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"img")
        self.assertEqual(headers["Cache-Control"], "private, max-age=86400")
        self.assertEqual(self.get(f"/media?key={key}&i=../../x")[0], 404)

    def test_media_urls_change_with_the_art(self):
        key = "lib/gb/Comet Garden (World).gb"
        game = json.loads(self.get("/api/game?key=" + urllib.parse.quote(key))[1])
        self.assertRegex(game["art"], r"^[0-9a-f]{8}$")
        headers = self.get(f"/media?key={urllib.parse.quote(key)}&i=cover&v={game['art']}")[2]
        self.assertEqual(headers["Cache-Control"], "private, max-age=31536000, immutable")
        self.svc.store.run("UPDATE games SET cover='images/other.png' WHERE key=?", (key,))
        again = json.loads(self.get("/api/game?key=" + urllib.parse.quote(key))[1])
        self.assertNotEqual(again["art"], game["art"])

    def test_stop_for_now_and_resume(self):
        self.svc.store.set_setting("contact", "ops@example.org")
        self.assertEqual(self.post("/api/reading/stop", {}), (200, {"stopped": True}))
        self.assertTrue(json.loads(self.get("/api/reading")[1])["stopped"])
        status, body = self.post("/api/sync", {})
        self.assertEqual(status, 400)
        self.assertIn("stopped for now", body["error"])
        self.assertEqual(self.post("/api/reading/resume", {}), (200, {"stopped": False}))
        self.assertEqual(self.svc.jobs.list(), [])  # nothing was running, so nothing starts

    def test_forget_fetched_pictures(self):
        pic = self.cfg.data / "art" / "gb" / "box" / "a.png"
        pic.parent.mkdir(parents=True)
        pic.write_bytes(b"\x89PNG")
        library_art = sorted(self.cfg.libraries[0].path.rglob("*.png"))
        self.assertTrue(library_art)
        status, body = self.post("/api/pictures/forget", {})
        self.assertEqual((status, body["done"], body["pictures"]), (200, True, 1))
        self.assertFalse(pic.exists())
        self.assertEqual(sorted(self.cfg.libraries[0].path.rglob("*.png")), library_art)

    def test_writes_need_json_from_this_site(self):
        req = urllib.request.Request(self.base + "/api/settings", data=b"contact=x",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        e.exception.close()
        self.assertEqual(e.exception.code, 403)
        status, _ = self.post("/api/settings", {"contact": "x@example.org"},
                              {"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.post("/api/settings", {"contact": "x@example.org"},
                              {"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        status, body = self.post("/api/settings", {"contact": "x@example.org"},
                                 {"Origin": self.base})
        self.assertEqual(status, 200)
        self.assertEqual(body["contact"], "x@example.org")

    def test_sync_without_contact_explains(self):
        status, body = self.post("/api/sync", {})
        self.assertEqual(status, 409)
        self.assertIn("contact", body["error"])

    def test_unknown_host_names_are_turned_away(self):
        # A site that points its own name at this computer (DNS rebinding).
        self.assertEqual(self.get("/api/home", {"Host": "evil.example:8460"})[0], 421)
        status, _ = self.post("/api/settings", {"contact": "x@example.org"},
                              {"Host": "evil.example:8460", "Origin": "http://evil.example:8460"})
        self.assertEqual(status, 421)
        self.assertEqual(self.get("/api/home", {"Host": "localhost:8460"})[0], 200)
        self.assertEqual(self.get("/api/home", {"Host": "[::1]:8460"})[0], 200)
        self.cfg.hostnames = ["notes.home.arpa"]
        self.assertEqual(self.get("/api/home", {"Host": "notes.home.arpa"})[0], 200)
        self.cfg.hostnames = []

    def test_writes_need_an_honest_length(self):
        port = self.httpd.server_address[1]
        for length in ("-1", "abc"):
            c = http.client.HTTPConnection("127.0.0.1", port)
            c.putrequest("POST", "/api/settings")
            c.putheader("Content-Type", "application/json")
            c.putheader("Content-Length", length)
            c.endheaders()
            c.send(b'{"contact": "x@example.org"}')
            self.assertEqual(c.getresponse().status, 400, length)
            c.close()

    def test_refuses_to_listen_openly_without_a_password(self):
        cfg = Config(data=self.cfg.data, host="0.0.0.0", port=0)
        with self.assertRaises(SystemExit):
            server.serve(Service(cfg))

    def test_exposure_rules(self):
        Cfg = lambda **kw: Config(data=self.cfg.data, **kw)
        for cfg in (Cfg(host="0.0.0.0"), Cfg(hostnames=["notes.example"]),
                    Cfg(host="0.0.0.0", password="change me"), Cfg(password="short")):
            with self.assertRaises(SystemExit, msg=repr(cfg)):
                server.check_exposure(cfg)
        for cfg in (Cfg(), Cfg(host="0.0.0.0", password="a long passphrase"),
                    Cfg(hostnames=["notes.example"], open=True)):
            server.check_exposure(cfg)

    def test_a_password_does_not_open_the_door_to_other_names(self):
        self.cfg.password = "a long passphrase"
        good = base64.b64encode(b"x:a long passphrase").decode()
        self.assertEqual(self.get("/api/home", {"Host": "attacker.example:8460",
                                                "Authorization": f"Basic {good}"})[0], 421)

    def test_wrong_passwords_lock_the_address_out(self):
        self.cfg.password = "a long passphrase"
        server._FAILURES = server._Failures(limit=3)
        bad = base64.b64encode(b"x:guess").decode()
        codes = [self.get("/api/home", {"Authorization": f"Basic {bad}"})[0] for _ in range(4)]
        self.assertEqual(codes, [401, 401, 401, 429])
        server._FAILURES = server._Failures()

    def test_the_lockout_keeps_no_entry_per_visitor(self):
        f = server._Failures(limit=3)
        for i in range(1000):
            f.blocked(f"198.51.100.{i % 250}")
        self.assertEqual(f._seen, {})
        for _ in range(3):
            f.add("203.0.113.9")
        self.assertTrue(f.blocked("203.0.113.9"))

    def test_password(self):
        self.cfg.password = "hunter2"
        self.assertEqual(self.get("/api/home")[0], 401)
        good = base64.b64encode(b"x:hunter2").decode()
        self.assertEqual(self.get("/api/home", {"Authorization": f"Basic {good}"})[0], 200)


if __name__ == "__main__":
    unittest.main()
