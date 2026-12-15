import io
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
from pathlib import Path

import offline  # noqa: F401  (before any Service: no downloads, no folder removed under a job)
from linernotes import downloads, history, library
from linernotes.app import Service
from linernotes.config import Config, Library
from test_app import FakeWiki
from test_library import make_library


def result(title, size=40_000, cats=(1000,), protocol="usenet", indexer="Example"):
    return {"title": title, "size": size, "protocol": protocol, "indexer": indexer,
            "categories": [{"id": c} for c in cats], "age": 3, "grabs": 1, "guid": title,
            "downloadUrl": f"http://prowlarr.lan/1/download?apikey=SECRET&t={title}"}


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class Opener:
    """Stands in for urlopen: records each request and answers from `fn`."""

    def __init__(self, fn):
        self.fn, self.seen = fn, []

    def __call__(self, req, timeout=None):
        self.seen.append(req)
        return Answer(json.dumps(self.fn(req)).encode())


class RankTest(unittest.TestCase):
    def test_single_games_for_the_system_come_first(self):
        found = downloads.rank([
            result("Comet Garden OST FLAC", cats=(3000,)),
            result("Comet.Garden.2019.1080p.WEB", cats=(2000, 5000)),
            result("Comet Garden Collection Every Game Boy Game", size=900 << 20),
            result("Comet Garden Deluxe PC", cats=(4000,)),
            result("Game Boy - Comet Garden (World)"),
            result("Comet Garden", protocol="torrent"),
            result("Lantern Moth (World)"),
        ], "Comet Garden", "gb")
        titles = [r["title"] for r in found]
        self.assertEqual(titles[0], "Game Boy - Comet Garden (World)")
        self.assertNotIn("Comet Garden OST FLAC", titles)
        self.assertNotIn("Comet.Garden.2019.1080p.WEB", titles)
        self.assertNotIn("Lantern Moth (World)", titles)
        self.assertEqual(len(titles), 3)
        pack = next(r for r in found if "Collection" in r["title"])
        self.assertTrue(any("collection" in w for w in pack["warnings"]))
        self.assertTrue(all(r["_url"].startswith("http://prowlarr.lan/") for r in found))

    def test_releases_are_read_and_listed_once(self):
        found = downloads.rank([
            result("Golden.Axe.III.USA.SMD.VC.WII-P2P", size=14 << 20, indexer="NZBgeek"),
            result("Golden.Axe.III.USA.SMD.VC.WII-P2P", size=14 << 20, indexer="altHUB", cats=(4000,)),
            result("Golden.Axe.S01E06.iTALiAN.1080p.WEB.H264-CHEOPE", cats=(5000, 8000)),
            result("Golden.Axe.III.JAP.Genesis-ROMz", size=1 << 20),
        ], "Golden Axe III", "megadrive")
        self.assertEqual([(r["title"], r["verdict"]) for r in found],
                         [("Golden.Axe.III.JAP.Genesis-ROMz", "fits"), ("Golden.Axe.III.USA.SMD.VC.WII-P2P", "package")])
        self.assertEqual(found[1]["indexer"], "NZBgeek, altHUB")
        self.assertEqual(found[1]["about"]["host"], "wii")
        self.assertIn("Wii", found[1]["says"])

    def test_searches_spell_names_plainly(self):
        self.assertEqual(downloads.search_words("Pokémon  Green"), "Pokemon Green")
        self.assertEqual(downloads.search_words("Æon Flux’s Œuvre: Straße"), "AEon Flux's OEuvre: Strasse")

    def test_a_name_that_is_far_too_big_or_a_fan_comic(self):
        found = downloads.rank([
            result("Super Nintendo - Dragon Quest V - Tenkuu no Hanayome", size=2 << 20),
            result("Dragon Quest V Hand Of The Heavenly Bride USA NDS-XPA", size=66 << 20),
            result("3424.-.Dragon.Quest.V.-.Hand.of.the.Heavenly.Bride.multi3.(US)", size=150 << 20),
            result("同人誌-RIN-モチ-Dragon Slave-ドラゴンクエストV-DL版", size=36 << 20),
        ], "Dragon Quest V", "snes")
        self.assertEqual([(r["verdict"], r["about"]["origin"] or r["about"]["host"]) for r in found],
                         [("fits", "snes"), ("other", "nds"), ("other", "")])
        self.assertIn("Far bigger than any", found[2]["says"])  # no pack word: not "several SNES games"
        self.assertEqual(found[1]["about"]["group"], "XPA")
        self.assertEqual(downloads.rank([result("Super Mario All-Stars Romset", size=300 << 20)],
                                        "Super Mario All-Stars", "snes")[0]["verdict"], "collection")

    def test_sequel_numbers_are_flagged(self):
        found = downloads.rank([result("Game Boy - Iron Owl 2 (USA)")], "Iron Owl 3", "gb")
        self.assertTrue(found[0]["warnings"])


