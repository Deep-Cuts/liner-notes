import tempfile
import threading
import time
import unittest
import zipfile
import zlib
from collections import Counter
from pathlib import Path

import offline  # noqa: F401
from linernotes import clones, dat, downloads, library, romsets
from linernotes.app import Service
from linernotes.config import Config, Library
from test_downloads import FakeSab, result
from test_library import make_library


def rom(tag: str) -> bytes:
    return tag.encode() * 40  # a different checksum for each


def write_dat(folder: Path, system: str, games: dict[str, bytes]) -> None:
    body = "\n".join(f'game (\n\tname "{n}"\n\trom ( name "{n}.gb" size {len(b)} crc {zlib.crc32(b):08X} )\n)'
                     for n, b in games.items())
    (folder / f"{system} (20260101-000000).dat").write_text(f'clrmamepro (\n\tname "{system}"\n)\n{body}\n')


GB = {"Tin Knight (USA)": rom("tk-us"), "Tin Knight (Europe)": rom("tk-eu"),
      "Tin Knight (USA) (Rev 1)": rom("tk-us1"), "Hollow Family (Japan)": rom("hf-jp"),
      "Golden Blade (Japan) (En)": rom("gb-jpen"), "Comet Garden (World)": rom("cg"),
      "Lantern Moth (USA) (Proto)": rom("lm-proto"), "Orbit Relay (World)": rom("or"),
      "Moth Classic (USA) (Virtual Console)": rom("mc-vc"), "Moth Classic (Europe)": rom("mc-eu"),
      "Fortune Wheel (Asia) (Unl)": rom("sachen"), "Night Patrol (Europe)": rom("np-eu"),
      "Yoru no Junkai (Japan) (En)": rom("np-jp"), "Star Courier (USA)": rom("sc-us"),
      "Hoshi Bin (Japan) (En)": rom("sc-jp"), "Pixel Toy (World)": rom("toy"), "Snow Ward (USA)": rom("sw"),
      "Snow Ward & Star Courier (USA)": rom("sw-sc"), "Palette Test (World)": rom("pt")}
CLONES = {"variants": [
    {"group": "Night Patrol", "titles": [{"searchTerm": "Night Patrol"}, {"searchTerm": "Yoru no Junkai"}]},
    {"group": "Star Courier", "titles": [{"searchTerm": "Hoshi Bin"}, {"searchTerm": "Star Courier"}]},
    {"group": "Snow Ward", "titles": [{"searchTerm": "Snow Ward"}],
     "compilations": [{"searchTerm": "Snow Ward & Star Courier", "titlePosition": 1}]},
    {"group": "Star Courier", "compilations": [{"searchTerm": "Snow Ward & Star Courier", "titlePosition": 2}]},
    {"group": "Palette Test", "categories": ["Applications"], "titles": [{"searchTerm": "Palette Test"}]},
    {"group": "Lolo", "titles": [{"searchTerm": "Lolo", "filters": [
        {"conditions": {"matchRegions": ["Japan"]}, "results": {"group": "Lolo 2"}}]}]},
    {"group": "Lolo 3", "titles": [{"searchTerm": "Lolo 3"}, {"searchTerm": "Lolo II"}]},
    {"group": "Bug Pack", "titles": [{"searchTerm": "Bug Pack"}, {"searchTerm": "Beetle (Acme)", "priority": 2}]},
    {"group": "Great Bat", "titles": [{"searchTerm": "Great Bat", "filters": [
        {"conditions": {"matchRegions": ["Japan"]}, "results": {"group": "Great Bat (Japan)"}}]}]}]}
GBC = {"Color Lantern (USA)": rom("cl")}


