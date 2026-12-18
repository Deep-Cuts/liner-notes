"""A computer's game that is a folder of files, known by what they hold (app._folder_facts, tosec.py)."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import library, tosec
from linernotes.app import Service
from linernotes.config import Config, Library


class FolderTest(unittest.TestCase):
    """A computer's game that is a folder of files is known by the files in it."""

    FILES = {"rroll/Disk 2.adf": b"two", "rroll/Disk 1.adf": b"one", "rroll/read me.txt": b"words",
             "IK/a karate.tap": b"first game", "IK/ik plus.tap": b"second game"}

    def test_hashed_named_and_its_own_game_chosen(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "dats").mkdir()
            for n, d in self.FILES.items():
                p = root / "lib" / "amiga" / n
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(d)
            (root / "lib" / "amiga" / "gamelist.xml").write_text("<gameList><game><path>./IK</path><name>Karate Plus</name></game></gameList>")
            rom = '<rom name="{}" size="1" crc="0" md5="0" sha1="{}"/>'
            names = (("Rock Roll v1.02 (1989)(Acme)(Disk 1 of 2).adf", b"one"), ("Rock Roll v1.02 (1989)(Acme)(Disk 2 of 2).adf", b"two"),
                     ("Karate (1985)(Acme).tap", b"first game"), ("Karate Plus (1987)(Acme).tap", b"second game"))
            (root / "dats" / "Commodore Amiga - Games - [ADF] (TOSEC-v2025-01-01_CM).dat").write_text(
                "<datafile>" + "".join(rom.format(n, hashlib.sha1(d).hexdigest()) for n, d in names) + "</datafile>")
            svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], dats=root / "dats", port=0))
            try:
                library.save(svc.store, "lib", root / "lib")
                for g in svc.store.all("SELECT * FROM games"):
                    svc._cartridge_facts(g)
                self.assertEqual([r["path"] for r in svc.store.all("SELECT path FROM folder_files WHERE key LIKE '%rroll' ORDER BY place")],
                                 ["Disk 1.adf", "Disk 2.adf"])
                self.assertEqual(svc.name_files(), ["amiga"])
                self.assertEqual({r["path"]: r["name"] for r in svc.store.all("SELECT path, name FROM games")},
                                 {"rroll": "Rock Roll", "IK": "Karate Plus"})
                self.assertEqual(tosec.of_system(svc.store, "amiga")["lib/amiga/IK"]["name"], "Karate Plus")
                self.assertEqual(json.loads(svc.store.one("SELECT facts FROM cartridge WHERE key LIKE '%IK'")["facts"]).get("folder"), True)
                # Games passed over as folders before they were hashed are read by the next start.
                svc.store.run("UPDATE cartridge SET size = NULL, mtime = NULL, sha1 = NULL, facts = '{}'")
                svc.store.set_setting("cartridge_reading", 2)
            finally:
                svc.close()
            svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], dats=root / "dats", port=0))
            try:
                self.assertEqual(svc.store.all("SELECT key FROM cartridge"), [])
            finally:
                svc.close()


if __name__ == "__main__":
    unittest.main()
