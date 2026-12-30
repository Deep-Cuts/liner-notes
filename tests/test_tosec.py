"""Naming a computer's files by TOSEC's lists (linernotes/tosec.py)."""

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import __main__ as cli
from linernotes import app, frames, history, library, match, pressing, tosec
from linernotes.config import Config, Library
from linernotes.store import Store

LIST = "TOSEC/Commodore C64 - {} (TOSEC-v2025-01-15_CM).dat"


def dat(*roms):
    """A Logiqx list of (name, data)."""
    return "<?xml version=\"1.0\"?>\n<datafile>" + "".join(
        f'<game name="x"><rom name="{n}" size="{len(d)}" crc="0" md5="0" sha1="{hashlib.sha1(d).hexdigest()}"/></game>'
        for n, d in roms) + "</datafile>"


class ParseTest(unittest.TestCase):
    def test_names(self):
        for listed, name, part, year in (
                ("Silent Fox Remix, The (1990)(Acme 3)(Side A)[cr Band][t +2 Band][a3].d64", "The Silent Fox Remix", "", 1990),
                ("Silent Fox Remix, The (1990)(Acme 3)(Side B)[cr Band].d64", "The Silent Fox Remix (Side B)", "Side B", 1990),
                ("Tin Crown (1989)(Acme)(Disk 2 of 4 Side A)(Master A).d64", "Tin Crown (Disk 2, Side A)", "Disk 2, Side A", 1989),
                ("Tin Crown (1989)(Acme)(Disk 1 of 4 Side A).d64", "Tin Crown", "", 1989),
                ("Voice (demo) (199x)(-).t64", "Voice", "", None),
                ("Harbour v1.2 (19xx)(-).prg", "Harbour", "", None)):
            with self.subTest(listed):
                p = tosec.parse(listed, "games")
                self.assertEqual((tosec.shown(p), p["part"], p["year"]), (name, part, year))

    def test_kind(self):
        self.assertEqual(tosec.parse("A (1987)(B).d64", "educational")["kind"], "")
        self.assertEqual(tosec.parse("Pile Disk 7 (1996)(B).d64", "collections")["kind"], "collections")


