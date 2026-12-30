import json
import tempfile
import time
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import fits, library
from linernotes.app import Service
from linernotes.config import Config, Library
from test_library import make_library

COMET = "lib/gb/Comet Garden (World).gb"
ORBIT = "lib/gb/Orbit, The (USA).gb"


class FitsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0)
        self.svc = Service(self.cfg)
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")
        self.n = 0

    def item(self, qid, label, facts, year=1992, links=10, catalog=True):
        if catalog:
            self.st.run("INSERT OR REPLACE INTO catalog(system, qid, label, aliases, year, links, enwiki) "
                        "VALUES('gb',?,?,'[]',?,?,?)", (qid, label, year, links, label))
        self.st.run("INSERT OR REPLACE INTO items(qid, label, description, enwiki, facts, fetched_at) VALUES(?,?,'',?,?,?)",
                    (qid, label, label, json.dumps({"facts": facts}), time.time()))

    def own(self, key, qid):
        self.st.run("INSERT OR REPLACE INTO matches(key, qid, method, matched_at) VALUES(?,?,'title',0)", (key, qid))

    def label(self, qid, label, enwiki=None):
        self.st.run("INSERT OR REPLACE INTO labels(qid, label, enwiki, fetched_at) VALUES(?,?,?,0)", (qid, label, enwiki))

    def add(self, name, qid, year=1994):
        self.n += 1
        key = f"lib/gb/{name}.gb"
        self.st.run("""INSERT INTO games(key, library, folder, system, path, name, sort_name, year, added_at, seen_at)
                       VALUES(?, 'lib', 'gb', 'gb', ?, ?, ?, ?, 0, 0)""", (key, f"{name}.gb", name, name.lower(), year))
        self.own(key, qid)
        return key

    def test_a_game_fits_its_series_people_chip_and_machine(self):
        kondo = {"id": "Q500"}
        self.item("Q1", "Comet One", {"P156": [{"id": "Q2"}]}, year=1990)
        self.item("Q2", "Comet Garden", {"P155": [{"id": "Q1"}], "P179": [{"id": "Q9"}], "P86": [kondo],
                                         "P162": [{"id": "Q501"}]})
        self.item("Q3", "Orbit", {"P86": [kondo]}, year=1989)
        self.label("Q9", "Comet")
        self.label("Q500", "Koji Kondo")
        self.label("Q501", "Solo Producer")
        self.own(COMET, "Q2")
        self.own(ORBIT, "Q3")
        self.st.run("UPDATE games SET year = 1989 WHERE key = ?", (ORBIT,))
        self.st.run("UPDATE games SET year = 1992 WHERE key = ?", (COMET,))
        self.st.run("INSERT INTO cartridge(key, facts) VALUES(?, ?), (?, ?)",
                    (COMET, json.dumps({"facts": [["Cartridge", "MBC3 + timer + RAM + battery"]]}),
                     ORBIT, json.dumps({"facts": [["Cartridge", "MBC3 + timer + RAM + battery"]]})))
        f = self.svc.fit(COMET)
        s = f["series"]
        self.assertEqual((s["name"], s["at"], s["owned"]), ("Comet", 1, 1))
        self.assertEqual([g["qid"] for g in s["games"]], ["Q1", "Q2"])
        self.assertEqual([(p["name"], p["role"], p["games"]) for p in f["people"]],
                         [("Koji Kondo", "Composer", 2), ("Solo Producer", "Producer", 1)])
        self.assertEqual(f["people"][0]["first"], {"name": "The Orbit", "year": 1989})
        self.assertEqual((f["chip"]["kind"], f["chip"]["name"], f["chip"]["count"]), ("extra", "Real-time clock", 2))
        self.assertEqual(f["chip"]["examples"], ["The Orbit"])
        self.assertEqual((f["machine"]["system"], f["machine"]["year"]), ("gb", 1992))

    def test_an_unmatched_game_fits_only_its_machine(self):
        self.assertEqual(list(self.svc.fit(COMET)), ["machine"])
        self.assertEqual(self.svc.fit("lib/gb/none.gb"), {})

    def test_a_search_names_a_credited_person_with_their_games_in_order(self):
        self.label("Q500", "Koji Kondo", "Koji Kondo")
        self.label("Q600", "Koji Igarashi")
        self.item("Q1", "Comet Garden", {"P86": [{"id": "Q500"}]}, year=1992)
        self.item("Q3", "Orbit", {"P86": [{"id": "Q500"}], "P57": [{"id": "Q600"}]}, year=1989)
        self.own(COMET, "Q1")
        self.own(ORBIT, "Q3")
        self.st.run("UPDATE games SET year = 1989 WHERE key = ?", (ORBIT,))
        self.st.run("UPDATE games SET year = 1992 WHERE key = ?", (COMET,))
        self.st.run("INSERT INTO articles(title, lead, fetched_at, checked_at) VALUES('Koji Kondo', "
                    "'<p>Koji Kondo (born 1960) is a Japanese composer. He wrote music. More.</p>', 0, 0)")
        p = self.svc.person("koji kondo")
        self.assertEqual((p["name"], p["role"], p["count"], p["first"], p["last"]), ("Koji Kondo", "Composer", 2, 1989, 1992))
        self.assertEqual(p["lead"], "Koji Kondo is a Japanese composer. He wrote music.")
        self.assertEqual([(g["qid"], g["year"]) for g in p["games"]], [("Q3", 1989), ("Q1", 1992)])  # the credited year
        self.assertNotIn("reading", p)
        self.assertEqual(self.svc.person("koji"), {})  # two people of that name: none is meant
        self.assertEqual(self.svc.person("kon"), {})  # too short to name anyone
        self.assertEqual(self.svc.person("igarashi")["name"], "Koji Igarashi")

    def test_a_name_is_found_without_its_accents_and_in_any_order(self):
        self.label("Q500", "Frédéric Motte")
        self.item("Q1", "Comet Garden", {"P86": [{"id": "Q500"}]}, year=1992)
        self.own(COMET, "Q1")
        for asked in ("Frédéric Motte", "frederic motte", "Motte Frederic"):
            self.assertEqual(self.svc.person(asked).get("name"), "Frédéric Motte", asked)

    def test_a_person_counts_no_hidden_adult_game(self):
        self.label("Q500", "Koji Kondo")
        for qid, key in (("Q1", COMET), ("Q3", ORBIT)):
            self.item(qid, qid, {"P86": [{"id": "Q500"}]})
            self.own(key, qid)
        self.assertEqual(self.svc.person("koji kondo")["count"], 2)
        self.svc.correct({"system": "gb", "kind": "adult", "subject": "Q3", "value": "1"})
        self.assertEqual(self.svc.person("koji kondo")["count"], 1)
        self.svc.update_settings({"adult_content": "blur"})
        self.assertEqual(self.svc.person("koji kondo")["count"], 2)

    def test_a_search_names_an_engineer_with_their_machines(self):
        p = self.svc.person("Gunpei Yokoi")
        self.assertEqual((p["kind"], p["name"]), ("engineer", "Gunpei Yokoi"))
        gb = next(m for m in p["machines"] if m["system"] == "gb")
        self.assertEqual((gb["mine"], gb["games"]), (True, 2))
        self.assertEqual(self.svc.person("comet garden"), {})  # a game, not a person


if __name__ == "__main__":
    unittest.main()
