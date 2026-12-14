import tempfile
import time
import unittest
import zipfile
import zlib
from collections import Counter
from pathlib import Path

import offline  # noqa: F401
from linernotes import dat, downloads, library, romsets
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
      "Fortune Wheel (Asia) (Unl)": rom("sachen")}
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

    def target(self, sid, have=()):
        dest = self.lib / sid
        dest.mkdir(parents=True, exist_ok=True)
        return romsets.Target(sid=sid, dest=dest, ext=".gb" if sid == "gb" else ".gbc",
                              have_keys=set(have), have_qids=set(), qid_of={},
                              publisher_of={"fortunewheel": "Sachen"})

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
