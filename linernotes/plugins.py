"""Plugins: Python packages in `<data folder>/plugins/<name>/`, loaded once at start.

A plugin sets ``API = 1`` and defines ``register(host)``; everything it may do goes through the
`Host` it is given (docs/design/plugins.md). The project lists and ships no plugin that obtains
games, and the core never fetches, updates or suggests one: a plugin is a folder its owner put
there.

A plugin that fails to import, asks for an interface this core lacks, or raises in ``register`` is
logged and skipped; one whose hook raises later costs that hook's work and nothing else.
"""

from __future__ import annotations

import importlib.util
import mimetypes
import re
import shutil
import sys
import threading
import time
import traceback
import types
from pathlib import Path

SUPPORTED = {1}  # the interface versions this core offers
NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
ROUTE = re.compile(r"[a-z0-9][a-z0-9_/-]{0,79}")
FILE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}\.(js|css)")
PROGRAM = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,39}")
EVENTS = {"requests.viewed", "close"}
CORE_STATES = {"wanted", "done"}
SAY_AGAIN = 3600  # the same failure of a plugin's hook is logged at most this often
PACKAGE = "linernotes_plugins"


class Upstream(RuntimeError):
    """A program a plugin talks to said no, or could not be reached: the page gets a 502."""


class NoIntro:
    """The No-Intro DATs, by a DAT's name (a system's `systems.get(id).dat`): what a cartridge's
    dump is named, and Retool's clone groups. Falsy when this install reads no DATs."""

    def __init__(self, service):
        self._service = service

    @property
    def _index(self):
        return self._service.dats

    def __bool__(self) -> bool:
        return self._index is not None

    def read(self, path: Path, header: str = "") -> dict:
        """A cartridge file's size and hashes (headerless ones too, given its system's `header`
        parser, `systems.get(id).header`), as `lookup` wants them. Two reads at a time across the
        app, as each can take 96 MB."""
        from . import cartridge
        with self._service._cartridges:
            return cartridge.describe(Path(path), header)

    def lookup(self, dat: str, facts: dict) -> str | None:
        """The No-Intro name of the dump `read` described, or None when the DAT doesn't know it."""
        return self._index.lookup(dat, facts) if self._index is not None and dat else None

    def names(self, dat: str) -> set[str]:
        """Every dump name in the DAT."""
        return set(self._index._for(dat).values()) if self._index is not None and dat else set()

    def clones(self, dat: str):
        """Retool's clone groups for the DAT (clones.Groups), kept in the data folder a while."""
        from . import clones
        svc = self._service
        return clones.load(dat, Path(svc.config.data) / "clonelists", svc.clones_fetch)