class ClientTest(unittest.TestCase):
    def test_prowlarr_sends_the_key_as_a_header(self):
        op = Opener(lambda req: [result("Game Boy - Comet Garden")])
        p = downloads.Prowlarr("http://prowlarr.lan:9696/", "KEY", opener=op)
        self.assertEqual(len(p.search("Comet Garden")), 1)
        req = op.seen[0]
        self.assertEqual(req.get_header("X-api-key"), "KEY")
        self.assertNotIn("KEY", req.full_url)

    def test_errors_never_carry_the_address(self):
        def boom(req, timeout=None):
            raise urllib.error.URLError("connection refused")
        s = downloads.Sabnzbd("http://sab.lan:8080", "SABKEY", opener=boom)
        with self.assertRaises(downloads.DownloadError) as e:
            s.add("http://x/nzb", "Comet Garden")
        self.assertNotIn("SABKEY", str(e.exception))
        with self.assertRaises(ValueError):
            downloads.Sabnzbd("file:///etc", "k")
        with self.assertRaises(ValueError):
            downloads.Prowlarr("http://user:hunter2@p.lan", "k")

    def test_odd_sabnzbd_answers_are_errors(self):
        for answer in ({"queue": "busy"}, {"queue": {"slots": "x"}}, ["not", "a", "dict"]):
            s = downloads.Sabnzbd("http://sab.lan", "K", opener=Opener(lambda req, a=answer: a))
            with self.assertRaises(downloads.DownloadError, msg=answer):
                s.jobs(["SABnzbd_nzo_1"])
        self.assertEqual(downloads._num("inf"), 0.0)
        self.assertEqual(downloads._num("250"), 100.0)

    def test_sabnzbd_add_and_status(self):
        def answer(req):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(req.full_url).query))
            if q["mode"] == "addurl":
                self.assertEqual(q["cat"], "liner-notes")
                return {"status": True, "nzo_ids": ["SABnzbd_nzo_1"]}
            if q["mode"] == "queue":
                return {"queue": {"slots": [{"nzo_id": "SABnzbd_nzo_1", "status": "Downloading",
                                             "percentage": "42", "timeleft": "0:01:00"}]}}
            return {"history": {"slots": [{"nzo_id": "SABnzbd_nzo_2", "status": "Completed",
                                           "storage": "/dl/x"}]}}
        s = downloads.Sabnzbd("http://sab.lan:8080", "K", opener=Opener(answer))
        self.assertEqual(s.add("http://x/nzb", "Comet"), "SABnzbd_nzo_1")
        jobs = s.jobs(["SABnzbd_nzo_1", "SABnzbd_nzo_2"])
        self.assertEqual(jobs["SABnzbd_nzo_1"]["percentage"], 42.0)
        self.assertEqual(jobs["SABnzbd_nzo_2"]["storage"], "/dl/x")


class FilingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dl = self.root / "downloads"
        self.dl.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_downloads_inside_the_folder(self):
        (self.dl / "job").mkdir()
        self.assertEqual(downloads.local_folder("/sab/complete/job", self.dl, "/sab/complete"),
                         (self.dl / "job").resolve())
        self.assertEqual(downloads.local_folder(str(self.dl / "job"), self.dl), (self.dl / "job").resolve())
        (self.dl / "job" / "inner").mkdir()
        for bad in ("/etc", "/sab/complete/../../etc", "/sab/complete", str(self.dl), "",
                    "/sab/complete/job/inner", str(self.dl.parent)):
            self.assertIsNone(downloads.local_folder(bad, self.dl, "/sab/complete"), bad)
        os.symlink("/etc", self.dl / "sneaky")
        self.assertIsNone(downloads.local_folder(str(self.dl / "sneaky"), self.dl))

    def test_only_game_files_are_taken(self):
        job = self.dl / "job"
        (job / "extras").mkdir(parents=True)
        for n in ("Comet Garden (World).gb", "setup.exe", "readme.nfo", "job.par2", "job.r00",
                  "job.rar", "sample-comet.gb", "extras/Lantern Moth.gb", "Comet.sfv"):
            (job / n).write_bytes(b"x")
        os.symlink("/etc/hostname", job / "link.gb")
        self.assertEqual(downloads.game_files(job), ["Comet Garden (World).gb", "extras/Lantern Moth.gb"])

    def test_a_cue_sheet_brings_its_tracks(self):
        job = self.dl / "job"
        job.mkdir()
        (job / "Iron Owl.cue").write_text('FILE "Iron Owl 01.bin" BINARY\nFILE "Iron Owl 02.wav" WAVE\n')
        (job / "Iron Owl 01.bin").write_bytes(b"1")
        (job / "Iron Owl 02.wav").write_bytes(b"2")
        self.assertEqual(downloads.game_files(job), ["Iron Owl.cue"])
        dest = self.root / "lib" / "segacd"
        self.assertEqual(downloads.file_into(job, "Iron Owl.cue", dest, stem="Ignored For Cue"), "Iron Owl.cue")
        self.assertEqual(sorted(p.name for p in dest.iterdir()),
                         ["Iron Owl 01.bin", "Iron Owl 02.wav", "Iron Owl.cue"])

    def test_filing_never_overwrites_and_takes_the_dat_name(self):
        job = self.dl / "job"
        job.mkdir()
        (job / "comet.GB").write_bytes(b"new")
        dest = self.root / "lib" / "gb"
        dest.mkdir(parents=True)
        self.assertEqual(downloads.file_into(job, "comet.GB", dest, stem="Comet Garden (World)"),
                         "Comet Garden (World).gb")
        with self.assertRaises(FileExistsError):
            downloads.file_into(job, "comet.GB", dest, stem="Comet Garden (World)")
        self.assertEqual(downloads.safe_stem('A/B: "C"?'), "A-B- -C--")
        self.assertEqual(sorted(os.listdir(dest)), ["Comet Garden (World).gb"])

    def test_title_stem_keeps_region_tags(self):
        self.assertEqual(downloads.title_stem("Lantern Moth", "a8f3k2.gb"), "Lantern Moth")
        self.assertEqual(downloads.title_stem("Lantern Moth", "lantern_moth (USA) [!].gb"),
                         "Lantern Moth (USA) [!]")

    def test_cleanup_takes_only_a_job_directly_inside(self):
        (self.dl / "job" / "inner").mkdir(parents=True)
        downloads.remove_job(self.dl / "job" / "inner", self.dl)
        self.assertTrue((self.dl / "job" / "inner").exists())
        downloads.remove_job(self.dl, self.dl)
        self.assertTrue(self.dl.exists())
        downloads.remove_job(self.dl / "job", self.dl)
        self.assertFalse((self.dl / "job").exists())

    def test_a_playlist_cannot_bring_programs(self):
        job = self.dl / "job"
        job.mkdir()
        (job / "Iron Owl.m3u").write_text("Iron Owl.chd\nsetup.sh\nautorun.exe\n")
        for n in ("Iron Owl.chd", "setup.sh", "autorun.exe"):
            (job / n).write_bytes(b"x")
        dest = self.root / "lib" / "psx"
        with self.assertRaises(ValueError):
            downloads.file_into(job, "Iron Owl.m3u", dest)
        self.assertEqual(list(dest.iterdir()) if dest.exists() else [], [])

    def test_unsafe_names_are_cleaned_or_refused(self):
        job = self.dl / "job"
        job.mkdir()
        (job / "bad\nname.gb").write_bytes(b"x")
        dest = self.root / "lib" / "gb"
        self.assertEqual(downloads.file_into(job, "bad\nname.gb", dest), "bad-name.gb")
        long_title = "\u30b2\u30fc\u30e0" * 40  # 360 bytes of title
        name = downloads.file_into(job, "bad\nname.gb", dest, stem=long_title)
        self.assertLessEqual(len(name.encode()), 200)
        (job / "evil.cue").write_text('FILE "t\n.bin" BINARY\n')
        (job / "t\n.bin").write_bytes(b"x")
        with self.assertRaises(ValueError):
            downloads.file_into(job, "evil.cue", dest)

    def test_a_file_swapped_for_a_link_is_not_copied(self):
        job = self.dl / "job"
        job.mkdir()
        secret = self.root / "secret.txt"
        secret.write_text("private")
        (job / "game.gb").write_bytes(b"x")
        files = downloads.game_files(job)
        (job / "game.gb").unlink()
        os.symlink(secret, job / "game.gb")
        dest = self.root / "lib" / "gb"
        with self.assertRaises(OSError):
            downloads.file_into(job, files[0], dest)
        self.assertFalse((dest / "game.gb").exists())

    def test_never_overwrites_a_file_that_appears_meanwhile(self):
        job = self.dl / "job"
        job.mkdir()
        (job / "Iron Owl.cue").write_text('FILE "t1.bin" BINARY\nFILE "t2.bin" BINARY\n')
        (job / "t1.bin").write_bytes(b"new")
        (job / "t2.bin").write_bytes(b"new")
        dest = self.root / "lib" / "segacd"
        dest.mkdir(parents=True)
        (dest / "t2.bin").write_bytes(b"mine")
        with self.assertRaises(FileExistsError):
            downloads.file_into(job, "Iron Owl.cue", dest)
        self.assertEqual(sorted(os.listdir(dest)), ["t2.bin"])
        self.assertEqual((dest / "t2.bin").read_bytes(), b"mine")

    def test_a_broken_copy_never_shows_under_its_name(self):
        job = self.dl / "job"
        job.mkdir()
        (job / "Crashy.gb").write_bytes(b"x" * 5000)
        dest = self.root / "lib" / "gb"
        real = downloads.shutil.copyfileobj
        seen = []

        def dies(r, w, n=0):
            seen.append(sorted(os.listdir(dest)))
            w.write(r.read(1000))
            raise OSError("disk pulled")
        downloads.shutil.copyfileobj = dies
        try:
            with self.assertRaises(OSError):
                downloads.file_into(job, "Crashy.gb", dest)
        finally:
            downloads.shutil.copyfileobj = real
        self.assertNotIn("Crashy.gb", seen[0])  # only a hidden temp file while copying
        self.assertEqual(os.listdir(dest), [])
        self.assertEqual(downloads.file_into(job, "Crashy.gb", dest), "Crashy.gb")

    def test_no_folder_named_like_the_gamelist(self):
        job = self.dl / "job"
        (job / "gamelist.xml").mkdir(parents=True)
        (job / "gamelist.xml" / "t.bin").write_bytes(b"x")
        (job / "Iron Owl.cue").write_text('FILE "gamelist.xml/t.bin" BINARY\n')
        with self.assertRaises(ValueError):
            downloads.file_into(job, "Iron Owl.cue", self.root / "lib" / "psx")

    def test_a_nested_layout_says_what_to_change(self):
        (self.dl / "liner-notes" / "job").mkdir(parents=True)
        self.assertIsNone(downloads.local_folder(str(self.dl / "liner-notes" / "job"), self.dl))
        self.assertIn(str(self.dl / "liner-notes"),
                      downloads.why_not(str(self.dl / "liner-notes" / "job"), self.dl))

    def test_pick(self):
        one = [{"path": "x.gb", "dat": None}]
        self.assertEqual(downloads.pick(one, "Anything"), "x.gb")
        two = [{"path": "Comet Garden (World).gb", "dat": None}, {"path": "Lantern Moth (USA).gb", "dat": None}]
        self.assertEqual(downloads.pick(two, "Comet Garden"), "Comet Garden (World).gb")
        self.assertIsNone(downloads.pick(two, "Orbit Relay"))


class FakeProwlarr:
    def __init__(self, results):
        self.results = results

    def search(self, query):
        self.query = query
        return self.results


