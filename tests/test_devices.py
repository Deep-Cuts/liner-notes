import base64
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path

from linernotes import devices


class FakeKeys(devices.Keys):
    def public(self):
        return "ssh-ed25519 AAAA test"


class Result:
    def __init__(self, rc=0, out=b"", err=b""):
        self.returncode, self.stdout, self.stderr = rc, out, err


class FakeProc:
    def __init__(self, args, **kw):
        self.args = args
        self.stdin = io.BytesIO()
        self.stdin.close = lambda: None
        self.stderr = io.BytesIO(b"")

    def wait(self):
        return 0

    def kill(self):
        pass


class FakeSP:
    def __init__(self, outputs=None):
        self.calls = []
        self.outputs = list(outputs or [])
        self.procs = []
        self.kws = []

    def run(self, args, input=None, capture_output=True, timeout=None, **kw):
        self.calls.append((args, input))
        self.kws.append(kw)
        return self.outputs.pop(0) if self.outputs else Result()

    def Popen(self, args, **kw):
        p = FakeProc(args)
        p.kw = kw
        self.procs.append(p)
        return p


DEVICE = {"id": 1, "name": "Pocket", "host": "192.0.2.10", "port": 22, "user": "root",
          "roms_path": "/userdata/roms", "folders": "{}"}


class DeviceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.keys = FakeKeys(self.root / "data")

    def tearDown(self):
        self.tmp.cleanup()

    def test_safe_rel(self):
        for bad in ("", "/etc/passwd", "../x", "a/../../b", "a\nb", "./x"):
            with self.assertRaises(devices.DeviceError, msg=bad):
                devices.safe_rel(bad)
        self.assertEqual(devices.safe_rel("Comet Garden (World).gb"), "Comet Garden (World).gb")

    def test_folder_for(self):
        self.assertEqual(devices.folder_for(DEVICE, "arcade", "mame-libretro"), "mame")
        self.assertEqual(devices.folder_for(DEVICE, "unknownsys", "weird"), "weird")
        d = dict(DEVICE, folders=json.dumps({"arcade": "fbneo"}))
        self.assertEqual(devices.folder_for(d, "arcade", "mame-libretro"), "fbneo")
        with self.assertRaises(devices.DeviceError):
            devices.folder_for(dict(DEVICE, folders=json.dumps({"gb": "../../etc"})), "gb", "gb")

    def test_ssh_args_reject_option_injection(self):
        k = devices.Knulli(self.keys, FakeSP())
        for host in ("-oProxyCommand=x", "a b", "root@host", "", "x;id"):
            with self.assertRaises(devices.DeviceError, msg=host):
                k.ssh_args(dict(DEVICE, host=host))
        for user in ("-oProxyCommand=id>/tmp/x;#", "a b", "-l", "r@x"):
            with self.assertRaises(devices.DeviceError, msg=user):
                k.ssh_args(dict(DEVICE, user=user))
        with self.assertRaises(devices.DeviceError):
            k.ssh_args(dict(DEVICE, port=70000))
        args = k.ssh_args(DEVICE)
        self.assertIn("BatchMode=yes", args)
        self.assertEqual(args[1:3], ["-F", "/dev/null"])
        self.assertEqual(args[-5:], ["-l", "root", "-p", "22", "--", "192.0.2.10"][-5:])
        self.assertEqual(args[-2:], ["--", "192.0.2.10"])
        v6 = k.ssh_args(dict(DEVICE, host="[fe80::1%wlan0]"))
        self.assertEqual(v6[-1], "fe80::1%wlan0")
        self.assertEqual(k.ssh_args(dict(DEVICE, host="[fe80::1%25wlan0]"))[-1], "fe80::1%wlan0")
        for ok in ("::1", "[::1]", "::ffff:192.0.2.5", "knulli.local"):
            k.ssh_args(dict(DEVICE, host=ok))

    def test_gamelist_entries_drop_xml_control_characters(self):
        self.assertEqual(devices.XML_UNSAFE.sub("", "Comet\x01 Garden\x1f"), "Comet Garden")

    def test_scan(self):
        out = ("R\t/userdata/roms\n"
               "regular file/32768/gb/Comet Garden (World).gb\n"
               "regular file/1000/gb/gamelist.xml\n"
               "directory/4096/gb/images\n"
               "regular file/10/gb/Comet Garden (World).srm\n"
               "directory/4096/psx/Two Discs (USA)\n").encode()
        k = devices.Knulli(self.keys, FakeSP([Result(0, out)]))
        files = k.scan(DEVICE)
        self.assertEqual([(f["folder"], f["path"], f["dir"], f["root"]) for f in files],
                         [("gb", "Comet Garden (World).gb", False, ""),
                          ("psx", "Two Discs (USA)", True, "")])

    def test_scan_reads_other_cards(self):
        # A second SD card: Knulli mounts it under /media and lists its roms folder too.
        out = ("R\t/userdata/roms\n"
               "regular file/32768/gb/Comet Garden (World).gb\n"
               "R\t/media/NO_LABEL/roms\n"
               "regular file/65536/gb/Lantern Moth (USA).gb\n"
               "R\t/media/../etc/roms\n"
               "regular file/1/gb/Not Read (USA).gb\n").encode()
        sp = FakeSP([Result(0, out)])
        files = devices.Knulli(self.keys, sp).scan(DEVICE)
        self.assertEqual([(f["path"], f["root"]) for f in files],
                         [("Comet Garden (World).gb", ""),
                          ("Lantern Moth (USA).gb", "/media/NO_LABEL/roms")])
        script = sp.calls[0][0][-1]
        self.assertIn("/media/*/[Rr][Oo][Mm][Ss]", script)
        self.assertIn("%d:%i", script)  # skips a /media/*/roms that is the ROM folder itself

    def test_card_root(self):
        self.assertEqual(devices.card_root("/media/SD 2/roms"), "/media/SD 2/roms")
        for bad in ("/media/roms", "/userdata/roms", "/media/../roms", "/media/x/roms/gb",
                    "/media/x/bios", "media/x/roms", "/media/a\nb/roms"):
            with self.assertRaises(devices.DeviceError, msg=bad):
                devices.card_root(bad)

    def test_remove_from_other_card(self):
        sp = FakeSP()
        k = devices.Knulli(self.keys, sp)
        k.remove(DEVICE, "gb", "gb", "Lantern Moth (USA).gb", device_folder="gb",
                 root="/media/NO_LABEL/roms")
        rm = sp.calls[0][0][-1]
        self.assertIn("/media/NO_LABEL/roms/gb/Lantern Moth (USA).gb", rm)
        self.assertNotIn("/userdata/roms", rm)
        self.assertIn("/media/NO_LABEL/roms/gb/gamelist.xml", sp.calls[1][0][-1])
        with self.assertRaises(devices.DeviceError):
            k.remove(DEVICE, "gb", "gb", "x.gb", device_folder="gb", root="/etc")

    def test_probe_lists_every_card(self):
        # A second card whose roms Knulli binds onto /userdata/roms: it holds the ROM folder.
        out = ("Knulli 2025\n@@KNULLI\n@@/dev/mmcblk1p1 124983296 120940800 4042496 97% /userdata/roms\n@@"
               "D\tcard\t/media/SHARE\t119550848\t331648\t119219200\t\n"
               "D\tmain\t/media/NO_LABEL\t124983296\t120940800\t4042496\t"
               '{   "liner_notes_card": 1,   "id": "353154b245d0250f",   "name": "oldies bonus card",   "hue": 140 } \n'
               "D\tcard\t/media/../etc\t1\t1\t1\t\n"
               "D\tcard\t/media/Empty\t\t\t\t\n").encode()
        sp = FakeSP([Result(0, out)])
        st = devices.Knulli(self.keys, sp).probe(DEVICE)
        self.assertEqual(st["free"], 4042496 * 1024)
        self.assertEqual([(d["path"], d["main"], d["free"], (d["card"] or {}).get("name")) for d in st["disks"]],
                         [("/media/SHARE", False, 119219200 * 1024, None),
                          ("/media/NO_LABEL", True, 4042496 * 1024, "oldies bonus card")])
        self.assertEqual(st["disks"][1]["card"]["hue"], 140)
        script = sp.calls[0][0][-1]
        self.assertIn("-w", script)  # read-only boot partitions are left out
        from linernotes import storage
        self.assertIn(storage.LABEL, script)
        # On no card under /media: the ROM folder stands for its card.
        out = b"K\n@@K\n@@x\n@@D\tmain\t/userdata/roms\t10\t1\t9\t\n"
        st = devices.Knulli(self.keys, FakeSP([Result(0, out)])).probe(DEVICE)
        self.assertEqual([(d["path"], d["main"]) for d in st["disks"]], [("/userdata/roms", True)])

    def test_offline_and_refused(self):
        k = devices.Knulli(self.keys, FakeSP([Result(255, b"", b"ssh: connect to host: No route to host")]))
        with self.assertRaises(devices.Offline):
            k.probe(DEVICE)
        k = devices.Knulli(self.keys, FakeSP([Result(255, b"", b"root@x: Permission denied (publickey).")]))
        with self.assertRaises(devices.DeviceError) as e:
            k.probe(DEVICE)
        self.assertNotIsInstance(e.exception, devices.Offline)

    def test_commands_share_one_connection(self):
        # Five connections in two minutes trip common router intrusion rules.
        sp = FakeSP([Result(0, b"Knulli\n@@knulli\n@@")])
        k = devices.Knulli(self.keys, sp)
        k.probe(DEVICE)
        args = sp.calls[0][0]
        self.assertIn("ControlMaster=auto", args)
        self.assertIn(f"ControlPersist={devices.SHARE_SECONDS}", args)
        self.assertTrue((self.root / "data" / "ssh" / "cm").is_dir())
        k.disconnect(DEVICE)
        self.assertEqual(sp.calls[-1][0][-8:-5], ["-O", "exit", "-l"])
        # A data folder too deep for a socket path just doesn't share.
        deep = FakeKeys(self.root / ("d" * 90))
        self.assertIsNone(deep.control_path())
        sp = FakeSP([Result(0, b"Knulli\n@@knulli\n@@")])
        devices.Knulli(deep, sp).probe(DEVICE)
        self.assertFalse(any("ControlMaster" in a for a in sp.calls[0][0]))

    def test_password_for_cards_that_refuse_keys(self):
        keys = devices.Keys(self.root / "data")
        sp = FakeSP([Result(0, b"Knulli\n@@knulli\n@@/dev/x 1 1 1024 1% /userdata")])
        k = devices.Knulli(keys, sp)
        dev = dict(DEVICE, password="it's \"linux\" $HOME")
        k.probe(dev)
        args, kw = sp.calls[0][0], sp.kws[0]
        self.assertIn("BatchMode=no", args)
        self.assertNotIn("BatchMode=yes", args)
        self.assertNotIn(dev["password"], " ".join(args))
        env = kw["env"]
        self.assertEqual(env["SSH_ASKPASS_REQUIRE"], "force")
        # The helper prints the password exactly, whatever it holds.
        out = subprocess.run([env["SSH_ASKPASS"], "password:"], env=env, capture_output=True)
        self.assertEqual(out.stdout.decode(), dev["password"] + "\n")
        # Without a password nothing changes: batch mode, no extra environment.
        sp = FakeSP([Result(0, b"Knulli\n@@knulli\n@@")])
        devices.Knulli(keys, sp).probe(DEVICE)
        self.assertIn("BatchMode=yes", sp.calls[0][0])
        self.assertEqual(sp.kws[0], {})
        # A refusal says which one was refused.
        sp = FakeSP([Result(255, b"", b"root@x: Permission denied (publickey,password).")])
        with self.assertRaisesRegex(devices.DeviceError, "refused the password"):
            devices.Knulli(keys, sp).probe(dev)
        sp = FakeSP([Result(255, b"", b"root@x: Permission denied (publickey).")])
        with self.assertRaisesRegex(devices.DeviceError, "exFAT"):
            devices.Knulli(keys, sp).probe(DEVICE)

    def test_send_passes_the_password_to_the_copy(self):
        lib = self.root / "lib"
        (lib / "gb").mkdir(parents=True)
        (lib / "gb" / "Comet Garden (World).gb").write_bytes(b"R" * 10)
        game = {"system": "gb", "folder": "gb", "path": "Comet Garden (World).gb",
                "name": "Comet Garden", "cover": "", "screenshots": "[]"}
        sp = FakeSP([Result(0, b"")])
        devices.Knulli(devices.Keys(self.root / "data"), sp).send(dict(DEVICE, password="pw"), game, lib)
        self.assertEqual(sp.procs[0].kw["env"]["LINER_NOTES_SSH_PASSWORD"], "pw")
        self.assertTrue(all(kw.get("env", {}).get("LINER_NOTES_SSH_PASSWORD") == "pw" for kw in sp.kws))

    def test_send_streams_rom_and_art(self):
        lib = self.root / "lib"
        (lib / "gb" / "images").mkdir(parents=True)
        (lib / "gb" / "Comet Garden (World).gb").write_bytes(b"R" * 5000)
        (lib / "gb" / "images" / "c-boxart.png").write_bytes(b"P")
        (lib / "gb" / "images" / "c-shot.png").write_bytes(b"S")
        game = {"system": "gb", "folder": "gb", "path": "Comet Garden (World).gb",
                "name": "Comet Garden", "cover": "gb/images/c-boxart.png",
                "screenshots": json.dumps(["gb/images/c-shot.png"]), "released": "2019-04",
                "description": "A homebrew."}
        sp = FakeSP()
        k = devices.Knulli(self.keys, sp)
        seen = []
        sent = k.send(DEVICE, game, lib, progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(sent, 5002)
        self.assertEqual(seen[-1], (5002, 5002))
        proc = sp.procs[0]
        self.assertIn("tar -C /userdata/roms/gb -xf -", proc.args[-1])
        tar = tarfile.open(fileobj=io.BytesIO(proc.stdin.getvalue()))
        self.assertEqual(sorted(tar.getnames()), ["Comet Garden (World).gb",
                                                  "images/Comet Garden (World)-image.png",
                                                  "images/Comet Garden (World)-thumb.png"])
        # Then the gamelist edit and the reload, over plain ssh.
        self.assertIn("[ -e", sp.calls[0][0][-1])
        self.assertIn("/userdata/roms/gb/Comet Garden (World).gb", sp.calls[0][0][-1])
        edit = sp.calls[1][0][-1]
        self.assertIn("python3 -c", edit)
        payload = json.loads(base64.b64decode(edit.split()[-1].strip("'")))
        self.assertEqual(payload["add"]["releasedate"], "20190401T000000")
        self.assertEqual(payload["add"]["thumbnail"], "./images/Comet Garden (World)-thumb.png")
        self.assertIn("reloadgames", sp.calls[2][0][-1])

    def test_a_packed_game_arrives_unpacked(self):
        import zipfile
        lib = self.root / "lib"
        (lib / "pc").mkdir(parents=True)
        with zipfile.ZipFile(lib / "pc" / "Cave Crawler.zip", "w") as z:
            z.writestr("SAVES/", "")
            z.writestr("CAVE.EXE", b"MZ" * 50)
            z.writestr("DATA/LEVEL1.DAT", b"L" * 300)
            z.writestr("../escape.txt", b"no")  # never outside the game's folder
        game = {"system": "dos", "folder": "pc", "path": "Cave Crawler.zip", "name": "Cave Crawler",
                "screenshots": "[]"}
        self.assertEqual(devices.on_device(game), "Cave Crawler")
        sp = FakeSP()
        sent = devices.Knulli(self.keys, sp).send(DEVICE, game, lib)
        self.assertEqual(sent, 400)
        self.assertIn("tar -C /userdata/roms/dos -xf -", sp.procs[0].args[-1])
        tar = tarfile.open(fileobj=io.BytesIO(sp.procs[0].stdin.getvalue()))
        self.assertEqual(tar.getnames(), ["Cave Crawler", "Cave Crawler/SAVES", "Cave Crawler/CAVE.EXE",
                                          "Cave Crawler/DATA", "Cave Crawler/DATA/LEVEL1.DAT"])
        self.assertEqual(tar.extractfile("Cave Crawler/DATA/LEVEL1.DAT").read(), b"L" * 300)
        self.assertTrue(tar.getmember("Cave Crawler/SAVES").isdir())
        self.assertIn("/userdata/roms/dos/Cave Crawler", sp.calls[0][0][-1])  # fresh: is the folder there?
        edit = json.loads(base64.b64decode(sp.calls[1][0][-1].split()[-1].strip("'")))
        self.assertEqual(edit["add"]["path"], "./Cave Crawler")

    def test_send_takes_the_tracks_of_a_cue_sheet(self):
        lib = self.root / "lib"
        (lib / "psx").mkdir(parents=True)
        (lib / "psx" / "Disc Game (USA).cue").write_text(
            'FILE "Disc Game (USA) (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\n'
            'FILE "Disc Game (USA) (Track 2).bin" BINARY\n  TRACK 02 AUDIO\n')
        (lib / "psx" / "Disc Game (USA) (Track 1).bin").write_bytes(b"1" * 100)
        (lib / "psx" / "Disc Game (USA) (Track 2).bin").write_bytes(b"2" * 50)
        sp = FakeSP()
        k = devices.Knulli(self.keys, sp)
        k.send(DEVICE, {"system": "psx", "folder": "psx", "path": "Disc Game (USA).cue",
                        "name": "Disc Game", "screenshots": "[]"}, lib)
        tar = tarfile.open(fileobj=io.BytesIO(sp.procs[0].stdin.getvalue()))
        self.assertEqual(sorted(tar.getnames()), ["Disc Game (USA) (Track 1).bin",
                                                  "Disc Game (USA) (Track 2).bin",
                                                  "Disc Game (USA).cue"])

    def test_a_device_that_floods_stderr_does_not_stall_a_send(self):
        lib = self.root / "lib"
        (lib / "gb").mkdir(parents=True)
        (lib / "gb" / "Big.gb").write_bytes(b"R" * (2 << 20))
        k = devices.Knulli(self.keys, subprocess)
        # Stands in for ssh: 300 KB of complaints, then it reads the tar.
        k.ssh_args = lambda d: ["sh", "-c", "head -c 300000 /dev/zero >&2; cat >/dev/null", "--"]
        k._exists = lambda *a: False
        k.gamelist = lambda *a, **kw: None
        k.reload = lambda *a, **kw: None
        result = []
        t = threading.Thread(target=lambda: result.append(
            k.send(DEVICE, {"system": "gb", "folder": "gb", "path": "Big.gb", "name": "Big",
                            "screenshots": "[]"}, lib)), daemon=True)
        t.start()
        t.join(20)
        self.assertFalse(t.is_alive(), "send stalled")
        self.assertEqual(result, [2 << 20])

    def _real_send(self, script):
        lib = self.root / "lib"
        (lib / "gb").mkdir(parents=True, exist_ok=True)
        (lib / "gb" / "Big.gb").write_bytes(b"R" * (4 << 20))
        k = devices.Knulli(self.keys, subprocess)
        k.ssh_args = lambda d: ["sh", "-c", script, "--"]
        cleaned = []
        k._clean = lambda *a: cleaned.append(a)
        k._exists = lambda *a: self.existed
        k.gamelist = lambda *a, **kw: None
        k.reload = lambda *a, **kw: None
        game = {"system": "gb", "folder": "gb", "path": "Big.gb", "name": "Big", "screenshots": "[]"}
        return k, game, lib, cleaned

    existed = False

    def test_a_failed_resend_leaves_the_copy_already_there(self):
        self.existed = True
        k, game, lib, cleaned = self._real_send("head -c 100000 >/dev/null; exit 2")
        with self.assertRaises(devices.DeviceError):
            k.send(DEVICE, game, lib)
        self.assertEqual(cleaned, [])

    def test_a_full_disk_removes_the_half_copy(self):
        k, game, lib, cleaned = self._real_send(
            "head -c 100000 >/dev/null; echo 'tar: write error: No space left on device' >&2; exit 2")
        with self.assertRaises(devices.DeviceError) as e:
            k.send(DEVICE, game, lib)
        self.assertNotIsInstance(e.exception, devices.Offline)
        self.assertIn("No space left", str(e.exception))
        self.assertEqual(len(cleaned), 1)

    def test_a_lost_link_mid_copy_is_offline(self):
        k, game, lib, cleaned = self._real_send(
            "exec 0<&-; sleep 0.5; echo 'Connection reset by peer' >&2; exit 255")
        with self.assertRaises(devices.Offline):
            k.send(DEVICE, game, lib)

    def test_removing_an_old_record_touches_only_the_folder_that_holds_it(self):
        sp = FakeSP([Result(0, b""), Result(0, b"yes\n")])
        k = devices.Knulli(self.keys, sp)
        k.gamelist = lambda *a, **kw: None
        k.reload = lambda *a, **kw: None
        k.remove(DEVICE, "arcade", "fbneo", "sf.zip")
        scripts = [c[0][-1] for c in sp.calls]
        self.assertEqual(len(scripts), 3)
        self.assertIn("rm -rf", scripts[2])
        self.assertIn("/userdata/roms/mame/sf.zip", scripts[2])
        self.assertNotIn("/userdata/roms/fbneo/sf.zip", scripts[2])

    def test_send_refuses_paths_outside_the_library(self):
        lib = self.root / "lib"
        lib.mkdir()
        k = devices.Knulli(self.keys, FakeSP())
        with self.assertRaises(devices.DeviceError):
            k.send(DEVICE, {"system": "gb", "folder": "gb", "path": "../../secret", "screenshots": "[]"}, lib)


class GamelistEditTest(unittest.TestCase):
    """The script that runs on the device, run here with the local Python."""

    def edit(self, path, add=None, remove=None):
        payload = base64.b64encode(json.dumps({"add": add, "remove": remove}).encode()).decode()
        subprocess.run([sys.executable, "-c", devices.GAMELIST_EDIT, str(path), payload], check=True)

    def test_add_keep_and_remove(self):
        with tempfile.TemporaryDirectory() as d:
            gl = Path(d) / "gamelist.xml"
            gl.write_text('<?xml version="1.0"?><gameList><game><path>./Old.gb</path>'
                          '<name>Old</name></game></gameList>')
            self.edit(gl, add={"path": "./New.gb", "name": "New & Shiny"})
            self.edit(gl, add={"path": "./Old.gb", "name": "Changed"})
            text = gl.read_text()
            self.assertIn("<name>New &amp; Shiny</name>", text)
            self.assertIn("<name>Old</name>", text)
            self.assertNotIn("Changed", text)
            self.assertTrue((Path(d) / "gamelist.xml.liner-notes.bak").exists())
            self.edit(gl, remove="./New.gb")
            self.assertNotIn("New", gl.read_text())

    def test_creates_a_missing_gamelist(self):
        with tempfile.TemporaryDirectory() as d:
            gl = Path(d) / "gamelist.xml"
            self.edit(gl, add={"path": "./A.gb", "name": "A"})
            self.assertIn("<path>./A.gb</path>", gl.read_text())


if __name__ == "__main__":
    unittest.main()