class Host:
    """What one plugin is given: the interface, version 1. Registrations take effect only when
    ``register`` returns."""

    def __init__(self, service, name: str, folder: Path):
        # The core itself: not part of the interface (docs/design/plugins.md). Kept for plugins
        # written before the named methods below; a plugin should use those instead.
        self.service = service
        self.name = name
        self.folder = folder
        self.store = service.store
        self.config = service.config
        self._routes: dict[tuple[str, str], callable] = {}
        self._files: dict[str, Path] = {}
        self._script = self._style = None
        self._every: list[list] = []  # [seconds, fn, last]
        self._events: dict[str, list] = {}
        self._requests: dict | None = None
        self._settings = None
        self._needs: list[tuple[tuple[str, ...], str]] = []  # (a program and its stand-ins, what for)

    # -- what a plugin uses -------------------------------------------------------------------

    def setting(self, env: str, key: str = "", default: str = "") -> str:
        """A setting from the environment, else from config.json's `key`."""
        import os
        value = os.environ.get(env) or (self.config.file.get(key) if key else None) or default
        return str(value).strip()

    def log(self, message: str, kind: str | None = None) -> None:
        self.store.log(kind or self.name, message)

    def notify(self, message: str) -> None:
        self.service.notify(message)

    def submit(self, job: str, title: str, work, lane: str | None = None):
        return self.service.jobs.submit(lane or f"plugin:{self.name}", job, title, work)

    def running(self) -> set[str]:
        """The names of the background jobs queued or running now, in every lane."""
        return {j["name"] for j in self.service.jobs.list() if j["state"] in ("queued", "running")}

    @staticmethod
    def md(text: str) -> str:
        """Text safe to drop into a `notify` message: no Markdown, no links."""
        from .app import _md
        return _md(text)

    # -- the library: filing a game, matching and pinning it ----------------------------------

    def rescan(self, system: str, folder: str, library: str | None = None) -> None:
        """Read one system's folder of a library (the first, unless named) again, after a plugin put
        files in it, and match to Wikidata the games in it never matched."""
        from . import history
        from . import library as lib_
        lib = self.config.library(library) if library else (self.config.libraries or [None])[0]
        if lib is None:
            raise KeyError(library or "no library")
        lib_.save(self.store, lib.name, lib.path, folders=[folder])
        history.match_system(self.store, system, only_new=True)

    def pin(self, key: str, qid: str | None) -> None:
        """Hold a library game to this Wikidata item, as the page's "This is the game" does."""
        from . import history
        history.pin(self.store, key, qid)

    def rerank(self) -> dict:
        """Rank every game again (about a second for 30,000), so a new game gets its crest and stamp."""
        return self.service.rerank()

    def read_history(self, systems: list[str]) -> bool:
        """Read these systems' history from Wikimedia, when a contact is set and no reading is under
        way; while background reading is stopped it waits for resume. True when it was started or
        put off, False when nothing was asked for."""
        svc = self.service
        if not svc.contact() or svc.jobs.busy("wiki"):
            return False
        from .app import Paused
        try:
            svc.sync_history(list(systems))
        except Paused:
            svc._restart("history")  # held: its history comes on resume
        return True

    # -- requests -----------------------------------------------------------------------------

    def open_request(self, system: str, title: str, qid: str | None = None,
                     states: tuple[str, ...] | None = None) -> dict | None:
        """The request for this game on this system in one of these states (default: any still
        open): the same Wikidata item, or for one asked for by name alone, the same name."""
        return self.service._open_request(system, title, qid, tuple(states) if states else None)

    def requestable(self, system: str, title: str, qid: str | None = None) -> None:
        """Raise ValueError, with the page's words, when the game can't be asked for on this system:
        no dump of it is known there, or you said it never came out there."""
        self.service._need_dump(system, qid, title)

    def settle_wanted(self) -> int:
        """Close the wanted requests whose games are now in the library, and send each on to its
        device. Returns how many."""
        return self.service.settle_wanted()

    # -- devices ------------------------------------------------------------------------------

    def device(self, device_id: int) -> dict:
        """A device's row. KeyError when there is no such device."""
        return self.service._device(int(device_id))

    def send(self, key: str, device_id: int) -> dict:
        """Queue a library game to go to a device. KeyError when either is gone."""
        return self.service.send(key, int(device_id))

    # -- the No-Intro DATs --------------------------------------------------------------------

    @property
    def nointro(self) -> "NoIntro":
        """The No-Intro DATs this install reads (LINER_NOTES_DATS): falsy when there are none."""
        return NoIntro(self.service)

    # -- what a plugin registers --------------------------------------------------------------

    def route(self, method: str, path: str, fn) -> None:
        method, path = method.upper(), path.strip("/")
        if method not in ("GET", "POST") or not ROUTE.fullmatch(path):
            raise ValueError(f"not a route a plugin can have: {method} {path!r}")
        self._routes[(method, path)] = fn

    def _file(self, file: str) -> Path:
        p = self.folder / file
        if not FILE.fullmatch(file) or not p.is_file():
            raise ValueError(f"no such file in the plugin's folder: {file!r}")
        self._files[file] = p
        return p

    def script(self, file: str) -> None:
        self._file(file)
        self._script = file

    def style(self, file: str) -> None:
        self._file(file)
        self._style = file

    def every(self, seconds: float, fn) -> None:
        self._every.append([float(seconds), fn, 0.0])

    def on(self, event: str, fn) -> None:
        if event not in EVENTS:
            raise ValueError(f"no such event: {event!r}")
        self._events.setdefault(event, []).append(fn)

    def requests(self, states: dict, cancel, fields=None, on=None) -> None:
        """Act on requests: the states this plugin moves its requests through (state -> the page's
        label), how to stop one (`cancel(row)`), what the page needs of each (`fields(row)`), and
        whether it can act now (`on()`)."""
        if not isinstance(states, dict) or not states:
            raise ValueError("requests needs the states it claims")
        bad = set(states) & CORE_STATES
        if bad:
            raise ValueError(f"the core's own states can't be claimed: {sorted(bad)}")
        self._requests = {"states": {str(k): str(v) for k, v in states.items()}, "cancel": cancel,
                          "fields": fields, "on": on}

    def settings(self, fn) -> None:
        self._settings = fn

    def needs(self, program, why: str) -> None:
        """A program this plugin runs, and what for ("unpacking ROM sets"). Settings says so when this
        server lacks it. A tuple names stand-ins, any one of which will do: ("7z", "7zz", "7za")."""
        names = (program,) if isinstance(program, str) else tuple(program)
        if not names or not all(isinstance(n, str) and PROGRAM.fullmatch(n) for n in names):
            raise ValueError(f"not a program's name: {program!r}")
        self._needs.append((names, " ".join(str(why).split())[:120]))

    def _programs(self) -> list[dict]:
        """The programs it said it needs: each {program, why, found}, `program` being the stand-in
        found, else the first named."""
        out = []
        for names, why in self._needs:
            found = next((n for n in names if shutil.which(n)), None)
            out.append({"program": found or names[0], "why": why, "found": bool(found)})
        return out


