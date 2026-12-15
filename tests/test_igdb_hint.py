import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import igdb, igdb_hint
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.web import server
from test_gamelists import FakeIgdb, http_error
from test_library import make_library

# IGDB's games: the SNES is 19 and the Super Famicom 58; the Game Boy 33, the Game Boy Color 22.
GAMES = [
    {"id": 1, "name": "Comet Garden", "platforms": [19]},
    {"id": 2, "name": "Lantern Moth: The Long Night", "platforms": [19]},
    {"id": 3, "name": "Hoshi no Kakera", "alternative_names": [{"name": "Star Shards"}], "platforms": [58]},
    {"id": 4, "name": "Moth Racer DX", "platforms": [22]},
    {"id": 5, "name": "Moth Racer", "platforms": [33, 22]},
]


class HintTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], host="127.0.0.1", port=0)
        self.svc = Service(self.cfg)
        self.fake = FakeIgdb(GAMES)
        self.svc.igdb_post = self.fake
        for kept in (igdb_hint._lists, igdb_hint._seen, igdb_hint._failed):
            kept.clear()
        self.svc.store.many(
            "INSERT INTO catalog(system, qid, label, aliases, dumped) VALUES(?, ?, ?, ?, 0)",
            [("snes", "Q1", "Comet Garden", "[]"),
             ("snes", "Q2", "Lantern Moth", "[]"),  # IGDB adds a subtitle: its name rules
             ("snes", "Q3", "Star Shards (Japan)", '["Hoshi no Kakera"]'),  # an alias, on the Super Famicom
             ("snes", "Q4", "Never Released Here", "[]"),
             ("gb", "Q5", "Moth Racer DX", "[]"),  # IGDB has it on the Game Boy Color only
             ("gb", "Q6", "Moth Racer", "[]")])

    def hint(self, *games):
        return self.svc.igdb_hint(list(games))

    def test_nothing_without_igdb(self):
        self.assertEqual(self.hint("snes:Q1"), {"on": False, "known": {}})
        self.assertEqual(self.fake.queries, [])

    def test_the_games_igdb_lists_on_their_system(self):
        self.svc.store.set_setting("igdb", {"id": "id", "secret": "secret"})
        got = self.hint("snes:Q1", "snes:Q2", "snes:Q3", "snes:Q4", "gb:Q5", "gb:Q6")
        self.assertEqual(got, {"on": True, "known": {
            "snes:Q1": "Comet Garden", "snes:Q2": "Lantern Moth: The Long Night",
            "snes:Q3": "Hoshi no Kakera", "gb:Q6": "Moth Racer"}})
        # The SNES and the Super Famicom are read, the Game Boy alone: the Game Boy Color is a system of its own.
        read = sorted(int(q.split("platforms = (", 1)[1].split(")", 1)[0]) for q in self.fake.queries)
        self.assertEqual(read, [19, 33, 58])
        self.assertTrue((self.cfg.data / "igdb" / "platform-19.json").exists())  # igdb.py's own list, kept
        # Asked again: nothing read from IGDB, the answers kept.
        self.assertEqual(self.hint("snes:Q1", "gb:Q5")["known"], {"snes:Q1": "Comet Garden"})
        self.assertEqual(len(self.fake.queries), 3)
        # Nothing stored in the database: no correction, no IGDB match.
        self.assertEqual(self.svc.store.one("SELECT COUNT(*) AS n FROM corrections")["n"], 0)
        self.assertEqual(self.svc.store.one("SELECT COUNT(*) AS n FROM igdb")["n"], 0)

    def test_what_it_is_asked_is_checked(self):
        self.svc.store.set_setting("igdb", {"id": "id", "secret": "secret"})
        self.assertEqual(self.hint("snes:1", "nope:Q1", "gameandwatch:Q1", "snes", "snes:Q99")["known"], {})
        self.assertEqual(self.fake.queries[0].count("platforms"), 2)  # only the SNES' lists were read
        many = [f"snes:Q{i}" for i in range(100, 100 + igdb_hint.MAX_GAMES)] + ["snes:Q1"]
        self.assertEqual(self.hint(*many)["known"], {})  # past MAX_GAMES: not looked at

    def test_a_list_igdb_cannot_give(self):
        self.svc.store.set_setting("igdb", {"id": "id", "secret": "secret"})

        def down(url, body, headers, timeout=None):
            if url == igdb.TOKEN:
                return self.fake(url, body, headers)
            raise http_error(url, 503)

        self.svc.igdb_post = down
        self.assertEqual(self.hint("snes:Q1"), {"on": True, "known": {}})
        # Not asked again for an hour, even with IGDB back.
        self.svc.igdb_post = self.fake
        self.assertEqual(self.hint("snes:Q1")["known"], {})
        self.assertEqual(self.fake.queries, [])
        igdb_hint._failed.clear()
        self.assertEqual(self.hint("snes:Q1")["known"], {"snes:Q1": "Comet Garden"})
        # A month-old list is read again; while IGDB can't give it, the old one serves.
        for p in (19, 58):
            path = self.cfg.data / "igdb" / f"platform-{p}.json"
            old = time.time() - (igdb.LIST_DAYS + 1) * 86400
            os.utime(path, (old, old))
            path.write_text(json.dumps({"at": old, "games": json.loads(path.read_text())["games"]}))
            os.utime(path, (old, old))
        self.svc.igdb_post = down
        self.assertEqual(self.hint("snes:Q1")["known"], {"snes:Q1": "Comet Garden"})

    def test_the_route(self):
        self.svc.store.set_setting("igdb", {"id": "id", "secret": "secret"})
        server.Handler.service = self.svc
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}/api/igdb_hint"
        with urllib.request.urlopen(f"{base}?games=snes:Q1,snes:Q4") as r:
            self.assertEqual(json.loads(r.read()), {"on": True, "known": {"snes:Q1": "Comet Garden"}})
        with urllib.request.urlopen(base) as r:
            self.assertEqual(json.loads(r.read()), {"on": True, "known": {}})


class PlatformsTest(unittest.TestCase):
    def test_a_system_and_its_twins_never_a_sibling(self):
        self.assertEqual(igdb_hint.platforms("snes"), (19, 58))
        self.assertEqual(igdb_hint.platforms("nes"), (18, 99))
        self.assertEqual(igdb_hint.platforms("fds"), (51,))
        self.assertEqual(igdb_hint.platforms("gb"), (33,))
        self.assertEqual(igdb_hint.platforms("gbc"), (22,))
        self.assertEqual(igdb_hint.platforms("neogeo"), (80, 79))
        self.assertEqual(igdb_hint.platforms("gameandwatch"), ())


if __name__ == "__main__":
    unittest.main()