class FakeSab:
    def __init__(self):
        self.added, self.deleted, self.state = [], [], {}

    def add(self, url, name):
        self.added.append((url, name))
        return f"nzo{len(self.added)}"

    def jobs(self, ids):
        return {i: self.state[i] for i in ids if i in self.state}

    def delete(self, nzo):
        self.deleted.append(nzo)


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.dl = root / "downloads"
        self.dl.mkdir()
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0,
                          prowlarr="http://p.lan", prowlarr_key="PROWLARR-SECRET",
                          sabnzbd="http://s.lan", sabnzbd_key="SAB-SECRET", downloads=self.dl, sab_downloads="/sab/complete")
        self.sab = FakeSab()
        self.svc = Service(self.cfg, prowlarr=FakeProwlarr([result("Game Boy - Lantern Moth (World)")]),
                           sabnzbd=self.sab)
        library.save(self.svc.store, "lib", root / "lib")
        self.lib = root / "lib"

    def tearDown(self):
        for _ in range(250):  # let background jobs finish before their files go
            if not any(j["state"] in ("queued", "running") for j in self.svc.jobs.list()):
                break
            time.sleep(0.02)
        self.tmp.cleanup()

    def wait(self, rid, states):
        for _ in range(200):
            r = self.svc.store.one("SELECT * FROM requests WHERE id=?", (rid,))
            if r["state"] in states:
                return r
            time.sleep(0.02)
        self.fail(f"request stayed {r['state']}: {r['detail']}")

    def ask(self, title="Lantern Moth"):
        found = self.svc.find_releases("gb", title)
        self.assertNotIn("_url", json.dumps(found))
        self.assertNotIn("SECRET", json.dumps(found))
        return self.svc.request({"token": found[0]["token"], "title": title, "qid": "Q300"})["id"]

    def test_request_download_and_file(self):
        rid = self.ask()
        self.assertIn("SECRET", self.sab.added[0][0])  # the link goes to SABnzbd, not the page
        with self.assertRaises(ValueError):
            self.ask()  # already on its way
        self.sab.state["nzo1"] = {"where": "queue", "status": "Downloading", "percentage": 50.0,
                                  "timeleft": "0:00:10"}
        self.svc.poll_requests()
        self.assertEqual(self.svc.store.one("SELECT progress FROM requests WHERE id=?", (rid,))["progress"], 50)
        job = self.dl / "Lantern Moth (Game Boy)"
        job.mkdir()
        (job / "lantern.gb").write_bytes(b"\0" * 32768)
        (job / "lantern.nfo").write_text("hi")
        self.sab.state["nzo1"] = {"where": "history", "status": "Completed",
                                  "storage": "/sab/complete/Lantern Moth (Game Boy)"}
        self.svc.poll_requests()
        r = self.wait(rid, ("done", "wanted"))
        self.assertEqual(r["state"], "done", r["detail"])
        self.assertEqual(r["game_key"], "lib/gb/Lantern Moth.gb")
        self.assertTrue((self.lib / "gb" / "Lantern Moth.gb").is_file())
        for _ in range(100):  # the request reads done a moment before its folder goes
            if not job.exists():
                break
            time.sleep(0.02)
        self.assertFalse(job.exists())  # the finished download is cleared away
        m = self.svc.store.one("SELECT qid, method FROM matches WHERE key='lib/gb/Lantern Moth.gb'")
        self.assertEqual((m["qid"], m["method"]), ("Q300", "pinned"))
        # Done ones clear from the list.
        self.svc.cancel_request(rid)
        self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM requests WHERE id=?", (rid,)))

    def test_several_games_wait_for_a_pick(self):
        rid = self.ask()
        job = self.dl / "pack"
        job.mkdir()
        (job / "Orbit Relay (USA).gb").write_bytes(b"1")
        (job / "Tin Knight (USA).gb").write_bytes(b"2")
        self.sab.state["nzo1"] = {"where": "history", "status": "Completed", "storage": "/sab/complete/pack"}
        self.svc.poll_requests()
        r = self.wait(rid, ("choose", "wanted"))
        self.assertEqual(r["state"], "choose", r["detail"])
        with self.assertRaises(ValueError):
            self.svc.choose_file(rid, "../../etc/passwd")
        self.svc.choose_file(rid, "Tin Knight (USA).gb")
        r = self.wait(rid, ("done", "wanted"))
        self.assertEqual(r["state"], "done", r["detail"])
        self.assertTrue((self.lib / "gb" / "Tin Knight (USA).gb").is_file())
        m = self.svc.store.one("SELECT method FROM matches WHERE key='lib/gb/Tin Knight (USA).gb'")
        self.assertNotEqual(m and m["method"], "pinned")  # not pinned to the game asked for
        self.assertFalse((self.lib / "gb" / "Orbit Relay (USA).gb").exists())

    def test_a_download_outside_the_folder_is_refused(self):
        rid = self.ask()
        self.sab.state["nzo1"] = {"where": "history", "status": "Completed", "storage": "/etc"}
        self.svc.poll_requests()
        r = self.wait(rid, ("done", "wanted"))
        self.assertEqual(r["state"], "wanted")  # still wanted: the fetch failed, not the request
        self.assertIn("downloads folder", r["detail"])

    def test_failed_and_stopped_fetches_stay_wanted(self):
        rid = self.ask()
        self.sab.state["nzo1"] = {"where": "history", "status": "Failed", "fail": "Out of retention"}
        self.svc.poll_requests()
        r = self.svc.store.one("SELECT state, detail, nzo_id FROM requests WHERE id=?", (rid,))
        self.assertEqual((r["state"], r["detail"], r["nzo_id"]),
                         ("wanted", "Last fetch failed: SABnzbd: Out of retention", None))
        self.assertEqual(self.ask("Lantern Moth"), rid)  # the next fetch is for the same request
        self.svc.cancel_request(rid)
        self.assertEqual(self.sab.deleted, ["nzo2"])
        r = self.svc.store.one("SELECT state, detail FROM requests WHERE id=?", (rid,))
        self.assertEqual((r["state"], r["detail"]), ("wanted", "Fetch stopped"))
        self.svc.cancel_request(rid)  # and then off the list
        self.assertIsNone(self.svc.store.one("SELECT 1 AS x FROM requests WHERE id=?", (rid,)))

    def test_a_stuck_import_is_picked_up_again_and_can_be_cancelled(self):
        rid = self.ask()
        self.svc.store.run("UPDATE requests SET state='importing', storage='/sab/complete/gone', "
                           "updated_at=0 WHERE id=?", (rid,))
        self.svc._recover_imports()
        r = self.wait(rid, ("wanted",))
        self.assertIn("downloads folder", r["detail"])
        rid = self.ask()
        self.svc.store.run("UPDATE requests SET state='importing', updated_at=0 WHERE id=?", (rid,))
        self.svc.cancel_request(rid)
        self.assertEqual(self.svc.store.one("SELECT state FROM requests WHERE id=?", (rid,))["state"],
                         "wanted")

    def test_recovery_runs_while_the_page_keeps_polling(self):
        rid = self.ask()
        self.svc.store.run("UPDATE requests SET state='importing', storage='/sab/complete/gone', "
                           "updated_at=0 WHERE id=?", (rid,))
        self.svc._last = {"scan": time.time(), "retry": time.time()}
        self.svc._polled = time.time()  # the page has just asked SABnzbd
        self.svc._tick()
        self.assertEqual(self.wait(rid, ("wanted",))["state"], "wanted")

    def test_cancel_is_not_blocked_by_another_requests_job(self):
        rid = self.ask()
        self.svc.store.run("UPDATE requests SET state='importing' WHERE id=?", (rid,))
        self.svc.jobs.list = lambda: [{"name": f"import:{rid}2", "state": "running"}]
        self.svc.cancel_request(rid)
        self.assertEqual(self.svc.store.one("SELECT state FROM requests WHERE id=?", (rid,))["state"],
                         "wanted")

    def test_the_search_drops_accents(self):
        self.svc.find_releases("gb", "Pokémon Green")
        self.assertEqual(self.svc.prowlarr.query, "Pokemon Green")

    def test_a_game_filed_while_stopped_still_goes_to_its_device(self):
        self.svc.store.set_setting("contact", "ops@example.org")
        device = self.svc.save_device({"name": "Pocket", "host": "192.0.2.10"})["id"]
        found = self.svc.find_releases("gb", "Lantern Moth")
        rid = self.svc.request({"token": found[0]["token"], "title": "Lantern Moth", "qid": "Q300",
                                "device": device})["id"]
        sent = []
        self.svc.send = lambda key, device_id: sent.append((key, device_id))
        self.svc.stop_background()
        job = self.dl / "Lantern Moth (Game Boy)"
        job.mkdir()
        (job / "lantern.gb").write_bytes(b"\0" * 32768)
        self.sab.state["nzo1"] = {"where": "history", "status": "Completed",
                                  "storage": "/sab/complete/Lantern Moth (Game Boy)"}
        self.svc.poll_requests()
        r = self.wait(rid, ("done", "wanted"))
        for _ in range(250):  # the follow-up runs after the request says done
            if sent:
                break
            time.sleep(0.02)
        self.assertEqual(r["state"], "done", r["detail"])
        self.assertEqual(sent, [(r["game_key"], device)])  # stopped reading holds no send back
        self.assertEqual(self.svc._held, {"history"})  # its history waits for Resume
        self.assertFalse(any(j["name"] == "history" for j in self.svc.jobs.list()))

    def test_a_filed_game_stays_done_when_the_follow_up_fails(self):
        rid = self.ask()
        job = self.dl / "Lantern Moth (Game Boy)"
        job.mkdir()
        (job / "lantern.gb").write_bytes(b"\0" * 32768)

        def broken(message):
            raise RuntimeError("Discord exploded")
        self.svc.notify = broken
        self.sab.state["nzo1"] = {"where": "history", "status": "Completed",
                                  "storage": "/sab/complete/Lantern Moth (Game Boy)"}
        self.svc.poll_requests()
        self.wait(rid, ("done", "wanted"))
        for _ in range(250):  # and stays so once the job has finished
            if not any(j["state"] in ("queued", "running") for j in self.svc.jobs.list()):
                break
            time.sleep(0.02)
        self.assertEqual(self.svc.store.one("SELECT state FROM requests WHERE id=?", (rid,))["state"], "done")

    def test_a_pick_is_claimed_once(self):
        rid = self.ask()
        self.svc.store.run("UPDATE requests SET state='choose', files=? WHERE id=?",
                           (json.dumps([{"path": "a.gb", "size": 1, "dat": None}]), rid))
        self.svc.store.run("UPDATE requests SET state='importing' WHERE id=?", (rid,))
        with self.assertRaises(KeyError):
            self.svc.choose_file(rid, "a.gb")

    def test_a_down_sabnzbd_is_logged_once(self):
        self.ask()

        class Down:
            def jobs(self, ids):
                raise downloads.DownloadError("could not reach SABnzbd: refused")
        self.svc.sabnzbd = Down()
        for _ in range(5):
            self.svc._polled = 0
            self.svc._poll_quietly()
        with self.svc._poll_lock:  # a poll already under way is not an answer
            self.svc._polled = 0
            self.svc._poll_quietly()
        self.svc._polled = 0
        self.svc._poll_quietly()
        logged = [e for e in self.svc.store.events(50) if "Could not ask SABnzbd" in e["message"]]
        self.assertEqual(len(logged), 1)

    def test_downloads_may_not_overlap_the_library(self):
        from linernotes import config
        with self.assertRaises(ValueError):
            config.check_downloads(Config(data=self.cfg.data, libraries=self.cfg.libraries,
                                          downloads=self.lib.parent))
        with self.assertRaises(ValueError):
            config.check_downloads(Config(data=self.cfg.data, libraries=self.cfg.libraries,
                                          downloads=self.lib / "gb"))
        config.check_downloads(self.cfg)

    def test_expired_tokens_and_folder_systems(self):
        with self.assertRaises(ValueError):
            self.svc.request({"token": "made-up"})
        # A folder system whose games are not kept packed can be looked for, never fetched.
        from unittest import mock
        with mock.patch.object(library, "PACKED_SYSTEMS", set()):
            found = self.svc.find_releases("dos", "Lantern Moth")
            self.assertEqual({r["fetchable"] for r in found}, {False})
            self.assertTrue(self.svc.find_releases("gb", "Lantern Moth")[0]["fetchable"])
            with self.assertRaises(ValueError):
                self.svc.request({"token": found[0]["token"], "title": "Cave Crawler"})
            self.assertEqual(self.svc.want({"system": "dos", "title": "Cave Crawler"})["fetchable"], False)
        self.assertTrue(self.svc.find_releases("dos", "Lantern Moth")[0]["fetchable"])  # DOS is packed

    def test_a_dos_game_is_filed_packed(self):
        found = self.svc.find_releases("dos", "Lantern Moth")  # the fake indexer has one release
        rid = self.svc.request({"token": found[0]["token"], "title": "Cave Crawler", "qid": "Q500"})["id"]
        job = self.dl / "DOS.games.Cave.Crawler.1993"
        game = job / "CAVE"  # a wrapper folder that holds only the game
        (game / "SAVES").mkdir(parents=True)
        (game / "DATA").mkdir()
        (game / "CAVE.EXE").write_bytes(b"MZ" + b"\0" * 100)
        (game / "DATA" / "LEVEL1.DAT").write_bytes(b"L" * 300)
        (job / "cave.nfo").write_text("greets")
        (job / "cave.par2").write_bytes(b"p")
        (job / "Sample").mkdir()
        (job / "Sample" / "s.avi").write_bytes(b"v")
        self.sab.state["nzo1"] = {"where": "history", "status": "Completed",
                                  "storage": "/sab/complete/DOS.games.Cave.Crawler.1993"}
        self.svc.poll_requests()
        r = self.wait(rid, ("done", "wanted"))
        self.assertEqual(r["state"], "done", r["detail"])
        self.assertEqual(r["game_key"], "lib/dos/Cave Crawler.zip")
        self.assertIn("Kept packed: 2 files", r["detail"])
        import zipfile
        with zipfile.ZipFile(self.lib / "dos" / "Cave Crawler.zip") as z:
            self.assertEqual(sorted(z.namelist()), ["CAVE.EXE", "DATA/", "DATA/LEVEL1.DAT", "SAVES/"])
        self.assertEqual([p.name for p in (self.lib / "dos").iterdir()], ["Cave Crawler.zip"])  # nothing loose
        m = self.svc.store.one("SELECT qid, method FROM matches WHERE key='lib/dos/Cave Crawler.zip'")
        self.assertEqual((m["qid"], m["method"]), ("Q500", "pinned"))
        # On a device it is a folder, and the folder is known as this game.
        from linernotes import devices
        d = self.svc.save_device({"name": "Pocket", "host": "192.0.2.10"})["id"]
        self.svc.store.run("INSERT INTO device_files(device_id, system, path, folder) "
                           "VALUES(?, 'dos', 'Cave Crawler', 'dos')", (d,))
        devices.link_files(self.svc.store, d)
        self.assertEqual(self.svc.store.one("SELECT game_key FROM device_files WHERE device_id=?", (d,))
                         ["game_key"], "lib/dos/Cave Crawler.zip")

    def test_a_fake_dos_post_is_refused_and_deleted(self):
        found = self.svc.find_releases("dos", "Lantern Moth")
        rid = self.svc.request({"token": found[0]["token"], "title": "Cave Crawler", "qid": "Q500"})["id"]
        job = self.dl / "DOS.games.Cave.Crawler.1993"
        job.mkdir()
        stub = bytearray(0x200)
        stub[0:2] = b"MZ"
        stub[0x18], stub[0x3C] = 0x40, 0x80
        stub[0x80:0x84] = b"PE\0\0"
        (job / "Cave Crawler Setup.exe").write_bytes(bytes(stub))  # a Windows program, nothing else
        self.sab.state["nzo1"] = {"where": "history", "status": "Completed",
                                  "storage": "/sab/complete/DOS.games.Cave.Crawler.1993"}
        self.svc.poll_requests()
        r = self.wait(rid, ("done", "wanted"))
        self.assertEqual(r["state"], "wanted")
        self.assertIn("Not filed: it holds no DOS program, only Windows ones", r["detail"])
        self.assertFalse(job.exists())
        self.assertFalse((self.lib / "dos").exists() and any((self.lib / "dos").iterdir()))

    def test_packing_takes_the_game_and_never_overwrites(self):
        job = self.dl / "job"
        (job / "Game").mkdir(parents=True)
        (job / "Game" / "INSTALL.EXE").write_bytes(b"i")
        (job / "Game" / "GAME.CUE").write_text("FILE x")
        dest = self.lib / "dos"
        about = downloads.pack_into(job, dest, "Disc Game")
        self.assertEqual((about["name"], about["files"], about["image"], about["programs"]),
                         ("Disc Game.zip", 2, True, True))
        with self.assertRaises(FileExistsError):
            downloads.pack_into(job, dest, "Disc Game")
        self.assertEqual(sorted(p.name for p in dest.iterdir()), ["Disc Game.zip"])  # no temp left
        empty = self.dl / "empty"
        empty.mkdir()
        (empty / "x.nfo").write_text("n")
        with self.assertRaises(ValueError):
            downloads.pack_into(empty, dest, "Nothing")
        # A download that is one zip is read from inside (test_screen has more).
        import zipfile
        one = self.dl / "one"
        one.mkdir()
        with zipfile.ZipFile(one / "game.zip", "w") as z:
            z.writestr("GAME.EXE", b"MZ" + b"\0" * 100)
        self.assertEqual(downloads.pack_into(one, dest, "Zipped")["name"], "Zipped.zip")
        with zipfile.ZipFile(dest / "Zipped.zip") as z:
            self.assertEqual(z.namelist(), ["GAME.EXE"])

    def test_missing_lists_what_the_library_lacks(self):
        history.sync(self.svc.store, FakeWiki(), ["gb"])
        self.assertEqual(self.svc.missing("gb")["total"], 0)  # both catalog games are here
        history.pin(self.svc.store, "lib/gb/Orbit, The (USA).gb", None)
        d = self.svc.missing("gb")
        self.assertEqual([g["label"] for g in d["games"]], ["The Orbit"])
        self.assertTrue(d["catalog"])
        self.assertEqual(self.svc.missing_counts(), {"gb": 1})
        self.assertEqual(next(s for s in self.svc.systems_list() if s["id"] == "gb")["missing"], 1)

    def test_fetching_is_off_without_settings(self):
        svc = Service(Config(data=self.cfg.data, libraries=self.cfg.libraries, port=0))
        self.assertIs(svc.settings()["requests"]["fetch"], False)
        self.assertIs(self.svc.settings()["requests"]["fetch"], True)
        self.assertEqual(self.svc.settings()["requests"]["downloads"], str(self.dl))
        with self.assertRaises(ValueError):
            svc.find_releases("gb", "Lantern Moth")
        self.assertNotIn("SECRET", json.dumps(self.svc.settings()))

    def test_a_fetch_is_for_the_wanted_request(self):
        rid = self.svc.want({"system": "gb", "title": "Lantern Moth", "qid": "Q300"})["id"]
        found = self.svc.find_releases("gb", "Lantern Moth")
        with self.assertRaises(ValueError):  # a request id that is not waiting
            self.svc.request({"token": found[0]["token"], "title": "Lantern Moth", "id": rid + 99})
        self.assertEqual(self.svc.request({"token": found[0]["token"], "title": "Lantern Moth", "id": rid})["id"], rid)
        r = self.svc.store.one("SELECT state, nzo_id, release, qid FROM requests WHERE id=?", (rid,))
        self.assertEqual((r["state"], r["nzo_id"], r["qid"]), ("downloading", "nzo1", "Q300"))
        self.assertEqual(r["release"], "Game Boy - Lantern Moth (World)")
        self.assertEqual(self.svc.store.one("SELECT COUNT(*) AS n FROM requests")["n"], 1)
        self.assertEqual(self.svc.want({"system": "gb", "title": "Lantern Moth", "qid": "Q300"}),
                         {"id": rid, "state": "downloading", "already": True, "fetchable": True})
        self.assertTrue(self.svc.requests()[0]["fetchable"])