class RulesTest(unittest.TestCase):
    def test_the_version_kept(self):
        yours = ["en"]
        order = sorted(["Game (Japan)", "Game (Europe)", "Game (USA)", "Game (USA) (Rev 1)", "Game (World)",
                        "Game (USA) (Virtual Console)", "Game (Japan) (En)"], key=lambda n: romsets.rank(n, yours))
        self.assertEqual(order, ["Game (USA) (Rev 1)", "Game (USA)", "Game (World)", "Game (Europe)",
                                 "Game (Japan) (En)", "Game (USA) (Virtual Console)", "Game (Japan)"])
        # A game sold in English only as a re-release: the re-release.
        self.assertLess(romsets.rank("Game (USA) (Virtual Console)", yours), romsets.rank("Game (Japan)", yours))

    def test_what_is_left_out(self):
        for name in ("Game (USA) (Proto)", "Game (USA) (Beta 2)", "Game (USA) (Demo)", "Game (World) (Pirate)",
                     "Game (USA) (Aftermarket) (Unl)", "Game (World) (Homebrew)", "[BIOS] Game Boy (World)",
                     "Game (USA) (Program)"):
            self.assertTrue(romsets.extra(name), name)
        self.assertTrue(romsets.extra("Fortune Wheel (Asia) (Unl)", "Sachen"))
        self.assertEqual(romsets.extra("Bible Adventures (USA) (Unl)", "Wisdom Tree"), "")  # kept, as curated
        self.assertEqual(romsets.extra("Game (USA) (Rev 1)"), "")

    def test_a_release_is_found_by_its_title(self):
        hits = [result("Roms GoodSMS Sega Master System V3 13 Complete GoodMerged Roms-OneUp"),
                result("Sega.Master.System.Full.Set.790.Roms-mV"), result("SEGA.Mega.Drive.1041.Roms.US&amp;EU-STELLAN")]
        self.assertEqual(romsets.pick(hits, "Roms.GoodSMS.Sega.Master.System.V3.13.Complete.GoodMerged.Roms-OneUp"),
                         hits[0])
        self.assertEqual(romsets.pick(hits, "SEGA.Mega.Drive.1041.Roms.US&EU-STELLAN"), hits[2])
        self.assertIsNone(romsets.pick(hits, "Roms.GoodNES"))


