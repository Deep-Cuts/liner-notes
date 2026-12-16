import hashlib
import json
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import boxart, clones, dat, dumps, history, library, names, systems
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store
from test_app import FakeWiki
from test_names import rdb


def sha(n: int) -> str:
    return f"{n:040x}"


def game(name: str, n: int, rom: str = "", serial: str = "", crc: str = "") -> str:
    """One game of a clrmamepro DAT, as libretro-database writes them."""
    rom = rom or f"{name}.gb"
    extra = f' serial "{serial}"' if serial else ""
    head = f'\tserial "{serial}"\n' if serial else ""
    return (f'game (\n\tname "{name}"\n\tregion "{dumps.region(name)}"\n{head}'
            f'\trom ( name "{rom}" size {1024 * n} crc {crc or f"{n:08X}"} md5 {n:032X} sha1 {sha(n).upper()}{extra} )\n)\n')


HEADER = 'clrmamepro (\n\tname "Nintendo - Game Boy"\n\tversion "2026.11.14"\n)\n\n'
GB_DAT = HEADER + "".join([
    game("Lantern Moth (USA)", 1, crc="01020304"),
    game("Lantern Moth (Europe) (Rev 1)", 2),
    game("Hotaru Ga (Japan)", 3),  # the same game, by the clone list
    game("Lantern Moth (USA) (Proto)", 4),
    game("Glow Kit (World)", 5, rom="Glow Kit (World) (Aftermarket) (Unl).gb"),  # libretro cut its tags
    game("Palette Test (World)", 6),  # a utility, by the clone list's category
    game("Hollow Family, The (Japan)", 7),
    game("Snow Ward & Star Courier (USA)", 8),  # a compilation
    game("Tin Knight (USA) (Demo)", 9),
])
CLONES = {"variants": [
    {"group": "Lantern Moth", "titles": [{"searchTerm": "Lantern Moth"}, {"searchTerm": "Hotaru Ga"}]},
    {"group": "Palette Test", "categories": ["Applications"], "titles": [{"searchTerm": "Palette Test"}]},
    {"group": "Snow Ward", "titles": [{"searchTerm": "Snow Ward"}],
     "compilations": [{"searchTerm": "Snow Ward & Star Courier"}]},
]}
RECS = [
    {"name": "Lantern Moth (USA)", "crc": bytes.fromhex("01020304"), "releaseyear": 1992, "releasemonth": 7,
     "developer": "Moth Works", "publisher": "Glowsoft"},
    {"name": "Lantern Moth (Europe) (Rev 1)", "sha1": bytes.fromhex(sha(2)), "releaseyear": 1993,
     "developer": "Moth Works", "genre": "Platform"},
    {"name": "Hotaru Ga (Japan)", "sha1": bytes.fromhex(sha(3)), "releaseyear": 1991, "developer": "Hotaru"},
]
LIST_URL = dumps.LISTING.format(folder="no-intro")
DAT_URL = dumps.RAW.format(path=urllib.parse.quote("no-intro/Nintendo - Game Boy.dat"))


class Lists:
    """GitHub, as far as the dump lists go: answers and counts each request."""

    def __init__(self, text: str = GB_DAT, clones: dict | None = None):
        self.text = text
        self.clones = CLONES if clones is None else clones
        self.urls = []

    def listing(self, folder: str) -> list[dict]:
        if folder == "redump":
            return [{"type": "file", "name": "Sony - PlayStation 2.dat", "sha": "ffff"}]
        return [{"type": "file", "name": "Nintendo - Game Boy.dat", "sha": dumps.blob_sha(self.text.encode())},
                {"type": "file", "name": "Nintendo - Game Boy Color.dat", "sha": "eeee"},
                {"type": "dir", "name": "old", "sha": "dddd"}]

    def __call__(self, url, timeout=None):
        self.urls.append(url)
        for folder in dumps.FOLDERS:
            if url == dumps.LISTING.format(folder=folder):
                return json.dumps(self.listing(folder)).encode()
        if url == DAT_URL:
            return self.text.encode()
        if "retool-clonelists-metadata" in url and "Game%20Boy%20%28No-Intro%29" in url:
            return json.dumps(self.clones).encode()
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    def dat_reads(self) -> int:
        return self.urls.count(DAT_URL)


class ParseTest(unittest.TestCase):
    def test_reads_every_field_and_flag(self):
        rows = {r["name"]: r for r in dumps.parse(GB_DAT, "no-intro")}
        moth = rows["Lantern Moth (USA)"]
        self.assertEqual((moth["sha1"], moth["crc32"], moth["size"], moth["region"], moth["langs"], moth["flags"]),
                         (sha(1), "01020304", 1024, "USA", "en", ""))
        self.assertEqual(rows["Glow Kit (World)"]["flags"], "aftermarket unl")  # from its file's name
        self.assertEqual(rows["Lantern Moth (USA) (Proto)"]["flags"], "proto")
        self.assertEqual(rows["Tin Knight (USA) (Demo)"]["flags"], "demo")
        self.assertEqual(rows["Hotaru Ga (Japan)"]["langs"], "ja")

    def test_a_disc(self):
        text = HEADER + game("Ashura (Japan) (Disc 1)", 1, rom="Ashura (Japan) (Disc 1) (Unl) (Track 01).bin",
                             serial="SLPM-65002")
        [row] = dumps.parse(text, "redump")
        self.assertEqual((row["serial"], row["flags"], row["source"]), ("SLPM-65002", "unl", "redump"))

    def test_quotes_and_odd_fields(self):
        text = ('game (\n\tname "Say \\"Hi\\" (USA)"\n\tlanguage "English / French"\n'
                '\trom ( name "Say \\"Hi\\" (USA).iso" size 4 crc 00000001 sha1 ' + sha(1) + ' )\n)\n'
                'game (\n\tname "No Hash (USA)"\n\trom ( name "No Hash (USA).iso" size 4 crc 00000002 )\n)\n')
        self.assertEqual([g["name"] for g in dat.games(text)], ['Say "Hi" (USA)', "No Hash (USA)"])
        self.assertEqual([r["name"] for r in dumps.parse(text, "no-intro")], ['Say "Hi" (USA)'])  # none without a sha1

    def test_flags(self):
        self.assertEqual(dumps.flags("A (Japan) (Taikenban)"), {"demo"})
        self.assertEqual(dumps.flags("A (USA) (Beta 2) (Pirate)"), {"beta", "pirate"})
        self.assertEqual(dumps.flags("A (USA) (Theme)"), {"addon"})
        self.assertEqual(dumps.flags("A (USA) (Rev 1)"), set())

    def test_promotional_and_cheat_discs_are_no_game_sold(self):
        # Redump keeps them untagged, as sold or unlicensed; their names say what they are.
        def kind(*dump_names, flags=""):
            rows = [{"sha1": sha(i), "name": n, "crc32": None, "size": None, "serial": "", "region": dumps.region(n),
                     "langs": "en", "flags": flags, "source": "redump"} for i, n in enumerate(dump_names)]
            return dumps._kind(rows, rows[0], [clones.Groups()])  # one clone group
        self.assertEqual(kind("Euro Demo 16 (Europe)"), "demo")
        self.assertEqual(kind("Official U.S. PlayStation Magazine Demo Disc 70 (USA)"), "demo")
        self.assertEqual(kind("Kiosk Disc 2.2 (USA)"), "demo")
        self.assertEqual(kind("Square's Preview (Japan)"), "demo")
        self.assertEqual(kind("Derby Stallion Magazine Furoku CD-ROM Vol. 3 (Japan)"), "demo")
        self.assertEqual(kind("Gran Turismo 3 - A-Spec - Tentou Shiyuu Disc (Japan)"), "demo")
        self.assertEqual(kind("Karat PS2-you Pro Action Replay 2 Taikenban (Japan)", flags="unl"), "not_game")
        self.assertEqual(kind("Action Replay Ultimate Codes for Use with The Legend of Zelda - Twilight Princess "
                              "(USA)", flags="unl"), "not_game")
        self.assertEqual(kind("GameShark Sampler (USA)", "Euro Demo 16 (Europe)"), "demo")  # one of each
        # Games: the pattern spares them, or one of the group's dumps is sold.
        self.assertEqual(kind("Doko Demo Issho (Japan)"), "")
        self.assertEqual(kind("Ohitorisama demo Utemasu! (Japan)"), "")
        self.assertEqual(kind("Bomb on Basic City (World)", "Bomb on Basic City - Special Edition + Papi Commando "
                              "Tennis Demo (World)", flags="aftermarket"), "aftermarket")
        self.assertEqual(kind("Moth Odyssey (USA) (Proto)", flags="proto"), "proto")

    def test_promotional_and_utility_discs_by_serial_and_name(self):
        # A name that doesn't give it away: Sony's serials for discs it never sold do.
        def kind(*dumps_, flags=""):
            rows = [{"sha1": sha(i), "name": n, "crc32": None, "size": None, "serial": s, "region": dumps.region(n),
                     "langs": "en", "flags": flags, "source": "redump"} for i, (n, s) in enumerate(dumps_)]
            return dumps._kind(rows, rows[0], [clones.Groups()])
        self.assertEqual(kind(("Compilation 01 (Australia)", "SLED-02310")), "demo")
        self.assertEqual(kind(("Australian Summer Special (Australia)", "SCED-01570")), "demo")
        self.assertEqual(kind(("Play-Pre Vol. 1 (Japan)", "PCPX-96017")), "demo")
        self.assertEqual(kind(("Official Disc 2003 (Japan)", "PAPX-90507")), "demo")
        self.assertEqual(kind(("Analog Controller Service Disc (USA)", "PUPX-93008"),
                              ("Analog Controller Service Disc (Revised) (Europe)", "PEPX-94009")), "not_game")
        self.assertEqual(kind(("Aging Disk (Japan)", "PTPX-97002")), "not_game")
        # And names: Sony America's magazine discs, promotion discs, the 32X's samples, set-up discs.
        self.assertEqual(kind(("The Best of PlayStation Underground Year One (USA)", "SCUS-94261")), "demo")
        self.assertEqual(kind(("Jampack Vol. 1 (USA)", "SCUS-94176")), "demo")
        self.assertEqual(kind(("Memories Off 2nd - Promotion Disc (Japan)", "")), "demo")
        self.assertEqual(kind(("Mars Sample Program - Pharaoh (Japan, USA)", "")), "demo")
        self.assertEqual(kind(("Online Start-Up Disc v1.0 (Latin America)", "PBPX-95250")), "not_game")
        self.assertEqual(kind(("PSP Seizou Kensa Disc (Japan)", "")), "not_game")
        # Japan's magazine discs and Sony America's launch sampler, with retail serials.
        self.assertEqual(kind(("Dengeki PlayStation D21 (Japan)", "SLPM-80457")), "demo")
        self.assertEqual(kind(("Dengeki PS2 PlayStation D46 (Japan)", "SLPM-61012")), "demo")
        self.assertEqual(kind(("Hyper PlayStation Re-mix 1999 No. 9 (Japan) (Disc 1)", "SLPM-80470"),
                              ("Hyper PlayStation Re-mix 1999 No. 9 (Japan) (Disc 2)", "PCPX-96170")), "demo")
        self.assertEqual(kind(("Tech PlayStation 97-4 (Japan)", "SLPM-80084")), "demo")
        self.assertEqual(kind(("Famitsu Wave Soukangou Vol. 1 (Japan)", "SLPM-80256")), "demo")
        self.assertEqual(kind(("PlayStation Picks (USA) (SCUS-94952)", "SPUS-94951"),
                              ("PlayStation Picks (USA) (SCUS-94960)", "SCUS-94960")), "demo")
        # Development tools and boot discs: Sony's DTL serials, or a boot disc's name.
        self.assertEqual(kind(("PlayStation Programmer Tool - Runtime Library Version 3.3 (Japan) (En,Ja)",
                               "DTL-S2190")), "not_game")
        self.assertEqual(kind(("Net Yarou ze Kidou Disc - Version 1.0 (Japan)", "DTL-S3030")), "not_game")
        self.assertEqual(kind(("PSY-Q Debugging Station Boot Disk V2-00 (Europe)", "")), "not_game")
        # Games: a sold dump in the group, a pack-in that is the game, a serial sold beside a demo's.
        self.assertEqual(kind(("Crash Bandicoot (Japan) (Otameshi Disc)", "PAPX-90010"),
                              ("Crash Bandicoot (USA)", "SCUS-94900")), "")
        self.assertEqual(kind(("Gran Turismo 3 - A-Spec (Japan, Asia)", "PBPX-95502")), "")
        self.assertEqual(kind(("Ape Escape (Europe)", "SCED-01234, SCES-01564")), "")
        self.assertEqual(kind(("Tony Hawk's Underground (USA)", "SLUS-20731")), "")
        self.assertEqual(kind(("Idol Promotion - Suzuki Yumie (Japan)", "SLPS-02077")), "")
        self.assertEqual(kind(("Dengeki Construction - Ochigee Yarou ze! (Japan)", "SLPS-01215")), "")
        self.assertEqual(kind(("Dengeki PlayStation Toho Project Fungame (Japan)", "")), "")

    def test_blob_sha_is_gits(self):
        self.assertEqual(dumps.blob_sha(b"hello\n"), "ce013625030ba8dba906f756967f9e9ca394464a")


class ReadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / "db.sqlite")
        self.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 0)", (time.time(),))
        self.lists = Lists()
        self.rdb_urls = []
        self.recs = RECS

    def tearDown(self):
        self.tmp.cleanup()

    def refresh(self, system="gb", **kw):
        def rdb_fetch(url, timeout=None):
            self.rdb_urls.append(url)
            return rdb(self.recs)
        return names.refresh(self.store, system, rdb_fetch, gate=boxart.Gate(), clonelists=self.root / "clonelists",
                             dumps_fetch=self.lists, **kw)

    def titles(self) -> dict[str, dict]:
        return {t["name"]: t for t in self.store.all("SELECT * FROM titles WHERE system = 'gb'")}

    def test_reads_dumps_into_games(self):
        self.assertTrue(dumps.due(self.store, "gb"))
        self.refresh()
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM dumps WHERE system = 'gb'")["n"], 9)
        t = self.titles()
        self.assertEqual(set(t), {"Lantern Moth", "Glow Kit", "Palette Test", "The Hollow Family",
                                  "Snow Ward & Star Courier", "Tin Knight"})
        moth = t["Lantern Moth"]  # USA's name; Japan's and the prototype's dumps in it
        self.assertEqual((moth["year"], moth["month"], moth["developer"], moth["publisher"], moth["genre"],
                          moth["kind"]), (1991, None, "Moth Works", "Glowsoft", "Platform", ""))
        self.assertEqual(self.store.one("SELECT COUNT(*) AS n FROM dumps WHERE title = ?", (moth["id"],))["n"], 4)
        self.assertEqual({k: t[k]["kind"] for k in ("Glow Kit", "Palette Test", "Snow Ward & Star Courier",
                                                     "Tin Knight")},
                         {"Glow Kit": "aftermarket", "Palette Test": "not_game",
                          "Snow Ward & Star Courier": "compilation", "Tin Knight": "demo"})
        self.assertEqual(t["The Hollow Family"]["sort_name"], "hollow family")
        state = self.store.one("SELECT * FROM dump_state WHERE system = 'gb'")
        self.assertEqual((json.loads(state["files"]), state["count"]),
                         ({"no-intro/Nintendo - Game Boy.dat": dumps.blob_sha(GB_DAT.encode())}, 9))
        self.assertFalse(dumps.due(self.store, "gb"))
        # Two listings, the DAT, its clone list; the rdb once, for the names and the dumps alike.
        self.assertEqual(len(self.lists.urls), 4)
        self.assertEqual(len(self.rdb_urls), 1)

    def test_only_when_they_change(self):
        self.refresh()
        ids = {k: v["id"] for k, v in self.titles().items()}
        month_ago = time.time() - 31 * 86400
        self.store.run("UPDATE dump_state SET fetched_at = ?", (month_ago,))
        self.store.run("UPDATE known_state SET fetched_at = ?", (month_ago,))
        self.lists.clones = {"variants": []}  # kept a month: not asked for again yet
        self.refresh()
        self.assertEqual(self.lists.dat_reads(), 1)  # the same sha: grouped again from the dumps kept
        self.assertEqual(self.lists.urls.count(LIST_URL), 1)  # the listing kept a day
        self.assertEqual({k: v["id"] for k, v in self.titles().items()}, ids)
        self.assertGreater(self.store.one("SELECT fetched_at FROM dump_state")["fetched_at"], month_ago + 86400)

        # No-Intro renames the Japanese release and drops the demo: read again, the games keep their ids.
        self.lists.text = GB_DAT.replace("Hotaru Ga (Japan)", "Hotaru Ga (Japan) (Rev 1)").replace(
            game("Tin Knight (USA) (Demo)", 9), "")
        self.store.set_setting("dump_listing", {})
        self.store.run("UPDATE dump_state SET fetched_at = 0")
        self.refresh()
        self.assertEqual(self.lists.dat_reads(), 2)
        t = self.titles()
        self.assertEqual(t["Lantern Moth"]["id"], ids["Lantern Moth"])
        self.assertIsNotNone(t["Tin Knight"]["gone_at"])  # kept, so what names it doesn't dangle
        self.assertIsNone(t["Lantern Moth"]["gone_at"])
        self.assertEqual(self.store.one("SELECT name FROM dumps WHERE sha1 = ?", (sha(3),))["name"],
                         "Hotaru Ga (Japan) (Rev 1)")

    def test_a_game_regrouped_keeps_its_id_by_its_dumps(self):
        self.store.run("INSERT INTO catalog(system, qid, label) VALUES('gb', 'Q301', 'Hotaru Ga')")
        self.refresh()
        before = self.titles()["Lantern Moth"]
        self.assertEqual(before["qid"], "Q301")  # joined by its Japanese name
        # The clone list now names the group for its Japanese title.
        self.lists.clones = {"variants": [{"group": "Hotaru Ga", "titles": [{"searchTerm": "Lantern Moth"},
                                                                             {"searchTerm": "Hotaru Ga"}]}]}
        for f in (self.root / "clonelists").iterdir():
            f.unlink()
        self.store.run("UPDATE dump_state SET fetched_at = 0")
        self.refresh()
        after = self.titles()["Lantern Moth"]
        self.assertEqual((after["id"], after["grp"], after["qid"], after["seen_at"]),
                         (before["id"], "group:hotaru ga", "Q301", before["seen_at"]))

    def test_computers_and_arcade_are_not_read(self):  # the arcade's come from MAME's list (mame.py)
        for system in ("msx", "arcade"):
            self.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES(?, ?, 0)", (system, time.time()))
            self.assertFalse(dumps.due(self.store, system))
            self.refresh(system)
        self.assertEqual(self.lists.urls, [])

    def test_waits_for_the_catalogue(self):
        self.store.run("UPDATE catalog_state SET reread = 1")
        self.assertFalse(dumps.due(self.store, "gb"))
        self.store.run("DELETE FROM catalog_state")
        self.assertFalse(dumps.due(self.store, "gb"))
        self.assertFalse(names.due(self.store, "gb"))

    def test_a_system_with_no_list_is_read_as_none(self):
        self.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('vectrex', ?, 0)", (time.time(),))
        self.refresh("vectrex")
        self.assertEqual(self.store.one("SELECT count, files FROM dump_state WHERE system = 'vectrex'"),
                         {"count": 0, "files": "{}"})
        self.assertFalse(dumps.due(self.store, "vectrex"))

    def test_trouble_never_stops_the_names(self):
        lists = self.lists

        def down(url, timeout=None):
            if "api.github.com" in url:
                return lists(url)
            raise urllib.error.HTTPError(url, 503, "Unavailable", {}, None)
        self.lists = down
        self.assertEqual(self.refresh(), 2)  # the names are read all the same
        self.assertIn("Dump lists for Game Boy failed", self.store.events()[0]["message"])
        self.assertFalse(dumps.due(self.store, "gb"))  # waits ten minutes
        row = self.store.one("SELECT tries, retry_at FROM wiki_failures WHERE kind = ?", (dumps.FAILED,))
        self.assertLess(row["retry_at"], time.time() + boxart.RETRY_SOON + 5)
        self.lists = lists
        self.store.run("UPDATE wiki_failures SET retry_at = 0")
        self.refresh()
        self.assertEqual(len(self.titles()), 6)
        self.assertIsNone(self.store.one("SELECT 1 AS x FROM wiki_failures WHERE kind = ?", (dumps.FAILED,)))

    def test_a_listing_refused_waits_a_day_for_every_system(self):
        def refuse(url, timeout=None):
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
        self.lists = refuse
        self.refresh()
        self.assertIn("Dump lists failed", self.store.events()[0]["message"])
        self.assertFalse(dumps.due(self.store, "gb"))
        self.assertGreater(self.store.one("SELECT retry_at FROM wiki_failures WHERE kind = ? AND key = ''",
                                          (dumps.FAILED,))["retry_at"], time.time() + 86000)

    def test_a_429_stops_github_and_reads_nothing(self):
        gate = boxart.Gate()

        def limited(url, timeout=None):
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {"Retry-After": "120"}, None)
        self.refresh()  # read once
        self.store.run("UPDATE dump_state SET fetched_at = 0")
        self.store.set_setting("dump_listing", {})
        with self.assertRaises(boxart.RateLimited):
            names.refresh(self.store, "gb", lambda url, timeout=None: rdb(RECS), gate=gate,
                          clonelists=self.root / "clonelists", dumps_fetch=limited)
        self.assertTrue(gate.closed("api.github.com"))
        self.assertTrue(dumps.due(self.store, "gb"))  # no failure kept: the gate's stop is the wait
        self.assertEqual(len(self.titles()), 6)

    def test_a_refresh_reads_them_again(self):
        self.refresh()
        self.assertFalse(dumps.due(self.store, "gb"))
        self.assertTrue(dumps.due(self.store, "gb", since=time.time() + 1))
        self.refresh(since=time.time() + 1)
        self.assertEqual(self.lists.urls.count(LIST_URL), 2)  # listed again for the refresh
        self.assertEqual(self.lists.dat_reads(), 1)  # nothing changed

    def test_a_new_reading_reads_them_again_once(self):
        self.refresh()
        names.settle(self.store)
        self.assertFalse(dumps.due(self.store, "gb"))  # a first reading reads nothing again
        with mock.patch.object(dumps, "READING", dumps.READING + 1):
            names.settle(self.store)
            self.assertTrue(dumps.due(self.store, "gb"))
            self.refresh()
            names.settle(self.store)
            self.assertFalse(dumps.due(self.store, "gb"))


