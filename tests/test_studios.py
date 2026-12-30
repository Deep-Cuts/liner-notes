import datetime
import json
import tempfile
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import library, studios
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.wiki.client import WikiError
from test_library import make_library

COMET = "lib/gb/Comet Garden (World).gb"


def ent(qid, label, claims=None, enwiki=None):
    return {"id": qid, "labels": {"en": {"value": label}}, "claims": claims or {},
            "sitelinks": {"enwiki": {"title": enwiki}} if enwiki else {}}


def item(prop, qid, start=None, end=None, rank="normal"):
    st = {"rank": rank, "mainsnak": {"datavalue": {"type": "wikibase-entityid", "value": {"id": qid}}}}
    quals = {}
    if start:
        quals["P580"] = [{"datavalue": {"value": {"time": f"+{start}-00-00T00:00:00Z"}}}]
    if end:
        quals["P582"] = [{"datavalue": {"value": {"time": f"+{end}-00-00T00:00:00Z"}}}]
    if quals:
        st["qualifiers"] = quals
    return st


def when(year):
    return {"mainsnak": {"datavalue": {"type": "time", "value": {"time": f"+{year}-03-01T00:00:00Z", "precision": 11}}}}


ULTIMATE = ent("Q100", "Ultimate Play the Game", {
    "P571": [when(1982)], "P576": [when(1988)], "P112": [item("P112", "Q201"), item("P112", "Q202")],
    "P159": [item("P159", "Q301")], "P740": [item("P740", "Q300")], "P1366": [item("P1366", "Q101")],
    "P127": [item("P127", "Q201"), item("P127", "Q400", start=1987)],  # a founder is not listed as an owner
}, enwiki="Ultimate Play the Game")
RARE = ent("Q101", "Rare Ltd.", {"P571": [when(1985)], "P1365": [item("P1365", "Q100")],
                            "P749": [item("P749", "Q401", start=2002), item("P749", "Q402", start=1994, end=2002)]})
NAMES = {"Q201": "Tim Stamper", "Q202": "Chris Stamper", "Q300": "Ashby-de-la-Zouch", "Q400": "U.S. Gold",
         "Q401": "Microsoft", "Q402": "Nintendo", "Q900": "David Wise"}
UK = ("Q302", "United Kingdom")


class FakeClient:
    def __init__(self):
        self.calls = []

    def json(self, url, params):
        ids = params["ids"].split("|")
        self.calls.append(ids)
        out = {}
        for q in ids:
            if q in ("Q100", "Q101"):
                out[q] = {"Q100": ULTIMATE, "Q101": RARE}[q]
            elif q in NAMES:
                out[q] = ent(q, NAMES[q])
        return {"entities": out}


class StudiosTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")
        self.n = 0

    def game(self, title, year, dev, people=(), key=None):
        """A game on your shelf developed by `dev`, crediting `people` as composer."""
        self.n += 1
        qid = f"Q{self.n}"
        if key is None:
            key = f"lib/gb/G{self.n}.gb"
            self.st.run("""INSERT INTO games(key, library, folder, system, path, name, sort_name, year, added_at, seen_at)
                           VALUES(?, 'lib', 'gb', 'gb', ?, ?, ?, ?, 0, 0)""", (key, f"G{self.n}.gb", title, title.lower(), year))
        facts = {"facts": {"P178": [{"id": dev}], "P86": [{"id": p} for p in people]}}
        self.st.run("INSERT INTO catalog(system, qid, label, year, links, enwiki) VALUES('gb', ?, ?, ?, 10, ?)", (qid, title, year, title))
        self.st.run("INSERT INTO items(qid, label, description, enwiki, facts, fetched_at) VALUES(?, ?, '', ?, ?, 0)",
                    (qid, title, title, json.dumps(facts)))
        self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, ?, 'title', 0)", (key, qid))
        return qid

    def shelf(self):
        for t, y in (("Jetpac", 1983), ("Knight Lore", 1984), ("Alien 8", 1985)):
            self.game(t, y, "Q100", people=["Q900"] if t != "Jetpac" else ())
        for t, y in (("Snake Rattle", 1990), ("Battletoads", 1991), ("Donkey Kong Country", 1994)):
            self.game(t, y, "Q101", people=["Q900"], key=COMET if t == "Donkey Kong Country" else None)
        self.game("Knight Lore", 1984, "Q101")  # credited to Rare, out before Rare was founded
        self.game("One-off", 1990, "Q102")  # one game: not read
        self.game("Team Game", 1996, "Q103", people=["Q900"])  # a team U.S. Gold owns, as it owns Ultimate

    def test_reading_reduces_each_studio_and_names_what_it_points_at(self):
        self.shelf()
        self.st.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES(?, ?, NULL, 0)", UK)
        self.assertEqual(studios.due(self.st), ["Q101", "Q100"])  # most games of yours first
        client = FakeClient()
        self.assertEqual(studios.read(self.st, client), {"studios": 2})
        self.assertEqual(studios.due(self.st), [])
        self.assertEqual(studios.due(self.st, time.time() + studios.REFRESH + 1), ["Q101", "Q100"])
        self.st.run("UPDATE studios SET facts = json_set(facts, '$.reader', 1) WHERE qid = 'Q101'")
        self.assertEqual(studios.due(self.st), ["Q101"])  # read by an older reader: read again
        f = json.loads(self.st.one("SELECT facts FROM studios WHERE qid = 'Q100'")["facts"])
        self.assertEqual((f["founded"], f["closed"], f["became"], f["place"]), (1982, 1988, ["Q101"], "Q300"))
        self.assertEqual(f["owners"], [{"id": "Q400", "start": 1987, "end": None}])
        self.assertEqual(self.st.one("SELECT label FROM labels WHERE qid = 'Q201'")["label"], "Tim Stamper")
        self.assertEqual(studios.lines(self.st, f),
                         "Founded in 1982 in Ashby-de-la-Zouch by Tim Stamper and Chris Stamper. "
                         "Owned by U.S. Gold from 1987. It became Rare in 1988.")
        self.assertIn("in the United Kingdom", studios.lines(self.st, {**f, "place": "Q302"}))
        # An owner that is also what it became is told once, as what it became.
        f["owners"].append({"id": "Q101", "start": None, "end": None})
        self.assertTrue(studios.lines(self.st, f).endswith("Owned by U.S. Gold from 1987. It became Rare in 1988."))

    def test_a_studio_whose_names_could_not_be_read_is_read_again(self):
        self.shelf()

        class Failing(FakeClient):
            def json(self, url, params):
                if self.calls:
                    raise WikiError("gave up")
                return super().json(url, params)
        with self.assertRaises(WikiError):
            studios.read(self.st, Failing())
        self.assertEqual(self.st.all("SELECT qid FROM studios"), [])
        self.assertEqual({r["key"] for r in self.st.all("SELECT key FROM wiki_failures")}, {"Q100", "Q101"})

    def test_a_studio_tells_a_band_and_a_search_card(self):
        self.shelf()
        self.st.run("INSERT INTO labels(qid, label, enwiki, fetched_at) VALUES('Q900', 'David Wise', NULL, 0)")
        studios.read(self.st, FakeClient())
        rare = studios.told(self.st, "Q101")
        self.assertEqual((rare["count"], rare["founded"], rare["first"], rare["last"]), (3, 1985, 1990, 1994))
        self.assertEqual(rare["text"], "Founded in 1985. It grew out of Ultimate Play the Game. "
                                       "Owned by Nintendo from 1994, then Microsoft from 2002.")
        self.assertEqual([(l["role"], l["name"], l["count"]) for l in rare["links"]],
                         [("Grew out of", "Ultimate Play the Game", 3), ("Owned by", "Nintendo", 0), ("Owned by", "Microsoft", 0)])
        ultimate = studios.told(self.st, "Q100")
        # Rare is what Ultimate became, so going there is not leaving; nor is a team with the same owner.
        self.assertEqual(ultimate["moves"], [])
        self.st.run("UPDATE studios SET facts = json_set(facts, '$.became', json('[]')) WHERE qid = 'Q100'")
        self.assertEqual(studios.told(self.st, "Q100")["moves"],
                         [{"qid": "Q900", "name": "David Wise", "to": "Q101", "to_name": "Rare", "year": 1990}])
        self.assertEqual(rare["moves"], [])  # nobody left Rare for another studio of yours
        self.assertEqual(sorted(b["qid"] for b in studios.band(self.st, datetime.date(2026, 12, 14))), ["Q100", "Q101"])
        self.st.run("INSERT INTO studios(qid, label, facts, fetched_at) VALUES('Q103', 'Team', ?, 0)",
                    (json.dumps({"owners": [{"id": "Q400", "start": None, "end": None}]}),))
        self.assertEqual(studios._family(self.st, "Q100", json.loads(self.st.one("SELECT facts FROM studios WHERE qid = 'Q100'")["facts"])),
                         {"Q100", "Q400", "Q103"})
        self.assertEqual(studios.find(self.st, "rare"), "Q101")
        self.assertEqual(studios.find(self.st, "Ultimate: Play the Game"), "Q100")
        self.assertIsNone(studios.find(self.st, "Ultimate"))  # names a studio exactly or not at all
        p = self.svc.person("Rare")
        self.assertEqual((p["kind"], p["count"], p["name"]), ("studio", 3, "Rare"))
        self.assertEqual([g["year"] for g in p["games"]], [1990, 1991, 1994])
        self.assertIn("studios", [b["id"] for b in self.svc.bands()["bands"]])


if __name__ == "__main__":
    unittest.main()
