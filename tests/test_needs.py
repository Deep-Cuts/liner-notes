import io
import json
import tarfile
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import offline  # noqa: F401
from linernotes import card, library, needs, storage
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store

V = needs.MODELS["rg40xxv"]

MAME_XML = b"""<?xml version="1.0"?>
<mame build="0.289">
 <machine name="pacman"><display tag="screen" rotate="90"/><input players="2" coins="2">
  <control type="joy" ways="4"/></input></machine>
 <machine name="bang"><display rotate="0"/><input players="2"><control type="lightgun"/></input></machine>
 <machine name="marble"><input players="2"><control type="trackball"/><control type="joy"/></input></machine>
 <machine name="sf2"><display rotate="0"/><input players="2" buttons="6"><control type="joy"/></input></machine>
 <machine name="z80" isdevice="yes"><input><control type="keyboard"/></input></machine>
</mame>"""


class FakeWiki:
    """Category members as Wikipedia's API gives them, a page at a time."""

    def __init__(self, cats, subcats=None, page=2):
        self.cats, self.subcats, self.page, self.calls = cats, subcats or {}, page, []

    def json(self, url, params):
        self.calls.append(dict(params))
        name = params["cmtitle"].split(":", 1)[1]
        pool = [f"Category:{c}" for c in self.subcats.get(name, [])] if params["cmtype"] == "subcat" \
            else self.cats.get(name, [])
        at = int(params.get("cmcontinue", 0))
        doc = {"query": {"categorymembers": [{"title": t} for t in pool[at:at + self.page]]}}
        if at + self.page < len(pool):
            doc["continue"] = {"cmcontinue": str(at + self.page)}
        return doc


def mame_fetch(xml=MAME_XML):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mame0289.xml", xml)
    data = buf.getvalue()

    def fetch(url):
        if url == needs.MAME_RELEASE:
            return json.dumps({"tag_name": "mame0289", "assets": [
                {"name": "mame0289b_x64.exe", "browser_download_url": "https://x/exe"},
                {"name": "mame0289lx.zip", "browser_download_url": "https://x/lx.zip"}]}).encode()
        assert url == "https://x/lx.zip", url
        return data
    return fetch


class FitTest(unittest.TestCase):
    def test_a_light_gun_never_fits_a_handheld_and_a_keypad_is_awkward(self):
        self.assertEqual(needs.fit({"lightgun": "required"}, "nes", V),
                         {"verdict": "no", "reasons": ["needs light gun"]})
        self.assertEqual(needs.fit({"keypad": "required"}, "colecovision", V)["verdict"], "awkward")

    def test_only_required_needs_count(self):
        self.assertEqual(needs.fit({"lightgun": "optional", "mouse": "optional"}, "snes", V),
                         {"verdict": "fine", "reasons": []})

    def test_the_chip_speaks_for_its_systems(self):
        self.assertEqual(needs.fit({}, "gamecube", V)["verdict"], "no")
        self.assertEqual(needs.fit({}, "n64", V)["verdict"], "awkward")
        self.assertEqual(needs.fit({}, "nes", V)["verdict"], "fine")

    def test_the_worst_reason_comes_first(self):
        f = needs.fit({"keypad": "required", "lightgun": "required"}, "nes", V)
        self.assertEqual(f, {"verdict": "no", "reasons": ["needs light gun", "needs number keypad"]})

    def test_sticks_decide_the_n64(self):
        n64 = needs.system_needs("n64")
        self.assertEqual(needs.fit(n64, "n64", needs.MODELS["rg40xxh"])["reasons"],
                         ["runs only some Nintendo 64 games well"])
        self.assertIn("needs C buttons", needs.fit(n64, "n64", V)["reasons"])
        none = needs.fit(n64, "n64", needs.MODELS["rg35xxplus"])["reasons"]
        self.assertIn("needs analog stick", none)

    def test_a_vertical_screen_is_only_said(self):
        self.assertEqual(needs.fit({"vertical": "required"}, "arcade", V)["verdict"], "fine")

    def test_a_device_without_a_profile_gets_no_verdict(self):
        self.assertIsNone(needs.fit({"lightgun": "required"}, "nes", None))
        self.assertIsNone(needs.profile("{}"))
        self.assertIsNone(needs.profile("not json"))

    def test_two_screens_and_touch_need_a_device_with_them(self):
        ds = needs.system_needs("nds")
        self.assertEqual(needs.fit(ds, "nds", V)["verdict"], "no")
        both = needs.profile({"model": "custom", "screens": 2, "touch": True, "sticks": 1})
        self.assertEqual(needs.fit(ds, "nds", both)["verdict"], "fine")

    def test_profiles_are_kept_clean(self):
        self.assertEqual(needs.clean_profile({"model": "rg40xxv", "sticks": 2}), {"model": "rg40xxv"})
        self.assertEqual(needs.clean_profile({"model": "nonsense"}), {})
        c = needs.clean_profile({"model": "custom", "sticks": "9", "screens": "2", "touch": "1"})
        self.assertEqual(c, {"model": "custom", "sticks": 2, "screens": 2, "touch": True, "keyboard": False,
                             "mouse": False, "analog_triggers": False, "mic": False, "motion": False})
        self.assertEqual(needs.describe(needs.profile(c)), "two sticks, two screens, touchscreen")

    def test_systems_start_out_needing_their_controllers(self):
        self.assertEqual(needs.system_needs("colecovision"), {"keypad": "required"})
        self.assertEqual(needs.system_needs("dos"), {"keyboard": "required"})
        self.assertEqual(needs.system_needs("snes"), {})


class SourcesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "db.sqlite")

    def tearDown(self):
        self.tmp.cleanup()

    def test_mame_names_controls_and_turned_monitors(self):
        found = needs.mame_needs(io.BytesIO(MAME_XML))
        self.assertEqual(found, {"pacman": {"vertical": "required"}, "bang": {"lightgun": "required"},
                                 "marble": {"trackball": "required"}})

    def test_a_reading_of_mame_replaces_the_last(self):
        self.store.run("INSERT INTO needs_found VALUES('mame', 'gone', 'lightgun', 'required')")
        report = needs.refresh(self.store, None, mame_fetch(), ["mame"])
        self.assertEqual(report["mame"], {"release": "mame0289", "machines": 3, "games": {"arcade": 0, "neogeo": 0},
                                          "reading": needs.MAME_READING})
        rows = self.store.all("SELECT subject FROM needs_found WHERE source='mame' ORDER BY subject")
        self.assertEqual([r["subject"] for r in rows], ["bang", "marble", "pacman"])
        self.assertNotIn("mame", needs.due(self.store))

    def test_a_failed_reading_keeps_the_old_and_waits(self):
        self.store.run("INSERT INTO needs_found VALUES('mame', 'bang', 'lightgun', 'required')")

        def broken(url):
            raise OSError("GitHub is down")
        report = needs.refresh(self.store, None, broken, ["mame"])
        self.assertEqual(report["errors"], ["mame: GitHub is down"])
        self.assertEqual(self.store.one("SELECT COUNT(*) n FROM needs_found")["n"], 1)
        self.assertEqual(needs.due(self.store), [])  # a day's wait first

    def test_wikipedia_says_required_before_compatible_and_broad_categories_only_add(self):
        wiki = FakeWiki({
            "NES Zapper-required games": ["Duck Hunt", "Hogan's Alley"],
            "NES Zapper-compatible games": ["Duck Hunt", "Hogan's Alley", "Operation Wolf"],
            "Super NES Mouse-compatible games": ["Lemmings"],
            "Light gun games": ["Duck Hunt", "Area 51"],
            "Time Crisis": ["Time Crisis (video game)"],
            "Microphone-controlled video games": ["Hey You, Pikachu!"],
        }, subcats={"Light gun games": ["Time Crisis"]})
        found = needs.wikipedia_needs(wiki)
        self.assertEqual(found["Duck Hunt"], {"lightgun": "required"})
        self.assertEqual(found["Operation Wolf"], {"lightgun": "optional"})
        self.assertEqual(found["Lemmings"], {"mouse": "optional"})
        self.assertEqual(found["Area 51"], {"lightgun": "optional"})
        self.assertEqual(found["Time Crisis (video game)"], {"lightgun": "optional"})
        self.assertEqual(found["Hey You, Pikachu!"], {"mic": "required"})
        self.assertTrue(any("cmcontinue" in c for c in wiki.calls))  # it followed the pages on

    def test_overrides_win_and_none_clears(self):
        g = {"key": "lib/nes/Duck Hunt.nes", "system": "nes", "path": "Duck Hunt.nes"}
        self.store.run("INSERT INTO needs_found VALUES('wikipedia', 'Duck Hunt', 'lightgun', 'required')")
        found = needs.Found(self.store).for_game(g, "Duck Hunt")
        self.assertEqual(found, {"lightgun": {"level": "required", "source": "wikipedia"}})
        needs.set_override(self.store, g["key"], "lightgun", "none")
        needs.set_override(self.store, g["key"], "mouse", "optional")
        found = needs.Found(self.store).for_game(g, "Duck Hunt")
        self.assertEqual(found, {"mouse": {"level": "optional", "source": "you"}})
        needs.set_override(self.store, g["key"], "lightgun", None)
        self.assertIn("lightgun", needs.Found(self.store).for_game(g, "Duck Hunt"))
        with self.assertRaises(ValueError):
            needs.set_override(self.store, g["key"], "jetpack", "required")

    def test_an_arcade_game_is_its_machine(self):
        self.store.run("INSERT INTO needs_found VALUES('mame', 'bang', 'lightgun', 'required')")
        g = {"key": "lib/mame-libretro/bang.zip", "system": "arcade", "path": "bang.zip"}
        self.assertEqual(needs.levels(needs.Found(self.store).for_game(g, None)), {"lightgun": "required"})
        g = dict(g, system="nes", key="lib/nes/bang.zip")  # only arcade and Neo Geo games are machines
        self.assertEqual(needs.Found(self.store).for_game(g, None), {})


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        lib = root / "lib"
        for folder, files in {"nes": ["Duck Hunt (World).nes", "Comet Garden (World).nes"],
                              "coleco": ["Cosmic Avenger (USA).col"],
                              "gc": ["Big Disc (USA).iso"],
                              "mame-libretro": ["bang.zip", "sf2.zip"]}.items():
            (lib / folder).mkdir(parents=True)
            for f in files:
                (lib / folder / f).write_bytes(b"\0" * 100)
        (lib / "nes" / "images").mkdir()
        (lib / "nes" / "images" / "Comet Garden (World)-thumb.png").write_bytes(b"png")
        (lib / "nes" / "gamelist.xml").write_text(
            "<gameList><game><path>./Comet Garden (World).nes</path><name>Comet Garden</name>"
            "<image>./images/Comet Garden (World)-thumb.png</image></game></gameList>")
        (lib / "BIOS").mkdir()
        (lib / "BIOS" / "coleco.rom").write_bytes(b"bios")
        cfg = Config(data=root / "data", libraries=[Library("lib", lib)], port=0)
        self.svc = Service(cfg)
        library.save(self.svc.store, "lib", lib)
        s = self.svc.store
        s.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, 'Q1', 'title', 0)",
              ("lib/nes/Duck Hunt (World).nes",))
        s.run("INSERT INTO items(qid, enwiki, fetched_at) VALUES('Q1', 'Duck Hunt', 0)")
        s.run("INSERT INTO needs_found VALUES('wikipedia', 'Duck Hunt', 'lightgun', 'required')")
        s.run("INSERT INTO needs_found VALUES('mame', 'bang', 'lightgun', 'required')")
        self.dev = self.svc.save_device({"name": "Vee", "host": "192.0.2.9", "profile": {"model": "rg40xxv"}})["id"]
        self.bare = self.svc.save_device({"name": "Bare", "host": "192.0.2.8"})["id"]

    def tearDown(self):
        for _ in range(250):
            if not any(j["state"] in ("queued", "running") for j in self.svc.jobs.list()):
                break
            time.sleep(0.02)
        self.tmp.cleanup()

    def test_the_game_page_shows_needs_and_how_each_device_fits(self):
        g = self.svc.game("lib/nes/Duck Hunt (World).nes")
        self.assertEqual([(n["id"], n["level"], n["source"]) for n in g["needs"]],
                         [("lightgun", "required", "wikipedia")])
        fits = {d["name"]: d["fit"] for d in g["devices"]}
        self.assertEqual(fits["Vee"], {"verdict": "no", "reasons": ["needs light gun"]})
        self.assertIsNone(fits["Bare"])
        self.assertIn("lightgun", [k["id"] for k in g["need_kinds"]])

    def test_one_games_needs_read_only_what_was_said_of_it(self):
        g = {"key": "lib/arcade/bang.zip", "system": "arcade", "path": "bang.zip"}
        self.assertEqual(needs.of_game(self.svc.store, g), {"lightgun": {"level": "required", "source": "mame"}})
        self.assertEqual(needs.titles(self.svc.store, ["lib/nes/Duck Hunt (World).nes", "lib/nes/nothing.nes"]),
                         {"lib/nes/Duck Hunt (World).nes": "Duck Hunt"})

    def test_a_need_set_by_hand_changes_the_fit(self):
        r = self.svc.set_need("lib/nes/Duck Hunt (World).nes", "lightgun", "none")
        self.assertEqual((r["needs"], r["cleared"]), ([], ["lightgun"]))
        g = self.svc.game("lib/nes/Duck Hunt (World).nes")
        self.assertEqual({d["name"]: d["fit"] for d in g["devices"]}["Vee"]["verdict"], "fine")
        with self.assertRaises(KeyError):
            self.svc.set_need("lib/nes/nothing.nes", "lightgun", "none")

    def test_devices_say_their_model(self):
        d = {x["name"]: x for x in self.svc.devices()}
        self.assertEqual((d["Vee"]["model"], d["Vee"]["has"]), ("Anbernic RG40XXV", "one stick"))
        self.assertEqual((d["Bare"]["model"], d["Bare"]["profile"]), ("", {}))
        self.assertIn("rg40xxv", [m["id"] for m in self.svc.device_models()["models"]])

    def test_the_plan_leaves_out_what_wont_play(self):
        plan = self.svc.device_plan(self.dev)
        self.assertEqual(sorted(g["path"] for g in plan["games"]),
                         ["Comet Garden (World).nes", "Cosmic Avenger (USA).col", "sf2.zip"])
        by = {s["id"]: s for s in plan["systems"]}
        self.assertEqual((by["nes"]["games"], by["nes"]["left_out"]), (1, 1))
        self.assertEqual(by["nes"]["why"], [{"reason": "needs light gun", "games": 1}])
        self.assertEqual((by["gamecube"]["left_out"], by["colecovision"]["awkward"]), (1, 1))
        self.assertEqual(by["arcade"]["folder"], "mame")
        skipped = self.svc.device_plan(self.dev, ("colecovision",))
        self.assertEqual(len(skipped["games"]), 2)
        self.assertEqual(len(self.svc.device_plan(self.bare)["games"]), 6)

    def test_a_card_holds_the_games_their_lists_and_the_bios(self):
        out = io.BytesIO()
        report = card.write(self.svc, self.dev, out)
        self.assertEqual((report["games"], report["failed"], report["folders"]), (3, [], 3))
        out.seek(0)
        with tarfile.open(fileobj=out) as tar:
            names = set(tar.getnames())
            self.assertTrue({"bios/coleco.rom", "roms/nes/Comet Garden (World).nes",
                             "roms/nes/images/Comet Garden (World)-thumb.png", "roms/colecovision/gamelist.xml",
                             "roms/mame/sf2.zip"} <= names, names)
            self.assertNotIn("roms/nes/Duck Hunt (World).nes", names)
            self.assertFalse(any(n.startswith("roms/gamecube") for n in names))
            gl = tar.extractfile("roms/nes/gamelist.xml").read().decode()
        self.assertIn("<path>./Comet Garden (World).nes</path>", gl)
        self.assertIn("<thumbnail>./images/Comet Garden (World)-thumb.png</thumbnail>", gl)

    def test_a_file_that_breaks_off_costs_the_card_only_its_game(self):
        real = storage.Entry.open

        class Broken(io.BytesIO):
            def read(self, n=-1):
                if self.tell() >= 40:
                    raise OSError("Input/output error")
                return super().read(40)

        def opened(e):
            return Broken(b"C" * 100) if e.key == "lib/coleco/Cosmic Avenger (USA).col" else real(e)
        out = io.BytesIO()
        with mock.patch.object(storage.Entry, "open", opened):
            report = card.write(self.svc, self.dev, out)
        self.assertEqual((report["games"], report["failed"]), (2, ["lib/coleco/Cosmic Avenger (USA).col"]))
        out.seek(0)
        with tarfile.open(fileobj=out) as tar:
            for name in ("roms/nes/Comet Garden (World).nes", "roms/mame/sf2.zip"):
                self.assertEqual(tar.extractfile(name).read(), b"\0" * 100)

    def test_a_hard_linked_picture_goes_on_the_card_as_a_file(self):
        lib = Path(self.tmp.name) / "lib" / "nes"
        (lib / "Duck Hunt (World).nes").unlink()  # no game twice: link a picture across two games
        (lib / "images" / "Comet Garden (World)-image.png").hardlink_to(lib / "images" / "Comet Garden (World)-thumb.png")
        library.save(self.svc.store, "lib", lib.parent)
        out = io.BytesIO()
        card.write(self.svc, self.dev, out)
        out.seek(0)
        with tarfile.open(fileobj=out) as tar:
            pics = [m for m in tar.getmembers() if m.name.startswith("roms/nes/images/")]
        self.assertTrue(pics and all(m.isfile() for m in pics), [(m.name, m.type) for m in pics])

    def test_a_card_can_be_only_its_lists(self):
        out = io.BytesIO()
        report = card.write(self.svc, self.dev, out, files=False)
        self.assertEqual(report["games"], 3)
        out.seek(0)
        with tarfile.open(fileobj=out) as tar:
            names = set(tar.getnames())
        self.assertIn("roms/nes/gamelist.xml", names)
        self.assertIn("bios/coleco.rom", names)
        self.assertNotIn("roms/nes/Comet Garden (World).nes", names)

    def test_the_reading_runs_as_a_job(self):
        self.svc.needs_fetch = mame_fetch()
        job = self.svc.read_needs(["mame"])
        for _ in range(250):
            if job.view()["state"] not in ("queued", "running"):
                break
            time.sleep(0.02)
        self.assertEqual(job.view()["result"]["mame"]["machines"], 3)
        self.assertEqual(self.svc.store.one("SELECT COUNT(*) n FROM needs_found WHERE source='mame'")["n"], 3)


if __name__ == "__main__":
    unittest.main()