class LinkTest(unittest.TestCase):
    """Joining the dumps' games to the Wikidata catalogue and marking catalog.dumped (dumps.link)."""

    def setUp(self):
        self.st = Store(":memory:")
        self.addCleanup(self.st._memory.close)
        self.n = 0

    def game(self, qid, label, aliases=(), year=None, places="", kind="", links=0, system="nes"):
        self.st.run("INSERT INTO catalog(system, qid, label, aliases, year, places, kind, links) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (system, qid, label, json.dumps([label, *aliases]), year, places, kind, links))

    def lists(self, system, games):
        """The system's dump lists, read: each game {name: [dump names, or (name, serial)], year, parts,
        kind}."""
        titles = []
        for name, g in games.items():
            ds = []
            for d in g["dumps"]:
                d, serial = d if isinstance(d, tuple) else (d, "")
                self.n += 1
                ds.append({"sha1": sha(self.n), "name": d, "crc32": None, "size": None, "serial": serial,
                           "region": dumps.region(d), "langs": ",".join(sorted(names.languages(d)[0])),
                           "flags": " ".join(sorted(dumps.flags(d))), "source": "no-intro"})
            titles.append({"grp": "group:" + name.lower(), "name": name, "sort_name": name.lower(),
                           "year": g.get("year"), "month": None, "developer": "", "publisher": "", "genre": "",
                           "kind": g.get("kind", ""), "dumps": ds, "parts": g.get("parts", [])})
        self.st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES(?, ?, 0)", (system, time.time()))
        dumps._keep(self.st, system, titles, {})

    def marks(self, system="nes"):
        return {r["qid"]: r["dumped"] for r in self.st.all("SELECT qid, dumped FROM catalog WHERE system = ?",
                                                           (system,))}

    def titles(self, system="nes"):
        return {r["name"]: (r["qid"], r["work_qid"], r["how"])
                for r in self.st.all("SELECT * FROM titles WHERE system = ?", (system,))}

    def test_a_game_joins_by_any_of_its_clone_groups_names(self):
        self.game("Q1", "Secret Command", year=1986, places="Q46", system="mastersystem")
        self.game("Q2", "Lunar Pool", year=1987, system="mastersystem")  # no dump of it
        self.game("Q3", "Moth Hack", kind="hack", system="mastersystem")
        self.lists("mastersystem", {"Rambo - First Blood Part II": {
            "dumps": ["Rambo - First Blood Part II (USA)", "Ashura (Japan)", "Secret Command (Europe)",
                      "Rambo - First Blood Part II (USA) (Proto)"], "year": 1986}})
        self.assertTrue(dumps.link_due(self.st, "mastersystem"))
        counts = dumps.link(self.st, "mastersystem")
        self.assertEqual(self.titles("mastersystem"), {"Rambo - First Blood Part II": ("Q1", None, "label")})
        self.assertEqual(self.marks("mastersystem"), {"Q1": 1, "Q2": 0, "Q3": 0})
        self.assertEqual((counts["none"], counts["joined"]), (1, 1))  # a hack's item is not counted for review
        self.assertIn("Dump lists for Master System: no known dump for 1 of its 3 Wikidata games",
                      self.st.events()[0]["message"])
        self.assertFalse(dumps.link_due(self.st, "mastersystem"))

    def test_an_unreleased_item_takes_no_retail_games_dumps(self):
        # SNES SimCity: its prototype's item is nearer the dumps' year than the game sold, whose year is
        # the PC original's. The game sold takes the dumps; the prototype's item is no broader item.
        self.game("Q7798922", "SimCity", year=1989, places="Q17 Q49", links=40, system="snes")
        self.game("Q106936768", "Sim City", year=1991, kind="unreleased", system="snes")
        self.lists("snes", {"SimCity": {"dumps": ["SimCity (USA)", "SimCity (Japan)", "SimCity (Europe)",
                                                  "SimCity (USA) (Proto)"], "year": 1991}})
        dumps.link(self.st, "snes")
        self.assertEqual(self.titles("snes"), {"SimCity": ("Q7798922", None, "label")})
        self.assertEqual(self.marks("snes"), {"Q7798922": 1, "Q106936768": 0})

    def test_a_game_only_dumped_unsold_joins_only_an_unreleased_item(self):
        # The NES never had SimCity but for a prototype; a game sold elsewhere takes no prototype's dump.
        self.game("Q106936768", "Sim City", year=1991, kind="unreleased")
        self.game("Q2", "Moth Odyssey", year=1994)
        self.lists("nes", {"SimCity": {"dumps": ["SimCity (USA) (Proto)", "SimCity (USA) (Proto 2)"], "kind": "proto"},
                           "Moth Odyssey": {"dumps": ["Moth Odyssey (USA) (Proto)"], "kind": "proto"},
                           "Moth Odyssey Taikenban": {"dumps": ["Moth Odyssey (Japan) (Taikenban)"], "kind": "demo"}})
        dumps.link(self.st, "nes")
        self.assertEqual(self.titles(), {"SimCity": ("Q106936768", None, "label"), "Moth Odyssey": (None, None, ""),
                                         "Moth Odyssey Taikenban": (None, None, "")})
        self.assertEqual(self.marks(), {"Q106936768": 1, "Q2": 0})

    def test_a_pirate_cart_joins_its_own_game_and_no_other(self):
        # NES "No known dump" was mostly pirate carts whose every dump is tagged (Pirate): Somari is its
        # own game; the Tekken and Super Mario Bros. 2 carts are bootlegs of games sold elsewhere.
        self.game("Q887292", "Somari", aliases=["Somari the Adventurer"], year=1994)
        self.game("Q887289", "Dian Shi Mali", year=1989)
        self.game("Q631331", "Super Mario Bros.: The Lost Levels", aliases=["Super Mario Bros. 2"], year=1986,
                  places="Q17")  # Japan's, on the Disk System
        self.game("Q854479", "Super Mario Bros. 2", year=1988, places="Q30")
        self.game("Q63225346", "BS The Legend of Zelda", year=1995)
        self.game("Q4", "Tekken 2", year=1996)  # filed under the NES by mistake, dumped on the PlayStation
        self.game("Q4", "Tekken 2", year=1996, system="psx")
        self.st.run("UPDATE catalog SET dumped = 1 WHERE system = 'psx'")
        self.game("Q5", "Moth Racer", year=1992)
        self.lists("nes", {
            "Jiqi Mao - Xiao Dingdang": {"dumps": ["Somari (Taiwan) (En) (Pirate)", "Jiqi Mao - Xiao Dingdang (Asia) (Pirate)"],
                                         "kind": "pirate"},
            "Dianshi Mali - Big TV Mary Bar": {"dumps": ["Dianshi Mali - Big TV Mary Bar (Taiwan) (En) (Pirate)"],
                                               "kind": "pirate"},
            "Super Mario Bros. 2j": {"dumps": ["Super Mario Bros. 2 (Asia) (En) (Pirate)"], "kind": "pirate"},
            "Super Mario Bros. 2": {"dumps": ["Super Mario Bros. 2 (USA)"]},
            "The Legend of Zelda": {"dumps": ["Legend of Zelda, The (World) (NES Conversion) (Pirate)"], "kind": "pirate"},
            "Tekken 2": {"dumps": ["Tekken 2 (Taiwan) (En) (Pirate)"], "kind": "pirate"},
            "Moth Racer": {"dumps": ["Moth Racer (USA)"]},
            "Moth Racer 2": {"dumps": ["Moth Racer (Asia) (Pirate)"], "kind": "pirate"}})  # the item is taken
        dumps.link(self.st, "nes")
        joined = {n: q for n, (q, _, _) in self.titles().items()}
        self.assertEqual(joined, {"Jiqi Mao - Xiao Dingdang": "Q887292", "Dianshi Mali - Big TV Mary Bar": "Q887289",
                                  "Super Mario Bros. 2j": None, "Super Mario Bros. 2": "Q854479",
                                  "The Legend of Zelda": None, "Tekken 2": None, "Moth Racer": "Q5", "Moth Racer 2": None})
        self.assertEqual(self.marks(), {"Q887292": 1, "Q887289": 1, "Q631331": 0, "Q854479": 1, "Q63225346": 0,
                                        "Q4": 0, "Q5": 1})

    def test_a_demo_disc_joins_an_item_wikidata_names_as_one(self):
        # Wikidata has an item for Football Kingdom's trial disc, beside the game; the disc is a demo
        # (dumps.named), so it joins the trial's item and leaves the game's to the game.
        self.game("Q29919760", "Football Kingdom: Trial Edition", year=2004, system="ps2")
        self.game("Q2", "Football Kingdom", year=2004, system="ps2")
        self.game("Q3", "Euro Demo", year=1999, kind="hack", system="ps2")
        self.lists("ps2", {"Football Kingdom - Trial Edition": {"dumps": ["Football Kingdom - Trial Edition (Japan)"],
                                                                "kind": "demo"},
                           "Euro Demo 16": {"dumps": ["Euro Demo 16 (Europe)"], "kind": "demo"}})
        dumps.link(self.st, "ps2")
        self.assertEqual(self.titles("ps2"), {"Football Kingdom - Trial Edition": ("Q29919760", None, "label"),
                                              "Euro Demo 16": (None, None, "")})
        self.assertEqual(self.marks("ps2"), {"Q29919760": 1, "Q2": 0, "Q3": 0})

    def test_a_work_item_beside_its_version(self):
        # Wikidata files Tetris under the NES and the NES version as an item of its own; the dumps join the version.
        self.game("Q71910", "Tetris", year=1984, links=95)
        self.game("Q67387683", "Tetris", year=1989, links=7)
        self.game("Q3", "Tetris 2", year=1993)
        self.game("Q4", "Tetris", year=1988, kind="unreleased")
        self.lists("nes", {"Tetris": {"dumps": ["Tetris (USA)", "Tetris (Europe)"], "year": 1989}})
        dumps.link(self.st, "nes")
        self.assertEqual(self.titles(), {"Tetris": ("Q67387683", "Q71910", "label")})
        self.assertEqual(self.marks(), {"Q71910": 1, "Q67387683": 1, "Q3": 0, "Q4": 0})

    def test_a_game_only_on_a_compilation(self):
        self.game("Q1", "Snow Ward", system="gb")
        self.game("Q2", "Star Courier", system="gb")
        self.game("Q3", "Snow Ward & Star Courier", system="gb")
        self.lists("gb", {"Snow Ward & Star Courier": {"dumps": ["Snow Ward & Star Courier (USA)"],
                                                       "kind": "compilation", "parts": ["Snow Ward", "Star Courier"]},
                          "Snow Ward": {"dumps": ["Snow Ward (Japan)"]}})
        dumps.link(self.st, "gb")
        self.assertEqual(self.marks("gb"), {"Q1": 1, "Q2": 2, "Q3": 1})  # Snow Ward has dumps of its own
        self.assertEqual({r["name"]: r["qid"] for r in self.st.all("SELECT name, qid FROM title_parts")},
                         {"Snow Ward": "Q1", "Star Courier": "Q2"})

    def test_a_game_boy_game_counts_on_the_color_only_with_a_color_dump(self):
        # systems.py reads the Game Boy's platform into the Color's catalogue.
        for system in ("gb", "gbc"):
            self.game("Q1", "Pocket Pals", year=1996, system=system)
        self.game("Q2", "Moth Color", year=1999, system="gbc")
        self.lists("gb", {"Pocket Pals": {"dumps": ["Pocket Pals (USA)"]}})
        self.lists("gbc", {"Moth Color": {"dumps": ["Moth Color (USA)"]}})
        dumps.link(self.st, "gb")
        counts = dumps.link(self.st, "gbc")
        self.assertEqual((self.marks("gb"), self.marks("gbc")), ({"Q1": 1}, {"Q1": 0, "Q2": 1}))
        self.assertEqual((counts["none"], counts["elsewhere"]), (1, 1))

    def test_as_before_where_the_dumps_say_nothing(self):
        self.game("Q1", "Lantern Moth", system="msx")  # a computer: not trusted
        self.game("Q2", "Lantern Moth", system="vectrex")  # trusted, but its lists hold no dumps
        self.lists("vectrex", {})
        self.st.run("UPDATE catalog SET dumped = 0")
        self.assertIsNone(dumps.link(self.st, "msx"))
        self.assertIsNone(dumps.link(self.st, "vectrex"))
        self.assertEqual(self.marks("vectrex"), {"Q2": None})
        self.assertFalse(systems.trusted("msx") or systems.trusted("dos"))
        self.assertTrue(systems.trusted("nes") and systems.trusted("gbc") and systems.trusted("arcade"))
        # The arcade's catalogue stays as before until MAME's list is read (mame.py).
        self.game("Q3", "Lantern Moth", system="arcade")
        self.assertIsNone(dumps.link(self.st, "arcade"))
        self.assertEqual(self.marks("arcade"), {"Q3": None})

    def test_joined_again_once_for_a_new_joining(self):
        self.game("Q1", "Tetris")
        self.lists("nes", {"Tetris": {"dumps": ["Tetris (USA)"]}})
        names.settle(self.st)
        dumps.link(self.st, "nes")
        names.settle(self.st)
        self.assertFalse(dumps.link_due(self.st, "nes"))
        with mock.patch.object(dumps, "LINKING", dumps.LINKING + 1):
            names.settle(self.st)
            self.assertTrue(dumps.link_due(self.st, "nes"))

    def test_promotional_discs_kept_before_their_names_were_read_are_made_demos_once(self):
        self.lists("psx", {"Euro Demo 16": {"dumps": ["Euro Demo 16 (Europe)"]},
                           "Action Replay": {"dumps": ["Action Replay (Europe) (Unl)"], "kind": "unlicensed"},
                           "Doko Demo Issho": {"dumps": ["Doko Demo Issho (Japan)"]},
                           "Kiosk Disc": {"dumps": ["Kiosk Disc (USA)"]},
                           "Moth Demo Disc": {"dumps": ["Moth Demo Disc (USA)"]}})
        tid = self.st.one("SELECT id FROM titles WHERE name = 'Moth Demo Disc'")["id"]
        self.st.run("UPDATE titles SET kind = 'unlicensed', fixed = ? WHERE id = ?",
                    (json.dumps({"kind": ""}), tid))  # a correction said so
        self.st.run("UPDATE titles SET gone_at = 1 WHERE name = 'Kiosk Disc'")
        self.st.set_setting("dumps_linking", 3)
        dumps.settle(self.st)
        kinds = {r["name"]: r["kind"] for r in self.st.all("SELECT name, kind FROM titles")}
        self.assertEqual(kinds, {"Euro Demo 16": "demo", "Action Replay": "not_game", "Doko Demo Issho": "",
                                 "Kiosk Disc": "", "Moth Demo Disc": "unlicensed"})
        self.assertTrue(dumps.link_due(self.st, "psx"))
        self.st.run("UPDATE titles SET kind = '' WHERE name = 'Euro Demo 16'")
        dumps.settle(self.st)  # once
        self.assertEqual(self.st.one("SELECT kind FROM titles WHERE name = 'Euro Demo 16'")["kind"], "")

    def test_promotional_discs_known_by_their_serials_are_made_demos_once(self):
        self.lists("psx", {"Compilation 01": {"dumps": [("Compilation 01 (Australia)", "SLED-02310")]},
                           "Analog Controller Service Disc": {"dumps": [("Analog Controller Service Disc (USA)",
                                                                         "PUPX-93008")]},
                           "Crash Bandicoot": {"dumps": [("Crash Bandicoot (Japan) (Otameshi Disc)", "PAPX-90010"),
                                                         ("Crash Bandicoot (USA)", "SCUS-94900")]}})
        self.st.run("UPDATE titles SET kind = ''")  # as an older reading kept them
        self.st.set_setting("dumps_linking", 5)
        dumps.settle(self.st)
        kinds = {r["name"]: r["kind"] for r in self.st.all("SELECT name, kind FROM titles")}
        self.assertEqual(kinds, {"Compilation 01": "demo", "Analog Controller Service Disc": "not_game",
                                 "Crash Bandicoot": ""})

    def test_magazine_and_development_discs_are_made_so_once(self):
        self.lists("psx", {"Dengeki PlayStation D21": {"dumps": [("Dengeki PlayStation D21 (Japan)", "SLPM-80457")]},
                           "PlayStation Programmer Tool - Runtime Library Version 2.6": {
                               "dumps": [("PlayStation Programmer Tool - Runtime Library Version 2.6 (Japan) (En,Ja)",
                                          "DTL-S2170")]},
                           "Dengeki Construction - Ochigee Yarou ze!": {
                               "dumps": [("Dengeki Construction - Ochigee Yarou ze! (Japan)", "SLPS-01215")]}})
        self.st.run("UPDATE titles SET kind = ''")  # as LINKING 6 kept them
        self.st.set_setting("dumps_linking", 6)
        dumps.settle(self.st)
        kinds = {r["name"]: r["kind"] for r in self.st.all("SELECT name, kind FROM titles")}
        self.assertEqual(kinds, {"Dengeki PlayStation D21": "demo",
                                 "PlayStation Programmer Tool - Runtime Library Version 2.6": "not_game",
                                 "Dengeki Construction - Ochigee Yarou ze!": ""})


class CatalogueTest(unittest.TestCase):
    """The names pass joins the dumps' games when they or the catalogue are read."""

    def test_joined_after_reading_and_after_the_catalogue_is_read_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / "db.sqlite")
            history.refresh_catalog(store, FakeWiki(), "gb")  # Q100 Comet Garden and Q200 The Orbit
            store.run("INSERT INTO catalog(system, qid, label) VALUES('gb', 'Q301', 'Hotaru Ga')")
            lists = Lists()
            names.refresh(store, "gb", lambda url, timeout=None: rdb(RECS), gate=boxart.Gate(),
                          clonelists=root / "clonelists", dumps_fetch=lists)
            marks = lambda: {r["qid"]: r["dumped"] for r in store.all("SELECT qid, dumped FROM catalog")}  # noqa: E731
            self.assertEqual(marks(), {"Q100": 0, "Q200": 0, "Q301": 1})
            self.assertFalse(names.due(store, "gb"))
            # Read again, the catalogue keeps its marks until they are joined again; Q301 is gone from it.
            history.refresh_catalog(store, FakeWiki(), "gb", since=time.time() + 1)
            self.assertEqual(marks(), {"Q100": 0, "Q200": 0})
            self.assertTrue(dumps.link_due(store, "gb") and names.due(store, "gb"))
            store.run("UPDATE catalog SET label = 'Lantern Moth' WHERE qid = 'Q200'")
            names.refresh(store, "gb", lambda url, timeout=None: rdb(RECS), gate=boxart.Gate(),
                          clonelists=root / "clonelists", dumps_fetch=lists)
            self.assertEqual(marks(), {"Q100": 0, "Q200": 1})
            self.assertEqual(lists.dat_reads(), 1)  # joined again, not read again