class LibraryTest(unittest.TestCase):
    FILES = {"0000006a.d64": b"side a", "0000006b.d64": b"side b", "01.p00": b"a level",
             "One, Two, Three.d64": b"pile", "Marble Run.d64": b"pile two", "Targ.t64": b"targ",
             "Cyber-1.t64": b"cyborg", "My Pick.d64": b"pick"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.dats, self.c64 = root / "dats", root / "lib" / "c64"
        self.dats.mkdir()
        self.c64.mkdir(parents=True)
        for n, d in self.FILES.items():
            (self.c64 / n).write_bytes(d)
        (self.c64 / "gamelist.xml").write_text("<gameList><game><path>./My Pick.d64</path><name>The One I Named</name>"
                                               "</game></gameList>")
        self.pack = self.dats / "TOSEC - DAT Pack.zip"
        self.write({"Games - Adventure - [D64]": dat(
            ("Silent Fox, The (1990)(Acme)(Side A)[cr Band].d64", b"side a"),
            ("Silent Fox, The (1990)(Acme)(Side B)[cr Band].d64", b"side b"),
            ("Targ &amp; Co - Escape (1985)(N).t64", b"targ"), ("Cyborg (1986)(E).t64", b"cyborg"),
            ("Picked (1986)(E).d64", b"pick"), ("Not Here (1986)(E).d64", b"elsewhere")),
            "Collections - Pile": dat(("Pile Disk 1 (1996)(W).d64", b"pile"), ("Pile Disk 2 (1996)(W).d64", b"pile two"))})
        cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], dats=self.dats)
        self.svc = app.Service(cfg, Store(root / "data" / "db.sqlite"))
        self.st = self.svc.store
        library.save(self.st, "lib", root / "lib")
        for g in self.st.all("SELECT * FROM games"):
            self.svc._cartridge_facts(g)
        self.st.many("INSERT INTO catalog(system, qid, label, aliases, year) VALUES('c64', ?, ?, ?, ?)",
                     [(q, n, json.dumps([n]), y) for q, n, y in (
                         ("Q1", "The Silent Fox", 1990), ("Q2", "Marble Run", 1986), ("Q3", "Targ", 1984),
                         ("Q4", "Cyber 1", 1986), ("Q5", "One", 1986))])

    def write(self, lists):
        with zipfile.ZipFile(self.pack, "w") as z:
            for k, v in lists.items():
                z.writestr(LIST.format(k), v)

    def names(self):
        return {r["path"]: r["name"] for r in self.st.all("SELECT path, name FROM games")}

    def qid(self, path):
        return self.st.one("SELECT qid FROM matches WHERE key = ?", (f"lib/c64/{path}",))["qid"]

    def test_named_matched_and_kept(self):
        self.assertEqual(self.svc.name_files(), ["c64"])
        want = {"0000006a.d64": "The Silent Fox", "0000006b.d64": "The Silent Fox (Side B)", "01.p00": "01",
                "One, Two, Three.d64": "Pile Disk 1", "Marble Run.d64": "Marble Run", "Targ.t64": "Targ & Co - Escape",
                "Cyber-1.t64": "Cyborg", "My Pick.d64": "The One I Named"}
        self.assertEqual(self.names(), want)
        self.assertEqual(self.qid("0000006a.d64"), "Q1")
        self.assertEqual(self.qid("0000006b.d64"), "Q1")
        self.assertIsNone(self.qid("One, Two, Three.d64"))  # several programs: no one game
        self.assertEqual(self.qid("Marble Run.d64"), "Q2")  # a collection's disk filed as just one
        self.assertEqual(self.qid("Targ.t64"), "Q3")  # its file's name, inside the list's title
        self.assertIsNone(self.qid("Cyber-1.t64"))  # the list says another game than the file's name
        self.assertEqual(self.st.one("SELECT year FROM games WHERE path = '0000006a.d64'")["year"], 1990)
        self.assertIsNone(self.st.one("SELECT 1 AS x FROM file_names WHERE name = 'Not Here'"))
        # Nothing changed: nothing is read again, and a rescan, which names by file, names them again.
        self.assertEqual(self.svc.name_files(), [])
        library.save(self.st, "lib", self.c64.parent)
        self.assertEqual(self.names(), want)

    def test_lists_gone_keep_the_names(self):
        self.svc.name_files()
        self.pack.unlink()
        self.assertEqual(self.svc.name_files(), [])
        library.save(self.st, "lib", self.c64.parent)
        self.assertEqual(self.names()["0000006a.d64"], "The Silent Fox")

    def test_changed_list_and_a_broken_pack(self):
        self.svc.name_files()
        self.pack.write_bytes(b"not a zip")
        (self.dats / "Commodore C64 - Games - [D64] (TOSEC-v2026-01-01_CM).dat").write_text(
            dat(("Silent Wolf, The (1990)(Acme).d64", b"side a")))
        self.assertEqual(self.svc.name_files(), ["c64"])
        self.assertEqual(self.st.one("SELECT name FROM file_names WHERE kind = '' ORDER BY name")["name"], "The Silent Wolf")

    def test_a_near_title_of_another_year_is_another_game(self):
        self.st.run("UPDATE catalog SET label = 'Silent Fox Hunting', aliases = ?, year = 1999 WHERE qid = 'Q1'",
                    ('["Silent Fox Hunting"]',))
        self.svc.name_files()
        self.assertIsNone(self.qid("0000006a.d64"))

    def test_a_later_side_shows_the_first_sides_pictures(self):
        self.svc.name_files()
        a, b = (hashlib.sha1(self.FILES[n]).hexdigest() for n in ("0000006a.d64", "0000006b.d64"))
        self.assertEqual(frames.sha1_of(self.st, "lib/c64/0000006b.d64"), a)
        folder = self.svc.config.data / "frames"
        lines = []
        for sha1, kind, take in ((a, "title", "a" * 16), (a, "snap", "b" * 16), (b, "title", "c" * 16)):
            lines.append("\t".join(["c64", sha1, "unlisted", kind, "1", take, "384", "272", "9", "1", "r", "owner", "2026-12-17"]))
            p = folder / "c64" / sha1 / f"{take}.png"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"\x89PNG")
        (folder / "index.tsv").write_text("\n".join(lines) + "\n")
        cards = {c["key"]: c for c in self.svc.games(system="c64")["games"]}
        for n in ("0000006a.d64", "0000006b.d64"):
            c = cards[f"lib/c64/{n}"]
            self.assertEqual(c["frame"], "a" * 16)  # the title screen first, and sent though a box may be fetched
            self.assertTrue(self.svc.media(c["key"], "pd-" + c["frame"]))

    def test_a_collection_disk_is_found_by_what_is_on_it(self):
        self.svc.name_files()
        self.assertEqual([g["name"] for g in self.svc.games(q="three")["games"]], ["Pile Disk 1"])
        self.assertEqual(self.svc.games(q="0000006a")["total"], 0)  # a game goes by its name

    def test_the_lists_system_is_hashed_and_its_page_says_the_list(self):
        self.assertIn("c64", app._hashed_systems(None, self.dats))
        self.svc.name_files()
        self.assertEqual(self.svc.cartridge("lib/c64/0000006b.d64")["dump"],
                         {"name": "Silent Fox, The (1990)(Acme)(Side B)[cr Band].d64", "source": "tosec"})


