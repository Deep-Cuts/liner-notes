import io
import json
import tarfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest import mock

import offline  # noqa: F401
import test_needs
from linernotes import card, library, storage


class StorageTest(unittest.TestCase):
    """A library of six games, a one-stick handheld (three of them suit it) and its cards."""

    setUp = test_needs.ServiceTest.setUp
    tearDown = test_needs.ServiceTest.tearDown

    def card(self, **kw):
        return self.svc.save_card({"name": "Blue 128", "hue": 214, "capacity": 128_000_000_000,
                                   "device_id": self.dev, **kw})

    def test_a_new_card_gets_an_id_and_a_label_to_write(self):
        c = self.card()
        self.assertRegex(c["id"], r"^[0-9a-f]{16}$")
        label = json.loads(c["label"])
        self.assertEqual((label["id"], label["name"], label["hue"]), (c["id"], "Blue 128", 214))
        self.assertEqual(storage.read_label(c["label"])["id"], c["id"])
        s = self.svc.storage()
        self.assertEqual([(x["name"], x["device"]) for x in s["cards"]], [("Blue 128", "Vee")])
        self.assertEqual(s["library"]["games"], 6)
        self.assertEqual(s["library"]["systems"][0]["bytes"] >= 100, True)
        with self.assertRaises(ValueError):
            self.svc.save_card({"name": ""})
        with self.assertRaises(ValueError):
            self.svc.save_card({"name": "Again", "id": c["id"]})

    def test_a_label_from_another_install_keeps_its_id(self):
        c = self.svc.save_card({"name": "Red 64", "id": "00112233aabbccdd"})
        self.assertEqual((c["id"], c["device_id"], c["plan"]), ("00112233aabbccdd", None, None))
        with self.assertRaises(ValueError):
            storage.read_label("{\"name\": \"no id\"}")

    def test_an_empty_card_needs_everything_and_only_that_is_served(self):
        c = self.card()
        r = self.svc.read_card(c["id"], {"files": [], "where": "Desktop"})
        self.assertEqual(r["plan"]["missing"]["count"], 3)
        self.assertEqual({x["name"]: x["games"] for x in r["plan"]["missing"]["systems"]},
                         {"Nintendo Entertainment System": 1, "ColecoVision": 1, "Arcade": 1})
        paths = {p for p, _ in r["copy"]}
        self.assertTrue({"bios/coleco.rom", "roms/nes/Comet Garden (World).nes", "roms/mame/sf2.zip",
                         "roms/nes/images/Comet Garden (World)-thumb.png", "roms/nes/gamelist.xml"} <= paths, paths)
        self.assertNotIn("roms/nes/Duck Hunt (World).nes", paths)
        self.assertEqual((r["seen_by"], r["seen_where"]), ("browser", "Desktop"))
        e = self.svc.card_source(c["id"], "roms/nes/Comet Garden (World).nes")
        with e.open() as fh:
            self.assertEqual(fh.read(), b"\0" * 100)
        with self.assertRaises(KeyError):
            self.svc.card_source(c["id"], "roms/nes/Duck Hunt (World).nes")
        with self.assertRaises(KeyError):
            self.svc.card_source(c["id"], "../lib/nes/Duck Hunt (World).nes")

    def test_a_filled_card_matches_its_plan_in_the_drawer(self):
        c = self.card()
        r = self.svc.read_card(c["id"], {"files": [], "where": "Desktop"})
        done = self.svc.card_filled(c["id"], {"copied": [p for p, _ in r["copy"]], "failed": ["roms/mame/sf2.zip"],
                                              "where": "Desktop"})
        self.assertEqual(done["plan"]["missing"]["count"], 1)
        self.assertEqual(done["plan"]["missing"]["items"][0]["system"], "Arcade")
        self.assertIsNotNone(done["filled_at"])
        tracks = {t["folder"]: t for t in done["tracks"]}
        self.assertEqual((tracks["nes"]["games"], tracks["mame"]["add"]), (1, 1))
        with self.assertRaises(ValueError):
            self.svc.card_filled(c["id"], {"copied": []})  # a fill starts with a read

    def test_a_changed_file_is_outdated_and_a_stranger_is_gone(self):
        c = self.card()
        r = self.svc.read_card(c["id"], {"files": [], "where": "Desktop"})
        files = [[p, n] for p, n in r["copy"]]
        files = [[p, 7 if p.endswith("sf2.zip") else n] for p, n in files]
        files += [["roms/nes/Old Prototype (Proto).nes", 40], ["roms/nes/images/Old Prototype (Proto)-thumb.png", 3],
                  ["roms/ports/Doom.sh", 5], ["system/batocera.conf", 9]]
        r = self.svc.read_card(c["id"], {"files": files, "where": "Desktop"})
        p = r["plan"]
        self.assertEqual((p["missing"]["count"], p["outdated"]["count"]), (0, 1))
        self.assertEqual([g["name"] for g in p["gone"]["items"]], ["Old Prototype (Proto).nes"])
        self.assertEqual([x for x, _ in r["copy"]], ["roms/mame/sf2.zip"])
        self.assertEqual(self.svc.storage()["cards"][0]["games"], 4)

    def test_a_card_filled_again_keeps_what_the_handheld_wrote(self):
        lib = Path(self.tmp.name) / "lib"
        (lib / "dos").mkdir()
        with zipfile.ZipFile(lib / "dos" / "Cave Crawler.zip", "w") as z:
            z.writestr("CAVE.EXE", b"M" * 50)
            z.writestr("SCORES.DAT", b"0" * 10)
        (lib / "dos" / "Mole Digger").mkdir()
        (lib / "dos" / "Mole Digger" / "MOLE.EXE").write_bytes(b"M" * 50)
        (lib / "dos" / "Mole Digger" / "GAME0.SAV").write_bytes(b"0" * 10)
        library.save(self.svc.store, "lib", lib)
        c = self.card()
        r = self.svc.read_card(c["id"], {"files": [], "where": "Desktop"})
        on = dict(map(tuple, r["copy"]))
        on["roms/dos/Cave Crawler/SCORES.DAT"] = on["roms/dos/Mole Digger/GAME0.SAV"] = 700
        gl = "roms/nes/gamelist.xml"
        on[gl] += 60
        r = self.svc.read_card(c["id"], {"files": [[p, n] for p, n in on.items()], "where": "Desktop"})
        self.assertEqual([p for p, _ in r["copy"]], [gl])
        theirs = ("<gameList><!-- mine --><game><path>./Comet Garden (World).nes</path><name>Old</name>"
                  "<favorite>true</favorite></game><game><path>Homebrew.nes</path></game></gameList>")
        root = ET.fromstring(self.svc.card_list(c["id"], gl, theirs)["text"])
        games = {g.findtext("path"): g for g in root.findall("game")}
        self.assertEqual(sorted(games), ["./Comet Garden (World).nes", "Homebrew.nes"])
        comet = games["./Comet Garden (World).nes"]
        self.assertEqual((comet.findtext("name"), comet.findtext("favorite")), ("Comet Garden", "true"))
        self.assertIn("Comet Garden", self.svc.card_list(c["id"], gl, "<gameList><game>")["text"])  # a broken one
        with self.assertRaises(KeyError):
            self.svc.card_list(c["id"], "roms/nes/Comet Garden (World).nes", theirs)
        # The list put together from both is as it should be, until the handheld writes in it again.
        text = self.svc.card_list(c["id"], gl, theirs)["text"]
        self.svc.card_filled(c["id"], {"copied": [gl]})
        for size, copied in ((len(text.encode()), []), (len(text.encode()) + 30, [gl])):
            on[gl] = size
            r = self.svc.read_card(c["id"], {"files": [[p, n] for p, n in on.items()], "where": "Desktop"})
            self.assertEqual([p for p, _ in r["copy"]], copied)
        # A copy that broke off is finished; a browser leaves each file whole or not there.
        del on["roms/dos/Cave Crawler/CAVE.EXE"]
        r = self.svc.read_card(c["id"], {"files": [[p, n] for p, n in on.items()], "where": "Desktop"})
        self.assertEqual([p for p, _ in r["copy"]], ["roms/dos/Cave Crawler/CAVE.EXE", gl])

    def test_a_game_named_by_its_full_path_is_the_same_game(self):
        ours = storage.gamelist([{"path": "./Sub/A.gb", "name": "A"}, {"path": "./B.gb", "name": "B"}])
        theirs = ("<gameList><game><path>/userdata/roms/gb/Sub/A.gb</path><name>Mine</name><playcount>7</playcount>"
                  "</game><game><path>/elsewhere/C.gb</path></game></gameList>")
        games = {g.findtext("path"): g for g in ET.fromstring(storage.merged(theirs, ours, "gb")).findall("game")}
        self.assertEqual(sorted(games), ["./B.gb", "/elsewhere/C.gb", "/userdata/roms/gb/Sub/A.gb"])
        a = games["/userdata/roms/gb/Sub/A.gb"]
        self.assertEqual((a.findtext("name"), a.findtext("playcount")), ("A", "7"))

    def test_a_game_that_changed_after_the_plan_is_named_not_cut(self):
        lib = Path(self.tmp.name) / "lib"
        (lib / "dos").mkdir()
        for name in ("Cave.zip", "Mole.zip"):
            with zipfile.ZipFile(lib / "dos" / name, "w") as z:
                z.writestr("GAME.DAT", b"M" * 1000)
        library.save(self.svc.store, "lib", lib)
        real = storage.build

        def build(*a):
            m = real(*a)
            for name, inside in (("Cave.zip", "GAME.DAT"), ("Mole.zip", "OTHER.DAT")):
                with zipfile.ZipFile(lib / "dos" / name, "w") as z:
                    z.writestr(inside, b"M" * 5000)
            (lib / "nes" / "Comet Garden (World).nes").write_bytes(b"x" * 5000)
            return m
        out = io.BytesIO()
        with mock.patch.object(storage, "build", build):
            done = card.write(self.svc, self.dev, out)
        self.assertEqual(sorted(done["failed"]), ["lib/dos/Cave.zip", "lib/dos/Mole.zip", "lib/nes/Comet Garden (World).nes"])
        out.seek(0)
        with tarfile.open(fileobj=out, mode="r|") as tar:
            names = [t.name for t in tar]
        self.assertIn("roms/mame/sf2.zip", names)
        self.assertEqual([n for n in names if n.endswith((".DAT", "(World).nes"))], [])

    def test_a_card_for_nothing_is_kept_track_of(self):
        c = self.svc.save_card({"name": "Grey 32"})
        r = self.svc.read_card(c["id"], {"files": [["roms/gb/Tetris (World).gb", 32768], ["/etc/passwd", 1],
                                                     ["roms/../../x", 1]], "where": "Laptop"})
        self.assertIsNone(r["plan"])
        self.assertNotIn("copy", r)
        self.assertEqual([(t["name"], t["games"]) for t in r["tracks"]], [("Game Boy", 1)])
        self.assertEqual(r["used"], 32768)

    def test_forgetting_a_card_or_its_device(self):
        c = self.card()
        self.svc.delete_device(self.dev)
        self.assertIsNone(self.svc.card(c["id"])["device_id"])
        self.svc.forget_card(c["id"])
        with self.assertRaises(KeyError):
            self.svc.card(c["id"])

    def test_a_rescan_drops_the_kept_manifest(self):
        c = self.card()
        self.svc.read_card(c["id"], {"files": [], "where": "Desktop"})
        lib = Path(self.tmp.name) / "lib"
        (lib / "nes" / "Bonus Round (World).nes").write_bytes(b"\1" * 10)
        library.save(self.svc.store, "lib", lib)
        self.svc.manifests.forget()
        self.assertEqual(self.svc.card(c["id"])["plan"]["missing"]["count"], 4)


if __name__ == "__main__":
    unittest.main()