class SearchTest(unittest.TestCase):
    """Search's names, on a system whose dump lists are read, are its games' there (dumps.search_names)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root / "db.sqlite")
        self.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 0)", (time.time(),))
        self.store.run("INSERT INTO catalog(system, qid, label, links) VALUES('gb', 'Q301', 'Lantern Moth', 12)")
        self.lists = Lists()
        self.rdb_urls = []
        # A fan translation's name gives its game's name a fan language; a name only the rdb has
        # (a GoodTools bad dump of a game no verified list holds) is no game to find.
        self.recs = RECS + [{"name": "Hotaru Ga (Japan) [T+Eng]"}, {"name": "Moth Racer (USA) [b1]"},
                            {"name": "Hollow Family, The (Japan)", "sha1": bytes.fromhex(sha(7)), "enhancement_hw": "SA-1"}]

    def refresh(self):
        def rdb_fetch(url, timeout=None):
            self.rdb_urls.append(url)
            return rdb(self.recs)
        return names.refresh(self.store, "gb", rdb_fetch, gate=boxart.Gate(), clonelists=self.root / "clonelists",
                             dumps_fetch=self.lists)

    def rows(self) -> dict[str, dict]:
        return {r["title"]: r for r in self.store.all("SELECT * FROM known_names WHERE system = 'gb'")}

    def test_names_are_the_games_in_the_lists(self):
        self.assertEqual(self.refresh(), 5)
        rows = self.rows()
        # Not the utility, the demo, the prototype, nor the name only the rdb has.
        self.assertEqual(set(rows), {"Lantern Moth", "Hotaru Ga", "Glow Kit", "The Hollow Family",
                                     "Snow Ward & Star Courier"})
        moth, hotaru, hollow = rows["Lantern Moth"], rows["Hotaru Ga"], rows["The Hollow Family"]
        self.assertEqual((moth["qid"], hotaru["qid"], moth["title_id"]), ("Q301", "Q301", hotaru["title_id"]))
        self.assertEqual((moth["langs"], hotaru["langs"], hotaru["fan_langs"]), ("en", "ja", "en"))
        self.assertEqual((hotaru["year"], hotaru["developer"], hotaru["publisher"]), (1991, "Moth Works", "Glowsoft"))
        self.assertEqual((hollow["qid"], hollow["chip"], hollow["source"]), (None, "SA-1", "libretro"))
        self.assertIsNotNone(hollow["title_id"])
        # A game with two names shows once, by the name searched for; a game only the lists know is found.
        self.assertEqual([r["title"] for r in names.search(self.store, "moth")], ["Lantern Moth"])
        self.assertEqual([r["title"] for r in names.search(self.store, "hotaru ga")], ["Hotaru Ga"])
        self.assertEqual([(r["title"], r["qid"]) for r in names.search(self.store, "hollow")],
                         [("The Hollow Family", None)])
        self.assertEqual(names.search(self.store, "racer"), [])

    def test_made_again_when_the_games_are_joined_again(self):
        self.refresh()
        # The catalogue read again, with an item for The Hollow Family: its names follow the joining,
        # with no rdb read; what only the rdb said stays.
        self.store.run("INSERT INTO catalog(system, qid, label) VALUES('gb', 'Q302', 'The Hollow Family')")
        self.store.run("UPDATE catalog_state SET fetched_at = ?", (time.time(),))
        self.refresh()
        rows = self.rows()
        self.assertEqual(len(self.rdb_urls), 1)
        self.assertEqual((rows["The Hollow Family"]["qid"], rows["The Hollow Family"]["chip"]), ("Q302", "SA-1"))
        self.assertEqual(rows["Hotaru Ga"]["fan_langs"], "en")
        self.assertEqual(self.store.one("SELECT count FROM known_state WHERE system = 'gb'")["count"], 5)
        self.assertFalse(names.due(self.store, "gb"))
        self.assertEqual([r["qid"] for r in names.search(self.store, "hollow")], ["Q302"])

    def test_names_the_rdb_gave_are_made_from_the_lists_once_with_no_download(self):
        self.refresh()
        # As an install read them before: the rdb's names, joined by name.
        names._keep(self.store, "gb", names.collapse(list(names.records(rdb(self.recs)))), read=True)
        names.link(self.store, "gb")
        self.assertIn("Moth Racer", self.rows())
        self.store.set_setting("names_reading", names.READING)
        self.store.set_setting("dumps_linking", 1)
        names.settle(self.store)
        self.assertTrue(names.due(self.store, "gb"))
        self.refresh()
        rows = self.rows()
        self.assertEqual(len(self.rdb_urls), 1)
        self.assertNotIn("Moth Racer", rows)
        self.assertEqual((rows["Hotaru Ga"]["fan_langs"], rows["The Hollow Family"]["chip"]), ("en", "SA-1"))
        self.assertTrue(all(r["title_id"] for r in rows.values()))
        self.assertFalse(names.due(self.store, "gb"))

    def test_a_name_two_games_share_goes_to_the_one_it_names_whatever_was_read_first(self):
        # As on the Game Boy: Japan's dump of Wario Blast is named Bomberman GB, Japan's own game.
        for order in ((0, 1), (1, 0)):
            st = Store(":memory:")
            self.addCleanup(st._memory.close)
            for qid, label in (("Q1", "Wario Blast featuring Bomberman!"), ("Q2", "Bomberman GB")):
                st.run("INSERT INTO catalog(system, qid, label) VALUES('gb', ?, ?)", (qid, label))
            st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', 1, 2)")
            games = [("group:wario blast", "Wario Blast featuring Bomberman!", "Bomberman GB (Japan)", 1),
                     ("group:bomberman gb", "Bomberman GB", "Bomberman GB (Japan) (SGB Enhanced)", 2)]
            dumps._keep(st, "gb", [{"grp": g, "name": name, "sort_name": name.lower(), "year": None, "month": None,
                                    "developer": "", "publisher": "", "genre": "", "kind": "", "parts": [],
                                    "dumps": [{"sha1": sha(n), "name": d, "crc32": None, "size": None, "serial": "",
                                               "region": "Japan", "langs": "ja", "flags": "", "source": "no-intro"}]}
                                   for g, name, d, n in (games[i] for i in order)], {})
            dumps.link(st, "gb")
            got = {r["key"]: r["title_id"] for r in dumps.search_names(st, "gb")}
            own = st.one("SELECT id FROM titles WHERE grp = 'group:bomberman gb'")["id"]
            self.assertEqual(got["bombermangb"], own, order)

    def test_a_system_whose_lists_are_not_read_keeps_the_rdbs_names(self):
        self.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('c64', ?, 0)", (time.time(),))
        names.refresh(self.store, "c64", lambda url, timeout=None: rdb(self.recs), gate=boxart.Gate(),
                      clonelists=self.root / "clonelists", dumps_fetch=self.lists)
        got = {r["title"]: r["title_id"] for r in self.store.all("SELECT * FROM known_names WHERE system = 'c64'")}
        self.assertEqual(got, {"Lantern Moth": None, "Hotaru Ga": None, "The Hollow Family": None, "Moth Racer": None})


class IdentifyTest(unittest.TestCase):
    """A library cartridge whose hashes are a verified dump's is that dump's game (dumps.identify), and
    matched to Wikidata through it before its name is (history.match_system)."""

    game = LinkTest.game
    lists = LinkTest.lists

    def setUp(self):
        self.st = Store(":memory:")
        self.addCleanup(self.st._memory.close)
        self.n = 0

    def dump(self, name: str) -> dict:
        return dict(self.st.one("SELECT * FROM dumps WHERE name = ?", (name,)))

    def own(self, path: str, sha1: str | None, system: str = "nes", facts: dict | None = None, stale: bool = False):
        key = f"lib/{system}/{path}"
        name = names.parse_name(path.rsplit(".", 1)[0]) or path
        self.st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, size, mtime, added_at, "
                    "seen_at) VALUES(?, 'lib', ?, ?, ?, ?, ?, 1024, 5, 0, 0)",
                    (key, system, system, path, name, name.lower()))
        self.st.run("INSERT INTO cartridge(key, size, mtime, crc32, sha1, facts) VALUES(?, 1024, ?, ?, ?, ?)",
                    (key, 6 if stale else 5, (facts or {}).get("crc32", "00000000"), sha1,
                     json.dumps({"facts": [], **(facts or {})})))
        return key

    def matched(self, key: str) -> tuple:
        m = self.st.one("SELECT qid, method FROM matches WHERE key = ?", (key,))
        return (m["qid"], m["method"]) if m else None

    def test_a_file_is_found_by_sha1_or_by_crc32_and_size(self):
        self.game("Q1", "Lantern Moth")
        self.lists("nes", {"Lantern Moth": {"dumps": ["Lantern Moth (USA)", "Lantern Moth (Japan)"]}})
        self.st.run("UPDATE dumps SET crc32 = 'aabbccdd', size = 40960 WHERE name = 'Lantern Moth (Japan)'")
        dumps.link(self.st, "nes")
        usa, japan = self.dump("Lantern Moth (USA)"), self.dump("Lantern Moth (Japan)")
        self.assertEqual(dumps.find(self.st, "nes", {"crc32": "0", "sha1": usa["sha1"]})["name"], "Lantern Moth (USA)")
        # An iNES header the lists leave out: the body's crc32 and size name the dump.
        hit = dumps.find(self.st, "nes", {"crc32": "01020304", "sha1": sha(99), "size": 40976,
                                          "headerless_crc32": "aabbccdd", "headerless_size": 40960})
        self.assertEqual((hit["name"], hit["qid"], hit["how"]), ("Lantern Moth (Japan)", "Q1", "label"))
        self.assertIsNone(dumps.find(self.st, "nes", {"crc32": "aabbccdd", "sha1": sha(99), "size": 1}))
        self.assertIsNone(dumps.find(self.st, "snes", {"crc32": "0", "sha1": usa["sha1"]}))  # another system's
        self.assertEqual(japan["title"], usa["title"])

    def test_one_file_is_found_as_identify_finds_it(self):
        # dumps.of_key, for a pin: the one file's dump, by the same rule as the whole system's.
        self.game("Q1", "Lantern Moth")
        self.lists("nes", {"Lantern Moth": {"dumps": ["Lantern Moth (USA)", "Lantern Moth (Japan)"]}})
        self.st.run("UPDATE dumps SET crc32 = 'aabbccdd', size = 40960 WHERE name = 'Lantern Moth (Japan)'")
        dumps.link(self.st, "nes")
        usa = self.own("Lantern Moth (USA).nes", self.dump("Lantern Moth (USA)")["sha1"])
        body = self.own("Lantern Moth (Japan).nes", sha(99), facts={"crc32": "01020304", "size": 40976,
                                                                    "headerless_crc32": "aabbccdd",
                                                                    "headerless_size": 40960})
        stale = self.own("Lantern Moth (Europe).nes", self.dump("Lantern Moth (USA)")["sha1"], stale=True)
        none = self.own("Glow Kit (USA).nes", sha(98))
        found = dumps.identify(self.st, "nes")
        for key in (usa, body, stale, none):
            one = dumps.of_key(self.st, key)
            self.assertEqual(one, found.get(key))
        self.assertEqual((dumps.of_key(self.st, body)["name"], dumps.of_key(self.st, body)["qid"]),
                         ("Lantern Moth (Japan)", "Q1"))
        self.assertIsNone(dumps.of_key(self.st, "lib/nes/nothing.nes"))

    def test_a_cartridge_is_matched_by_its_dump_before_its_name(self):
        # Lantern Moth, filed under another game's name: the dump says what the cartridge is.
        self.game("Q1", "Lantern Moth", year=1994)
        self.game("Q2", "Glow Kit", year=1993)
        self.lists("nes", {"Lantern Moth": {"dumps": ["Lantern Moth (USA)"]},
                           "Glow Kit": {"dumps": ["Glow Kit (USA)"]}})
        dumps.link(self.st, "nes")
        moth = self.own("Glow Kit (USA).nes", self.dump("Lantern Moth (USA)")["sha1"])
        kit = self.own("Glow Kit (Europe).nes", sha(99))  # no dump: by its name
        stale = self.own("Lantern Moth (Europe).nes", self.dump("Glow Kit (USA)")["sha1"],
                         stale=True)  # the file changed since it was hashed: by its name
        res = history.match_system(self.st, "nes")
        self.assertEqual((self.matched(moth), self.matched(kit), self.matched(stale)),
                         (("Q1", "dump"), ("Q2", "title"), ("Q1", "title")))
        self.assertEqual(res, {"matched": 3, "unmatched": 0, "dumps": 1})

    def test_a_loose_join_leaves_a_file_to_a_name_that_finds_a_game(self):
        # The dumps' game joined Wikidata only by its main title: firm enough when the name finds
        # nothing, not to overrule a name that does.
        self.game("Q1", "Spider-Man: Return of the Sinister Six", system="mastersystem")
        self.game("Q2", "Spider-Man vs. The Kingpin", system="mastersystem")
        self.game("Q3", "Moth Patrol", system="mastersystem")
        self.lists("mastersystem", {"Spider-Man": {"dumps": ["Spider-Man (USA)"]},
                                    "Moth Patrol": {"dumps": ["Moth Patrol (Europe)"]}})
        self.st.run("UPDATE titles SET qid = 'Q1', how = 'main' WHERE name = 'Spider-Man'")
        self.st.run("UPDATE titles SET qid = 'Q3', how = 'other' WHERE name = 'Moth Patrol'")
        spidey = self.own("Spider-Man vs. The Kingpin (USA).sms", self.dump("Spider-Man (USA)")["sha1"], "mastersystem")
        moth = self.own("Kaiju Keibitai (Japan).sms", self.dump("Moth Patrol (Europe)")["sha1"], "mastersystem")
        history.match_system(self.st, "mastersystem")
        self.assertEqual((self.matched(spidey), self.matched(moth)), (("Q2", "title"), ("Q3", "dump")))

    def test_a_name_that_finds_the_broader_item_keeps_it(self):
        self.game("Q71910", "Tetris", year=1984, links=95)
        self.game("Q67387683", "Tetris", year=1989, links=7)
        self.lists("nes", {"Tetris": {"dumps": ["Tetris (USA)"], "year": 1989}})
        dumps.link(self.st, "nes")
        self.st.run("UPDATE catalog SET enwiki = 'Tetris' WHERE qid = 'Q71910'")  # the name finds the work
        key = self.own("Tetris (USA).nes", self.dump("Tetris (USA)")["sha1"])
        self.st.run("INSERT INTO matches(key, qid, method, matched_at) VALUES(?, 'Q71910', 'title', 0)", (key,))
        history.match_system(self.st, "nes", only_new=True)
        self.assertEqual(self.matched(key), ("Q71910", "dump"))  # the dump agrees: it says so, and keeps it

    def test_only_what_is_new_is_matched_again(self):
        self.game("Q1", "Lantern Moth")
        self.game("Q2", "Glow Kit")
        self.lists("nes", {"Lantern Moth": {"dumps": ["Lantern Moth (USA)"]}})
        dumps.link(self.st, "nes")
        key = self.own("Glow Kit (USA).nes", None)  # not hashed yet
        pinned = self.own("Glow Kit (Europe).nes", self.dump("Lantern Moth (USA)")["sha1"])
        history.pin(self.st, pinned, "Q2")
        history.match_system(self.st, "nes", only_new=True)
        self.assertEqual(self.matched(key), ("Q2", "title"))
        self.st.run("UPDATE cartridge SET sha1 = ? WHERE key = ?", (self.dump("Lantern Moth (USA)")["sha1"], key))
        self.assertEqual(history.match_system(self.st, "nes", only_new=True)["dumps"], 1)  # hashed since
        self.assertEqual((self.matched(key), self.matched(pinned)), (("Q1", "dump"), ("Q2", "pinned")))
        self.assertEqual(history.match_system(self.st, "nes", only_new=True), {"matched": 0, "unmatched": 0, "dumps": 0})
        # Its dump joined no game after all (the catalogue changed): its name decides again.
        self.st.run("UPDATE titles SET qid = NULL, how = ''")
        history.match_system(self.st, "nes", only_new=True)
        self.assertEqual(self.matched(key), ("Q2", "title"))


class ServiceTest(unittest.TestCase):
    def test_the_names_pass_reads_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "lib").mkdir()
            svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
            svc.store.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 0)", (time.time(),))
            svc.names_fetch = lambda url: rdb(RECS)
            svc.dumps_fetch = Lists()
            # Its names are its games' in the lists: Lantern Moth and Hotaru Ga, Glow Kit, The Hollow
            # Family, and the compilation; not the utility, the demo or the prototype.
            self.assertEqual(svc.refresh_names(["gb"]), {"gb": 5})
            self.assertEqual(svc.store.one("SELECT count FROM dump_state WHERE system = 'gb'")["count"], 9)
            self.assertTrue((root / "data" / "clonelists" / "Nintendo - Game Boy.json").is_file())


    def test_a_cartridge_read_in_the_background_is_matched_by_its_dump(self):
        # The PC Engine has no header to read: its cartridges are read for their hashes alone.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "lib" / "pcengine").mkdir(parents=True)
            rom = b"moth" * 2048
            (root / "lib" / "pcengine" / "Glow Kit (Japan).pce").write_bytes(rom)
            svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
            st = svc.store
            library.save(st, "lib", root / "lib")
            for qid, label in (("Q1", "Lantern Moth"), ("Q2", "Glow Kit")):
                st.run("INSERT INTO catalog(system, qid, label, aliases) VALUES('pcengine', ?, ?, ?)",
                       (qid, label, json.dumps([label])))
            st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('pcengine', ?, 2)", (time.time(),))
            history.match_system(st, "pcengine")
            key = "lib/pcengine/Glow Kit (Japan).pce"
            self.assertEqual(st.one("SELECT qid FROM matches WHERE key = ?", (key,))["qid"], "Q2")  # by its name
            d = {"sha1": hashlib.sha1(rom).hexdigest(), "name": "Lantern Moth (Japan)", "crc32": None, "size": None,
                 "serial": "", "region": "Japan", "langs": "ja", "flags": "", "source": "no-intro"}
            for sid in ("pcengine", "gb"):
                dumps._keep(st, sid, [{"grp": "lantern moth", "name": "Lantern Moth", "sort_name": "lantern moth",
                                       "year": None, "month": None, "developer": "", "publisher": "", "genre": "",
                                       "kind": "", "dumps": [d], "parts": []}], {})
            # A Game Boy cartridge hashed before its dumps were read is matched by them too.
            st.run("INSERT INTO catalog(system, qid, label, aliases) VALUES('gb', 'Q1', 'Lantern Moth', '[\"Lantern Moth\"]')")
            st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', ?, 1)", (time.time(),))
            st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, size, mtime, added_at, seen_at) "
                   "VALUES('lib/gb/x.gb', 'lib', 'gb', 'gb', 'x.gb', 'X', 'x', 1, 1, 0, 0)")
            st.run("INSERT INTO cartridge(key, size, mtime, crc32, sha1, facts) VALUES('lib/gb/x.gb', 1, 1, '0', ?, '{}')",
                   (d["sha1"],))
            dumps.link(st, "pcengine")
            dumps.link(st, "gb")
            job = svc.read_cartridges()
            for _ in range(250):
                if job.state not in ("queued", "running"):
                    break
                time.sleep(0.02)
            self.assertEqual(job.result, {"read": 1, "by_dump": 2})
            self.assertEqual(st.one("SELECT qid FROM matches WHERE key = 'lib/gb/x.gb'")["qid"], "Q1")
            self.assertEqual(dict(st.one("SELECT qid, method FROM matches WHERE key = ?", (key,))),
                             {"qid": "Q1", "method": "dump"})
            self.assertEqual(svc.cartridge(key)["dump"], {"name": "Lantern Moth (Japan)", "source": "no-intro"})


def hx(n: int) -> str:
    """A sha1 whose first 12 digits differ from the next one's, as real ones do."""
    return f"{n:04x}" + "ab" * 18


