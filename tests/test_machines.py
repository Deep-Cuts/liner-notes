import datetime
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import library, machines
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.wiki import wikidata, wikipedia
from test_library import make_library

DAY = datetime.date(2026, 12, 12)

PAGE = """<html><body><p>Lead.</p>
<table class="infobox hproduct"><tbody>
<tr><th class="infobox-above">Game Boy</th></tr>
<tr><th class="infobox-label">Developer</th><td class="infobox-data">Nintendo R&amp;D1</td></tr>
<tr class="infobox-hiddenrow"><th class="infobox-label">Secret</th><td class="infobox-data">x</td></tr>
<tr><th class="infobox-label">Units sold</th><td class="infobox-data">118.69 million<sup class="reference">[1]</sup></td></tr>
<tr><th class="infobox-label">CPU</th><td class="infobox-data">Sharp SM83 @ 4.2&#160;MHz</td></tr>
<tr><th class="infobox-label">Memory</th><td class="infobox-data"><ul><li>8 KB RAM</li><li>8 KB Video RAM</li></ul></td></tr>
<tr><th class="infobox-label">Display</th><td class="infobox-data">STN LCD<br>160 × 144 px<style>.x{}</style></td></tr>
<tr><th class="infobox-label">Introductory price</th><td class="infobox-data">¥12,500 (equivalent to ¥14,000 in 2019); US$89.99</td></tr>
</tbody></table>
<table class="infobox"><tr><th class="infobox-label">Second</th><td class="infobox-data">no</td></tr></table>
</body></html>"""


def claim(value, rank="normal"):
    return {"rank": rank, "mainsnak": {"datavalue": {"value": value}}}


def qty(amount, unit="1"):
    return claim({"amount": f"+{amount}", "unit": f"http://www.wikidata.org/entity/{unit}"})


class InfoboxTest(unittest.TestCase):
    def test_reads_the_first_infobox_without_references_or_hidden_rows(self):
        rows = wikipedia.infobox(PAGE)
        self.assertEqual(rows[:5], [("Developer", "Nintendo R&D1"), ("Units sold", "118.69 million"),
                                    ("CPU", "Sharp SM83 @ 4.2 MHz"), ("Memory", "8 KB RAM; 8 KB Video RAM"),
                                    ("Display", "STN LCD; 160 × 144 px")])
        self.assertNotIn("Secret", dict(rows))
        self.assertNotIn("Second", dict(rows))

    def test_facts_take_quantities_dollars_and_the_preferred_figure(self):
        ent = {"claims": {
            "P176": [claim({"id": "Q8093"})], "P880": [claim({"id": "Q1"}), claim({"id": "Q2"}, "deprecated")],
            "P2664": [qty(200000000), {**qty(118690000), "rank": "preferred"}],
            "P2284": [qty(12500, "Q8146"),
                      {**qty(49.95, "Q4917"), "qualifiers": {"P585": [{"datavalue": {"value": {"time": "+2001-12-00T00:00:00Z", "precision": 10}}}]}},
                      {**qty(89.99, "Q4917"), "qualifiers": {"P585": [{"datavalue": {"value": {"time": "+1989-07-31T00:00:00Z", "precision": 11}}}]}}],
            "P2669": [claim({"time": "+2003-03-31T00:00:00Z", "precision": 11}),
                      claim({"time": "+2001-00-00T00:00:00Z", "precision": 9})],
            "P156": [claim({"id": "Q186437"})]}}
        f = machines.facts_of(ent)
        self.assertEqual(f["maker"], ["Q8093"])
        self.assertEqual(f["cpu"], ["Q1"])
        self.assertEqual(f["sold"], 118690000)
        self.assertEqual(f["price"], 89.99)
        self.assertEqual(f["ended"], "2003-03-31")
        self.assertEqual(f["followed"], ["Q186437"])