class WantTest(unittest.TestCase):
    """Requests with no Prowlarr or SABnzbd: a list of the games you want."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        self.root = root
        self.svc = Service(Config(data=root / "data", libraries=[Library("lib", root / "lib")], port=0))
        library.save(self.svc.store, "lib", root / "lib")
        self.said = []
        self.svc.notify = self.said.append

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_game_is_wanted_without_any_downloader(self):
        out = self.svc.want({"system": "gb", "title": "  Lantern   Moth ", "qid": "Q300"})
        self.assertEqual(out["state"], "wanted")
        r = self.svc.requests()[0]
        self.assertEqual((r["title"], r["state"], r["qid"], r["fetchable"]), ("Lantern Moth", "wanted", "Q300", False))
        self.assertEqual(self.said, ["Requested **Lantern Moth** (Game Boy)."])
        again = self.svc.want({"system": "gb", "title": "lantern moth", "qid": "Q300"})
        self.assertEqual((again["id"], again["already"]), (out["id"], True))
        self.assertEqual(len(self.svc.requests()), 1)
        self.assertEqual(self.svc.want({"system": "nes", "title": "Lantern Moth", "qid": "Q300"})["state"], "wanted")
        for bad in ({"system": "", "title": "X game"}, {"system": "gb", "title": "x"},
                    {"system": "gb", "title": "Lantern Moth", "qid": "300"}):
            with self.assertRaises(ValueError):
                self.svc.want(bad)
        with self.assertRaises(ValueError):  # fetching needs Prowlarr and SABnzbd
            self.svc.find_releases("gb", "Lantern Moth")
        # Folder systems can be wanted; DOS games can be fetched too, kept packed.
        self.assertEqual(self.svc.want({"system": "dos", "title": "Cave Crawler"})["state"], "wanted")
        self.assertTrue(next(s for s in self.svc.requestable_systems() if s["id"] == "dos")["fetch"])

    def dumped_catalogue(self):
        """Game Boy and NES lists whose dumps have been read: Q300 dumped on the Game Boy, Q301 on
        neither, Q302 on a system whose dumps don't decide (NULL), Q303 on the NES only, Q304 nowhere."""
        st = self.svc.store
        st.many("INSERT INTO catalog(system, qid, label, aliases, links, dumped) VALUES(?, ?, ?, '[]', ?, ?)",
                [("gb", "Q300", "Lantern Moth", 50, 1), ("gb", "Q301", "Moth Two", 40, 0),
                 ("gb", "Q302", "Moth Three", 30, None), ("gb", "Q303", "Moth Four", 20, 0),
                 ("nes", "Q303", "Moth Four", 20, 1), ("gb", "Q304", "Moth Five", 10, 0),
                 ("nes", "Q304", "Moth Five", 10, 0)])
        st.many("INSERT INTO catalog_state(system, fetched_at, count) VALUES(?, 1, 5)", [("gb",), ("nes",)])

    def test_missing_lists_games_no_dump_backs_apart(self):
        self.dumped_catalogue()
        qids = lambda d: [(g["qid"], g["system"]) for g in d["games"]]
        self.assertEqual(qids(self.svc.missing("gb", sort="known")), [("Q300", "gb"), ("Q302", "gb")])
        no = self.svc.missing("gb", sort="known", nodump=True)
        self.assertEqual((qids(no), no["total"]), ([("Q301", "gb"), ("Q303", "gb"), ("Q304", "gb")], 3))
        self.assertEqual({g["dumped"] for g in no["games"]}, {0})
        # Across systems a game is in one group or the other: Moth Four is the NES's to find.
        self.assertEqual(qids(self.svc.missing(sort="known")), [("Q300", "gb"), ("Q302", "gb"), ("Q303", "nes")])
        self.assertEqual([q for q, _ in qids(self.svc.missing(sort="known", nodump=True))], ["Q301", "Q304"])
        self.assertEqual(self.svc.missing_counts(), {"gb": 2, "nes": 1})
        self.assertEqual(self.svc.item("gb", "Q301")["dumped"], 0)
        self.assertEqual(self.svc.item("nes", "Q303")["dumped"], 1)

    def test_a_game_no_dump_backs_is_not_requested(self):
        self.dumped_catalogue()
        st = self.svc.store
        st.run("INSERT INTO requests(system, title, qid, state, created_at, updated_at) "
               "VALUES('gb', 'Moth Five', 'Q304', 'wanted', 0, 0)")
        with self.assertRaises(ValueError) as e:
            self.svc.want({"system": "gb", "title": "Moth Two", "qid": "Q301"})
        self.assertIn("No dump of Moth Two is known for the Game Boy", str(e.exception))
        self.assertTrue(self.svc.want({"system": "gb", "title": "Moth Five", "qid": "Q304"})["already"])  # left alone
        self.assertEqual(self.svc.want({"system": "nes", "title": "Moth Four", "qid": "Q303"})["state"], "wanted")
        self.assertEqual(self.svc.want({"system": "gb", "title": "Moth Three", "qid": "Q302"})["state"], "wanted")
        self.assertEqual(self.svc.want({"system": "gb", "title": "Moth Two"})["state"], "wanted")  # by name alone

    def test_owning_a_game_counts_by_the_dumps_game(self):
        """A copy matched to the item the dumps joined owns their broader item there, and the other way
        round: Tetris for the NES and Tetris are one game on the NES."""
        st = self.svc.store
        st.many("INSERT INTO catalog(system, qid, label, aliases, links, dumped) VALUES('gb', ?, ?, '[]', ?, 1)",
                [("Q310", "Comet Garden for Game Boy", 5), ("Q311", "Comet Garden", 50), ("Q312", "Other", 1)])
        st.run("INSERT INTO catalog_state(system, fetched_at, count) VALUES('gb', 1, 3)")
        st.run("INSERT INTO titles(system, grp, name, sort_name, qid, work_qid, seen_at) "
               "VALUES('gb', 'comet', 'Comet Garden', 'comet garden', 'Q310', 'Q311', 0)")
        missing = lambda: sorted(g["qid"] for g in self.svc.missing("gb")["games"])
        self.assertEqual(missing(), ["Q310", "Q311", "Q312"])
        history.pin(st, "lib/gb/Comet Garden (World).gb", "Q310")
        self.assertEqual(missing(), ["Q312"])
        history.pin(st, "lib/gb/Comet Garden (World).gb", "Q311")
        self.assertEqual(missing(), ["Q312"])

    def test_a_game_you_have_is_not_wanted(self):
        with self.assertRaises(ValueError):
            self.svc.want({"system": "gb", "title": "The Orbit"})

    def test_wanted_games_are_done_once_they_turn_up(self):
        by_name = self.svc.want({"system": "gb", "title": "Lantern Moth"})["id"]
        by_item = self.svc.want({"system": "gb", "title": "Moth of Lanterns", "qid": "Q300"})["id"]
        other = self.svc.want({"system": "nes", "title": "Lantern Moth"})["id"]
        self.assertEqual(self.svc.settle_wanted(), 0)
        (self.root / "lib" / "gb" / "Lantern Moth (USA).gb").write_bytes(b"\0" * 64)
        library.save(self.svc.store, "lib", self.root / "lib")
        key = "lib/gb/Lantern Moth (USA).gb"
        history.pin(self.svc.store, key, "Q300")
        self.assertEqual(self.svc.settle_wanted(), 2)
        for rid in (by_name, by_item):
            r = self.svc.store.one("SELECT state, game_key, detail FROM requests WHERE id=?", (rid,))
            self.assertEqual((r["state"], r["game_key"], r["detail"]), ("done", key, "Arrived in the library"))
        self.assertEqual(self.svc.store.one("SELECT state FROM requests WHERE id=?", (other,))["state"], "wanted")
        self.assertIn("**Lantern Moth** (Game Boy) is in the library.", self.said)
        self.assertEqual(self.svc.settle_wanted(), 0)

    def test_a_wanted_game_goes_to_its_device_when_it_arrives(self):
        device = self.svc.save_device({"name": "Pocket", "host": "192.0.2.10"})["id"]
        self.svc.want({"system": "gb", "title": "Lantern Moth", "device": device})
        sent = []
        self.svc.send = lambda key, device_id: sent.append((key, device_id))
        (self.root / "lib" / "gb" / "Lantern Moth (USA).gb").write_bytes(b"\0" * 64)
        library.save(self.svc.store, "lib", self.root / "lib")
        self.svc.settle_wanted()
        self.assertEqual(sent, [("lib/gb/Lantern Moth (USA).gb", device)])

    def test_name_only_games_show_their_request(self):
        rid = self.svc.want({"system": "gb", "title": "Lantern Moth"})["id"]
        games = [{"qid": None, "name": "Lantern Moth", "system": "gb"},
                 {"qid": None, "name": "Lantern Moth", "system": "nes"}]
        self.svc._add_request_state(games)
        self.assertEqual(games[0]["request"], {"id": rid, "state": "wanted", "progress": 0})
        self.assertIsNone(games[1]["request"])

    def test_removing_a_wanted_game(self):
        rid = self.svc.want({"system": "gb", "title": "Lantern Moth"})["id"]
        self.svc.cancel_request(rid)
        self.assertEqual(self.svc.requests(), [])


if __name__ == "__main__":
    unittest.main()
