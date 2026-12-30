"""Sends, scans and removals against a folder that stands in for a handheld: its commands run in a
shell here, as sshd would run them there."""
import os
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import offline  # noqa: F401
from linernotes import devices, library
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.store import Store
from test_app import wait_for

LINK = 'if [ -e "$OFF" ]; then echo "No route to host" >&2; exit 255; fi; eval "$*"'


class HandheldTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.lib, self.roms, self.off = root / "lib", root / "dev" / "roms", root / "asleep"
        self.lib.mkdir()
        self.roms.mkdir(parents=True)
        for p in (mock.patch.object(devices, "MEDIA", str(root / "media")),
                  mock.patch.object(devices.Knulli, "ssh_args", lambda k, d: ["sh", "-c", self.link, "ssh"]),
                  mock.patch.object(devices.Knulli, "reload", lambda *a: None),
                  mock.patch.dict(os.environ, {"OFF": str(self.off)})):
            p.start()
            self.addCleanup(p.stop)
        self.link = LINK
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", self.lib)], port=0))
        self.dev = self.svc.save_device({"name": "Pocket", "host": "192.0.2.10", "roms_path": str(self.roms)})["id"]

    def tearDown(self):
        deadline = time.monotonic() + 5
        while any(j["state"] in ("queued", "running") for j in self.svc.jobs.list()) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.tmp.cleanup()

    def put(self, path, data=b"R" * 1000):
        p = self.lib / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def read(self):
        library.save(self.svc.store, "lib", self.lib)

    def there(self):
        """Every file on the device but its lists: {path: size}."""
        return {p.relative_to(self.roms).as_posix(): p.stat().st_size for p in self.roms.rglob("*")
                if p.is_file() and not p.name.startswith("gamelist")}

    def send(self, key):
        tid = self.svc.send(key, self.dev)["id"]
        wait_for(self.svc, f"transfer:{tid}")
        return self.svc.store.one("SELECT * FROM transfers WHERE id=?", (tid,))

    def scan(self):
        wait_for(self.svc, self.svc.scan_device(self.dev).name)

    def on(self, key):
        return [d["name"] for d in self.svc.game(key)["on_devices"]]

    def test_a_game_with_folders_arrives_whole(self):
        with zipfile.ZipFile(self.lib / "x.zip", "w") as z:
            z.writestr("CAVE 1.EXE", b"M" * 50)
            z.writestr("DATA/IT'S.DAT", b"L" * 300)
            z.writestr("SAVES/", "")
        self.put("dos/Cave Crawler (1991).zip", (self.lib / "x.zip").read_bytes())
        self.read()
        t = self.send("lib/dos/Cave Crawler (1991).zip")
        self.assertEqual((t["state"], t["detail"]), ("done", ""))
        self.assertEqual(self.there(), {"dos/Cave Crawler (1991)/CAVE 1.EXE": 50,
                                        "dos/Cave Crawler (1991)/DATA/IT'S.DAT": 300})
        self.assertTrue((self.roms / "dos/Cave Crawler (1991)/SAVES").is_dir())
        self.assertEqual([p.name for p in (self.roms / "dos").iterdir() if p.name.startswith(".")], [])
        # Played, and sent again: what the game saved into its own files stays.
        there = self.roms / "dos/Cave Crawler (1991)"
        (there / "DATA/IT'S.DAT").write_bytes(b"an evening of play")
        (there / "CAVE 1.EXE").unlink()
        self.assertEqual(self.send("lib/dos/Cave Crawler (1991).zip")["state"], "done")
        self.assertEqual((there / "DATA/IT'S.DAT").read_bytes(), b"an evening of play")
        self.assertEqual((there / "CAVE 1.EXE").stat().st_size, 50)

    def test_a_send_that_breaks_off_leaves_what_was_there(self):
        self.put("psx/Quest (USA).chd", b"1" * 3_000_000)
        self.read()
        key = "lib/psx/Quest (USA).chd"
        self.assertEqual(self.send(key)["state"], "done")
        self.put("psx/Quest (USA).chd", b"2" * 3_000_000)
        real = self.svc.knulli.send

        def cancelled(dev, g, root, progress=None, stop=None):
            return real(dev, g, root, stop=stop, progress=lambda a, b: a > 1_000_000 and stop.set())
        self.svc.knulli.send = cancelled
        self.assertEqual(self.send(key)["detail"], "Cancelled")
        self.svc.knulli.send = real
        # The link drops part way, and just between two files, which tar takes for the end.
        self.link = 'case "$*" in *-xf*) head -c 1000000 | eval "$*"; exit 255;; esac; eval "$*"'
        self.assertEqual(self.send(key)["state"], "waiting")
        self.assertEqual((self.roms / "psx/Quest (USA).chd").read_bytes(), b"1" * 3_000_000)
        self.put("psx/Two Discs/a.bin", b"a" * 512)
        self.put("psx/Two Discs/b.bin", b"b" * 512)
        self.read()
        self.link = 'case "$*" in *-xf*) head -c 1536 | eval "$*"; exit;; esac; eval "$*"'
        self.assertEqual(self.send("lib/psx/Two Discs")["state"], "failed")
        self.assertEqual(self.there(), {"psx/Quest (USA).chd": 3_000_000})

    def test_a_move_that_fails_is_not_done(self):
        self.put("gb/Moth (USA).gb")
        self.read()
        (self.roms / "gb" / "Moth (USA).gb" / "Moth (USA).gb").mkdir(parents=True)
        self.assertEqual(self.send("lib/gb/Moth (USA).gb")["state"], "failed")

        self.put("psx/Quest.m3u", b"Quest.chd\n")
        self.put("psx/Quest.chd")
        self.read()
        own = self.roms / "psx" / "Quest.m3u" / "Quest.m3u"
        own.parent.mkdir(parents=True)
        own.write_bytes(b"the handheld's own")
        self.assertEqual(self.send("lib/psx/Quest.m3u")["state"], "failed")
        self.assertEqual(own.read_bytes(), b"the handheld's own")

    def test_a_refusal_is_told_and_not_waited_out(self):
        self.put("gb/Moth (USA).gb")
        self.read()
        told = []
        self.svc.notify = told.append
        for said, why in (("root@192.0.2.10: Permission denied (publickey,password).", "refused the key"),
                          ("Host key verification failed.", "host key changed")):
            self.link = f'cat >/dev/null & echo "{said}" >&2; exit 255'
            t = self.send("lib/gb/Moth (USA).gb")
            self.assertEqual(t["state"], "failed", said)
            self.assertIn(why, t["detail"])
            self.assertIn(why, told.pop())

    def test_the_owners_file_of_the_same_name_is_not_the_librarys(self):
        self.put("mame/sf2.zip", b"m" * 300)
        self.read()
        own = self.roms / "fbneo" / "sf2.zip"
        own.parent.mkdir()
        own.write_bytes(b"mine")
        self.scan()
        key = "lib/mame/sf2.zip"
        self.assertEqual(self.on(key), [])
        self.assertEqual(self.send(key)["state"], "done")
        self.scan()
        self.svc.remove_from_device(key, self.dev)
        self.assertEqual(wait_for(self.svc, f"remove:{self.dev}:{key}")["state"], "done")
        self.assertEqual(self.there(), {"fbneo/sf2.zip": 4})
        self.assertEqual(self.on(key), [])

        self.put("c64/Archive/Yonder.d64", b"l" * 300)
        self.put("c64/gamelist.xml", b"<gameList><game><path>./Archive/Yonder.d64</path></game></gameList>")
        self.read()
        (self.roms / "c64").mkdir()
        (self.roms / "c64" / "Yonder.d64").write_bytes(b"m" * 300)  # beside where a send would put it, a disk's size
        self.scan()
        self.assertEqual(self.on("lib/c64/Archive/Yonder.d64"), [])

    def test_a_disc_shows_as_there_and_leaves_whole(self):
        self.put("psx/Quest.cue", b'FILE "Quest.bin" BINARY\n')
        self.put("psx/Quest.bin", b"b" * 900)
        self.put("psx/images/Quest-thumb.png", b"P")
        self.read()
        key = "lib/psx/Quest.cue"
        self.send(key)
        (self.roms / "psx").rename(self.roms / "ps1")  # as another image names the folder
        self.scan()
        self.assertEqual(self.on(key), ["Pocket"])
        self.lib.joinpath("psx").rename(self.lib / "away")
        self.lib.joinpath("psx").mkdir()  # the place its drive is mounted at
        self.svc.remove_from_device(key, self.dev)
        self.assertEqual(wait_for(self.svc, f"remove:{self.dev}:{key}")["state"], "failed")  # its tracks can't be told
        self.assertEqual(self.on(key), ["Pocket"])
        self.lib.joinpath("psx").rmdir()
        self.lib.joinpath("away").rename(self.lib / "psx")
        self.svc.remove_from_device(key, self.dev)
        self.assertEqual(wait_for(self.svc, f"remove:{self.dev}:{key}")["state"], "done")
        self.assertEqual(self.there(), {})

    def test_a_removal_during_a_read_forgets_the_file_it_removed(self):
        for n in ("Bat", "Cat"):
            self.put(f"gb/{n}.gb")
        self.read()
        for n in ("Bat", "Cat"):
            self.send(f"lib/gb/{n}.gb")
        self.scan()
        (self.roms / "gb" / "Ant.gb").write_bytes(b"x")  # moves the rows down
        went, real = threading.Event(), devices.Knulli.scan

        def scan(knulli, device):
            found = sorted(real(knulli, device), key=lambda f: f["path"])
            went.wait(5)
            return found
        with mock.patch.object(devices.Knulli, "scan", scan):
            job = self.svc.scan_device(self.dev).name
            self.svc.remove_from_device("lib/gb/Cat.gb", self.dev)
            went.set()
            wait_for(self.svc, job)
            wait_for(self.svc, f"remove:{self.dev}:lib/gb/Cat.gb")
        self.assertEqual({r["path"] for r in self.svc.store.all("SELECT path FROM device_files")}, {"Ant.gb", "Bat.gb"})

    def test_a_removal_leaves_the_picture_another_game_shows(self):
        self.put("naomi/moth.zip", b"z" * 300)
        self.put("naomi/moth/moth.chd", b"c" * 900)
        self.read()
        for key in ("lib/naomi/moth", "lib/naomi/moth.zip"):
            self.assertEqual(self.send(key)["state"], "done")
        picture = self.roms / "naomi" / "images" / "moth-thumb.png"
        picture.write_bytes(b"P")
        for key, left in (("lib/naomi/moth.zip", True), ("lib/naomi/moth", False)):
            self.svc.remove_from_device(key, self.dev)
            self.assertEqual(wait_for(self.svc, f"remove:{self.dev}:{key}")["state"], "done")
            self.assertEqual(picture.exists(), left, key)

    def test_a_send_asks_what_a_card_put_there(self):
        self.put("mame/crazy.zip", b"m" * 300)
        self.put("fba/crazy.zip", b"f" * 400)
        self.read()
        where = self.roms / "mame" / "crazy.zip"
        where.parent.mkdir()
        where.write_bytes(b"m" * 300)  # by a card filled here: no scan has seen it
        t = self.send("lib/fba/crazy.zip")
        self.assertEqual((t["state"], where.stat().st_size), ("failed", 300))
        self.assertEqual(self.on("lib/mame/crazy.zip"), ["Pocket"])  # and so it can be removed
        where.unlink()
        self.svc.store.run("DELETE FROM device_files")
        self.assertEqual(self.send("lib/fba/crazy.zip")["state"], "done")

        self.put("mame/kinst/k.chd", b"m" * 300)
        self.put("fba/kinst/k.chd", b"f" * 400)
        self.read()
        disk = self.roms / "mame" / "kinst" / "k.chd"
        disk.parent.mkdir()
        disk.write_bytes(b"m" * 300)
        self.assertEqual((self.send("lib/fba/kinst")["state"], disk.stat().st_size), ("failed", 300))
        self.scan()  # which finds a folder there, and must say whose
        self.assertEqual((self.on("lib/mame/kinst"), self.on("lib/fba/kinst")), (["Pocket"], []))
        self.assertEqual((self.send("lib/fba/kinst")["state"], disk.stat().st_size), ("failed", 300))

    def test_a_folder_of_any_size_is_read(self):
        names = [f"{i:05d} {'x' * 200}.gb" for i in range(12000)]  # past what one command line holds
        (self.roms / "gb").mkdir()
        for n in names:
            (self.roms / "gb" / n).touch()
        (self.roms / "gb" / ".hidden.gb").touch()
        got = self.svc.knulli.scan(self.svc._device(self.dev))
        self.assertEqual(sorted(f["path"] for f in got), names)

    def test_a_removal_the_device_refused_is_not_done(self):
        self.put("gb/Moth (USA).gb")
        self.read()
        key = "lib/gb/Moth (USA).gb"
        self.send(key)
        self.link = LINK.replace('eval "$*"', 'rm() { echo "Read-only file system" >&2; return 1; }; '
                                              'shift 2; eval "eval $*"')
        self.svc.remove_from_device(key, self.dev)
        self.assertEqual(wait_for(self.svc, f"remove:{self.dev}:{key}")["state"], "failed")
        self.assertEqual(self.on(key), ["Pocket"])

    def test_a_folder_game_takes_its_own_pictures_with_it(self):
        self.put("psx/Dr. Quest/a.bin")
        self.read()
        self.send("lib/psx/Dr. Quest")
        images = self.roms / "psx" / "images"
        for n in ("Dr. Quest-thumb.png", "Dr-thumb.png", "Dr-image.png"):
            (images / n).write_bytes(b"P")
        self.svc.remove_from_device("lib/psx/Dr. Quest", self.dev)
        wait_for(self.svc, f"remove:{self.dev}:lib/psx/Dr. Quest")
        self.assertEqual(sorted(p.name for p in images.iterdir()), ["Dr-image.png", "Dr-thumb.png"])

    def test_a_folder_in_a_folder_of_its_name_leaves_at_once(self):
        for n in ("Freddy", "Epic"):
            self.put(f"amiga/{n}/{n}/disk.adf")
        self.put("amiga/gamelist.xml", b"<gameList>" + b"".join(
            b"<game><path>./%s/%s</path></game>" % (n, n) for n in (b"Freddy", b"Epic")) + b"</gameList>")
        self.read()
        for n in ("Freddy", "Epic"):
            self.assertEqual(self.send(f"lib/amiga/{n}/{n}")["state"], "done")
        there = next(self.roms.rglob("Freddy/Freddy")).parents[1]
        (there / "Epic" / "notes.txt").write_bytes(b"mine")
        for n in ("Freddy", "Epic"):
            (there / "images").mkdir(exist_ok=True)
            (there / "images" / f"{n}-thumb.png").write_bytes(b"P")
        self.scan()
        for n in ("Freddy", "Epic"):
            key = f"lib/amiga/{n}/{n}"
            self.svc.remove_from_device(key, self.dev)
            self.assertEqual(wait_for(self.svc, f"remove:{self.dev}:{key}")["state"], "done")
            self.assertEqual(self.on(key), [])
        self.assertEqual([p.name for p in there.iterdir() if p.is_dir() and p.name != "images"], ["Epic"])
        self.assertEqual((there / "Epic" / "notes.txt").read_bytes(), b"mine")
        self.assertEqual(list((there / "images").iterdir()), [])

    def test_a_removal_leaves_a_track_another_game_plays(self):
        for name in ("Quest (USA)", "Quest (Hack)"):
            self.put(f"psx/{name}.cue", f'FILE "{name} 1.bin" BINARY\nFILE "Music.bin" BINARY\n'.encode())
            self.put(f"psx/{name} 1.bin")
        self.put("psx/Music.bin")
        self.read()
        self.send("lib/psx/Quest (USA).cue")
        self.send("lib/psx/Quest (Hack).cue")
        key = "lib/psx/Quest (Hack).cue"
        self.svc.remove_from_device(key, self.dev)
        wait_for(self.svc, f"remove:{self.dev}:{key}")
        self.assertEqual(sorted(self.there()), ["psx/Music.bin", "psx/Quest (USA) 1.bin", "psx/Quest (USA).cue"])

    def test_a_scan_knows_which_game_a_file_is(self):
        self.put("c64/Archive/Crossbow.d64", b"a" * 100)
        self.put("c64/Crossbow.d64", b"b" * 200)
        self.put("c64/Archive/Yonder.d64")
        self.put("c64/gamelist.xml", b"<gameList>" + b"".join(
            b"<game><path>./Archive/%s.d64</path></game>" % n for n in (b"Crossbow", b"Yonder")) + b"</gameList>")
        self.put("mame-libretro/crazy.zip", b"m" * 300)
        self.put("fba/crazy.zip", b"f" * 400)
        self.put("naomi/crazy.zip", b"n" * 500)
        self.read()
        self.assertEqual(self.send("lib/c64/Archive/Yonder.d64")["state"], "done")
        for key in ("lib/c64/Crossbow.d64", "lib/fba/crazy.zip", "lib/naomi/crazy.zip"):
            self.assertEqual(self.send(key)["state"], "done")
        self.scan()
        on = {k: bool(self.on(k)) for k in ("lib/c64/Archive/Crossbow.d64", "lib/c64/Crossbow.d64",
                                            "lib/c64/Archive/Yonder.d64", "lib/fba/crazy.zip",
                                            "lib/mame-libretro/crazy.zip", "lib/naomi/crazy.zip")}
        self.assertEqual([k for k, v in on.items() if not v],
                         ["lib/c64/Archive/Crossbow.d64", "lib/mame-libretro/crazy.zip"])
        # Another set's file is there under that name: it is not written over.
        t = self.send("lib/mame-libretro/crazy.zip")
        self.assertEqual(t["state"], "failed")
        self.assertIn("fba", t["detail"])
        self.assertEqual(self.there()["mame/crazy.zip"], 400)

    def test_a_sleeping_device_is_tried_once_a_round(self):
        for i in range(4):
            self.put(f"gb/Game {i}.gb")
        self.read()
        self.off.touch()
        tries = []
        real = self.svc.knulli.send
        hold = threading.Event()

        def send(*a, **kw):
            hold.wait(5)
            tries.append(1)
            return real(*a, **kw)
        self.svc.knulli.send = send
        ids = [self.svc.send(f"lib/gb/Game {i}.gb", self.dev)["id"] for i in range(4)]
        hold.set()
        for i in ids:
            wait_for(self.svc, f"transfer:{i}")
        self.assertEqual(len(tries), 1)
        self.assertEqual({t["state"] for t in self.svc.transfers()}, {"waiting"})
        self.off.unlink()
        self.svc.retry_waiting()
        for i in ids:
            wait_for(self.svc, f"transfer:{i}")
        self.assertEqual(len(self.there()), 4)

    def test_a_cancelled_send_stays_cancelled(self):
        self.put("gb/Moth (USA).gb")
        self.read()
        trying, go = threading.Event(), threading.Event()

        def send(*a, **kw):
            trying.set()
            go.wait(5)
            raise devices.Offline("no route")
        self.svc.knulli.send = send
        tid = self.svc.send("lib/gb/Moth (USA).gb", self.dev)["id"]
        trying.wait(5)
        self.svc.cancel_transfer(tid)
        go.set()
        wait_for(self.svc, f"transfer:{tid}")
        self.assertEqual(self.svc.transfers()[0]["state"], "failed")

    def test_a_send_cut_off_by_a_restart_is_sent_after_it(self):
        self.put("psx/Quest (USA).chd", b"1" * 3_000_000)
        self.read()
        self.link = 'case "$*" in *-xf*) head -c 500000 >/dev/null; exec sleep 5;; esac; eval "$*"'
        tid = self.svc.send("lib/psx/Quest (USA).chd", self.dev)["id"]
        row = lambda: self.svc.store.one("SELECT state FROM transfers WHERE id=?", (tid,))["state"]
        deadline = time.monotonic() + 5
        while row() != "sending" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.svc.close(5))
        self.assertEqual(row(), "sending")  # which the next start takes up (__main__._recover)

    def test_a_forgotten_device_gets_nothing_more(self):
        for i in range(3):
            self.put(f"gb/Game {i}.gb")
        self.read()
        hold = threading.Event()
        self.svc.jobs.submit("device", "hold", "Holding the lane", lambda job: hold.wait(5))
        ids = [self.svc.send(f"lib/gb/Game {i}.gb", self.dev)["id"] for i in range(3)]
        self.svc.delete_device(self.dev)
        hold.set()
        for i in ids:
            wait_for(self.svc, f"transfer:{i}")
        self.assertEqual(self.there(), {})
        self.assertEqual(self.svc.store.all("SELECT * FROM device_files"), [])

    def test_a_device_forgotten_while_it_is_read_leaves_nothing(self):
        self.put("gb/Moth (USA).gb")
        self.read()
        self.send("lib/gb/Moth (USA).gb")
        go, at, real = threading.Event(), threading.Event(), self.svc.knulli.scan

        def scan(d):
            out = real(d)
            at.set()
            go.wait(5)
            return out
        self.svc.knulli.scan = scan
        job = self.svc.scan_device(self.dev)
        self.assertTrue(at.wait(5))
        self.svc.delete_device(self.dev)
        go.set()
        wait_for(self.svc, job.name)
        self.assertEqual(self.svc.store.all("SELECT * FROM device_files"), [])

    def test_a_card_gets_one_game_a_place_and_the_folder_a_send_uses(self):
        self.put("mame/crazy.zip", b"m" * 300)
        self.put("fba/crazy.zip", b"f" * 400)
        self.put("fba/alone.zip", b"f" * 40)
        self.put("naomi/disc.zip", b"n" * 500)
        self.put("dos/Broken.zip", b"not a zip")
        self.read()
        m = self.svc.manifests.get(self.dev)
        self.assertEqual({p: e.size for p, e in m.files.items() if e.kind == "game"},
                         {"roms/mame/crazy.zip": 300, "roms/mame/alone.zip": 40, "roms/naomi/disc.zip": 500})
        self.assertEqual(m.failed, ["lib/dos/Broken.zip"])
        self.assertEqual({s["id"]: s["doubles"] for s in m.plan["systems"]}["arcade"], 1)

    def test_old_records_of_a_device_are_kept(self):
        path = Path(self.tmp.name) / "old.sqlite"
        st = Store(path)
        st.run("DROP TABLE device_files")
        st.run("CREATE TABLE device_files (device_id INTEGER NOT NULL, system TEXT NOT NULL, path TEXT NOT NULL, "
               "size INTEGER, folder TEXT, game_key TEXT, root TEXT DEFAULT '', PRIMARY KEY (device_id, system, path))")
        st.run("INSERT INTO device_files VALUES(1, 'gb', 'a.gb', 5, NULL, 'k', '/media/X/roms')")
        st.close()
        for _ in range(2):
            st = Store(path)
            self.assertEqual(st.all("SELECT * FROM device_files"),
                             [{"device_id": 1, "system": "gb", "path": "a.gb", "size": 5, "folder": "",
                               "game_key": "k", "root": "/media/X/roms"}])
            st.run("INSERT OR IGNORE INTO device_files(device_id, system, path, folder) VALUES(1, 'gb', 'a.gb', 'gb2')")
            self.assertEqual(st.one("SELECT COUNT(*) AS n FROM device_files")["n"], 2)
            st.run("DELETE FROM device_files WHERE folder='gb2'")
            st.close()


if __name__ == "__main__":
    unittest.main()