class ClonesTest(unittest.TestCase):
    def test_groups(self):
        g = clones.Groups(CLONES)
        self.assertEqual(g.group("Yoru no Junkai (Japan) (En)"), g.group("Night Patrol (Europe)"))
        self.assertEqual(g.group("Tin Knight (USA)"), "group:tin knight")
        self.assertNotEqual(g.group("Great Bat (Japan)"), g.group("Great Bat (USA)"))
        # Titles match exactly: Japan's "Lolo II" is Lolo 3, not the USA's Lolo 2.
        self.assertEqual(g.group("Lolo II (Japan)"), g.group("Lolo 3 (USA)"))
        self.assertNotEqual(g.group("Lolo 2 (USA)"), g.group("Lolo 3 (USA)"))
        self.assertEqual(g.group("Lolo (Japan)"), "group:lolo 2")
        self.assertEqual(g.group("Lolo 2 (USA)"), "group:lolo 2")
        # A title with a tag of its own matches only dumps that carry it.
        self.assertEqual(g.group("Beetle (USA) (Acme)"), g.group("Bug Pack (Europe)"))
        self.assertEqual(g.group("Beetle (USA)"), "group:beetle")
        self.assertTrue(g.not_a_game("Palette Test (World)"))
        self.assertFalse(g.not_a_game("Snow Ward (USA)"))
        self.assertEqual(g.parts("Snow Ward & Star Courier (USA)"),
                         [{g.group("Snow Ward (USA)"), "snowward"}, {g.group("Star Courier (USA)"), "starcourier"}])
        self.assertEqual(g.parts("Snow Ward (USA)"), [])
        self.assertEqual(romsets.library_keys(g, "Hoshi Bin (J) [!].gb", "Star Courier: Express"),
                         {"hoshibin", g.group("Star Courier (USA)"), "starcourierexpress",
                          "group:star courier: express"})

    def test_load_keeps_a_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            urls = []

            def fetch(url):
                urls.append(url)
                return b'{"variants": [{"group": "A", "titles": [{"searchTerm": "A"}, {"searchTerm": "B"}]}]}'
            g = clones.load("NEC - PC Engine - TurboGrafx 16", folder, fetch)
            self.assertEqual(g.group("B (Japan)"), g.group("A (USA)"))
            self.assertIn("TurboGrafx-16%20%28No-Intro%29.json", urls[0].replace(")", "%29").replace("(", "%28"))
            clones.load("NEC - PC Engine - TurboGrafx 16", folder, fetch)
            self.assertEqual(len(urls), 1)  # the kept copy served

            def down(url):
                raise OSError("offline")
            later = time.time() + clones.STALE + 1
            self.assertEqual(len(clones.load("NEC - PC Engine - TurboGrafx 16", folder, down, now=later)), 2)
            with self.assertRaises(OSError):
                clones.load("Sega - 32X", folder, down)  # nothing kept: the merge waits


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        dats = self.root / "dats"
        dats.mkdir()
        write_dat(dats, "Nintendo - Game Boy", GB)
        write_dat(dats, "Nintendo - Game Boy Color", GBC)
        self.dats = dat.Index(dats)
        self.set = self.root / "dl" / "set"
        self.set.mkdir(parents=True)
        for name in ("Tin Knight (USA)", "Tin Knight (Europe)", "Tin Knight (USA) (Rev 1)", "Hollow Family (Japan)",
                     "Golden Blade (Japan) (En)", "Comet Garden (World)", "Lantern Moth (USA) (Proto)",
                     "Moth Classic (USA) (Virtual Console)", "Moth Classic (Europe)", "Fortune Wheel (Asia) (Unl)"):
            (self.set / f"{name} [!].gb").write_bytes(GB[name])  # GoodTools' names: the DAT gives the real ones
        with zipfile.ZipFile(self.set / "orbit.zip", "w") as z:
            z.writestr("Orbit Relay (W).gb", GB["Orbit Relay (World)"])
        (self.set / "Color Lantern (U).gbc").write_bytes(GBC["Color Lantern (USA)"])
        (self.set / "Tin Knight (U) [h1].gb").write_bytes(b"hacked" * 50)  # not in the DAT
        (self.set / "set.nfo").write_text("greets")
        self.lib = self.root / "lib"

    def tearDown(self):
        self.tmp.cleanup()

    def target(self, sid, have=(), **more):
        dest = self.lib / sid
        dest.mkdir(parents=True, exist_ok=True)
        return romsets.Target(sid=sid, dest=dest, ext=".gb" if sid == "gb" else ".gbc",
                              have_keys=set(have), have_qids=set(), qid_of={},
                              publisher_of={"fortunewheel": "Sachen"}, **more)

    def merge(self, targets, folder):
        scratch = self.root / "scratch"
        scratch.mkdir(exist_ok=True)
        return romsets.merge(romsets.BY_ID["gbx"], [folder], targets, self.dats, ["en"], scratch,
                             lambda s, t: t.write_bytes(s.read_bytes()))

    def test_no_second_copy_of_a_game_under_another_name(self):
        folder = self.root / "aliases"
        folder.mkdir()
        for name in ("Yoru no Junkai (Japan) (En)", "Star Courier (USA)", "Hoshi Bin (Japan) (En)",
                     "Pixel Toy (World)", "Snow Ward (USA)", "Orbit Relay (World)",
                     "Snow Ward & Star Courier (USA)", "Palette Test (World)"):
            (folder / f"{name}.gb").write_bytes(GB[name])
        groups = clones.Groups(CLONES)
        # The library has Night Patrol, filed under its European name, and Snow Ward under the
        # name a scraper gave it.
        have = romsets.library_keys(groups, "Night Patrol (Europe).gb", "Night Patrol")
        have |= romsets.library_keys(groups, "Snow Ward (USA).gb", "Snow Ward: The Long Winter")
        targets = {"gb": self.target(
            "gb", have=have, groups=groups,
            described={"yorunojunkai", "starcourier", "hoshibin", "snowward", "snowwardstarcourier",
                       "palettetest"},  # not Pixel Toy or Orbit Relay
            qid_for=lambda name: ("Q9", "", True) if name.startswith("Orbit Relay") else (None, "", False)),
            "gbc": self.target("gbc")}
        report = self.merge(targets, folder)
        # One Star Courier (the USA one), no Japanese Night Patrol, no second Snow Ward, no
        # Pixel Toy (known to nothing: homebrew), no utility, and no compilation of two games
        # the library then has; Orbit Relay is in Wikidata, so kept.
        self.assertEqual(sorted(p.name for p in (self.lib / "gb").iterdir()),
                         ["Orbit Relay (World).gb", "Star Courier (USA).gb"])
        gb = Counter(report["systems"]["gb"])
        self.assertEqual((gb["added"], gb["had"], gb["extras"]), (2, 3, 3))
        self.assertEqual(sorted(report["skipped"]), [
            ["Pixel Toy (World).gb", "known to no list"],
            ["Snow Ward & Star Courier (USA).gb", "had by its games"],
            ["Yoru no Junkai (Japan) (En).gb", "had by another region's title"]])

    def test_a_verified_dump_replaces_an_unverified_copy(self):
        folder = self.root / "upgrade"
        folder.mkdir()
        for name in ("Tin Knight (USA) (Rev 1)", "Comet Garden (World)"):
            (folder / f"{name}.gb").write_bytes(GB[name])
        lib = self.lib / "gb"
        lib.mkdir(parents=True)
        (lib / "Tin Knight (U) [hI].gb").write_bytes(b"cracktro")
        (lib / "Tin Knight (U) [hI].srm").write_bytes(b"my save")
        (lib / "images").mkdir()
        (lib / "images" / "Tin Knight (U) [hI]-boxart.jpg").write_bytes(b"jpg")
        (lib / "gamelist.xml").write_text(
            "<gameList>\n\t<game>\n\t\t<path>./Tin Knight (U) [hI].gb</path>\n\t\t<name>Tin Knight</name>\n"
            "\t\t<image>./images/Tin Knight (U) [hI]-boxart.jpg</image>\n\t</game>\n</gameList>\n")
        (lib / "Comet Garden (World).gb").write_bytes(GB["Comet Garden (World)"])
        groups = clones.Groups()
        have, holders = set(), {}
        for f in ("Tin Knight (U) [hI].gb", "Comet Garden (World).gb"):
            for k in romsets.library_keys(groups, f):
                have.add(k)
                holders.setdefault(k, set()).add(f)
        targets = {"gb": self.target("gb", have=have, holders=holders, weak={"Tin Knight (U) [hI].gb"}),
                   "gbc": self.target("gbc")}
        scratch = self.root / "scratch"
        scratch.mkdir()

        def replace(sid, old, src, new):
            (lib / new).write_bytes(src.read_bytes())
            romsets.carry_over(lib, old, new)
            (lib / old).unlink()
        report = romsets.merge(romsets.BY_ID["gbx"], [folder], targets, self.dats, ["en"], scratch,
                               lambda s, t: t.write_bytes(s.read_bytes()), replace)
        self.assertEqual(report["upgraded"], [["Tin Knight (U) [hI].gb", "Tin Knight (USA) (Rev 1).gb"]])
        self.assertEqual(sorted(p.name for p in lib.iterdir()),
                         ["Comet Garden (World).gb", "Tin Knight (USA) (Rev 1).gb", "Tin Knight (USA) (Rev 1).srm",
                          "gamelist.xml", "images"])  # the verified Comet Garden is left alone
        self.assertEqual((lib / "Tin Knight (USA) (Rev 1).srm").read_bytes(), b"my save")
        self.assertEqual([p.name for p in (lib / "images").iterdir()], ["Tin Knight (USA) (Rev 1)-boxart.jpg"])
        text = (lib / "gamelist.xml").read_text()
        self.assertIn("<path>./Tin Knight (USA) (Rev 1).gb</path>", text)
        self.assertIn("./images/Tin Knight (USA) (Rev 1)-boxart.jpg", text)
        self.assertNotIn("[hI]", text)
        gb = Counter(report["systems"]["gb"])
        self.assertEqual((gb["upgraded"], gb["had"], gb["added"]), (1, 1, 0))

    def test_the_same_wikidata_item_is_one_game(self):
        folder = self.root / "items"
        folder.mkdir()
        for name in ("Star Courier (USA)", "Hoshi Bin (Japan) (En)", "Snow Ward (USA)", "Orbit Relay (World)"):
            (folder / f"{name}.gb").write_bytes(GB[name])
        items = {"Star Courier": ("Q1", "", True), "Hoshi Bin": ("Q1", "", True), "Snow Ward": ("Q2", "homebrew", True),
                 "Orbit Relay": ("Q1", "", False)}  # a near match proves nothing
        targets = {"gb": self.target("gb", qid_for=lambda name: items[name.split(" (")[0]]),
                   "gbc": self.target("gbc")}
        self.merge(targets, folder)
        self.assertEqual(sorted(p.name for p in (self.lib / "gb").iterdir()),
                         ["Orbit Relay (World).gb", "Star Courier (USA).gb"])

    def test_a_set_merges_one_copy_of_each_game_you_lack(self):
        targets = {"gb": self.target("gb", have={"cometgarden"}), "gbc": self.target("gbc")}

        def put(src, target):
            if target.exists():
                raise FileExistsError(target)
            target.write_bytes(src.read_bytes())
        scratch = self.root / "scratch"
        scratch.mkdir()
        report = romsets.merge(romsets.BY_ID["gbx"], [self.set], targets, self.dats, ["en"], scratch, put)
        self.assertEqual(sorted(p.name for p in (self.lib / "gb").iterdir()),
                         ["Golden Blade (Japan) (En).gb", "Moth Classic (Europe).gb", "Orbit Relay (World).gb",
                          "Tin Knight (USA) (Rev 1).gb"])
        self.assertEqual([p.name for p in (self.lib / "gbc").iterdir()], ["Color Lantern (USA).gbc"])
        self.assertEqual((self.lib / "gb" / "Tin Knight (USA) (Rev 1).gb").read_bytes(), GB["Tin Knight (USA) (Rev 1)"])
        gb = Counter(report["systems"]["gb"])
        self.assertEqual((gb["added"], gb["had"], gb["language"]), (4, 1, 1))
        self.assertEqual(gb["extras"], 5)  # two Tin Knights, a prototype, Sachen, the Virtual Console one
        self.assertEqual(report["unverified"], 1)  # the hack
        self.assertEqual(list(scratch.iterdir()), [])  # nothing left unpacked

    @unittest.skipUnless(romsets.seven_zip(), "no 7-Zip here")
    def test_goodmerged_archives_are_read(self):
        import subprocess
        for p in list(self.set.iterdir()):
            p.unlink()
        loose = self.root / "loose"
        loose.mkdir()
        (loose / "Tin Knight (U) [!].gb").write_bytes(GB["Tin Knight (USA)"])
        (loose / "Tin Knight (E) [!].gb").write_bytes(GB["Tin Knight (Europe)"])
        subprocess.run([romsets.seven_zip(), "a", "-bd", str(self.set / "Tin Knight.7z"), str(loose / "*")],
                       check=True, capture_output=True)
        targets = {"gb": self.target("gb"), "gbc": self.target("gbc")}
        scratch = self.root / "scratch"
        scratch.mkdir()
        romsets.merge(romsets.BY_ID["gbx"], [self.set], targets, self.dats, ["en"], scratch,
                      lambda s, t: t.write_bytes(s.read_bytes()))
        self.assertEqual([p.name for p in (self.lib / "gb").iterdir()], ["Tin Knight (USA).gb"])
        self.assertEqual(list(scratch.iterdir()), [])

    def test_another_language_you_read(self):
        targets = {"gb": self.target("gb"), "gbc": self.target("gbc")}
        scratch = self.root / "scratch"
        scratch.mkdir()
        romsets.merge(romsets.BY_ID["gbx"], [self.set], targets, self.dats, ["ja"], scratch,
                      lambda s, t: t.write_bytes(s.read_bytes()))
        self.assertIn("Hollow Family (Japan).gb", [p.name for p in (self.lib / "gb").iterdir()])