class MachinesTest(unittest.TestCase):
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

    def tearDown(self):
        self.assertEqual(self.st.all("SELECT message FROM events WHERE message LIKE '%could not be told%'"), [])

    def add(self, system, count=1, name="Game"):
        for _ in range(count):
            self.n += 1
            key = f"lib/{system}/{name} {self.n}.bin"
            self.st.run("""INSERT INTO games(key, library, folder, system, path, name, sort_name, added_at, seen_at)
                           VALUES(?, 'lib', ?, ?, ?, ?, ?, 0, 0)""",
                        (key, system, system, f"{name} {self.n}.bin", f"{name} {self.n}", f"{name} {self.n}"))
        return key

    def machine(self, system, facts=None, infobox=(), enwiki=None):
        self.st.run("INSERT OR REPLACE INTO machines(system, qid, enwiki, facts, infobox, fetched_at) VALUES(?,?,?,?,?,?)",
                    (system, "Q0", enwiki, json.dumps(facts or {}), json.dumps(list(infobox)), time.time()))

    # -- reading ------------------------------------------------------------------------------

    def test_read_stores_each_machine_and_its_engineers_once(self):
        ents = {"Q186437": {"claims": {"P176": [claim({"id": "Q8093"})], "P2664": [qty(118690000)]},
                            "sitelinks": {"enwiki": {"title": "Game Boy"}}}}

        def entities(client, ids, props=""):
            if "claims" in props or not props:
                return {q: ents.get(q, {}) for q in ids}
            return {q: {"labels": {"en": {"value": "Nintendo"}}} for q in ids}

        def fetch(client, title, with_infobox=False):
            doc = {"lead": f"<p>{title} was a machine.</p>", "sections": [], "words": 4, "revid": 1}
            if with_infobox:
                doc["infobox"] = [("CPU", "Sharp SM83"), ("Memory", "8 KB RAM")]
            if title == "Gunpei Yokoi":
                raise ValueError("bad page")
            return doc
        with mock.patch.object(wikidata, "entities", entities), mock.patch.object(wikipedia, "fetch", fetch):
            report = machines.read(self.st, client=None)
        self.assertEqual(report["machines"], 3)  # gb, segacd, psx
        gb = self.st.one("SELECT * FROM machines WHERE system = 'gb'")
        self.assertEqual(json.loads(gb["facts"])["sold"], 118690000)
        self.assertEqual(json.loads(gb["infobox"]), [["CPU", "Sharp SM83"], ["Memory", "8 KB RAM"]])
        self.assertEqual(self.st.one("SELECT label FROM labels WHERE qid = 'Q8093'")["label"], "Nintendo")
        titles = {r["title"] for r in self.st.all("SELECT title FROM articles")}
        self.assertIn("Satoru Okada", titles)  # an engineer of a machine on the shelf
        self.assertIn("Ken Kutaragi", titles)
        self.assertNotIn("Jay Miner", titles)  # none of his machines are here
        self.assertTrue(self.st.one("SELECT 1 AS x FROM wiki_failures WHERE key = 'Gunpei Yokoi'"))
        self.assertEqual(machines.due(self.st), [])  # read: not due again for a month
        with mock.patch.object(wikidata, "entities", entities), mock.patch.object(wikipedia, "fetch", fetch):
            self.assertEqual(machines.read(self.st, client=None), {"machines": 0, "people": 0})

    # -- the Systems page ---------------------------------------------------------------------

    def test_family_tree_gives_makers_lanes_and_computers_their_own(self):
        self.add("nes", 3)
        self.add("snes", 2)
        self.add("lynx")
        self.add("c64")
        self.machine("gb", {"ended": "2003-03-31", "sold": 118690000, "followed": ["Q203992"]})
        t = self.svc.machines_view(time.mktime(DAY.timetuple()))["tree"]
        names = [l["name"] for l in t["lanes"]]
        self.assertEqual(names[0], "Nintendo")  # the most games first
        self.assertEqual(names[-1], "Computers")
        self.assertIn(machines.LANES_ALONE, names)  # Atari, Sega and Sony have one machine each here
        nin = t["lanes"][0]["machines"]
        self.assertEqual([m["system"] for m in nin], ["nes", "gb", "snes"])  # by year
        gb = nin[1]
        self.assertEqual((gb["start"], gb["end"], gb["sold"], gb["games"]), (1989, 2003, 118690000, 2))
        self.assertEqual(gb["followed"], ["gbc"])
        self.assertEqual(t["games"], 2 + 1 + 1 + 3 + 2 + 1 + 1)

    def test_a_machine_counts_the_games_its_shelf_shows(self):
        keys = [self.add("c64") for _ in range(3)]
        self.st.run("INSERT INTO copies(key, system, grp, rank) VALUES(?,?,?,?)", (keys[0], "c64", keys[0], 0))
        self.st.run("INSERT INTO copies(key, system, grp, rank) VALUES(?,?,?,?)", (keys[1], "c64", keys[0], 1))
        self.assertEqual(machines._shelf_counts(self.st)["c64"], 2)
        self.assertEqual(self.svc.welcome()["counts"]["games"], sum(s["games"] for s in self.svc.systems_list()))
        self.svc.update_settings({"hide_copies": False})
        self.assertEqual(machines._shelf_counts(self.st)["c64"], 3)

    def test_engineers_and_chips_come_from_your_shelf(self):
        self.add("nes", 5)
        self.add("c64", 2)
        self.add("snes", 3)
        v = self.svc.machines_view(time.mktime(DAY.timetuple()))
        names = {e["name"] for e in v["engineers"]}
        self.assertIn("Masayuki Uemura", names)
        self.assertIn("Bob Yannes", names)
        self.assertNotIn("Jay Miner", names)
        ken = next(e for e in v["engineers"] if e["name"] == "Ken Kutaragi")
        self.assertEqual([(m["system"], m["mine"]) for m in ken["machines"]][:2], [("snes", True), ("psx", True)])
        chip = v["chips"][0]
        self.assertEqual(chip["id"], "6502")  # the Z80 runs one machine of yours: no story
        self.assertEqual([m["system"] for m in chip["machines"]], ["c64", "nes", "snes"])  # by year
        self.assertEqual(chip["games"], 10)

    def test_a_successor_counted_with_its_forebear_keeps_no_figure_of_its_own(self):
        self.add("gbc")
        self.machine("gb", infobox=[("Units sold", "118.69 million")])
        self.machine("gbc", {"sold": 118690000},  # its follows name the Game Boy Pocket, not the Game Boy
                     infobox=[("Units sold", "118.69 million (combined with the Game Boy)")])
        rows = {m["system"]: m for l in self.svc.machines_view()["tree"]["lanes"] for m in l["machines"]}
        self.assertEqual((rows["gb"]["sold"], rows["gbc"]["sold"]), (118690000, None))

    def test_an_engineer_reads_without_the_parentheses_after_their_name(self):
        self.add("c64")
        self.st.run("INSERT INTO articles(title, lead, fetched_at, checked_at) VALUES('Bob Yannes', "
                    "'<p>Robert Yannes (born 1957) is an American engineer. He designed the SID. He founded Ensoniq.</p>', 0, 0)")
        bob = next(e for e in self.svc.machines_view(time.mktime(DAY.timetuple()))["engineers"] if e["name"] == "Bob Yannes")
        self.assertEqual(bob["lead"], "Robert Yannes is an American engineer. He designed the SID.")

    def test_rivals_need_two_machines_with_sales(self):
        self.add("megadrive", 4)
        self.add("snes", 3)
        self.machine("megadrive", {"sold": 30750000})
        self.assertEqual(self.svc.machines_view()["rivals"], [])
        self.machine("snes", infobox=[("Units sold", "49.1 million")])
        r = self.svc.machines_view()["rivals"]
        self.assertEqual(r[0]["name"], "The 16-bit war")
        self.assertEqual([(m["system"], m["sold"]) for m in r[0]["machines"]], [("snes", 49.1e6), ("megadrive", 30750000)])

    # -- a system's page ----------------------------------------------------------------------

    def test_sleeve_tells_life_carts_and_the_hood(self):
        for qid, year in (("Q1", 1989), ("Q2", 1989), ("Q3", 1991), ("Q4", 1994)):
            self.st.run("INSERT INTO catalog(system, qid, label, year, links) VALUES('gb', ?, ?, ?, 5)", (qid, qid, year))
        comet = "lib/gb/Comet Garden (World).gb"
        self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, 'Q3', 'title', 0)", (comet,))
        self.st.run("INSERT INTO cartridge(key, facts) VALUES(?, ?)",
                    (comet, json.dumps({"facts": [["Cartridge", "MBC3 + timer + RAM + battery"]]})))
        self.machine("gb", {"ended": "2003-03-31"}, enwiki="Game Boy",
                     infobox=[("CPU", "Sharp SM83 @ 4.2 MHz"), ("Memory", "8 KB RAM; 8 KB Video RAM"),
                              ("Introductory price", "¥12,500 (equivalent to ¥14,000 in 2019); US$89.99")])
        self.st.run("INSERT INTO articles(title, lead, fetched_at, checked_at) VALUES('Game Boy', "
                    "'<p>The Game Boy is a handheld. It sold well. It had a link cable.</p>', 0, 0)")
        s = self.svc.machine("gb")
        self.assertEqual(s["lead"], "The Game Boy is a handheld. It sold well.")
        self.assertEqual(s["price"], 89.99)
        self.assertEqual([d["name"] for d in s["designers"]], ["Gunpei Yokoi", "Satoru Okada"])
        self.assertEqual([(y["year"], y["games"], y["mine"]) for y in s["life"]],
                         [(1989, 2, 0), (1990, 0, 0), (1991, 1, 1), (1992, 0, 0), (1993, 0, 0), (1994, 1, 0)])
        c = s["carts"]
        self.assertEqual((c["read"], c["games"]), (1, 1))
        self.assertEqual([(p["kind"], p["name"]) for p in c["parts"]],
                         [("extra", "Real-time clock"), ("battery", "Battery-backed save"), ("mapper", "MBC3")])
        self.assertEqual([h["part"] for h in s["hood"]], ["cpu", "memory"])
        self.assertIsNone(self.svc.machine("nonesuch"))

    def test_a_life_with_no_end_on_record_ends_with_its_catalogue_not_its_homebrew(self):
        rows = [(f"Q{i}", 1990 + i % 4) for i in range(60)] + [("Q900", 2021)]
        self.st.many("INSERT INTO catalog(system, qid, label, year, links) VALUES('gb', ?, ?, ?, 1)",
                     [(q, q, y) for q, y in rows])
        s = self.svc.machine("gb")
        self.assertEqual(s["end"], 1993)
        self.assertEqual(s["life"][-1]["year"], 1994)  # the year after its end, and no further

    def test_hood_keeps_the_machine_as_it_launched(self):
        self.machine("gb", infobox=[("CPU", "Original: Nintendo DMG-CPU (Sharp LR35902); Pocket/Light: Nintendo CPU MGB"),
                                    ("Display", "Original: STN LCD; 160 × 144 px; Pocket/Light: FSTN LCD")])
        self.assertEqual([h["text"] for h in machines.hood(self.st, "gb")],
                         ["Nintendo DMG-CPU (Sharp LR35902)", "STN LCD; 160 × 144 px"])

    def test_hood_stays_empty_without_a_cpu_or_memory(self):
        self.machine("gb", infobox=[("Display", "LCD")])
        self.assertEqual(machines.hood(self.st, "gb"), [])
        self.machine("gb", infobox=[("CPU", "a " * 80)])
        self.assertLessEqual(len(machines.hood(self.st, "gb")[0]["text"]), 90)


if __name__ == "__main__":
    unittest.main()
