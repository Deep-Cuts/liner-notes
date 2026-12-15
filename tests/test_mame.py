import io
import json
import time
import unittest
import zipfile

from linernotes import dumps, history, mame, needs
from linernotes.store import Store

# A few machines of MAME's -listxml, one of each kind the reading tells apart.
GAME = '<display type="raster" rotate="0"/><input players="2" coins="2"><control type="joy"/></input>'
TURNED = GAME.replace('rotate="0"', 'rotate="90"')
XML = f"""<?xml version="1.0"?>
<mame build="0.289">
 <machine name="puckman" sourcefile="pacman/pacman.cpp"><description>Puck Man (Japan set 1)</description>
  <year>1980</year><manufacturer>Namco</manufacturer>{TURNED}</machine>
 <machine name="pacman" sourcefile="pacman/pacman.cpp" cloneof="puckman" romof="puckman">
  <description>Pac-Man (Midway)</description><year>1980</year><manufacturer>Namco (Midway license)</manufacturer>{GAME}</machine>
 <machine name="pacmanbl" sourcefile="pacman/pacman.cpp" cloneof="puckman" romof="puckman">
  <description>Pac-Man (bootleg)</description><year>1981</year><manufacturer>bootleg</manufacturer>{GAME}</machine>
 <machine name="gtrak10" sourcefile="atari/atarittl.cpp"><description>Gran Trak 10/Trak 10/Formula K</description>
  <year>1974</year><manufacturer>Atari</manufacturer>{GAME}</machine>
 <machine name="moonchas" sourcefile="misc/moon.cpp"><description>Moon Chase (prototype)</description>
  <year>198?</year><manufacturer>Moonsoft</manufacturer>{GAME}</machine>
 <machine name="neogeo" sourcefile="snk/neogeo.cpp" isbios="yes"><description>Neo-Geo MV-6F</description>{GAME}</machine>
 <machine name="ng_mv1" sourcefile="snk/neogeo.cpp" romof="neogeo"><description>Neo-Geo MV-1</description>{GAME}</machine>
 <machine name="mslug" sourcefile="snk/neogeo.cpp" romof="neogeo"><description>Metal Slug - Super Vehicle-001</description>
  <year>1996</year><manufacturer>Nazca</manufacturer>{GAME}</machine>
 <machine name="sys246" sourcefile="namco/namcops2.cpp" isbios="yes"><description>System 246</description>
  <display type="raster"/><input players="1"/></machine>
 <machine name="timecrs3" sourcefile="namco/namcops2.cpp" romof="sys246"><description>Time Crisis 3 (TST1)</description>
  <year>2003</year><manufacturer>Namco</manufacturer><display type="raster"/><input players="1"/></machine>
 <machine name="jokpoker" sourcefile="misc/gei.cpp"><description>Joker Poker (Version 16.03B)</description>{GAME}</machine>
 <machine name="goldnpkr" sourcefile="misc/goldnpkr.cpp"><description>Golden Poker Double Up</description>
  <display type="raster"/><input players="1" coins="1"><control type="gambling"/></input></machine>
 <machine name="v4psi" sourcefile="barcrest/mpu4vid.cpp"><description>Prize Space Invaders</description>{GAME}</machine>
 <machine name="acitya" sourcefile="misc/epos.cpp" cloneof="goldnpkr"><description>Atlantic City Action</description>{GAME}</machine>
 <machine name="tfupdate" sourcefile="sega/triforce.cpp"><description>Triforce DIMM Updater (3.17)</description>{GAME}</machine>
 <machine name="empcity" sourcefile="seibu/stfight.cpp"><description>Empire City: 1931 (bootleg?)</description>
  <year>1986</year><manufacturer>Seibu Kaihatsu</manufacturer>{GAME}</machine>
 <machine name="empcityj" sourcefile="seibu/stfight.cpp" cloneof="empcity"><description>Empire City: 1931 (Japan)</description>
  <year>1986</year><manufacturer>Seibu Kaihatsu (Taito license)</manufacturer>{GAME}</machine>
 <machine name="jst_l2" sourcefile="pinball/s11.cpp" ismechanical="yes"><description>Joust (L-2)</description>
  <input players="2" coins="2"/></machine>
 <machine name="nes" sourcefile="nintendo/nes.cpp"><description>Nintendo Entertainment System / Famicom</description>
  <display type="raster"/><input players="2"><control type="joy"/></input><softwarelist name="nes"/></machine>
 <machine name="gnw_ball" sourcefile="handheld/hh_sm510.cpp"><description>Ball</description>
  <display type="svg"/><input players="1" coins="1"/></machine>
 <machine name="z80" isdevice="yes" runnable="no"><description>Zilog Z80</description></machine>
</mame>"""