class FakeProwlarr:
    def search(self, query):
        return [result("Roms.GoodGBx.Nintendo.Gameboy.Mono.Color.V3.14.3.miss.GoodMerged.Roms-OneUp", size=700_000)]


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.dl = root / "downloads"
        self.dl.mkdir()
        dats = root / "dats"
        dats.mkdir()
        write_dat(dats, "Nintendo - Game Boy", GB)
        write_dat(dats, "Nintendo - Game Boy Color", GBC)
        cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0, dats=dats,
                     prowlarr="http://p.lan", prowlarr_key="K", sabnzbd="http://s.lan", sabnzbd_key="K",
                     downloads=self.dl, sab_downloads="/sab/complete")
        self.sab = FakeSab()
        self.svc = Service(cfg, prowlarr=FakeProwlarr(), sabnzbd=self.sab)
        library.save(self.svc.store, "lib", root / "lib")
        self.lib = root / "lib"

    def tearDown(self):
        for _ in range(250):
            if not any(j["state"] in ("queued", "running") for j in self.svc.jobs.list()):
                break
            time.sleep(0.02)
        self.tmp.cleanup()

    def test_an_unverified_copy_in_the_library_is_upgraded(self):
        (self.lib / "gb" / "Orbit Relay (W) [hI].gb").write_bytes(b"cracktro" * 9)
        (self.lib / "gb" / "Orbit Relay (W) [hI].srm").write_bytes(b"save")
        library.save(self.svc.store, "lib", self.lib)
        self.svc.fetch_set("gbx")
        job = self.dl / "Set GoodGBx"
        job.mkdir()
        (job / "Orbit Relay (W).gb").write_bytes(GB["Orbit Relay (World)"])
        self.sab.state["nzo1"] = {"where": "history", "status": "Completed", "storage": "/sab/complete/Set GoodGBx"}
        self.svc.poll_requests()
        for _ in range(250):
            row = self.svc.store.one("SELECT * FROM romsets WHERE id='gbx'")
            if row["state"] in ("merged", "failed"):
                break
            time.sleep(0.02)
        self.assertEqual(row["state"], "merged", row["detail"])
        self.assertIn("put verified dumps in place of 1 unverified ones", row["detail"])
        gb = self.lib / "gb"
        self.assertFalse((gb / "Orbit Relay (W) [hI].gb").exists())
        self.assertEqual((gb / "Orbit Relay (World).gb").read_bytes(), GB["Orbit Relay (World)"])
        self.assertEqual((gb / "Orbit Relay (World).srm").read_bytes(), b"save")
        self.assertTrue((gb / "Comet Garden (World).gb").exists())  # unknown to the DAT, but no copy came

    def test_a_part_sabnzbd_failed_merges_what_arrived(self):
        self.svc.fetch_set("gbx")
        job = self.dl / "_FAILED_Set GoodGBx"
        job.mkdir()
        (job / "Orbit Relay (W).gb").write_bytes(GB["Orbit Relay (World)"])
        (job / "SF8055.001").write_bytes(b"half a file")
        self.sab.state["nzo1"] = {"where": "history", "status": "Failed", "fail": "File join of SF8055 failed",
                                  "storage": "/sab/complete/_FAILED_Set GoodGBx"}
        self.svc.poll_requests()
        for _ in range(250):
            row = self.svc.store.one("SELECT * FROM romsets WHERE id='gbx'")
            if row["state"] in ("merged", "failed"):
                break
            time.sleep(0.02)
        self.assertEqual(row["state"], "merged", row["detail"])
        self.assertIn("1 of its 1 parts came incomplete (SABnzbd: File join of SF8055 failed)", row["detail"])
        self.assertTrue((self.lib / "gb" / "Orbit Relay (World).gb").exists())
        self.assertFalse(job.exists())

    def test_a_failed_set_is_taken_up_from_what_sabnzbd_holds(self):
        self.svc.fetch_set("gbx")
        self.svc._set_failed("gbx", "SABnzbd: File join of SF8055 failed")  # as before parts were merged
        job = self.dl / "_FAILED_Set GoodGBx"
        job.mkdir()
        (job / "Orbit Relay (W).gb").write_bytes(GB["Orbit Relay (World)"])
        self.sab.state["nzo1"] = {"where": "history", "status": "Failed", "fail": "File join of SF8055 failed",
                                  "storage": "/sab/complete/_FAILED_Set GoodGBx"}
        self.assertTrue(self.svc.fetch_set("gbx").get("merging"))
        for _ in range(250):
            row = self.svc.store.one("SELECT * FROM romsets WHERE id='gbx'")
            if row["state"] in ("merged", "failed"):
                break
            time.sleep(0.02)
        self.assertEqual(row["state"], "merged", row["detail"])
        self.assertEqual(len(self.sab.added), 1)  # not fetched again
        self.assertTrue((self.lib / "gb" / "Orbit Relay (World).gb").exists())

    def test_a_failed_part_with_nothing_fails_the_set(self):
        self.svc.fetch_set("gbx")
        self.sab.state["nzo1"] = {"where": "history", "status": "Failed", "fail": "Out of retention",
                                  "storage": ""}
        self.svc.poll_requests()
        row = self.svc.store.one("SELECT * FROM romsets WHERE id='gbx'")
        self.assertEqual(row["state"], "failed")

    def test_a_poll_waits_for_the_one_under_way(self):
        # The page's own poll may be holding SABnzbd's answer from before the set finished;
        # a poll asked for now must not be skipped for it (a flaky CI failure, 2026-12-15).
        self.svc.fetch_set("gbx")
        held, done = threading.Event(), threading.Event()

        def page_poll():
            with self.svc._poll_lock:
                held.set()
                done.wait(0.3)
        page = threading.Thread(target=page_poll)
        page.start()
        held.wait()
        job = self.dl / "Set GoodGBx"
        job.mkdir()
        (job / "Orbit Relay (W).gb").write_bytes(GB["Orbit Relay (World)"])
        self.sab.state["nzo1"] = {"where": "history", "status": "Completed", "storage": "/sab/complete/Set GoodGBx"}
        self.assertTrue(self.svc.poll_requests())
        page.join()
        row = self.svc.store.one("SELECT state FROM romsets WHERE id='gbx'")
        self.assertIn(row["state"], ("merging", "merged"))

    def test_fetch_merge_and_fill_requests(self):
        rid = self.svc.want({"system": "gb", "title": "Orbit Relay"})["id"]
        self.assertEqual(self.svc.requests()[0]["set"]["id"], "gbx")
        self.assertEqual(self.svc.fetch_set("gbx")["size"], 700_000)
        with self.assertRaises(ValueError):
            self.svc.fetch_set("gbx")  # on its way
        job = self.dl / "Set GoodGBx"
        job.mkdir()
        (job / "Orbit Relay (W).gb").write_bytes(GB["Orbit Relay (World)"])
        (job / "Comet Garden (W).gb").write_bytes(GB["Comet Garden (World)"])  # the library has it
        (job / "Color Lantern (U).gbc").write_bytes(GBC["Color Lantern (USA)"])
        self.sab.state["nzo1"] = {"where": "history", "status": "Completed", "storage": "/sab/complete/Set GoodGBx"}
        self.svc.poll_requests()
        for _ in range(250):
            row = self.svc.store.one("SELECT * FROM romsets WHERE id='gbx'")
            if row["state"] in ("merged", "failed"):
                break
            time.sleep(0.02)
        self.assertEqual(row["state"], "merged", row["detail"])
        self.assertIn("Added 2 games; 1 you had", row["detail"])
        self.assertTrue((self.lib / "gb" / "Orbit Relay (World).gb").exists())
        self.assertTrue((self.lib / "gbc" / "Color Lantern (USA).gbc").exists())
        self.assertFalse(job.exists())  # the download is gone
        self.assertEqual(self.sab.deleted, ["nzo1"])  # and its line in SABnzbd
        self.assertEqual([p.name for p in self.dl.iterdir()], [])
        r = self.svc.store.one("SELECT state, game_key FROM requests WHERE id=?", (rid,))
        self.assertEqual((r["state"], r["game_key"]), ("done", "lib/gb/Orbit Relay (World).gb"))
        sets = {x["id"]: x for x in self.svc.romsets()}
        self.assertEqual(sets["gbx"]["report"]["systems"]["gbc"]["added"], 1)

    def test_a_big_set_asks_first(self):
        self.svc.prowlarr = type("P", (), {"search": lambda s, q: [result(
            "Roms.GoodGBx.Nintendo.Gameboy.Mono.Color.V3.14.3.miss.GoodMerged.Roms-OneUp", size=3 * 1024 ** 3)]})()
        self.assertTrue(self.svc.fetch_set("gbx")["confirm"])
        self.assertEqual(self.sab.added, [])
        self.svc.fetch_set("gbx", confirm=True)
        self.assertEqual(len(self.sab.added), 1)


if __name__ == "__main__":
    unittest.main()