class PressedTest(LibraryTest):
    """The same library on an install with no DAT folder: the lists come in the pressing, through
    masters (press tosec, press pack) and pressing.merge_tosec."""

    def setUp(self):
        super().setUp()
        root = Path(self.tmp.name)
        self.pack.unlink()  # LibraryTest's pack: this install has only what masters gives below
        masters, out = root / "masters", root / "pressing"
        (masters / pressing.TEXT).mkdir(parents=True)
        (masters / "withdrawn.tsv").write_text("# Liner Notes withdrawn, format 1: kind, system, key, day, ref, why\n")
        self.pack = self.dats / "TOSEC - DAT Pack - Complete (TOSEC-v2025-03-13).zip"
        lists = {"Games - Adventure - [D64]": dat(("Silent Fox, The (1990)(Acme)(Side A)[cr Band].d64", b"side a"),
                                                   ("Silent Fox, The (1990)(Acme)(Side B)[cr Band].d64", b"side b")),
                 "Demos - [D64]": dat(("Voice (demo) (199x)(-).d64", b"pick"))}
        self.write(lists)
        args = type("A", (), {"lists": str(self.pack), "folder": str(masters)})
        self.assertEqual(cli._press_tosec(pressing, args), 0)
        self.assertEqual(sorted(p.name for p in (masters / pressing.TEXT).iterdir()), ["c64.tosec.jsonl", "state.json"])
        index = pressing.pack(masters, out, "2027-01")
        self.assertEqual([(f["name"], f["rows"]) for f in index["files"]], [("c64.tosec.jsonl.gz", {"tosec": 2})])
        self.assertEqual(index["sources"]["tosec"]["release"], "2025-03-13")
        self.assertIn("## TOSEC", (out / "CREDITS.md").read_text())
        self.pack.unlink()  # this install has no DAT folder of its own
        self.svc.config.dats = None
        self.assertNotIn("c64", app._hashed_systems(self.svc.config.data, None))
        rep = pressing.merge(self.st, out, ["c64"], frames_dir=self.svc.config.data / "frames")
        self.assertEqual(rep["files"][0]["files"], 2)
        self.assertTrue((self.svc.config.data / "tosec" / "c64.tosec.jsonl.gz").is_file())
        self.assertIn("c64", app._hashed_systems(self.svc.config.data, None))

    def test_named_matched_and_kept(self):
        self.assertEqual(self.svc.name_files(), ["c64"])
        names = self.names()
        self.assertEqual((names["0000006a.d64"], names["0000006b.d64"]), ("The Silent Fox", "The Silent Fox (Side B)"))
        self.assertEqual(names["My Pick.d64"], "The One I Named")  # a demo list isn't pressed, and the owner's name stays
        self.assertEqual(self.qid("0000006a.d64"), "Q1")
        self.assertEqual(self.svc.name_files(), [])

    def test_a_dat_folder_comes_first(self):
        self.svc.config.dats = self.dats
        (self.dats / "Commodore C64 - Games - [D64] (TOSEC-v2026-01-01_CM).dat").write_text(
            dat(("Silent Wolf, The (1990)(Acme).d64", b"side a")))
        self.svc.name_files()
        self.assertEqual(self.names()["0000006a.d64"], "The Silent Wolf")
        self.assertEqual(self.names()["0000006b.d64"], "0000006b")  # the full lists here don't name it

    def test_press_lists_leaves_out_a_shared_prefix(self):
        a = b"x" * 10
        found = tosec.press_lists(self.dats)  # no lists left here
        self.assertEqual(found, {})
        (self.dats / "Commodore C64 - Games - [D64] (TOSEC-v2026-01-01_CM).dat").write_text(dat(("A (1990)(B).d64", a)))
        self.assertEqual(tosec.press_lists(self.dats), {"c64": [(hashlib.sha1(a).hexdigest()[:16], "A (1990)(B).d64", "games")]})
        self.assertEqual(tosec.version(self.dats), "2026-01-01")

    test_lists_gone_keep_the_names = test_changed_list_and_a_broken_pack = None
    test_a_later_side_shows_the_first_sides_pictures = test_a_collection_disk_is_found_by_what_is_on_it = None
    test_the_lists_system_is_hashed_and_its_page_says_the_list = None


if __name__ == "__main__":
    unittest.main()