class PageTest(unittest.TestCase):
    """Dump facts on a game's page, and pages for the games only the dump lists know."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "lib").mkdir()
        self.svc = svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        self.st = st = svc.store

        def d(name, n, flags="", serial="", langs="ja"):
            return {"sha1": hx(n), "name": name, "crc32": f"{n:08x}", "size": n, "serial": serial,
                    "region": dumps.region(name), "langs": langs, "flags": flags, "source": "no-intro"}

        def t(name, ds, year=None, kind="", parts=(), developer=""):
            return {"grp": clones._group_key(name), "name": name, "sort_name": library.sort_key(name), "year": year,
                    "month": None, "developer": developer, "publisher": "", "genre": "Shooter", "kind": kind,
                    "dumps": ds, "parts": list(parts)}

        dumps._keep(st, "nes", [
            t("Ashura", [d("Ashura (Japan)", 1), d("Secret Command (Europe)", 2, langs="en"),
                         d("Ashura (Japan) (Proto)", 3, "proto")], year=1986),
            t("Moth Lantern", [d("Moth Lantern (Japan)", 0x20), d("Moth Lantern (Japan) (Rev 1)", 0x10)],
              year=1988, developer="Hudson Soft"),
            t("Two in One", [d("Two in One (USA, Europe)", 0x30, langs="en")], kind="compilation",
              parts=("Ashura", "Moth Lantern", "Kite Song")),
        ], {})
        st.run("UPDATE titles SET qid = 'Q1' WHERE name = 'Ashura'")
        st.run("UPDATE title_parts SET qid = 'Q1' WHERE name = 'Ashura'")
        st.run("INSERT INTO catalog(system, qid, label, year, dumped) VALUES('nes', 'Q1', 'Ashura', 1980, 1)")
        st.run("INSERT INTO catalog(system, qid, label, year, dumped) VALUES('nes', 'Q9', 'Other Game', 1990, 1)")
        self.moth = dumps.ref(hx(0x10))

    def test_a_wikidata_game_page_tells_what_its_dumps_say(self):
        got = self.svc.item("nes", "Q1")["dumps"]
        self.assertEqual(got["year"], 1986)  # on the NES; the catalogue's 1980 is its first anywhere
        self.assertEqual(got["regions"], ["Europe", "Japan"])
        self.assertEqual(got["releases"], [{"region": "Europe", "names": ["Secret Command"], "serials": []},
                                           {"region": "Japan", "names": [], "serials": []}])
        self.assertEqual((got["unsold"], got["count"], got["sources"]), ({"proto": 1}, 3, ["No-Intro"]))
        self.assertEqual(got["on"], [{"name": "Two in One", "qid": None, "ref": dumps.ref(hx(0x30))}])
        self.assertEqual(got["parts"], [])
        self.assertIsNone(self.svc.item("nes", "Q9")["dumps"])  # nothing the lists say
        two = self.svc.dump_item("nes", dumps.ref(hx(0x30)))
        self.assertEqual(two["dumps"]["parts"], [
            {"name": "Ashura", "qid": "Q1", "ref": None},
            {"name": "Kite Song", "qid": None, "ref": None},  # no dumps of its own here
            {"name": "Moth Lantern", "qid": None, "ref": self.moth}])
        self.assertEqual((two["kind"], two["dumps"]["regions"]), ("compilation", ["USA", "Europe"]))

    def test_any_dump_names_a_dump_only_game(self):
        svc = self.svc
        page = svc.dump_item("nes", self.moth)
        self.assertEqual((page["name"], page["year"], page["developer"], page["ref"]),
                         ("Moth Lantern", 1988, "Hudson Soft", self.moth))
        self.assertEqual((page["language"], page["dumps"]["count"], page["request"], page["not_interested"]),
                         ("Japanese only", 2, None, False))
        self.assertEqual(page["dumps"]["releases"], [{"region": "Japan", "names": [], "serials": []}])
        for key in (dumps.ref(hx(0x20)), "d-" + hx(0x20), self.moth.upper().replace("D-", "d-")):
            self.assertEqual(svc.dump_item("nes", key)["name"], "Moth Lantern")
        for key in ("d-" + hx(0x99), "d-0000", "Q1", ""):
            self.assertIsNone(svc.dump_item("nes", key))
        self.assertIsNone(svc.dump_item("snes", self.moth))
        self.assertEqual(svc.dump_item("nes", dumps.ref(hx(2))), {"item": "Q1"})  # joined: its Wikidata page
        self.assertEqual([g["ref"] for g in svc.dump_only("nes")["games"]], [self.moth])

    def test_passing_on_a_dump_only_game(self):
        svc, st = self.svc, self.st
        svc.not_interested("", True, "nes", dumps.ref(hx(0x20)))
        self.assertEqual(dict(st.one("SELECT qid, system, sha1 FROM not_interested")),
                         {"qid": f"nes:{hx(0x10)}", "system": "nes", "sha1": hx(0x10)})
        self.assertTrue(svc.dump_item("nes", self.moth)["not_interested"])
        self.assertEqual(svc.dump_only("nes")["total"], 0)
        # Wikidata's games are still offered: the key is never NULL, which `NOT IN` would choke on.
        self.assertEqual([r["qid"] for r in st.all("SELECT qid FROM catalog WHERE qid NOT IN "
                                                   "(SELECT qid FROM not_interested) ORDER BY qid")], ["Q1", "Q9"])
        svc.not_interested("", False, "nes", "d-" + hx(0x20))  # by another of its dumps
        self.assertFalse(svc.dump_item("nes", self.moth)["not_interested"])
        with self.assertRaises(ValueError):
            svc.not_interested("", True, "nes", "d-" + hx(0x99))

    def test_asking_for_a_dump_only_game(self):
        svc, st = self.svc, self.st
        r = svc.want({"system": "nes", "title": "Moth Lantern", "ref": self.moth})
        self.assertEqual(st.one("SELECT sha1 FROM requests WHERE id = ?", (r["id"],))["sha1"], hx(0x10))
        self.assertEqual(svc.dump_item("nes", self.moth)["request"]["state"], "wanted")
        self.assertEqual(svc.item_request("nes", "", "d-" + hx(0x20))["request"]["id"], r["id"])
        self.assertEqual(svc.dump_only("nes")["games"][0]["requested"], "wanted")
        self.assertTrue(svc.want({"system": "nes", "title": "Moth Lantern", "ref": self.moth})["already"])
        # A file that is one of its dumps arrives, under a name of its own: the request is done.
        st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, size, mtime, added_at, seen_at) "
               "VALUES('lib/nes/m.nes', 'lib', 'nes', 'nes', 'm.nes', 'Mosu Rantan', 'mosu rantan', 5, 5, 0, 0)")
        st.run("INSERT INTO cartridge(key, size, mtime, crc32, sha1, facts) VALUES('lib/nes/m.nes', 5, 5, '0', ?, '{}')",
               (hx(0x20),))
        self.assertEqual(svc.settle_wanted(), 1)
        self.assertEqual(svc.dump_item("nes", self.moth), {"owned": "lib/nes/m.nes"})
        self.assertEqual(svc.game("lib/nes/m.nes")["dumps"]["releases"],
                         [{"region": "Japan", "names": [], "serials": []}])

    def test_search_finds_a_dump_only_game_and_opens_its_page(self):
        svc, st = self.svc, self.st
        names._keep(st, "nes", dumps.search_names(st, "nes"))
        names.link(st, "nes")
        got = svc.known("moth lantern")
        self.assertEqual([(g["name"], g["qid"], g["ref"], g["sha1"]) for g in got["games"]],
                         [("Moth Lantern", None, self.moth, hx(0x10))])
        self.assertEqual([g["qid"] for g in svc.known("secret command")["games"]], ["Q1"])  # Ashura's European name
        dumps._keep(st, "gamecube", dumps.group([
            {"sha1": hx(0x40), "name": "Action Replay Ultimate Codes for Moth Lantern (USA)", "crc32": None,
             "size": None, "serial": "", "region": "USA", "langs": "en", "flags": "unl", "source": "redump"}],
            [("redump", clones.Groups())], []), {})
        self.assertEqual(dumps.search_names(st, "gamecube"), [])  # a cheat disc is no game
        st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, size, mtime, added_at, seen_at) "
               "VALUES('lib/nes/h.nes', 'lib', 'nes', 'nes', 'h.nes', 'H', 'h', 9, 9, 0, 0)")
        st.run("INSERT INTO cartridge(key, size, mtime, crc32, sha1, facts) VALUES('lib/nes/h.nes', 9, 9, '0', ?, '{}')",
               (hx(0x20),))
        self.assertEqual(svc.known("moth lantern")["total"], 0)  # a file of yours is one of its dumps

    def test_a_headered_file_is_its_dump_by_its_body(self):
        st = self.st
        st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, size, mtime, added_at, seen_at) "
               "VALUES('lib/nes/h.nes', 'lib', 'nes', 'nes', 'h.nes', 'H', 'h', 9, 9, 0, 0)")
        st.run("INSERT INTO cartridge(key, size, mtime, crc32, sha1, facts) VALUES('lib/nes/h.nes', 9, 9, 'ffff', ?, ?)",
               ("f" * 40, json.dumps({"crc32": "ffffffff", "size": 9, "headerless_crc32": f"{0x20:08x}",
                                      "headerless_size": 0x20})))
        self.assertEqual(self.svc.dump_item("nes", self.moth), {"owned": "lib/nes/h.nes"})

    def test_a_game_you_have_leaves_the_dump_only_list(self):
        svc, st = self.svc, self.st
        self.assertEqual(svc.dump_only("nes")["total"], 1)
        st.run("INSERT INTO games(key, library, folder, system, path, name, sort_name, size, mtime, added_at, seen_at) "
               "VALUES('lib/nes/h.nes', 'lib', 'nes', 'nes', 'h.nes', 'H', 'h', 9, 9, 0, 0)")
        hashed = "INSERT OR REPLACE INTO cartridge(key, size, mtime, crc32, sha1, facts) VALUES('lib/nes/h.nes', 9, ?, '0', ?, ?)"
        st.run(hashed, (8, hx(0x10), "{}"))  # hashed before the file changed: not had
        self.assertEqual(svc.dump_only("nes")["total"], 1)
        st.run(hashed, (9, hx(0x10), "{}"))  # by its sha1
        self.assertEqual(svc.dump_only("nes")["total"], 0)
        st.run(hashed, (9, "f" * 40, json.dumps({"crc32": "ffffffff", "size": 9, "headerless_crc32": f"{0x20:08x}",
                                                 "headerless_size": 0x20})))  # by its body, its header cut
        self.assertEqual(svc.dump_only("nes")["total"], 0)


if __name__ == "__main__":
    unittest.main()
