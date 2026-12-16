import json
import tempfile
import textwrap
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import offline  # noqa: F401  (before any Service: no network, no folder removed under a job)
from linernotes import plugins
from linernotes.app import Service
from linernotes.config import Config, Library
from linernotes.web import server
from test_library import make_library

# A plugin that claims one request state, answers two routes, serves its page files, works on the
# schedule, and says on Settings what it has seen.
GOOD = '''
API = 1
NAME = "Example"
VERSION = "0.1"
seen = []


def register(host):
    from . import helper
    host.requests(states={"working": "working on it"}, cancel=lambda r: seen.append(("cancel", r["id"])),
                  fields=lambda r: {"system": r["system"], "n": helper.N}, on=lambda: True)
    host.route("GET", "hello", lambda q: {"hello": q.get("who", "")})
    host.route("POST", "work", work)
    host.route("POST", "boom", lambda b: (_ for _ in ()).throw(RuntimeError("boom")))
    host.route("POST", "refuse", lambda b: (_ for _ in ()).throw(ValueError("Not that one.")))
    host.route("POST", "upstream", lambda b: (_ for _ in ()).throw(host_upstream()))
    host.every(0, lambda: seen.append("tick"))
    host.on("requests.viewed", lambda: seen.append("viewed"))
    host.on("close", lambda timeout: True)
    host.settings(lambda: {"seen": len(seen), "setting": host.setting("LN_TEST_EXAMPLE", "example", "none")})
    host.script("ui.js")
    host.style("ui.css")
    global HOST
    HOST = host


def host_upstream():
    from linernotes.plugins import Upstream
    return Upstream("The other program said no.")


def work(body):
    HOST.store.run("UPDATE requests SET state='working', detail='On it', progress=40 WHERE id=?",
                   (int(body["id"]),))
    HOST.log("Working on a request")
    return {"ok": True}
'''


def plugin(root: Path, name: str, init: str, **files: str) -> Path:
    folder = root / "plugins" / name
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text(textwrap.dedent(init))
    for fname, text in files.items():
        (folder / fname.replace("_dot_", ".")).write_text(text)
    return folder


class PluginsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        make_library(self.root / "lib")
        self.cfg = Config(data=self.root / "data", libraries=[Library("lib", self.root / "lib")], port=0,
                          file={"example": "from the file"})

    def tearDown(self):
        self.tmp.cleanup()

    def service(self) -> Service:
        return Service(self.cfg)

    def good(self, name="example"):
        return plugin(self.root / "data", name, GOOD, helper_dot_py="N = 7\n",
                      ui_dot_js="window.LinerNotes.register('example', {});\n", ui_dot_css=".x { color: red; }\n")

    def test_no_plugins_folder_changes_nothing(self):
        svc = self.service()
        self.assertEqual((svc.plugins.loaded, svc.plugins.failed), ({}, {}))
        self.assertEqual(svc.settings()["plugins"], [])
        self.assertEqual(svc.badges()["requests"], 0)

    def test_a_good_plugin_loads_and_shows_on_settings(self):
        self.good()
        svc = self.service()
        self.assertEqual(list(svc.plugins.loaded), ["example"])
        s = svc.settings()
        self.assertEqual(s["plugins"], [{"name": "example", "title": "Example", "version": "0.1",
                                         "script": "/api/plugins/example/ui.js",
                                         "style": "/api/plugins/example/ui.css",
                                         "settings": {"seen": 0, "setting": "from the file"},
                                         "needs": []}])
        self.assertEqual(s["plugins_failed"], [])
        self.assertTrue(svc.mode()["request"])
        self.assertIn("Loaded example 0.1", [r["message"] for r in svc.store.all("SELECT message FROM events")])

    def test_broken_plugins_are_logged_and_skipped(self):
        data = self.root / "data"
        plugin(data, "a_syntax", "API = 1\ndef register(host:\n")
        plugin(data, "b_version", "API = 99\ndef register(host): pass\n")
        plugin(data, "c_raises", "API = 1\ndef register(host):\n    host.route('GET', 'x', dict)\n    raise RuntimeError('no')\n")
        plugin(data, "d_exits", "API = 1\nimport sys\nsys.exit(3)\n")
        plugin(data, "e_bad_hook", "API = 1\ndef register(host):\n    host.on('nonsense', print)\n")
        plugin(data, "f_core_state", "API = 1\ndef register(host):\n    host.requests({'done': 'x'}, cancel=print)\n")
        (data / "plugins" / "Not-A-Name").mkdir()
        (data / "plugins" / "loose.py").write_text("raise SystemExit")
        self.good("g_good")
        svc = self.service()
        self.assertEqual(list(svc.plugins.loaded), ["g_good"])
        self.assertEqual(sorted(svc.plugins.failed), ["a_syntax", "b_version", "c_raises", "d_exits",
                                                      "e_bad_hook", "f_core_state"])
        self.assertIn("interface 99", svc.plugins.failed["b_version"])
        # Registrations from a register that raised are dropped whole.
        with self.assertRaises(KeyError):
            svc.plugins.handle("GET", "c_raises", "x", {})
        logged = [r["message"] for r in svc.store.all("SELECT message FROM events WHERE kind='plugins'")]
        self.assertTrue(any(m.startswith("c_raises was not loaded: RuntimeError: no") for m in logged))
        self.assertEqual({p["name"] for p in svc.settings()["plugins_failed"]}, set(svc.plugins.failed))

    def test_hooks_that_raise_cost_only_their_own_work(self):
        plugin(self.root / "data", "flaky", """
            API = 1
            def register(host):
                host.requests({"busy": "busy"}, cancel=print, fields=lambda r: 1 / 0, on=lambda: 1 / 0)
                host.every(0, lambda: 1 / 0)
                host.on("requests.viewed", lambda: 1 / 0)
                host.settings(lambda: 1 / 0)
            """)
        svc = self.service()
        svc.plugins.tick()
        svc.plugins.tick()  # the same failure is logged once an hour
        self.assertEqual(svc.requests(), [])
        self.assertFalse(svc.plugins.requests_on())
        self.assertEqual(svc.settings()["plugins"][0]["settings"], None)
        logged = [r["message"] for r in svc.store.all("SELECT message FROM events WHERE kind='plugins'")]
        self.assertEqual(sum("scheduled work failed" in m for m in logged), 1)

    def test_requests_in_a_claimed_state_belong_to_their_plugin(self):
        self.good()
        svc = self.service()
        mod = svc.plugins.loaded["example"]
        rid = svc.want({"system": "gb", "title": "Orbit Relay"})["id"]
        svc.plugins.handle("POST", "example", "work", {"id": rid})
        row = svc.requests()[0]
        self.assertEqual((row["state"], row["label"], row["progress"], row["detail"]),
                         ("working", "working on it", 40, "On it"))
        self.assertEqual(row["ext"], {"example": {"system": "gb", "n": 7}})
        self.assertEqual(svc.badges()["requests"], 1)
        settle = svc.settle_wanted()  # never settled while a plugin works on it
        self.assertEqual(settle, 0)
        # Remove hands it to the plugin, which decides what becomes of it.
        svc.cancel_request(rid)
        seen = __import__("sys").modules["linernotes_plugins.example"].seen
        self.assertIn(("cancel", rid), seen)
        self.assertIn("viewed", seen)
        self.assertEqual(svc.store.one("SELECT state FROM requests WHERE id=?", (rid,))["state"], "working")
        self.assertTrue(mod)

    def test_a_request_whose_plugin_is_gone_is_wanted_again(self):
        svc = self.service()
        rid = svc.want({"system": "gb", "title": "Orbit Relay"})["id"]
        svc.store.run("UPDATE requests SET state='downloading', progress=30, detail='Half way' WHERE id=?", (rid,))
        row = svc.requests()[0]
        self.assertEqual((row["state"], row["detail"]), ("wanted", "Half way"))
        self.assertEqual(svc.badges()["requests"], 0)
        svc.cancel_request(rid)  # back on the list as wanted, not deleted
        self.assertEqual(svc.store.one("SELECT state FROM requests WHERE id=?", (rid,))["state"], "wanted")
        svc.cancel_request(rid)
        self.assertIsNone(svc.store.one("SELECT 1 AS x FROM requests WHERE id=?", (rid,)))

    def test_the_schedule_runs_plugin_work_and_close_asks_it(self):
        self.good()
        svc = self.service()
        svc.plugins.tick()
        self.assertIn("tick", __import__("sys").modules["linernotes_plugins.example"].seen)
        self.assertTrue(svc.close())

    def test_named_host_methods_file_match_and_send(self):
        """What a plugin that files games reaches for, named on the host, so it never needs the
        core's Service (host.service) itself."""
        import zlib
        from linernotes import library, systems
        rom = bytes(range(256)) * 4
        dats = self.root / "dats"
        dats.mkdir()
        (dats / "Nintendo - Game Boy.dat").write_text(
            '<?xml version="1.0"?><datafile><game name="Lantern Moth (World)">'
            f'<rom name="Lantern Moth (World).gb" size="{len(rom)}" crc="{zlib.crc32(rom):08x}"/>'
            '</game></datafile>')
        self.cfg.dats = dats
        svc = self.service()
        host = plugins.Host(svc, "x", self.root)
        library.save(svc.store, "lib", self.root / "lib")

        # The No-Intro DATs: a cartridge read and named, and every name the DAT holds.
        gb = systems.get("gb")
        p = self.root / "lib" / "gb" / "Lantern Moth (World).gb"
        p.write_bytes(rom)
        self.assertTrue(host.nointro)
        self.assertEqual(host.nointro.lookup(gb.dat, host.nointro.read(p, gb.header)), "Lantern Moth (World)")
        self.assertEqual(host.nointro.names(gb.dat), {"Lantern Moth (World)"})
        self.assertIsNone(host.nointro.lookup(gb.dat, host.nointro.read(self.root / "lib" / "gb" / "notes.txt")))

        def offline(*_a, **_k):
            raise OSError("offline")
        svc.clones_fetch = offline  # the core's own fetch, which tests swap, is the one it uses
        with self.assertRaises(OSError):
            host.nointro.clones(gb.dat)

        # Filed into the library: its folder read again, then pinned to the item asked for.
        key = "lib/gb/Lantern Moth (World).gb"
        self.assertIsNone(svc.store.one("SELECT 1 AS x FROM games WHERE key=?", (key,)))
        host.rescan("gb", "gb")
        self.assertTrue(svc.store.one("SELECT 1 AS x FROM games WHERE key=?", (key,)))
        host.pin(key, "Q42")
        self.assertEqual(svc.store.one("SELECT qid, method FROM matches WHERE key=?", (key,)),
                         {"qid": "Q42", "method": "pinned"})
        with self.assertRaises(KeyError):
            host.rescan("gb", "gb", library="elsewhere")
        self.assertIsInstance(host.rerank(), dict)

        # Requests: an open one found by name, a game you can ask for, and wanted ones settled.
        rid = svc.want({"system": "gb", "title": "Tin Knight"})["id"]
        self.assertEqual(host.open_request("gb", "tin knight")["id"], rid)
        self.assertIsNone(host.open_request("gb", "Tin Knight", states=("done",)))
        host.requestable("gb", "Tin Knight")  # asked for by name alone: always
        self.assertEqual(host.settle_wanted(), 0)

        # Devices, background work and Discord's words.
        with self.assertRaises(KeyError):
            host.device(99)
        with self.assertRaises(KeyError):
            host.send(key, 99)
        self.assertFalse(host.read_history(["gb"]))  # no contact set: nothing asked of Wikimedia
        gate = threading.Event()
        host.submit("x:hold", "Holding", lambda job: gate.wait(10))
        self.assertIn("x:hold", host.running())
        gate.set()
        self.assertEqual(host.md("*Moth* [x](y)"), r"\*Moth\* \[x\]\(y\)")

        # Without DATs the index is there, and empty.
        self.cfg.dats = None
        bare = plugins.Host(self.service(), "x", self.root).nointro
        self.assertFalse(bare)
        self.assertEqual((bare.lookup(gb.dat, {"size": 1, "crc32": "00"}), bare.names(gb.dat)), (None, set()))

    def test_a_plugin_says_which_programs_it_needs(self):
        import os
        import stat
        bin_ = self.root / "bin"
        bin_.mkdir()
        tool = bin_ / "lnfake7zz"
        tool.write_text("#!/bin/sh\n")
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
        plugin(self.root / "data", "tools", """
            API = 1
            def register(host):
                host.needs("lnfakeinno", "unpacking Windows installers")
                host.needs(("lnfake7z", "lnfake7zz"), "unpacking   sets")
            """)
        plugin(self.root / "data", "wrong", "API = 1\ndef register(host):\n    host.needs('rm -rf /', 'x')\n")
        was = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{bin_}{os.pathsep}{was}"
        try:
            svc = self.service()
            needs = svc.settings()["plugins"][0]["needs"]
        finally:
            os.environ["PATH"] = was
        self.assertEqual(needs, [{"program": "lnfakeinno", "why": "unpacking Windows installers", "found": False},
                                 {"program": "lnfake7zz", "why": "unpacking sets", "found": True}])
        self.assertIn("wrong", svc.plugins.failed)
        logged = [r["message"] for r in svc.store.all("SELECT message FROM events WHERE kind='plugins'")]
        self.assertIn("tools needs lnfakeinno for unpacking Windows installers, and this server doesn't have it",
                      logged)
        self.assertFalse(any("lnfake7z" in m for m in logged))

    def test_a_plugin_cannot_serve_what_it_did_not_name(self):
        folder = self.good()
        svc = self.service()
        (folder / "secret.js").write_text("x")
        for path in ("secret.js", "../ui.js", "__init__.py", "helper.py"):
            with self.assertRaises(KeyError):
                svc.plugins.handle("GET", "example", path, {})
        host = plugins.Host(svc, "x", folder)
        for bad in ("../../etc/passwd.js", "nope.js", "helper.py"):
            with self.assertRaises(ValueError):
                host.script(bad)


class PluginServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        make_library(root / "lib")
        plugin(root / "data", "example", GOOD, helper_dot_py="N = 7\n",
               ui_dot_js="window.LinerNotes.register('example', {});\n", ui_dot_css=".x { color: red; }\n")
        self.cfg = Config(data=root / "data", libraries=[Library("lib", root / "lib")], host="127.0.0.1", port=0)
        self.svc = Service(self.cfg)
        server.Handler.service = self.svc
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None):
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(self.base + path, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read(), e.headers.get("Content-Type", "")

    def test_routes_and_page_files(self):
        status, body, _ = self.call("/api/plugins/example/hello?who=you")
        self.assertEqual((status, json.loads(body)), (200, {"hello": "you"}))
        status, body, ctype = self.call("/api/plugins/example/ui.js")
        self.assertEqual((status, ctype.split(";")[0]), (200, "text/javascript"))
        self.assertIn(b"LinerNotes.register", body)
        self.assertEqual(self.call("/api/plugins/example/ui.css")[2].split(";")[0], "text/css")
        self.assertEqual(self.call("/api/plugins/example/helper.py")[0], 404)
        self.assertEqual(self.call("/api/plugins/nobody/hello")[0], 404)
        self.assertEqual(self.call("/api/plugins/example/nothing", {})[0], 404)
        self.assertEqual(self.call("/api/plugins/example/refuse", {})[:1], (400,))
        self.assertEqual(json.loads(self.call("/api/plugins/example/refuse", {})[1])["error"], "Not that one.")
        self.assertEqual(self.call("/api/plugins/example/upstream", {})[0], 502)
        self.assertEqual(self.call("/api/plugins/example/boom", {})[0], 500)
        # The page's own API is still there beside it.
        self.assertEqual(self.call("/health")[0], 200)
        self.assertEqual(self.call("/api/requests")[0], 200)


class PageHooksTest(unittest.TestCase):
    """The page loads each plugin's files once and calls its hooks, wrapped."""

    JS = Path(server.__file__).parent / "static" / "app.js"

    def setUp(self):
        import shutil
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        self.src = self.JS.read_text()

    def piece(self, start):
        i = self.src.index(start)
        return self.src[i:self.src.index("\n}\n", i) + 3]

    def test_scripts_load_once_and_broken_hooks_are_skipped(self):
        i = self.src.index("let pluginsAsked = false;")
        load = self.src[i:self.src.index("\n}\n", i) + 3]
        code = """
const added = [];
globalThis.document = { head: { append: (el) => added.push(el) } };
globalThis.console.error = () => {};
const h = (tag, attrs) => ({ tag, ...attrs });
const PLUGINS = new Map();
""" + load + self.piece("function pluginHooks(") + self.piece("function pluginCall(") + \
            self.piece("function pluginOne(") + self.piece("function pluginAll(") + """
const s = { plugins: [{ name: "a", script: "/api/plugins/a/ui.js", style: "/api/plugins/a/ui.css" }, { name: "b", script: null, style: null }] };
loadPlugins(s); loadPlugins(s);
PLUGINS.set("a", { requestActions: () => [null, "x", false], requestState: () => { throw new Error("no"); } });
PLUGINS.set("b", { requestActions: () => "y", requestState: () => ({ label: "b's" }) });
console.log(JSON.stringify({ added: added.map((e) => e.src || e.href), all: pluginAll("requestActions"),
  one: pluginOne("requestState").label, none: pluginAll("settings") }));
"""
        self.assertEqual(self.node(code), {"added": ["/api/plugins/a/ui.css", "/api/plugins/a/ui.js"],
                                           "all": ["x", "y"], "one": "b's", "none": []})

    def node(self, code):
        import subprocess
        out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_settings_shows_a_missing_program_under_its_plugin(self):
        code = """
const h = (tag, attrs, ...kids) => ({ tag, cls: attrs.class || "", kids: kids.flat(9).filter((k) => k != null) });
const text = (n) => typeof n === "string" ? n : n.kids.map(text).join("");
const PLUGINS = new Map();
""" + self.piece("function pluginsPanel(") + """
const panel = pluginsPanel({ plugins: [{ name: "a", title: "A", needs: [
  { program: "innoextract", why: "taking DOS games out of their installers", found: false },
  { program: "7z", why: "unpacking sets", found: true }] }] });
const notes = [];
const walk = (n) => { if (typeof n !== "string") { if (n.cls === "note") notes.push(text(n)); n.kids.forEach(walk); } };
walk(panel);
console.log(JSON.stringify(notes));
"""
        self.assertEqual(self.node(code), ["This server doesn't have innoextract, which it uses for taking DOS "
                                           "games out of their installers."])


if __name__ == "__main__":
    unittest.main()