class Plugins:
    """The loaded plugins and the failed ones, and the core's way into their hooks."""

    def __init__(self, service):
        self.service = service
        self.loaded: dict[str, Host] = {}
        self.about: dict[str, dict] = {}  # name -> {title, version}
        self.failed: dict[str, str] = {}
        self._said: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()

    # -- loading -----------------------------------------------------------------------------

    def load(self, root: Path) -> None:
        if not root.is_dir():
            return
        if PACKAGE not in sys.modules:
            pkg = types.ModuleType(PACKAGE)
            pkg.__path__ = []
            sys.modules[PACKAGE] = pkg
        for folder in sorted(root.iterdir()):
            name = folder.name
            if not NAME.fullmatch(name) or not (folder / "__init__.py").is_file():
                continue
            try:
                self._load_one(name, folder)
            except (Exception, SystemExit) as e:  # a plugin never stops the app
                why = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
                self.failed[name] = why[:300]
                sys.modules.pop(f"{PACKAGE}.{name}", None)
                self.service.store.log("plugins", f"{name} was not loaded: {why[:300]}")
                traceback.print_exc()

    def _load_one(self, name: str, folder: Path) -> None:
        full = f"{PACKAGE}.{name}"
        spec = importlib.util.spec_from_file_location(full, folder / "__init__.py",
                                                      submodule_search_locations=[str(folder)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules[full] = mod
        spec.loader.exec_module(mod)
        api = getattr(mod, "API", None)
        if api not in SUPPORTED:
            raise RuntimeError(f"written for interface {api!r}; this Liner Notes has "
                               f"{', '.join(map(str, sorted(SUPPORTED)))}")
        register = getattr(mod, "register", None)
        if not callable(register):
            raise RuntimeError("it has no register(host)")
        host = Host(self.service, name, folder)
        register(host)
        self.loaded[name] = host
        self.about[name] = {"title": str(getattr(mod, "NAME", "") or name)[:80],
                            "version": str(getattr(mod, "VERSION", "") or "")[:40]}
        self.service.store.log("plugins", f"Loaded {name}" + (
            f" {self.about[name]['version']}" if self.about[name]["version"] else ""))
        for p in host._programs():
            if not p["found"]:
                self.service.store.log("plugins", f"{name} needs {p['program']} for {p['why']}, "
                                       "and this server doesn't have it")

    # -- calling hooks -----------------------------------------------------------------------

    def _failed(self, name: str, what: str, e: BaseException) -> None:
        why = f"{name}: {what} failed: {type(e).__name__}: {e}"[:400]
        now = time.time()
        with self._lock:
            if now - self._said.get((name, why), 0) < SAY_AGAIN:
                return
            self._said[(name, why)] = now
        self.service.store.log("plugins", why)
        traceback.print_exc()

    def emit(self, event: str, *args) -> list:
        out = []
        for name, host in self.loaded.items():
            for fn in host._events.get(event, ()):
                try:
                    out.append(fn(*args))
                except Exception as e:
                    self._failed(name, event, e)
        return out

    def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        for name, host in self.loaded.items():
            for entry in host._every:
                seconds, fn, last = entry
                if now - last < seconds:
                    continue
                entry[2] = now
                try:
                    fn()
                except Exception as e:
                    self._failed(name, "scheduled work", e)

    def close(self, timeout: float) -> bool:
        return all(r is not False for r in self.emit("close", timeout))

    # -- requests ----------------------------------------------------------------------------

    def _handlers(self):
        return [(n, h._requests) for n, h in self.loaded.items() if h._requests]

    def claimed(self) -> dict[str, tuple[str, str]]:
        """state -> (plugin, the page's label), for every state a loaded plugin claims."""
        out = {}
        for name, r in self._handlers():
            for state, label in r["states"].items():
                out.setdefault(state, (name, label))
        return out

    def requests_on(self) -> bool:
        """Whether some plugin can act on requests now."""
        for name, r in self._handlers():
            try:
                if r["on"] is None or r["on"]():
                    return True
            except Exception as e:
                self._failed(name, "requests on", e)
        return False

    def cancel(self, row: dict) -> bool:
        """Hand a request in a claimed state to its plugin. False when no loaded plugin claims it."""
        owner = self.claimed().get(row["state"])
        if not owner:
            return False
        self.loaded[owner[0]]._requests["cancel"](row)
        return True

    def fields(self, row: dict) -> dict:
        """What each plugin adds to a request for the page, by plugin, and the state's label."""
        ext = {}
        for name, r in self._handlers():
            if not r["fields"]:
                continue
            try:
                got = r["fields"](row)
            except Exception as e:
                self._failed(name, "request fields", e)
                continue
            if got:
                ext[name] = got
        return ext

    # -- the page ----------------------------------------------------------------------------

    def view(self) -> dict:
        """For /api/settings: the loaded plugins, with their page files and Settings summary, and
        the ones that failed."""
        out = []
        for name, host in self.loaded.items():
            info = None
            if host._settings:
                try:
                    info = host._settings()
                except Exception as e:
                    self._failed(name, "settings", e)
            base = f"/api/plugins/{name}/"
            out.append({"name": name, **self.about[name],
                        "script": base + host._script if host._script else None,
                        "style": base + host._style if host._style else None,
                        "settings": info, "needs": host._programs()})
        return {"plugins": out, "plugins_failed": [{"name": n, "why": w} for n, w in self.failed.items()]}

    def handle(self, method: str, name: str, path: str, args: dict):
        """A request to /api/plugins/<name>/<path>: ("file", bytes, content type) for its page
        files, else ("json", answer). KeyError when there is no such plugin or route."""
        host = self.loaded.get(name)
        if host is None:
            raise KeyError(name)
        path = path.strip("/")
        if method == "GET" and path in (host._script, host._style):
            p = host._files[path]
            ctype = (mimetypes.guess_type(p.name)[0] or "text/plain") + "; charset=utf-8"
            return "file", p.read_bytes(), ctype
        fn = host._routes.get((method, path))
        if fn is None:
            raise KeyError(path)
        return "json", fn(args)


def load(service) -> Plugins:
    plugins = Plugins(service)
    plugins.load(Path(service.config.data) / "plugins")
    return plugins