def fetch(xml=XML, tags=("mame0289",)):
    """GitHub, as far as MAME's releases go: the newest release is the next of `tags` each time it
    is asked, its list always `xml`. Counts the downloads."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mame0289.xml", xml)
    data, asked = buf.getvalue(), list(tags)

    def get(url):
        get.urls.append(url)
        if url == needs.MAME_RELEASE:
            tag = asked.pop(0) if len(asked) > 1 else asked[0]
            return json.dumps({"tag_name": tag, "assets": [
                {"name": f"{tag}lx.zip", "browser_download_url": f"https://x/{tag}lx.zip"}]}).encode()
        return data
    get.urls = []
    return get


def machines(xml=XML) -> dict[str, dict]:
    return {m["name"]: m for m in needs.mame_read(io.BytesIO(xml.encode()))[1]}


class WhatCountsTest(unittest.TestCase):
    def test_only_arcade_games_count(self):
        why = {n: m["why"] for n, m in machines().items()}
        self.assertEqual(why, {
            "puckman": "", "pacman": "", "pacmanbl": "bootleg", "gtrak10": "", "moonchas": "", "neogeo": "system",
            "ng_mv1": "utility", "mslug": "", "sys246": "system", "timecrs3": "",  # a board MAME knows too little of
            "jokpoker": "gambling", "goldnpkr": "gambling", "v4psi": "gambling", "acitya": "",  # its parent is not
            "tfupdate": "utility", "empcity": "", "empcityj": "", "jst_l2": "mechanical", "nes": "coins",
            "gnw_ball": "screen", "z80": "system"})

    def test_regions_and_flags_from_a_sets_tags(self):
        self.assertEqual(mame.region("Street Fighter II: The World Warrior (World 910522)"), "World")
        self.assertEqual(mame.region("Donkey Kong (US set 1)"), "USA")
        self.assertEqual(mame.region("Tetris (set 4, Japan, System 16A)"), "Japan")
        self.assertEqual(mame.region("Bubble Bobble (Hong Kong / Euro)"), "Hong Kong")
        self.assertEqual(mame.region("Pac-Man (Midway)"), "")
        self.assertEqual(mame.flags("Moon Chase (Japan, prototype)"), "proto")
        self.assertEqual(mame.flags("Gauntlet (location test)"), "proto")
        self.assertEqual(mame.flags("Gauntlet (rev 14)"), "")


class TitlesTest(unittest.TestCase):
    def setUp(self):
        self.ms = list(machines().values())

    def test_a_parent_is_a_game_and_its_clones_its_dumps(self):
        ts = {t["grp"]: t for t in mame.titles(self.ms, "arcade")}
        self.assertEqual(sorted(ts), ["empcity", "gtrak10", "moonchas", "mslug", "puckman", "timecrs3"])
        pac = ts["puckman"]
        self.assertEqual((pac["name"], pac["year"], pac["developer"], pac["kind"]), ("Puck Man", 1980, "Namco", ""))
        self.assertEqual([(d["name"], d["region"], d["langs"], d["source"]) for d in pac["dumps"]],
                         [("Puck Man (Japan set 1)", "Japan", "ja", "mame"), ("Pac-Man (Midway)", "", "", "mame")])
        self.assertEqual(pac["dumps"][0]["sha1"], dumps.machine_sha("puckman"))
        # MAME's unsure "(bootleg?)" keeps its real clones.
        self.assertEqual(len(ts["empcity"]["dumps"]), 2)
        self.assertEqual((ts["moonchas"]["kind"], ts["moonchas"]["year"]), ("proto", None))

    def test_the_neo_geo_has_the_games_on_its_bios(self):
        self.assertEqual([t["name"] for t in mame.titles(self.ms, "neogeo")], ["Metal Slug - Super Vehicle-001"])

    def test_the_names_to_join_by(self):
        ds = mame.titles(self.ms, "arcade")
        trak = next(t for t in ds if t["grp"] == "gtrak10")["dumps"]
        self.assertEqual(dumps._names(trak), [("grantrak10trak10formulak", "Gran Trak 10/Trak 10/Formula K"),
                                              ("grantrak10", "Gran Trak 10"), ("trak10", "Trak 10"),
                                              ("formulak", "Formula K")])
        short = [{"name": "Mushiking IV / V / VI", "source": "mame"}]
        self.assertEqual([t for _, t in dumps._names(short)], ["Mushiking IV / V / VI", "Mushiking IV"])


class ReadingTest(unittest.TestCase):
    def setUp(self):
        self.st = Store(":memory:")
        self.addCleanup(self.st._memory.close)

    def test_read_with_the_needs_and_only_when_mame_has_a_new_release(self):
        get = fetch(tags=("mame0289", "mame0289", "mame0290"))
        report = needs.refresh(self.st, None, get, ["mame"])
        self.assertEqual(report["mame"]["games"], {"arcade": 6, "neogeo": 1})
        self.assertEqual(self.st.one("SELECT COUNT(*) n FROM dumps WHERE system = 'arcade'")["n"], 8)
        state = self.st.one("SELECT files, count FROM dump_state WHERE system = 'arcade'")
        self.assertEqual((json.loads(state["files"]), state["count"]), ({"mame": "mame0289"}, 8))
        self.assertEqual(len(get.urls), 2)
        # The same release again: one question, no download, and the reading stands.
        report = needs.refresh(self.st, None, get, ["mame"])
        self.assertEqual((len(get.urls), report["mame"]["games"]), (3, {"arcade": 6, "neogeo": 1}))
        needs.refresh(self.st, None, get, ["mame"])  # a new one is read
        self.assertEqual(get.urls[-1], "https://x/mame0290lx.zip")

    def test_a_reading_from_before_the_games_is_due_and_read_again(self):
        self.st.set_setting(needs.MAME_STATE, {"at": time.time(), "release": "mame0289", "machines": 3})
        self.assertIn("mame", needs.due(self.st))
        get = fetch()
        needs.refresh(self.st, None, get, ["mame"])
        self.assertIn("https://x/mame0289lx.zip", get.urls)
        self.assertNotIn("mame", needs.due(self.st))

    def test_the_names_pass_never_reads_the_lists_for_them(self):
        self.assertTrue(dumps.trusted("arcade") and dumps.trusted("neogeo"))
        self.assertFalse(dumps.listed("arcade"))
        self.st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('arcade', ?, 0)", (time.time(),))
        self.assertFalse(dumps.due(self.st, "arcade"))


class JoinTest(unittest.TestCase):
    """The arcade's games joined to Wikidata and matched to library files named for their machine."""

    def setUp(self):
        self.st = st = Store(":memory:")
        self.addCleanup(st._memory.close)
        for qid, label, year, aliases in (("Q1", "Pac-Man", 1980, []), ("Q2", "Gran Trak 10", 1974, []),
                                          ("Q3", "Computer Space", 1971, []),
                                          ("Q4", "Metal Slug", 1996, ["Metal Slug: Super Vehicle-001"])):
            for sid in ("arcade", "neogeo"):
                st.run("INSERT INTO catalog(system, qid, label, aliases, year) VALUES(?,?,?,?,?)",
                       (sid, qid, label, json.dumps([label, *aliases]), year))
        for sid in ("arcade", "neogeo"):
            st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES(?, ?, 4)", (sid, time.time()))
        mame.keep(st, list(machines().values()), "mame0289")

    def own(self, path, name, system="arcade"):
        key = f"lib/{system}/{path}"
        self.st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, size, mtime, added_at, "
                    "seen_at) VALUES(?, 'lib', 'mame', ?, ?, ?, ?, 1, 1, 0, 0)",
                    (key, system, path, name, name.lower()))
        return key

    def test_joined_and_marked_as_a_consoles_games_are(self):
        self.assertTrue(dumps.link_due(self.st, "arcade"))
        counts = dumps.link(self.st, "arcade")
        self.assertEqual((counts["joined"], counts["none"]), (3, 1))
        marks = {r["qid"]: r["dumped"] for r in self.st.all("SELECT qid, dumped FROM catalog WHERE system = 'arcade'")}
        self.assertEqual(marks, {"Q1": 1, "Q2": 1, "Q3": 0, "Q4": 1})
        dumps.link(self.st, "neogeo")
        self.assertEqual(self.st.one("SELECT dumped FROM catalog WHERE system = 'neogeo' AND qid = 'Q1'")["dumped"], 0)

    def test_a_file_named_for_its_machine_is_its_dump(self):
        dumps.link(self.st, "arcade")
        pac = self.own("pacman.zip", "Puck Man Clone")  # a gamelist name that finds nothing
        none = self.own("unknown.zip", "Pac-Man")
        res = history.match_system(self.st, "arcade")
        got = {r["key"]: (r["qid"], r["method"]) for r in self.st.all("SELECT key, qid, method FROM matches")}
        self.assertEqual((got[pac], got[none], res["dumps"]), (("Q1", "dump"), ("Q1", "title"), 1))
        tid = dumps.of_file(self.st, pac)
        self.assertEqual(self.st.one("SELECT grp FROM titles WHERE id = ?", (tid,))["grp"], "puckman")
        self.assertEqual(dumps.owned(self.st, "arcade", tid), pac)

    def test_the_games_you_have_leave_the_dump_only_list(self):
        dumps.link(self.st, "arcade")
        listed = lambda: [r["name"] for r in dumps.unlisted(self.st, "arcade")]  # noqa: E731
        self.assertEqual(listed(), ["Empire City: 1931", "Time Crisis 3"])
        self.own("timecrs3.zip", "Time Crisis 3")
        self.assertEqual(listed(), ["Empire City: 1931"])


if __name__ == "__main__":
    unittest.main()
