"""The service: what the web page asks for, and the work behind it."""

from __future__ import annotations

import calendar
import collections
import datetime as dt
import difflib
import functools
import hashlib
import itertools
import json
import math
import os
import random
import re
import secrets
import shutil
import threading
import time
import urllib.parse
import urllib.request
import zlib
from pathlib import Path, PurePosixPath

from . import (adult, art, bands, boxart, cartridge, clones, copies, corrections, dat, devices, dumps, follow, further, gamelists, gems, history, igdb, igdb_hint,
               engines, fits, frames, library, machines, making, plugins, screens, sounds, techniques, match, names, needs, newitem, pieces, pressing, ranking, series, spotlight, storage, studios, systems,
               tosec, welcome, years)
from .config import Config
from .jobs import Runner
from .store import Store
from .wiki import client as wclient
from .wiki import wikidata, wikipedia

# A request's states. Wanted: on the list; done: the game is in the library. A plugin may move a
# request through states of its own while it works on it (plugins.py); failed and cancelled are
# from before 2026-12-13 and read as closed.
CLOSED_REQUEST = ("done", "failed", "cancelled")

FACT_ORDER = list(wikidata.FACTS)
ART_EVERY = 3600  # how often the schedule looks for pictures to fill in the background
ART_FIRST = 600  # and how long after a start it first looks
EXAMPLE_CONTACT = "you@example.org"  # the contact screen's placeholder, in the User-Agent it shows
WRITE_EVERY = 600  # how often the schedule looks for pictures and history to write into the library
WRITE_FIRST = 300  # and how long after a start it first looks
AHEAD_EVERY = 60  # seconds between reads ahead of the database while somebody uses the page
PEOPLE = {"P170", "P287", "P57", "P162", "P943", "P86"}
COMPANIES = {"P178", "P123"}
# Computers whose games MyAbandonware lists (its platform menu, checked 2026-12-14): their pages
# link to its search.
NOW_LANE = "wiki-now"  # reads a person is waiting on; see jobs.py
OPEN_AGAIN = 15 * 60  # a page-open read that left something missing is not retried sooner
CONTACT_MAX = 200  # characters in the Wikimedia contact
OPEN_QUEUED = 3  # page-open reads kept waiting; older ones are for pages long since left
DISK_FRESH = 300  # the pictures' room on disk is counted again at most this often, unless one changes
FORGET_WAITS = 30.0  # how long forgetting pictures waits for a stopped hidden gems round to end
STORIES_EVERY = 600  # the Timeline's year stories are kept this long while a sync changes what they read
MACHINES_EVERY = 3600  # how often the schedule looks for machines due a reading (machines.py)
GEMS_EVERY = 600  # how often the schedule looks for hidden gems to search for or warm (gems.py)
NAMES_EVERY = 3600  # how often the schedule looks for game names due a reading (names.py)
NEEDS_EVERY = 3600  # how often the schedule looks for MAME's and Wikipedia's input facts due a reading
DAY_SHELF = 60  # cards on Discover's shelf of the games released on this day
SPOT_CREDITS = 4  # credits under the spotlight's story
SLEEVE_CREDITS = 5  # credits in the wide spotlight's side panel
SPOT_STORY = 1600  # characters of the article's lead the wide spotlight may set in columns
SPOT_PLACES = 4
CARTRIDGE_ROUND = 300  # cartridge headers read per background round
# The background reading of cartridges keeps out of the way of the library's own use and its pages: it
# rests after each file at least this long, and three times as long as the file took to read ...
CARTRIDGE_REST = 0.05
CARTRIDGE_SHARE = 0.25
CARTRIDGE_REST_ACTIVE = 1.0  # ... and this long while someone uses the page (wclient.ACTIVE_FOR)
FOLDER_FILE_MAX = 16 * 1024 * 1024  # the files hashed in a game's folder (_folder_facts): each at most this,
FOLDER_MAX = 64 * 1024 * 1024  # this in all,
FOLDER_FILES = 64  # and this many
FRAMES_HASH_NOW = 16 * 1024 * 1024  # a game page hashes a file this size or smaller itself (_frames)
CARTRIDGE_READING = 3  # raised when what is read of a file changes, to read the files it left out again
BANDS_CARDS_FOR = 300  # seconds the story bands' cards are kept while nothing they show changes  # regions in the wide spotlight's release dates
WARM_TRIES = 3  # games setup's warm-up reads, best known first, until one is ready for the spotlight
# The background work "Stop for now" holds, by lane: the history sync, the daily read of the games
# on this day, the spotlight's warm-up after setup, the picture fill, writing into the library and the
# hidden gems' search and warm-up. Reads a person waits on (NOW_LANE, pins, searches, pictures fetched
# on view) never stop.
BACKGROUND = {"wiki": ("history", "today", "spotlight"), "art": ("pictures",), "gems": ("gems",),
              "names": ("names", "pressing"), "needs": ("needs",), "write": ("write",),
              "cartridges": ("cartridges",), "years": ("years",), "machines": ("machines",),
              "engines": ("engines",), "studios": ("studios",)}


class Paused(ValueError):
    """Background reading and pictures are stopped for now; nothing new starts until they resume."""

    def __init__(self):
        super().__init__("Background reading is stopped for now. Resume it under Settings first.")


class Service:
    def __init__(self, config: Config, store: Store | None = None, knulli=None):
        self.config = config
        self.store = store or Store(config.db)
        self.store.frames = config.data / "frames"
        welcome.settle(self.store)  # before anything is read: an install in use never sees the welcome
        names.settle(self.store)  # names read by an older reading of their tags are read again
        history.settle_catalogues(self.store)  # catalogues read by an older query are read again
        history.settle_articles(self.store)  # and articles kept with a box's title are mended
        self._refilled = self._settle_mirror()  # before the page can save one: a new database's corrections
        _frames_dir = self.config.data / "frames"
        if (not self.store.one("SELECT 1 AS x FROM adult LIMIT 1")
                or self.store.setting(adult.FRAMES_SIG) != adult.frames_sig(_frames_dir)):
            adult.rebuild(self.store, _frames_dir)
        was = int(self.store.setting("cartridge_reading", 1) or 1)
        if was < CARTRIDGE_READING:
            if was < 2:  # files too large to read whole were left unhashed: read_cartridges hashes them now
                self.store.run("DELETE FROM cartridge WHERE crc32 IS NULL AND size IS NOT NULL")
            # And so were the computers' games that are folders of files (_folder_facts).
            self.store.run(f"""DELETE FROM cartridge WHERE size IS NULL AND key IN (SELECT key FROM games
                               WHERE system IN ({",".join("?" * len(tosec.PREFIXES))}))""", tuple(tosec.PREFIXES))
            self.store.set_setting("cartridge_reading", CARTRIDGE_READING)
        self.jobs = Runner(self.store)
        self.keys = devices.Keys(config.data)
        self.knulli = knulli or devices.Knulli(self.keys)
        self.dats = dat.Index(config.dats) if config.dats else None
        self._client = None
        self._client_key = None
        self._ahead_at = float("-inf")  # when the database was last read ahead for somebody
        # How box art reaches GitHub; tests swap these for fakes. Every request to GitHub, covers for
        # Discover and pictures for the library alike, takes a turn at one gate.
        self.boxart_fetch = boxart.fetch_json
        self.boxart_bytes = boxart.fetch_bytes
        self.names_fetch = names.fetch_bytes  # libretro-database's files, through the same gate
        self.clones_fetch = names.fetch_bytes  # Retool's clone lists, for set merges
        self.dumps_fetch = names.fetch_bytes  # No-Intro's and Redump's lists and their clone lists (dumps.py)
        self.shared_fetch = corrections.fetch_bytes  # the shared list of corrections on GitHub
        self.pressing_fetch = names.fetch_bytes  # the monthly pressing's index and files (pressing.fetch)
        self.shared_dir = corrections.BUNDLED  # and the copy this version brings
        self.needs_fetch = None  # MAME's machine list, from GitHub (needs.py); tests swap in a fake
        self.manifests = storage.Manifests(self)  # what belongs on a card filled for each device
        self._offline: dict[int, float] = {}  # device -> when a send last found it asleep
        self._fills: dict[str, dict] = {}  # a card being filled from a browser: what it was told to copy
        self.igdb_post = igdb.post  # IGDB's API and Twitch's tokens (igdb.py); tests swap in fakes
        self.igdb_get = igdb.get  # and IGDB's pictures
        self._owned_keys_cache: tuple = (None, set())
        self._search_lines_cache: tuple = (None, ([], collections.Counter()))  # _search_lines
        self._owned_titles_cache: dict[str, tuple] = {}  # system -> (what it was worked out from, title ids)
        self.github = boxart.Gate(on_close=self._github_paused, on_trouble=self._github_trouble,
                                  on_change=lambda state: self.store.set_setting("github_gate", state))
        self.github.restore(self.store.setting("github_gate", {}))  # a 429's pause outlives a restart
        self._save_failing = False  # the data folder refused a picture; said once until one saves
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._cartridges = threading.BoundedSemaphore(2)  # each read can take 96 MB
        self._opened: dict[str, float] = {}  # read_key(qid) -> when opening a page last asked Wikimedia
        self._rank_lock = threading.Lock()
        self._want_lock = threading.Lock()  # one request looked for and made at a time (want)
        self._bands_lock = threading.Lock()  # one telling of the story bands at a time (bands)
        self._pressing_lock = threading.Lock()  # one reading of the pressing at a time (refresh_pressing)
        self._peeked: tuple = (0.0, None, None)  # setup's look at the pressing's index: (when, source, view)
        # "Stop for now" lives only in memory, so the next start clears it. The lock makes stopping
        # and starting background work one step each, so a stop never misses a job just queued and
        # a resume never loses one to a stop. Reentrant: resume starts jobs while it holds it.
        self._background = threading.RLock()
        self._paused = False
        self._held: set[str] = set()  # background jobs a stop put off (BACKGROUND names), for resume
        # Set when the games on this day have been read and want their pictures: a running picture
        # fill makes way for them at its next game, then goes on (``fill_pictures``).
        self._today_due = threading.Event()
        # Goes up each time fetched pictures are forgotten. It is part of the art tag of every
        # picture that may be a fetched one, so a browser never shows a forgotten picture again.
        era = self.store.setting("pictures_era", 0)
        self._era = era if isinstance(era, int) and era > 0 else 0
        self._disk: tuple[float, dict] | None = None  # (when, sizes): the pictures counted on disk
        self._said_missing: set[Path] = set()  # library folders the log has said are missing
        self.plugins = plugins.load(self)  # last: a plugin's register may use any of the above

    # -- settings ----------------------------------------------------------------------

    def contact(self) -> str:
        return (self.store.setting("contact") or self.config.contact or "").strip()

    def settings(self) -> dict:
        return {
            "contact": self.contact(),
            "contact_from_env": bool(self.config.contact and not self.store.setting("contact")),
            "interval": float(self.store.setting("interval", 1.0)),
            "discord": bool(self.store.setting("discord")),
            "auto_library_hours": int(self.store.setting("auto_library_hours", 6)),
            "auto_history": bool(self.store.setting("auto_history", True)),
            "other_languages": self._other_languages(),
            "languages": names.readers(self.store)[0],
            "fan_translations": names.readers(self.store)[1],
            "language_names": names.LANGUAGE_NAMES,
            "first_systems": history.first_systems(self.store),
            "followed_systems": follow.picked(self.store),
            "explore": follow.exploring(self.store),
            "follow": self.follow_choices(),
            "picture_kinds": art.kinds_on(self.store),
            "hide_copies": copies.on(self.store),
            "copies": self.store.one("SELECT COUNT(*) AS n FROM copies WHERE rank > 0")["n"],
            "pieces": self.store.one("SELECT COUNT(*) AS n FROM pieces")["n"],
            "collected": series.hidden(self.store),
            "write_library": gamelists.on(self.store),
            "write_frames": gamelists.frames_on(self.store),
            "old_credits": len(gamelists.old_credits(self.store)),
            "frames_here": bool(frames.systems(self.config.data / "frames")),
            "writable": {l.name: gamelists.writable(l.path) for l in self.config.libraries},
            "igdb": self.igdb_info(),
            "setup_done": welcome.done(self.store),
            "not_interested": self.store.one("SELECT COUNT(*) AS n FROM not_interested")["n"],
            "corrections": self.store.one("SELECT COUNT(*) AS n FROM corrections WHERE source = 'yours'")["n"],
            "adult_content": adult.mode(self.store),
            "adult_count": adult.count(self.store),
            "suggest_systems": self.suggest_systems(),
            "libraries": [{"name": l.name, "path": str(l.path)} for l in self.config.libraries],
            "dats": str(self.config.dats) if self.config.dats else "",
            **self.plugins.view(),
            "sources": self.sources(),
            "version": __import__("linernotes").__version__,
        }

    def update_settings(self, body: dict) -> dict:
        if "setup_done" in body and not isinstance(body["setup_done"], bool):
            raise ValueError("setup_done takes true or false.")
        if "explore" in body and not isinstance(body["explore"], bool):
            raise ValueError("explore takes true or false.")
        if "followed_systems" in body:
            follow.check(body["followed_systems"])
        if "contact" in body:
            c = str(body["contact"] or "").strip()
            if c:
                # It travels in a header, which http.client sends as Latin-1: keep to plain ASCII.
                if len(c) > CONTACT_MAX or not all(" " <= ch <= "~" for ch in c):
                    raise ValueError(f"Keep the contact to plain letters, digits and punctuation (no accents "
                                     f"or other alphabets), at most {CONTACT_MAX} characters.")
                wclient.user_agent(c)  # validates
            self.store.set_setting("contact", c)
            if c and not body.get("during_setup"):
                self._finish_setup()  # a contact saved on Settings: the owner has set up by hand
        if "interval" in body:
            seconds = float(body["interval"])
            if not math.isfinite(seconds):
                raise ValueError("interval takes a number of seconds.")
            self.store.set_setting("interval", max(wclient.MIN_INTERVAL_FLOOR, seconds))
        if "discord" in body:
            url = str(body["discord"] or "").strip()
            if url and not url.startswith(("https://discord.com/api/webhooks/",
                                           "https://discordapp.com/api/webhooks/")):
                raise ValueError("That is not a Discord webhook URL.")
            self.store.set_setting("discord", url)
        if "auto_library_hours" in body:
            self.store.set_setting("auto_library_hours", max(0, int(body["auto_library_hours"])))
        if "auto_history" in body:
            self.store.set_setting("auto_history", bool(body["auto_history"]))
        if "other_languages" in body:
            self.store.set_setting("other_languages", bool(body["other_languages"]))
        if "fan_translations" in body:
            self.store.set_setting("fan_translations", bool(body["fan_translations"]))
        if "languages" in body:
            langs = body["languages"]
            if not isinstance(langs, list) or not langs or not all(x in names.LANGUAGE_NAMES for x in langs):
                raise ValueError("Pick at least one language from the list.")
            self.store.set_setting("languages", list(dict.fromkeys(langs)))
        if isinstance(body.get("suggest"), dict):
            quiet = set(self.store.setting("quiet_systems", []) or [])
            for sid, on in body["suggest"].items():
                if systems.get(str(sid)):
                    (quiet.discard if on else quiet.add)(str(sid))
            self.store.set_setting("quiet_systems", sorted(quiet))
        if "first_systems" in body:
            chosen = body["first_systems"]  # null is refused, as for picture_kinds; [] means no preference
            if not isinstance(chosen, list) or not all(
                    isinstance(s, str) and systems.get(s) for s in chosen):
                raise ValueError("first_systems takes a list of system ids.")
            self.store.set_setting("first_systems", list(dict.fromkeys(chosen)))
        if "explore" in body:  # the setup's choice: "Just explore" (True) or "From my library"
            self.store.set_setting("explore", body["explore"])
        if "followed_systems" in body:  # null is refused; [] follows only the shelf's systems
            before = set(follow.picked(self.store))
            if set(follow.set_picked(self.store, body["followed_systems"])) - before:
                self._explore_soon()
        if "picture_kinds" in body:  # which pictures art.py may fetch: "box", "title", "snap"
            self.store.set_setting("picture_kinds", art.check_kinds(body["picture_kinds"]))
        if "hide_copies" in body:  # one card for a game's copies (copies.py), or one each
            if not isinstance(body["hide_copies"], bool):
                raise ValueError("hide_copies takes true or false.")
            self.store.set_setting("hide_copies", body["hide_copies"])
        if "write_library" in body:
            if not isinstance(body["write_library"], bool):
                raise ValueError("write_library takes true or false.")
            self.store.set_setting("write_library", body["write_library"])
        if "write_frames" in body:  # Picture Disc's frames into the library too: off unless turned on
            if not isinstance(body["write_frames"], bool):
                raise ValueError("write_frames takes true or false.")
            self.store.set_setting("write_frames", body["write_frames"])
            if body["write_frames"]:
                self._write_soon()
        if "igdb_id" in body or "igdb_secret" in body:
            self.set_igdb(str(body.get("igdb_id") or ""), str(body.get("igdb_secret") or ""))
        if "setup_done" in body:
            was = welcome.done(self.store)
            self.store.set_setting("setup_done", body["setup_done"])
            if body["setup_done"] and not was:
                self._setup_finished()
        if body.get("clear_not_interested"):
            self.store.run("DELETE FROM not_interested")
        if "adult_content" in body:
            self.store.set_setting(adult.SETTING, adult.check_mode(body["adult_content"]))
        return self.settings()

    def follow_choices(self) -> dict:
        """Every system that can be followed, for setup's "What to explore" and Settings: a column per
        era (welcome.ERAS), each system with its games on the shelf and whether it is followed, and
        the quick picks (follow.GROUPS)."""
        shelf = {r["system"]: r["n"] for r in self.store.all(
            "SELECT system, COUNT(*) AS n FROM games WHERE hidden = 0 GROUP BY system")}
        picked = set(follow.picked(self.store))
        return {"systems": [{"id": s.id, "name": s.name, "short": welcome.tile_name(s), "year": s.year,
                             "era": welcome.era(s), "games": shelf.get(s.id, 0), "picked": s.id in picked}
                            for s in systems.SYSTEMS if follow.readable(s.id)],
                "eras": [{"id": i, "name": n} for i, n in welcome.ERAS],
                "groups": [{"id": i, "name": n, "systems": [x for x in ids if follow.readable(x)]}
                           for i, n, ids in follow.GROUPS]}

    def follow_system(self, sid: str, on: bool = True) -> dict:
        """Follow a system, or stop: from its page. A new one starts its reading when setup is done."""
        before = set(follow.picked(self.store))
        follow.follow(self.store, sid, on)
        if on and sid not in before:
            self._explore_soon()
        return follow.view(self.store)

    def _explore_soon(self) -> None:
        """A system was just followed: start the history sync, which reads its catalogue and then its
        games, best known first, when the schedule would start one (setup done, a contact, history
        on its own, nothing stopped) and none is running."""
        if not welcome.done(self.store) or not self.contact() or not self.store.setting("auto_history", True) \
                or self.jobs.busy("wiki") or self._paused:
            return
        try:
            self.sync_history()
        except (wclient.ContactMissing, Paused):
            pass

    def _finish_setup(self) -> None:
        """End setup (welcome.finish), and when that ended it just now, warm the spotlight."""
        if not welcome.done(self.store):
            welcome.finish(self.store)
            self._setup_finished()

    def _setup_finished(self) -> None:
        """Setup has just ended: this month's pressing is merged now (``start_pressing``), and
        Discover's spotlight is read (``warm_spotlight``)."""
        self.start_pressing()
        try:
            self.warm_spotlight()
        except Exception as e:  # finishing setup must not fail on it
            self.store.log("history", f"Could not start reading for the spotlight: {type(e).__name__}: {e}")

    def touch(self) -> None:
        """Someone is using the page: the history sync slows down for a while, and the database is read
        ahead for them (Store.read_ahead). Again each minute they stay: a NAS busy with other work lets
        go of it in one or two (rime, 2026-12-30), and reading what is still in memory takes 0.1 s."""
        now = time.monotonic()
        if now - self._ahead_at > AHEAD_EVERY:
            self._ahead_at = now
            self.store.read_ahead()
        client = self._client
        (client.gate if client is not None else wclient.GATE).touch()

    def welcome(self) -> dict:
        """What the first-run screens (#/welcome) show: the library, the choices so far, and how long
        the first reading will take at the configured pace (welcome.py)."""
        counts = self.store.one("SELECT COUNT(*) AS games, COUNT(DISTINCT g.system) AS systems "
                                "FROM games g WHERE g.hidden = 0" + copies.shown_sql(self.store))
        interval = float(self.store.setting("interval", 1.0))
        return {
            "setup_done": welcome.done(self.store),
            "counts": counts,
            "reading_library": self.jobs.busy("library"),
            "libraries": [{"name": l.name, "path": str(l.path)} for l in self.config.libraries],
            "contact": self.contact(),
            "contact_from_server": bool(self.config.contact),  # LINER_NOTES_CONTACT: the screen is skipped
            "systems": welcome.library_systems(self.store),
            "eras": [{"id": i, "name": n} for i, n in welcome.ERAS],
            # "From my library" or "Just explore", and every system there is to follow (follow.py).
            "explore": follow.exploring(self.store),
            "follow": self.follow_choices(),
            "first_systems": history.first_systems(self.store),  # in the order they are read
            # What every request to Wikimedia carries, for the contact screen to show with yours in it.
            "user_agent": wclient.user_agent(EXAMPLE_CONTACT),
            "example_contact": EXAMPLE_CONTACT,
            "picture_kinds": art.kinds_on(self.store),
            "igdb": self.igdb_info(),
            "writable": any(gamelists.writable(l.path) for l in self.config.libraries),
            "interval": interval,
            "active_pace": wclient.ACTIVE_PACE,  # while someone uses the page; the estimate leaves it out
            "active_for": wclient.ACTIVE_FOR,
            "picture_pace": art.PACE,
            "pressing": (press := self.pressing_view()),
            # What the pressing covers is counted at what it lacks; offline, today's estimate.
            "estimate": welcome.estimate(self.store, interval, self._ceiling(), press.get("covered", ())),
        }

    PEEK_FOR = 600  # setup's screens look at the pressing's index again after ten minutes
    PEEK_TIMEOUT = 8  # and wait this long for it, so an install with no internet still opens setup

    def pressing_view(self) -> dict:
        """What setup's screens say of this month's pressing, read from its index alone (nothing is
        merged before setup ends): "off" (switched off), "none" (nothing published), "away" (the
        host or the network is down, so today's estimate stands), or "ready", with its month and
        what it brings the systems followed (pressing.plan). The index is looked at once in ten
        minutes, so stepping through the screens asks GitHub once."""
        src = str(self.config.pressings or "")
        when, was, view = self._peeked
        if view is None or was != src or time.time() - when > self.PEEK_FOR:
            try:
                index = pressing.peek(src, lambda url: self.pressing_fetch(url, timeout=self.PEEK_TIMEOUT), self.github)
                view = {"state": "off" if pressing.source(src) is None else "none"} if index is None \
                    else {"state": "ready", "index": index}
            except Exception as e:  # GitHub down, offline, a closed gate, a newer format
                view = {"state": "away", "why": str(e) or type(e).__name__}
            self._peeked = (time.time(), src, view)
        if view["state"] != "ready":
            return view
        plan = pressing.plan(self.store, view["index"],
                             history.system_order(self.store, history.followed_systems(self.store)))
        return {"state": "ready", **plan, "says": welcome.rough(plan["seconds"])}

    def sources(self) -> dict:
        """Where this comes from, for Settings: the pressing in use (its month, CREDITS.md, the
        takedown page), and each source it carries with its licence and link."""
        use = pressing.in_use(self.store)
        src = pressing.source(self.config.pressings)
        credits = None
        if use:
            credits = (pressing.file_url(src, use["tag"], "CREDITS.md") if isinstance(src, str)
                       else pressing.file_url(pressing.URL, use["tag"], "CREDITS.md"))
        return {"pressing": use, "off": src is None, "credits": credits, "home": pressing.HOME,
                "takedown": pressing.TAKEDOWN,
                "list": [{"name": n, "url": u, "gives": g, "licence": l, "licence_url": lu}
                         for n, u, g, l, lu in pressing.CREDITS]}

    def start_pressing(self) -> None:
        """Merge this month's pressing now, in the background, when it is due: setup has ended, or
        its owner chose Leave for now. It needs no contact and sends Wikimedia nothing."""
        if self._paused or not self._pressing_due():
            return
        try:
            with self._background:
                if self._paused:
                    return
                self.jobs.submit("names", "pressing", "Merging this month's pressing", self.refresh_pressing)
        except Exception as e:  # leaving setup must not fail on it
            self.store.log("pressing", f"Could not start merging the pressing: {type(e).__name__}: {e}")

    def _ceiling(self) -> int:
        """The background requests a day the Wikimedia gate allows."""
        client = self._client
        return (client.gate if client is not None else wclient.GATE).ceiling

    def client(self) -> wclient.Polite:
        # One client for the life of the process; a settings change updates
        # it in place, so a running sync and a search never pace separately.
        contact, interval = self.contact(), float(self.store.setting("interval", 1.0))
        with self._lock:
            if self._client is None:
                self._client = wclient.Polite(contact, min_interval=interval)
                self._client.gate.remember(self.store)  # today's count survives a restart
            else:
                self._client.configure(contact, interval)
            return self._client

    # -- library -----------------------------------------------------------------------

    def scan_library(self) -> object:
        def work(job):
            report = {}
            for lib in self.config.libraries:
                if not lib.path.is_dir():
                    # Said once a start: a server with no library mount reads nothing every few hours.
                    if lib.path not in self._said_missing:
                        self._said_missing.add(lib.path)
                        self.store.log("library", f"{lib.path} is not a folder")
                    continue
                self._said_missing.discard(lib.path)
                report[lib.name] = library.save(self.store, lib.name, lib.path,
                                                progress=lambda m: setattr(job, "progress", m))
            total = self.store.one("SELECT COUNT(*) n FROM games")["n"]
            self.store.log("library", f"Library read: {total} games")
            self.name_files(job.stop)
            if self.contact():
                for sid in history.library_systems(self.store):
                    history.match_system(self.store, sid, only_new=True)
            self.settle_ranks()
            self.settle_wanted()
            self.manifests.forget()
            self._read_cartridges_soon()  # the new files' headers and hashes
            return report
        return self.jobs.submit("library", "scan", "Reading the library", work)

    def sync_history(self, systems_: list[str] | None = None, force: bool = False):
        if not self.contact():
            raise wclient.ContactMissing(
                "Add a contact under Settings first: Wikimedia asks every client for one.")

        def work(job):
            # This month's pressing first, when it is due: the sync then asks only for what it lacks.
            self.refresh_pressing(job)
            job.pause = self.client().gate.pause  # the jobs line says why it waits
            # Requests from this thread give up their turn, unsent, once the job is stopped.
            with wclient.stop_on(job.stop):
                report = history.sync(self.store, self.client(), systems_, stop=job.stop,
                                      progress=lambda m: setattr(job, "progress", m),
                                      force_catalog=force, then=self._today_pictures,
                                      first=lambda: self._warm(self.client(), job.stop))
            job.pause = None  # box art comes from GitHub: Wikimedia's pauses don't hold it
            a = report["articles"]
            self.store.log("history", f"History sync: {a.get('fetched', 0)} articles read, "
                           f"{a.get('changed', 0)} changed, {self.client().requests} requests so far")
            report["boxart"] = self.refresh_boxart(list(report["systems"]), force=force, job=job)
            report["names"] = self.refresh_names(list(report["systems"]), force=force, job=job)
            self.settle_ranks()
            # A sync that ran to its end (Gather history now, the command line) ends setup too, so a
            # new install set up by hand never waits on the welcome's questions.
            self._finish_setup()
            return report
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("wiki", "history", "Gathering history from Wikipedia", work)

    def read_today(self):
        """The games first released today and the next two days, owned or not (history.on_this_day):
        their credits and articles from Wikimedia, then their pictures. The schedule starts it after
        midnight; the history sync does the same before its fame order. What was read costs nothing."""
        if not self.contact():
            raise wclient.ContactMissing(
                "Add a contact under Settings first: Wikimedia asks every client for one.")

        def work(job):
            job.pause = self.client().gate.pause
            try:
                with wclient.stop_on(job.stop):
                    report = history.read_on_this_day(self.store, self.client(), stop=job.stop,
                                                      progress=lambda m: setattr(job, "progress", m))
            except wclient.Unavailable as e:  # the day's ceiling, or Wikimedia asking for quiet
                self.store.log("history", f"The games on this day wait: {e}")
                report = {"waiting": str(e)}
            finally:
                job.pause = None
            self._today_pictures()  # from GitHub: whatever Wikimedia said
            return report
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("wiki", "today", "Reading the games released on these days", work)

    def _today_pictures(self) -> None:
        """The games on this day want their pictures now: a picture fill under way makes way for
        them, else one starts (or is held while stopped). Nothing when they have them all, or
        before setup is finished: a new install fetches nothing on its own until then."""
        if welcome.done(self.store) and self._today_wanted():
            self._today_due.set()
            self._restart("pictures")

    def _today_wanted(self) -> bool:
        """Whether the games on this day still want a picture, or their systems' cover names (which
        say what libretro has for the games you don't have) are due. Asks nothing of GitHub."""
        games = history.on_this_day(self.store)
        return bool(games) and (bool(art.today(self.store, self.config.data / "boxart", games)) or any(
            boxart.names_due(self.store, s) for s in {s for g in games for s in g["systems"]}))

    # -- refreshing by hand --------------------------------------------------------------------
    # Nothing read is read again on a schedule (history.py). A person refreshes one game (its page),
    # a system, the library or everything (Settings), and the date each last finished is kept in
    # the setting "refreshed": {"all"|"library"|"system:<id>": {"at": when the last refresh that ran
    # to its end began, "began": when the one not yet finished began}}.

    def refresh(self, scope: str, system: str | None = None, key: str | None = None,
                qid: str | None = None) -> dict:
        """Read again what `scope` covers: "game" (`key`), "item" (a game you don't have:
        `system`, `qid`), "system", "library" or "all". Credits are read again, articles only
        when they changed, and pictures libretro lacked are asked for again; pictures here stay."""
        if scope == "game":
            g = self.store.one("SELECT key, system FROM games WHERE key=?", (key or "",))
            if not g:
                raise KeyError(key)
            m = self.store.one("SELECT qid FROM matches WHERE key=?", (g["key"],))
            return self._refresh_one(m["qid"] if m else None, [g["key"]])
        if scope == "item":
            if not re.fullmatch(r"Q\d+", qid or "") or not systems.get(system or ""):
                raise KeyError(qid)
            boxart.forget_misses(self.config.data / "boxart", system, qid)
            return self._refresh_one(qid, [art.item_key(system, qid)])
        if scope not in history.SCOPES:
            raise ValueError(f"A refresh is one of: game, item, {', '.join(history.SCOPES)}.")
        if scope == "system" and system not in history.followed_systems(self.store):
            raise ValueError(f"{system} is not one of the systems you follow.")
        if not self.contact():
            raise wclient.ContactMissing(
                "Add a contact under Settings first: Wikimedia asks every client for one.")
        sid = _scope_id(scope, system)
        what = {"all": "everything", "library": "the library"}.get(scope) or systems.display(system)

        def work(job):
            since = (self._stamps().get(sid) or {}).get("began") or 0
            if time.time() - since > 7 * 86400:  # an unfinished one this old is not carried on
                since = time.time()
            self._stamp(sid, began=since)  # before any request, so a stop part way is remembered
            data = self.config.data
            if scope == "library":
                forgot = art.forget_misses(self.store, items=False, before=since)
            else:
                forgot = art.forget_misses(self.store, system=system, before=since) + \
                    boxart.forget_misses(data / "boxart", system, before=since)
            job.pause = self.client().gate.pause
            with wclient.stop_on(job.stop):
                report = history.refresh(self.store, self.client(), scope, since, system, stop=job.stop,
                                         progress=lambda m: setattr(job, "progress", m))
            job.pause = None
            sids = [x for x in history.scope_systems(self.store, scope, system) if x in boxart.REPOS]
            report["boxart"] = self.refresh_boxart(sids, job=job, since=since)
            report["names"] = self.refresh_names(history.scope_systems(self.store, scope, system), job=job,
                                                 since=since)
            self.rerank()
            adult.rebuild(self.store, self.config.data / "frames")
            if job.stop.is_set():
                return report
            behind = [x for x in sids if (self.store.one("SELECT fetched_at FROM boxart_state WHERE system=?", (x,))
                                          or {"fetched_at": 0})["fetched_at"] < since
                      and self.store.one("SELECT 1 AS x FROM catalog_state WHERE system=?", (x,))]
            a = report["articles"]
            self.store.log("history", f"Refreshed {what}: {report['facts']} games' credits read again, "
                           f"{a.get('changed', 0)} articles changed and read again, "
                           f"{forgot} pictures libretro lacked to ask for again" +
                           (f"; picture names for {', '.join(systems.display(x) for x in behind)} could not be "
                            "read, so it is not finished: refresh again to carry on" if behind else ""))
            if not behind:
                done = [sid] + (["library"] + [_scope_id("system", x) for x in history.followed_systems(self.store)]
                                if scope == "all" else [])
                for d in done:
                    self._stamp(d, at=since, began=None)
            self._fill_soon()
            return report
        with self._background:
            if self._paused:
                raise Paused()
            job = self.jobs.submit("wiki", f"refresh:{sid}", f"Refreshing {what}", work)
        return job.view()

    def _refresh_one(self, qid: str | None, keys: list[str]) -> dict:
        """One game's refresh, from its page: what libretro lacked is asked for again on view, and
        its credits and article are read now (articles only if changed), as a page-open read is."""
        forgot = art.forget_misses(self.store, keys)
        if not qid or not self.contact():
            return {"reading": False, "pictures": forgot}
        since = time.time()
        rkey = read_key(qid)
        with self._lock:
            self._opened[rkey] = since  # the page reloading meanwhile doesn't queue a second read
        self.jobs.submit(NOW_LANE, f"refresh:{rkey}", "Refreshing this game's history",
                         lambda job: history.refresh_item(self.store, self.client().interactive(), qid, since=since),
                         key=rkey)
        return {"reading": True, "pictures": forgot}

    def _fill_soon(self) -> None:
        """Start the picture fill now, if there is something for it and nothing holds it."""
        try:
            if not self.jobs.busy("art") and not self.github.closed(boxart.RAW_HOST) and art.order(self.store):
                self.fill_pictures()
        except Paused:
            pass

    def _stamps(self) -> dict:
        st = self.store.setting("refreshed", {})
        return st if isinstance(st, dict) else {}

    def _stamp(self, sid: str, **change) -> None:
        with self._lock:
            st = self._stamps()
            st[sid] = {**(st.get(sid) if isinstance(st.get(sid), dict) else {}), **change}
            self.store.set_setting("refreshed", st)

    def refresh_state(self) -> dict:
        """When each refresh last ran to its end, and how far one not yet finished got: for Settings.
        ``{all, library, systems: {id: ...}}``, each ``{at, began, running}``, and ``done`` and
        ``of`` (games read again since it began) while one is unfinished."""
        stamps = self._stamps()
        running = {j["name"] for j in self.jobs.list() if j["state"] in ("queued", "running")}

        def view(scope: str, system: str | None = None) -> dict:
            sid = _scope_id(scope, system)
            e = stamps.get(sid) if isinstance(stamps.get(sid), dict) else {}
            out = {"at": e.get("at"), "began": e.get("began"), "running": f"refresh:{sid}" in running}
            if out["began"]:
                qids = history.scope_qids(self.store, scope, system)
                out.update(done=history.refreshed(self.store, qids, out["began"]), of=len(qids))
            return out
        return {"all": view("all"), "library": view("library"),
                "systems": {x: view("system", x) for x in history.followed_systems(self.store)}}

    # -- stop for now ------------------------------------------------------------------------

    @property
    def paused(self) -> bool:
        return self._paused

    def stop_background(self) -> dict:
        """Stop for now: the history sync and the picture fill stop at their next step, and the
        schedule starts neither again until ``resume_background`` or the next start. What a person
        is waiting on carries on: page-open reads, pins, searches, pictures fetched on view."""
        with self._background:
            was = self._paused
            self._paused = True
            for j in self.jobs.list():
                if j["state"] not in ("queued", "running"):
                    continue
                if j["name"] in BACKGROUND.get(j["lane"], ()) and self.jobs.cancel(j["id"]):
                    self._held.add(j["name"])
                elif j["lane"] == "wiki" and j["name"].startswith("refresh:"):
                    self.jobs.cancel(j["id"])  # remembered as unfinished: Refresh carries it on
        if not was:
            self.store.log("background", "Stopped reading Wikimedia and fetching pictures in the background "
                           "for now. Pages you open still read their history and show their pictures.")
        return {"stopped": True}

    def reading(self) -> dict:
        """What has been read and fetched so far, and whether background work is stopped: Settings'
        Reading and pictures panel. Pictures are counted on disk, where their room is taken."""
        props = ",".join("?" * len(self.CREDIT_PROPS))
        row = self.store.one(
            f"""SELECT COUNT(*) AS games,
                       SUM(CASE WHEN {self.HAS_CREDITS_SQL.format(props=props)} THEN 1 ELSE 0 END) AS credits,
                       SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS articles
                FROM games g LEFT JOIN matches m ON m.key = g.key LEFT JOIN items i ON i.qid = m.qid
                LEFT JOIN articles a ON a.title = i.enwiki WHERE g.hidden = 0""", self.CREDIT_PROPS)
        sizes = self._on_disk()
        return {"games": row["games"], "credits": row["credits"] or 0, "articles": row["articles"] or 0,
                "explored": self._explored_counts(),
                "pictures": sizes["art"], "covers": sizes["boxart"], "stopped": self._paused,
                "requests": self._requests_today(), "refreshed": self.refresh_state(),
                "systems": sorted(({"id": s, "name": systems.display(s)}
                                   for s in history.followed_systems(self.store)), key=lambda s: s["name"])}

    def _explored_counts(self) -> dict:
        """How far the reading of the systems picked to explore has got: their catalogue games (less
        the library's), and of those, how many have their credits read and an article read."""
        order = history.explore_order(self.store)
        if not order:
            return {"games": 0, "credits": 0, "articles": 0}
        read = {r["qid"]: r["enwiki"] for r in self.store.all("SELECT qid, enwiki FROM items WHERE label IS NOT NULL")}
        have = {r["title"] for r in self.store.all("SELECT title FROM articles")}
        return {"games": len(order), "credits": sum(1 for r in order if r["qid"] in read),
                "articles": sum(1 for r in order if (read.get(r["qid"]) or r["title"]) in have)}

    def _on_disk(self) -> dict:
        """The fetched pictures' count and size, per folder. Walking tens of thousands of files is
        slow on a NAS, so the total is kept, and counted again when a picture is saved or
        forgotten (``_disk_changed``), or after DISK_FRESH seconds while a fill runs."""
        kept = self._disk
        if kept is not None and time.monotonic() - kept[0] < DISK_FRESH:
            return kept[1]
        sizes = {}
        for name in ("art", "boxart"):
            found = [n for _p, n in _pngs(self.config.data / name)]
            sizes[name] = {"count": len(found), "bytes": sum(found)}
        self._disk = (time.monotonic(), sizes)
        return sizes

    def _disk_changed(self) -> None:
        self._disk = None

    def _requests_today(self) -> dict:
        """Background requests sent to Wikimedia today, against the daily ceiling: the gate's own
        count once the client is up, else what the last run kept, read the way the gate reads it."""
        gate = self._client.gate if self._client is not None else None
        if gate is None or gate.store is not self.store:
            gate = wclient.Gate()
            gate.remember(self.store)
        _day, spent = gate.today()
        return {"today": spent, "ceiling": gate.ceiling}

    def resume_background(self) -> dict:
        """Undo ``stop_background``, and start again what it stopped (or the schedule held off).
        All in one hold of the lock, so a stop arriving meanwhile waits and then stops (and holds)
        what this started, rather than finding nothing and losing it."""
        with self._background:
            was = self._paused
            self._paused = False
            held, self._held = self._held, set()
            for name in sorted(held):
                self._restart(name)
        if was:
            self.store.log("background", "Background reading and pictures carry on.")
        return {"stopped": self._paused}

    def _restart(self, name: str) -> None:
        """Start the background job `name` (one of BACKGROUND's) now, or hold it for resume while
        stopped; one step under the lock, so it is never lost between the two."""
        with self._background:
            if self._paused:
                self._held.add(name)
                return
            try:
                if name == "history":
                    if self.contact():
                        self.sync_history()
                elif name == "today":
                    self._today_pictures()  # from GitHub: they need no credits first
                    if self.contact():
                        self.read_today()
                elif name == "gems":
                    self._warm_gems_soon()  # with the same checks as the schedule's
                elif name == "spotlight":
                    self.warm_spotlight()
                elif name == "names":
                    self.gather_names()
                elif name == "needs":
                    self.read_needs()
                elif name == "write":
                    self.write_library()
                elif name == "cartridges":
                    self._read_cartridges_soon()
                elif name == "pressing":
                    self.start_pressing()
                elif name == "years":
                    self._read_years_soon()
                elif name == "machines":
                    self._read_machines_soon()
                elif name == "engines":
                    self._read_engines_soon()
                elif name == "studios":
                    self._read_studios_soon()
                else:
                    self.fill_pictures()
            except wclient.ContactMissing:
                pass

    # -- queries ---------------------------------------------------------------------------

    # -- ranks and stamps (ranking.py) ---------------------------------------------------

    def rerank(self, system: str | None = None, qids=()) -> dict:
        """Rank every game again from what is stored (a few seconds for 48,000 games), or, with
        `system`, only what a change of that system's games moves: a match, a stamp or a correction a
        person is waiting on. `qids`: the items the change was about (ranking.moved). The
        games with no date of their own take their year again first, as the matches now say, and which
        files are pieces of a game (pieces.py), copies of one (copies.py) or a collection's disks
        (series.py) is worked out again."""
        with self._rank_lock:
            try:
                pieces.refresh(self.store, system)
                library.borrow_years(self.store, system=system)
                copies.refresh(self.store, system)
                series.refresh(self.store)
                return ranking.rerank(self.store, ranking.moved(self.store, system, qids) if system else None)
            except Exception as e:  # a bad rank must never stop a sync or a scan
                self.store.log("history", f"Ranking failed: {type(e).__name__}: {e}")
                return {}

    def settle_ranks(self) -> None:
        """Rank the games and mark the adult ones again after a scan or a sync, unless nothing they are
        worked out from moved since the last time (history.mark)."""
        frames_dir = self.config.data / "frames"
        mark = [*history.mark(self.store), adult.frames_sig(frames_dir), follow.picked(self.store)]
        if self.store.setting("ranked_mark") == mark:
            return
        ranked = self.rerank()
        adult.rebuild(self.store, frames_dir)
        if ranked:
            self.store.set_setting("ranked_mark", mark)

    def rerank_if_stale(self) -> None:
        if self.store.setting("rank_version") != ranking.VERSION \
                or self.store.setting("copies_version") != copies.VERSION:
            self.rerank()

    @staticmethod
    def _rank_fields(r: dict) -> dict:
        """A card's crest and stamp. A game with no Wikidata match has neither."""
        rank = r.get("rank") if r.get("rank_qid") or r.get("qid") else None
        stamp = r.get("stamp") if rank else None
        return {"rank": rank, "rank_label": ranking.label(rank),
                "rank_reason": (r.get("rank_reason") or "") if rank else "",
                "stamp": stamp, "stamp_label": ranking.STAMP_NAMES.get(stamp) if stamp else None,
                "stamp_reason": (r.get("stamp_reason") or "") if stamp else ""}

    def set_stamp(self, key: str, stamp: str | None) -> dict:
        """Choose a game's stamp by hand: a stamp name, "" for none, or "auto" to let the
        rules decide again."""
        row = self.store.one("""SELECT g.system, m.qid FROM games g JOIN matches m ON m.key = g.key
                                WHERE g.key = ?""", (key,))
        if not row:
            raise KeyError(key)
        if not row["qid"]:
            raise ValueError("Match this game to Wikidata first: only matched games carry stamps.")
        ranked = lambda: (self.store.one("SELECT stamp FROM ranks WHERE system=? AND qid=?", (row["system"], row["qid"]))
                          or {}).get("stamp")
        had = ranked()
        stamp = (stamp or "").strip().lower()
        if stamp == "auto":
            self.store.run("DELETE FROM stamp_overrides WHERE system=? AND qid=?", (row["system"], row["qid"]))
        elif stamp in ("", "none") or stamp in ranking.STAMPS:
            self.store.run("INSERT OR REPLACE INTO stamp_overrides(system, qid, stamp, at) VALUES(?,?,?,?)",
                           (row["system"], row["qid"], "" if stamp == "none" else stamp, time.time()))
        else:
            raise ValueError("Not a stamp: " + stamp)
        self.rerank(row["system"])
        telling = self._bands_lock.locked()  # asked first: one that ends after this is in what was told
        told = getattr(self, "_bands_told", None)
        if telling or "infamous" in (had, ranked()) or (told and any(  # the one stamp a band picks its games by
                g.get("qid") == row["qid"] for b in told[1] for it in b["items"] for g in it.get("games") or ())):
            self._stamped = time.time()  # Discover tells of it, so its next answer waits (bands)
        return {"ok": True}

    def _gather(self, rows: list[dict], words: tuple[str, ...] | list[str] = ()) -> list[dict]:
        """Mark the rows that stand for a whole collection of disks (series.py), for ``_cards`` to say so:
        its lead on a shelf (copies.shown_sql), or the first that was found when every word searched for
        is in the collection's own name. Returns the rows."""
        if copies.on(self.store):
            for r in rows:
                r["gathered"] = bool(r.get("series_name")) and (
                    all(w.lower() in r["series_name"].lower() for w in words) if words else r["series_lead"] == r["key"])
        return rows

    def _collection(self, r: dict) -> dict:
        """What a collection's card says in place of its disk's: its name, how many disks, and the disk whose
        captured picture it shows, the first of them with one."""
        some = [k["key"] for k in self.store.all(
            "SELECT key FROM series WHERE system = ? AND name = ? ORDER BY key != ?, place LIMIT 24",
            (r["system"], r["series_name"], r["key"]))]
        found = frames.of_games(self.store, self.config.data / "frames", some)
        key, take = next(((k, found[k][0]["take"]) for k in some if found.get(k)), (r["key"], ""))
        return {"key": key, "name": r["series_name"], "cover": False, "fill": False, "frame": take, "shot": False,
                "art": _art("", take, era=self._era), "copies": 0, "on": 0, "on_names": "",
                "collection": {"name": r["series_name"], "disks": series.disks(self.store, r["system"], r["series_name"])}}

    def _cards(self, rows: list[dict]) -> list[dict]:
        out = []
        box_on = "box" in art.kinds_on(self.store)
        shot = self.config.data / "frames"
        bare = [r["key"] for r in rows if not r.get("cover") and not r.get("copy_cover")]
        found = frames.of_games(self.store, shot, bare)
        together = copies.on(self.store)
        held = self._copies_on([r["grp"] for r in rows if r.get("grp")]) if together else {}
        adults = adult.adult_games(self.store, [r["key"] for r in rows])
        for r in rows:
            # A copy with no box of its own shows the box of one that has (copies.py).
            cover = r.get("cover") or r.get("copy_cover")
            fill = not cover and art.card_box(r, box_on)
            # With no box at all, Picture Disc's title screen (else its gameplay) stands in, then the
            # library's first screenshot; while a box may still be fetched (`fill`) they are what the
            # page shows when none comes.
            take = next((t["take"] for t in found.get(r["key"], ())), "")
            shots = "" if cover else next(iter(json.loads(r.get("screenshots") or "[]")), "")
            on = held.get(r.get("grp")) or {"n": r.get("on_count") or 0, "names": r.get("on_names") or ""}
            out.append({
                "key": r["key"], "name": r["name"], "system": r["system"],
                "system_name": systems.display(r["system"]), "year": r.get("year"),
                "cover": bool(cover), "fill": fill, "frame": take, "shot": bool(shots),
                "copies": r.get("copy_count") or 0 if together else 0,
                "art": _art(cover, *([r["art_file"]] if r.get("art_file") and not cover else []),
                            *[x for x in (take, shots) if x], era=0 if cover else self._era),
                "notes": bool(r.get("article_title")),
                "words": r.get("words") or 0,
                "on": on["n"],
                "on_names": on["names"],
                "short": systems.short(r["system"]),
                "developer": r.get("developer") or "",
                "blurb": _blurb(r.get("lead"), r.get("description")),
                "adult": r["key"] in adults,
                **self._rank_fields(r),
                **(self._collection(r) if r.get("gathered") else {}),
            })
        return out

    def _copies_on(self, groups: list[str]) -> dict[str, dict]:
        """The devices any copy of each game is on: {the copy shown for it: {n, names}}."""
        if not groups:
            return {}
        rows = self.store.all(f"""SELECT c.grp, COUNT(DISTINCT d.id) AS n, group_concat(DISTINCT d.name) AS names
                                  FROM copies c JOIN device_files f ON f.game_key = c.key JOIN devices d ON d.id = f.device_id
                                  WHERE c.grp IN ({",".join("?" * len(groups))}) GROUP BY c.grp""", groups)
        return {r["grp"]: {"n": r["n"], "names": (r["names"] or "").replace(",", ", ")} for r in rows}

    def _shelf_cards(self, rows: list[dict]) -> list[dict]:
        """One card per game on a shelf: the same name on several systems (TaleSpin on Game Boy and NES)
        becomes the first one's card, which names the other systems in `also`."""
        first, keep = {}, []
        for r in rows:
            name = re.sub(r"[^0-9a-z]+", "", r["name"].casefold()) or r["key"]
            if name in first:
                first[name].setdefault("also", []).append(systems.display(r["system"]))
            else:
                first[name] = dict(r)
                keep.append(first[name])
        cards = self._cards(keep)
        for card, r in zip(cards, keep):
            card["also"] = [s for s in dict.fromkeys(r.get("also", [])) if s != card["system_name"]]
        return cards

    # on_count/on_names: the devices a game is on, for the tag on its card.
    # art_*: a fetched box for games the library has none for (art.card_box); grp, copy_*: its copies (copies.py); series_*: the collection it is a disk of (series.py).
    CARD_SQL = """SELECT g.key, g.name, g.system, g.year, g.cover, g.screenshots, g.developer, g.description,
                  a.title AS article_title, a.words, a.lead, m.qid AS rank_qid,
                  rk.rank, rk.score AS rank_score, rk.stamp, rk.rank_reason, rk.stamp_reason,
                  ab.file AS art_file, ab.retry_at AS art_retry, ab.error AS art_error, ab.via AS art_via,
                  bx.repo || '/' || bx.name AS art_now_via, cp.grp, cp.rank AS copy_rank,
                  sr.name AS series_name, sr.lead AS series_lead, sr.place AS series_place,
                  (SELECT b.cover FROM games b WHERE b.key = cp.box) AS copy_cover,
                  (SELECT COUNT(*) FROM copies cn WHERE cn.grp = cp.grp) AS copy_count,
                  (SELECT COUNT(*) FROM devices d WHERE d.id IN
                     (SELECT f.device_id FROM device_files f WHERE f.game_key = g.key)) AS on_count,
                  (SELECT group_concat(d.name, ', ') FROM devices d WHERE d.id IN
                     (SELECT f.device_id FROM device_files f WHERE f.game_key = g.key)) AS on_names
                  """
    CARD_FROM = """FROM games g
                  LEFT JOIN matches m ON m.key = g.key
                  LEFT JOIN items i ON i.qid = m.qid
                  LEFT JOIN articles a ON a.title = i.enwiki
                  LEFT JOIN ranks rk ON rk.system = g.system AND rk.qid = m.qid
                  LEFT JOIN art ab ON ab.key = g.key AND ab.kind = 'box'
                  LEFT JOIN boxart bx ON bx.system = g.system AND bx.qid = m.qid
                  LEFT JOIN cartridge cf ON cf.key = g.key AND cf.size = g.size AND cf.mtime = g.mtime
                  LEFT JOIN copies cp ON cp.key = g.key
                  LEFT JOIN series sr ON sr.key = g.key
                  WHERE g.hidden = 0"""
    CARD_SQL += CARD_FROM

    def home(self, now: float | None = None) -> dict:
        """Discover's shelves, in the order the page shows them, a tile per system, and the
        spotlight (``spotlight``), which leads the shelf of the games released on this day."""
        today = history.today_window(now)[0]
        pool = spotlight.day_games(self.store, today)  # read once, for the spotlight and its shelf
        shelf_pool = pool
        if adult.blurring(self.store):
            shelf_rows, owned_today = history.shown(
                self.store, history.catalog_on_day(self.store, today.month, today.day, year=today.year))
            for r in shelf_rows:
                r["owned"] = r["qid"] in owned_today
            shelf_pool = shelf_rows
        spot = self.spotlight(now, pool)
        once = copies.shown_sql(self.store) + adult.game_sql(self.store, "g")
        recent = self.store.all(self.CARD_SQL + once + " ORDER BY g.added_at DESC LIMIT 30")
        rich = self._drawn(once + " AND a.words > 1500", 30)
        random_ = self._drawn(once + " AND g.cover != ''", 30)
        on_dev = self.store.all(self.CARD_SQL + adult.game_sql(self.store, "g")
                                + " AND EXISTS (SELECT 1 FROM device_files f WHERE f.game_key = g.key)"
                                " ORDER BY g.sort_name LIMIT 30")
        od = self.on_devices_summary()
        holders = [d for d in od["devices"] if d["games"]]
        shelves = [
            {"id": "recent", "title": "Recently added", "games": self._shelf_cards(self._gather(recent)),
             "link": "#/all?sort=added"},
            {"id": "devices", "title": f"On {holders[0]['name']}" if len(holders) == 1 else "On your devices",
             "games": self._shelf_cards(on_dev), "link": "#/on-devices"},
            self._day_shelf(today, shelf_pool, also=bool(spot and spot["kind"] == "today")),
            {"id": "rich", "title": "Long liner notes", "games": self._shelf_cards(self._gather(rich)),
             "link": "#/all?sort=notes"},
            {"id": "random", "title": "Pulled from the shelf", "games": self._shelf_cards(self._gather(random_))},
        ]
        by_system, lacking = self._missing_tally()
        tiles = sorted(self.systems_list(by_system), key=lambda t: -t["games"])
        counts = {"games": sum(t["games"] for t in tiles), "systems": sum(1 for t in tiles if t["games"]),
                  "notes": sum(t["notes"] for t in tiles)}
        want = self.missing(sort="mixed", limit=30, covers_only=True)
        return {"shelves": [s for s in shelves if s["games"]], "systems": tiles,
                "missing": {"games": want["games"], "total": lacking} if want["catalog"] else None,
                "counts": counts, "needs_contact": not self.contact(), "on_devices": od,
                "setup_done": welcome.done(self.store), "spotlight": spot, "mode": self.mode()}

    # -- the spotlight (spotlight.py) ------------------------------------------------------

    def _drawn(self, where: str, n: int) -> list[dict]:
        """`n` games at random of those that pass `where`: drawn by key, then read as cards."""
        return self._rows([r["key"] for r in self.store.all(
            f"SELECT g.key {self.CARD_FROM}{where} ORDER BY RANDOM() LIMIT ?", (n,))])

    def _day_shelf(self, day: dt.date, pool: list[dict], also: bool = False) -> dict:
        """The games first released on this day: every one of yours first, then up to DAY_SHELF of
        those you don't have, best known first. Yours are the catalogue's games of the day you have
        (`pool`, ``spotlight.day_games``), best known first, then those only the library's own
        dates put on it (a gamelist's 1999-12-12 where Wikidata knows just 1999), oldest first, up
        to DAY_SHELF in all: your cards, each with ``qid``, one per item and per game. The rest are want cards."""
        title = f"{'Also released' if also else 'Released'} on {day.strftime('%B')} {day.day}"
        theirs = [g for g in pool if not g["owned"]][:DAY_SHELF]
        order = {g["qid"]: n for n, g in enumerate(g for g in pool if g["owned"])}
        first: dict[str, dict] = {}
        if order:
            q = ",".join("?" * len(order))
            for r in self.store.all(self.CARD_SQL + adult.game_sql(self.store, "g")
                                    + f" AND m.qid IN ({q}) ORDER BY g.sort_name, g.key", list(order)):
                first.setdefault(r["rank_qid"], r)
        rows = sorted(first.values(), key=lambda r: order[r["rank_qid"]])
        days = [f"%-{day.month:02d}-{day.day:02d}"]
        if (day.month, day.day) == (2, 28) and not calendar.isleap(day.year):
            days.append("%-02-29")  # as the catalogue's: 29 February's games have a day every year
        if day.day == 1 or (day.month, day.day) == (12, 31):
            # What a gamelist writes for a game it knows only the month or the year of: nine thousand
            # of rime's say 1 January or 31 December, where any other day has some sixty.
            days = []
        seen = {r["key"] for r in rows}
        for r in self.store.all(self.CARD_SQL + adult.game_sql(self.store, "g")
                                + " AND (" + " OR ".join("g.released LIKE ?" for _ in days) + ")"
                                " ORDER BY g.year, g.sort_name, g.key", days) if days else []:
            if r["key"] in seen or (r["rank_qid"] and r["rank_qid"] in first):
                continue
            seen.add(r["key"])
            if r["rank_qid"]:
                first[r["rank_qid"]] = r
            rows.append(r)
        rows = rows[:max(DAY_SHELF, len(order))]
        qid_of = {r["key"]: r["rank_qid"] or "" for r in rows}
        out = [{**c, "qid": qid_of[c["key"]]} for c in self._shelf_cards(rows)]
        have = len(out)
        want = self._want_cards(theirs)
        out += want
        return {"id": "today", "title": title, "games": out,
                "sub": f"{have} on your shelf" if have and pool else ""}

    def _want_cards(self, games: list[dict]) -> list[dict]:
        """Want cards for catalogue games you don't have (``day_games``' rows), each on the first of
        its systems libretro has a cover for, else on its first, with its request."""
        qids = [g["qid"] for g in games]
        boxes: dict[str, dict] = {}
        ranks: dict[tuple[str, str], dict] = {}
        if qids:
            q = ",".join("?" * len(qids))
            for r in self.store.all(f"SELECT system, qid, name FROM boxart WHERE qid IN ({q})", qids):
                boxes.setdefault(r["qid"], {})[r["system"]] = r["name"]
            ranks = {(r["system"], r["qid"]): r for r in self.store.all(
                f"SELECT * FROM ranks WHERE qid IN ({q})", qids)}
        order = history.system_order(self.store, sorted({s for g in games for s in g["systems"]}))
        place = {s: n for n, s in enumerate(order)}
        out = []
        for g in games:
            where = boxes.get(g["qid"], {})
            sid = sorted(g["systems"], key=lambda s: (s not in where, place.get(s, 0)))[0]
            out.append(self._want_card({**(ranks.get((sid, g["qid"])) or {}), "qid": g["qid"], "label": g["label"],
                                        "year": g["year"], "enwiki": g["enwiki"], "links": g["links"],
                                        "system": sid, "box": where.get(sid)}))
        self._add_request_state(out)
        self._add_languages(out)
        self._add_frames(out)
        adults = adult.adult_qid_pairs(self.store, [(g["system"], g["qid"]) for g in out])
        for g in out:
            g["adult"] = (g["system"], g["qid"]) in adults
        return out

    def spotlight(self, now: float | None = None, pool: list[dict] | None = None) -> dict | None:
        """One game's story for Discover (spotlight.py), and a few more for "Another": None when no
        game is ready. ``{kind: "today"|"archive", day, games}``; each game names its Wikidata item
        and system, its pictures (``key``, ``art`` and ``cover`` for one you have, which /media
        serves; ``box`` and ``art`` for one you don't, which /media/box and /media/item serve;
        ``shots``, what to ask for, gameplay first), the first sentences of its article's lead,
        up to four credits and its request. `pool` is today's ``spotlight.day_games`` when the caller
        has it. The database and the disk only, never the network."""
        day = history.today_window(now)[0]
        try:
            spot = spotlight.choose(self.store, self.config.data, self.config, day, pool=pool)
        except Exception as e:  # Discover must load whatever the spotlight's trouble
            self.store.log("history", f"The spotlight could not be chosen: {type(e).__name__}: {e}")
            return None
        if not spot:
            return None
        games = [self._spot_game(g) for g in spot["games"]]
        self._add_request_state([g for g in games if not g["key"]])
        return {"kind": spot["kind"], "day": spot["day"], "games": games}

    def _spot_game(self, g: dict) -> dict:
        pics = g["pictures"]
        item = self.store.one("SELECT * FROM items WHERE qid=?", (g["qid"],))
        system = pics["system"]
        year = int(g["released"][:4]) if (g.get("released") or "")[:4].isdigit() else g.get("year")
        name = (item or {}).get("label") or g["label"]
        wide, facts = self._wide(item, system, g["qid"], name, g["article"]["lead"])
        out = {"qid": g["qid"], "name": name, "year": year,
               "system": system, "system_name": systems.display(system), "short": systems.short(system),
               "key": pics.get("key"), "shots": pics["shots"],
               "lead": _first_sentences(_lead_text(g["article"]["lead"]), 3),
               "credits": self._spot_credits(facts, year, name), **wide,
               "article": {"title": g["article"]["title"], "url": wikipedia.page_url(g["article"]["title"]),
                           "revision_url": wikipedia.revision_url(g["article"]["title"], g["article"]["revid"])},
               "adult": adult.is_adult_game(self.store, pics["key"]) if pics.get("key")
               else adult.is_adult_item(self.store, system, g["qid"])}
        if pics.get("key"):
            row = self.store.one("SELECT cover, screenshots FROM games WHERE key=?", (pics["key"],))
            lacks = any(art.lacks(row, k) for k in art.KINDS)
            out.update(cover=pics["cover"], art=_art(row["cover"], row["screenshots"],
                                                     *art.files(self.store, pics["key"]),
                                                     era=self._era if lacks else 0))
        else:
            out.update(cover=bool(pics["box"]), box=self._box_tag(pics["box"]),
                       art=_art(*art.files(self.store, art.item_key(system, g["qid"])), era=self._era))
        return out

    # The credits the spotlight names, in this order, at most SPOT_CREDITS of them: (property, label).
    SPOT_PROPS = (("P178", "Studio"), ("P86", "Music"), ("P941", "Inspired by"), ("P179", "Series"),
                  ("P144", "Remake of"))

    def _wide(self, item: dict | None, system: str, qid: str, name: str, lead: str) -> tuple[dict, list[dict]]:
        """What a feature band adds on a wide screen (its Gatefold and Booklet forms): the lead's
        paragraphs (``story``), the makers in sleeve order (``sleeve``), the first release in each
        region (``releases``) and the game's crest and stamp on `system`. With the item's facts,
        for the band's own credits."""
        facts, releases, _ = self._credits(item, system)
        rank = self.store.one("SELECT rank, stamp FROM ranks WHERE system=? AND qid=?", (system, qid)) or {}
        crest = {k: v for k, v in self._rank_fields({**rank, "qid": qid}).items()
                 if k in ("rank", "rank_label", "stamp", "stamp_label")}
        return {"story": _lead_paragraphs(lead), "sleeve": self._sleeve_credits(facts, name),
                "releases": _first_per_place(releases), **crest}, facts

    # The Gatefold's side panel: the people and companies behind the game, first value of each, in
    # this order, at most SLEEVE_CREDITS of them.
    SLEEVE_PROPS = (("P178", "Studio"), ("P57", "Director"), ("P287", "Designer"), ("P162", "Producer"),
                    ("P86", "Music"), ("P943", "Programmer"), ("P123", "Publisher"), ("P179", "Series"))

    def _sleeve_credits(self, facts: list[dict], name: str) -> list[dict]:
        """``[{label, text}]`` for the wide band's side panel, as a record sleeve credits its makers.
        A series named as the game is left out, as in ``_spot_credits``."""
        by = {f["prop"]: f["values"] for f in facts}
        out = []
        for prop, label in self.SLEEVE_PROPS:
            values = [v for v in by.get(prop) or [] if prop != "P179" or not ranking._same_title(v["text"], name)]
            if values:
                out.append({"label": label, "text": values[0]["text"]})
            if len(out) >= SLEEVE_CREDITS:
                break
        return out

    def _spot_credits(self, facts: list[dict], year: int | None, name: str) -> list[dict]:
        """``[{label, text, work, year}]``, the first value of each: a work (Inspired by, Remake of)
        is a title, set in italics. A series named as the game is left out (After Burner's is
        After Burner). "Remake of" is an earlier game the item is based on, under another name
        (one of the same name is the same game, ported); a source that isn't an earlier game isn't
        named."""
        facts = {f["prop"]: f["values"] for f in facts}
        out = []
        for prop, label in self.SPOT_PROPS:
            values = facts.get(prop) or []
            when = None
            if prop == "P144":
                values, when = self._remade(values, year, name)
            elif prop == "P179":
                values = [v for v in values if not ranking._same_title(v["text"], name)]
            if not values:
                continue
            out.append({"label": label, "text": values[0]["text"], "work": prop in ("P941", "P144"), "year": when})
            if len(out) >= SPOT_CREDITS:
                break
        return out

    def _remade(self, values: list[dict], year: int | None, name: str) -> tuple[list[dict], int | None]:
        """Of "Based on" values, the first that is an earlier game (in a catalogue) under another
        name than `name`, and its year."""
        for v in values:
            if not v.get("qid") or not year or ranking._same_title(v["text"], name):
                continue
            src = self.store.one("SELECT MIN(year) AS year FROM catalog WHERE qid=?", (v["qid"],))
            if src and src["year"] and src["year"] < year:
                return [v], src["year"]
        return [], None

    def warm_spotlight(self) -> None:
        """Setup is finished: read the best known of today's games now, as a page someone opened would
        be (its credits and article, then its pictures), so the first Discover already has a
        spotlight. In the wiki lane, so it never reads a game while the history sync or the daily
        read reads it too. Before any catalogue is read there is nothing to choose from: the next
        sync does it once the catalogues are in (``_warm``, its ``first``). While stopped for now,
        it waits for Resume, as the rest of the background does."""
        self.store.set_setting("spotlight_warm", True)
        if not self.contact():
            return  # history waits for a contact, and the sync that comes with one warms it
        games = spotlight.day_games(self.store, history.today_window()[0])
        if not games:
            return  # no catalogue read yet: the sync does it once they are
        if spotlight.ready(self.store, self.config.data, self.config, games, want=1):
            self.store.set_setting("spotlight_warm", False)
            return  # one is ready already: nothing to read

        def work(job):
            # Setup is waiting on it, so its reads go first; Stop for now ends it between games.
            with wclient.stop_on(job.stop):
                return self._warm(self.client().interactive(), job.stop,
                                  progress=lambda m: setattr(job, "progress", m))
        with self._background:
            if self._paused:
                self._held.add("spotlight")
                return
            self.jobs.submit("wiki", "spotlight", "Reading a game for Discover's spotlight", work)

    def _warm(self, client, stop=None, progress=None) -> dict:
        """The warm-up itself, when setup asked for one (the setting ``spotlight_warm``): up to
        WARM_TRIES of today's games, best known first, until one is ready, read through `client`
        (the background's inside a sync, so Stop for now interrupts it). Asked once: once there
        are games to choose from, it is done, whatever it found or whatever went wrong, unless
        Stop for now ended it, when it runs again after Resume."""
        if not self.store.setting("spotlight_warm") or not self.contact():
            return {}
        try:
            games = spotlight.day_games(self.store, history.today_window()[0])
            if not games:
                return {"waiting": "no catalogue read yet"}
            self.store.set_setting("spotlight_warm", False)
            report = self._warm_round(client, games, stop, progress)
        except wclient.Stopped:
            report = {"stopped": True}
        except Exception:
            self.store.set_setting("spotlight_warm", False)  # never a failure read again and again
            raise
        if report.get("stopped"):
            self.store.set_setting("spotlight_warm", True)
        return report

    def _warm_round(self, client, games: list[dict], stop=None, progress=None) -> dict:
        data, cfg = self.config.data, self.config
        if spotlight.ready(self.store, data, cfg, games, want=1):
            return {"ready": True}
        for g in [g for g in games if g.get("enwiki")][:WARM_TRIES]:
            if stop is not None and stop.is_set():
                return {"stopped": True}
            if progress:
                progress(f"Spotlight: {g['label']}")
            # Read once: a game whose credits and lead are here goes straight to its pictures.
            read = self.store.one("SELECT 1 AS x FROM items WHERE qid=? AND fetched_at IS NOT NULL", (g["qid"],))
            if not read or not spotlight.leads(self.store, [g]):
                try:
                    history.refresh_item(self.store, client, g["qid"])
                except wclient.Stopped:
                    return {"stopped": True}
                except wclient.Unavailable as e:
                    self.store.log("history", f"The spotlight waits: {e}")
                    return {"waiting": str(e)}
                except Exception as e:  # one game's trouble: the next one may do
                    self.store.log("history", f"Could not read {g['label']} for the spotlight: {e}")
                    continue
            if stop is not None and stop.is_set():
                return {"stopped": True}
            try:
                self._spot_pictures(g)
            except boxart.NotNow as e:
                self.store.log("pictures", f"The spotlight's pictures wait: {e}")
                return {"waiting": str(e) or "rate limited"}
            except boxart.Unwritable as e:
                self._cannot_save(e)
                return {"waiting": "cannot save"}
            if spotlight.ready(self.store, data, cfg, [g], want=1):
                self.store.log("history", f"Discover's spotlight is ready: {g['label']}.")
                return {"ready": g["qid"]}
        return {"ready": False}

    def _spot_pictures(self, g: dict) -> None:
        """A spotlight candidate's cover and one screen, fetched as a gem's are (``_gem_pictures``),
        without the background's pause between pictures, since setup is waiting on this one: a game
        you have through its first copy, one you don't on its first system libretro covers."""
        if g.get("owned"):
            row = self.store.one("""SELECT g.key, g.system FROM matches m JOIN games g ON g.key = m.key
                                    WHERE m.qid = ? AND g.hidden = 0 ORDER BY g.sort_name, g.key LIMIT 1""",
                                 (g["qid"],))
            if row:
                self._gem_pictures(row["system"], g["qid"], row["key"], pace=0)
            return
        for system in history.system_order(self.store, list(g["systems"])):
            if system in boxart.REPOS:
                self.refresh_boxart([system])
                self._gem_pictures(system, g["qid"], pace=0)
                return

    def badges(self) -> dict:
        """The counts beside Requests and Devices in the sidebar."""
        busy = list(self.plugins.claimed())
        open_ = self.store.one(f"SELECT COUNT(*) AS n FROM requests WHERE state IN ({','.join('?' * len(busy))})",
                               busy) if busy else {"n": 0}
        online = sum(1 for d in self.store.all("SELECT status FROM devices")
                     if (d["status"] or "").startswith("{") and json.loads(d["status"]).get("online"))
        return {"requests": open_["n"], "devices": online, "setup": not welcome.done(self.store),
                "adult_content": adult.mode(self.store), **self.mode()}

    def mode(self) -> dict:
        """How the page presents itself: ``library`` (the server has games of its own), ``send``
        (Send and Devices, which need games), ``request`` (Request and Requests: a library for a game
        to turn up in, or a plugin that acts on requests), ``exploring`` (the setup's choice) and the
        systems you follow."""
        v = follow.view(self.store)
        return {**v, "send": v["library"], "request": v["library"] or self.plugins.requests_on()}

    def on_devices_summary(self) -> dict:
        """How many library games are on devices, in all and per device."""
        per = self.store.all(
            """SELECT d.id, d.name, COUNT(DISTINCT g.key) AS games FROM devices d
               LEFT JOIN device_files f ON f.device_id = d.id
               LEFT JOIN games g ON g.key = f.game_key AND g.hidden = 0
               GROUP BY d.id ORDER BY d.name""")
        total = self.store.one(
            """SELECT COUNT(DISTINCT f.game_key) AS n FROM device_files f
               JOIN games g ON g.key = f.game_key WHERE g.hidden = 0""")["n"]
        return {"games": total, "devices": per}

    def systems_list(self, missing: dict[str, int] | None = None) -> list[dict]:
        """A tile per system. `missing`: ``missing_counts``, when the caller has them."""
        rows = self.store.all(
            f"""SELECT g.system, COUNT(*) AS games,
                      SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS notes,
                      MIN(CASE WHEN g.cover != '' THEN g.key END) AS sample
               FROM games g LEFT JOIN matches m ON m.key=g.key LEFT JOIN items i ON i.qid=m.qid
               LEFT JOIN articles a ON a.title=i.enwiki
               WHERE g.hidden=0{copies.shown_sql(self.store)}{adult.game_sql(self.store, "g")} GROUP BY g.system""")
        # The systems you follow with no games here have a tile too: the catalogue's count.
        have = {r["system"] for r in rows}
        picked = follow.picked(self.store)
        rows += [{"system": sid, "games": 0, "notes": 0, "sample": None} for sid in picked if sid not in have]
        missing = self.missing_counts() if missing is None else missing
        out = []
        for r in rows:
            s = systems.get(r["system"])
            out.append({"id": r["system"], "name": systems.display(r["system"]),
                        "short": systems.short(r["system"]),
                        "maker": s.maker if s else "", "year": s.year if s else None,
                        "kind": s.kind if s else "", "games": r["games"],
                        "notes": r["notes"] or 0, "missing": missing.get(r["system"]),
                        "picked": r["system"] in picked})
        out.sort(key=lambda s: (s["year"] or 9999, s["name"]))
        return out

    # Wikidata items the library has on some system. A game owned on one system is not missing on
    # another: Lunar on Sega CD is not a gap in the Mega Drive shelf because Wikidata lists both.
    # Owning counts by the dumps' game (titles): a copy matched to Tetris for the NES owns Tetris,
    # the broader item the same dumps stand for there (work_qid), and the other way round. Read from
    # the few titles with a work_qid (titles_work), each looked up by matches_qid: the joins the
    # other way scan the library per title (4 s on rime's 33,000 games).
    OWNED_SQL = """SELECT m.qid FROM matches m JOIN games g ON g.key = m.key
                   WHERE g.hidden = 0 AND m.qid IS NOT NULL
                   UNION SELECT t.work_qid FROM titles t WHERE t.work_qid IS NOT NULL AND EXISTS (
                         SELECT 1 FROM matches m JOIN games g ON g.key = m.key
                         WHERE m.qid = t.qid AND +g.system = t.system AND g.hidden = 0)
                   UNION SELECT t.qid FROM titles t WHERE t.work_qid IS NOT NULL AND t.qid IS NOT NULL AND EXISTS (
                         SELECT 1 FROM matches m JOIN games g ON g.key = m.key
                         WHERE m.qid = t.work_qid AND +g.system = t.system AND g.hidden = 0)"""

    # Wikidata items that credit someone (a person or company) whose name contains the text.
    CREDITED_SQL = """SELECT i.qid FROM items i, json_each(i.facts, '$.facts') p, json_each(p.value) v
                      WHERE p.key IN ({props})
                        AND json_extract(v.value, '$.id') IN (SELECT qid FROM labels WHERE searchable(label) LIKE ? ESCAPE '\\')"""
    CREDIT_PROPS = sorted(PEOPLE | COMPANIES)
    HAS_CREDITS_SQL = "EXISTS (SELECT 1 FROM json_each(i.facts, '$.facts') p WHERE p.key IN ({props}))"

    def games(self, system: str = "", q: str = "", decade: int | None = None,
              notes: bool = False, sort: str = "", offset: int = 0, limit: int = 120,
              shots: bool = False, credits: bool = False, matched: bool = False,
              letter: str = "", letters: bool = False, device: str = "",
              stamp: str = "", tier: int = 0, collection: str = "", year: int = 0, to: int = 0,
              suggest: bool = True) -> dict:
        """One page of cards. Without a sort, text is ranked by relevance and the rest by name.

        q matches every word in the name, developer or publisher, or the whole text in the
        name of anyone Wikidata credits, with or without accents and with 7 for VII (match.searchable).
        When nothing matches, ``meant`` is the nearest text that finds something here, if any.
        year and to keep the games first released in those years, both included. letter (A-Z, or # for the rest) keeps names that
        start with it; letters=1 also lists the initials there are, ignoring letter.
        device ("all" or a device id) keeps games that are on a device.
        Copies of one game are one card, while hide_copies is on (copies.py), and so are a collection's
        disks (series.py), unless one is searched for by more than the collection's name. collection
        lists the disks of one.
        stamp keeps games with that stamp ("none" for unstamped); tier keeps rank tier or above.
        """
        where = adult.game_sql(self.store, "g")
        args: list = []
        props = ",".join("?" * len(self.CREDIT_PROPS))
        if device == "all":
            where += " AND EXISTS (SELECT 1 FROM device_files f WHERE f.game_key = g.key)"
        elif device.isdigit():
            where += " AND EXISTS (SELECT 1 FROM device_files f WHERE f.game_key = g.key AND f.device_id = ?)"
            args.append(int(device))
        if system:
            where += " AND g.system = ?"
            args.append(system)
        q = " ".join(q.split())
        if q:
            words = q.split()[:6]
            # A disk of many programs is shown by its collection's name; its file's may list what is on it.
            by_name = []
            for word in words:
                asked = match.looks_for(word)
                named = [f"{self.SEARCHED} LIKE ? ESCAPE '\\'"] * len(asked)
                if len(word) > 2 or not word.isdigit():  # any path has a 7 in it
                    named.append("(g.path LIKE ? ESCAPE '\\' AND EXISTS (SELECT 1 FROM file_names fn WHERE fn.system = g.system AND "
                                 "fn.sha1 = cf.sha1 AND fn.kind != ''))")
                    asked = asked + [f"%{match.literal(match.fold(word))}%"]
                by_name.append(f"({' OR '.join(named)})")
                args += asked
            by_name = " AND ".join(by_name)
            if len(q) >= 3:
                where += f" AND (({by_name}) OR m.qid IN ({self.CREDITED_SQL.format(props=props)}))"
                args += self.CREDIT_PROPS + [f"%{match.literal(match.fold(q).lower())}%"]
            else:
                where += f" AND {by_name}"
        if decade:
            where += " AND g.year >= ? AND g.year < ?"
            args += [decade, decade + 10]
        if year:
            where += " AND g.year BETWEEN ? AND ?"
            args += [year, max(year, to)]
        if notes:
            where += " AND a.title IS NOT NULL"
        if shots:
            where += " AND g.screenshots NOT IN ('', '[]')"
        if matched:
            where += " AND m.qid IS NOT NULL"
        if stamp in ranking.STAMPS:
            where += " AND rk.stamp = ?"
            args.append(stamp)
        elif stamp == "none":
            where += " AND rk.rank IS NOT NULL AND rk.stamp IS NULL"
        if 1 <= tier <= 5:
            where += " AND rk.rank >= ?"
            args.append(tier)
        if credits:
            where += " AND " + self.HAS_CREDITS_SQL.format(props=props)
            args += self.CREDIT_PROPS
        if collection:
            where += " AND sr.name = ?"
            args.append(collection)
        words = q.split()[:6]
        gather = not collection and not device
        # The whole list is worked out once, as keys in order: the count, the initials and the page
        # all come from it, and only the page's games are read as cards.
        columns = ["g.key AS key", "CASE WHEN substr(g.sort_name, 1, 1) BETWEEN 'a' AND 'z' "
                   "THEN upper(substr(g.sort_name, 1, 1)) ELSE '#' END AS initial"]
        shown: list = []
        only = ""
        if copies.on(self.store):  # of a game's copies, or a collection's disks, the first that passed what was asked for
            lead = ""
            if gather:
                asked = " AND ".join(["sr.name LIKE ? ESCAPE '\\'"] * len(words)) or "sr.lead != ''"
                lead = f"CASE WHEN {asked} THEN g.system || ' ' || sr.name END, "
                shown += [f"%{match.literal(w)}%" for w in words]
            columns.append(f"ROW_NUMBER() OVER (PARTITION BY COALESCE({lead}cp.grp, g.key) "
                           "ORDER BY COALESCE(cp.rank, 0), sr.place, g.key) AS nth")
            only = " WHERE nth = 1"
            if not device:  # a card for a piece only where it is asked what a device holds
                only += copies.PIECES
        if not sort:
            sort = "relevance" if q else "name"
        if sort == "relevance" and q:
            # The exact title, then titles that start with it, then games with a history.
            key = library.sort_key(q)
            same = " ".join(match.tokens(q)) or q.lower()
            order = ["CASE WHEN g.sort_name = ? OR lower(g.name) = lower(?) OR searchable(g.name) LIKE ? ESCAPE '\\' THEN 0 "
                     "WHEN g.sort_name LIKE ? ESCAPE '\\' OR searchable(g.name) LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END",
                     "a.title IS NULL", "i.enwiki IS NULL", "m.qid IS NULL",
                     "g.screenshots IN ('', '[]')", "g.cover = ''", "g.sort_name", "g.system"]
            like = match.literal(same)
            shown += [key, q, f"%| {like} ", match.literal(key) + "%", f"%| {like}%"]
        else:
            order = {"year": ["g.year IS NULL", "g.year", "g.sort_name"],
                     "added": ["g.added_at DESC", "g.rowid DESC"],  # as Discover's Recently added
                     "rank": ["rk.score IS NULL", "rk.score DESC", "g.sort_name"],
                     "known": [f"{self.FAME} DESC", "g.sort_name"],
                     "notes": ["a.words IS NULL", "a.words DESC"]}.get(sort, ["g.sort_name"])
        columns += [f"{o.removesuffix(' DESC')} AS o{n}" for n, o in enumerate(order)]
        # The key last, so games that tie keep one order from page to page.
        by = ", ".join([f"o{n}{' DESC' if o.endswith(' DESC') else ''}" for n, o in enumerate(order)] + ["key"])
        with self.store.connect() as db:
            found = db.execute(f"SELECT key, initial FROM (SELECT {', '.join(columns)} {self.CARD_FROM}{where}) g"
                               f"{only} ORDER BY {by}", shown + args).fetchall()
        index = sorted({r[1] for r in found}, key=lambda l: (l == "#", l)) if letters else None
        letter = (letter or "").strip().upper()[:1]
        if letter and (letter == "#" or "A" <= letter <= "Z"):
            found = [r for r in found if r[1] == letter]
        total = len(found)
        page = [r[0] for r in found[max(0, offset):max(0, offset) + max(1, min(limit, 500))]]
        rows = self._rows(page)
        out = {"total": total, "games": self._cards(self._gather(rows, words) if gather else rows)}
        if index is not None:
            out["letters"] = index
        if not total and q and suggest:
            near = self._meant(q)
            if near and self.games(system, near, decade, notes, sort, 0, 1, shots, credits, matched, letter, False,
                                   device, stamp, tier, collection, year, to, suggest=False)["total"]:
                out["meant"] = near
        return out

    def _rows(self, keys: list[str]) -> list[dict]:
        """The CARD_SQL rows of these games, in this order."""
        got = {}
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            got.update({r["key"]: r for r in self.store.all(
                f"{self.CARD_SQL} AND g.key IN ({','.join('?' * len(part))})", part)})
        return [got[k] for k in keys if k in got]

    # How many Wikipedias write about a game.
    FAME = "COALESCE((SELECT kn.links FROM catalog kn WHERE kn.system = g.system AND kn.qid = m.qid), 0)"
    SEARCHED = "searchable(g.name || ' ' || COALESCE(g.developer, '') || ' ' || COALESCE(g.publisher, ''))"

    def _search_lines(self) -> tuple[list[tuple[str, str]], collections.Counter]:
        """What a search can find, to look for a near miss in: (what is searched, its name) for every game
        and every person or company credited, and how often each word is among them. Read again when the
        library or the credits change."""
        mark = (tuple(self.store.one("SELECT COUNT(*) AS n, MAX(seen_at) AS s, MAX(added_at) AS a "
                                     "FROM games WHERE hidden = 0").values()),
                self.store.one("SELECT COUNT(*) AS n FROM labels")["n"],
                adult.hiding(self.store), adult.mark(self.store))
        seen, kept = self._search_lines_cache
        if seen == mark:
            return kept
        lines = [(" ".join(match.tokens(" ".join(filter(None, (r["name"], r["developer"], r["publisher"]))))), r["name"])
                 for r in self.store.all(f"SELECT DISTINCT g.name, g.developer, g.publisher FROM games g "
                                         f"WHERE g.hidden = 0{adult.game_sql(self.store, 'g')}")]
        lines += [(" ".join(match.tokens(r["label"])), r["label"]) for r in self.store.all(
            "SELECT DISTINCT label FROM labels WHERE COALESCE(label, '') != ''")]
        words = collections.Counter(w for line, _ in lines for w in line.split() if len(w) >= 3 and not w.isdigit())
        self._search_lines_cache = (mark, (lines, words))
        return lines, words

    def _meant(self, q: str) -> str:
        """The text nearest to a search that found nothing: its words with the fewest of them changed for one
        spelled like it, such that a game, a person or a company here has them all. '' when none is near."""
        asked = match.tokens(q)[:6]
        if not asked:
            return ""
        lines, words = self._search_lines()
        options = []
        for w in asked:
            near = [(w, 1.0)]
            if len(w) >= 3 and not w.isdigit():
                pool = [v for v in words if abs(len(v) - len(w)) <= 2 and v != w and (v[0] == w[0] or v[-2:] == w[-2:])]
                near += [(v, difflib.SequenceMatcher(None, w, v).ratio())
                         for v in difflib.get_close_matches(w, pool, n=5, cutoff=.74)]
            options.append(near)
        have = {v: {n for n, (line, _) in enumerate(lines) if f" {v}" in f" {line}"}
                for v in {v for near in options for v, _ in near}}
        best = None
        for combo in itertools.product(*options):
            text = " ".join(v for v, _ in combo)
            if text == " ".join(asked):
                continue
            found = set.intersection(*(have[v] for v, _ in combo))
            if found:
                rank = (sum(v != w for (v, _), w in zip(combo, asked)), -sum(r for _, r in combo), -len(found))
                if best is None or rank < best[0]:
                    best = (rank, text, found)
        if not best:
            return ""
        # Its name as the library writes it when the words are one's whole name: Super Mario Bros., not "super mario bros".
        whole = [name for line, name in (lines[n] for n in best[2]) if match.tokens(name) == best[1].split()]
        return min(whole, key=len) if whole else best[1]

    def timeline(self) -> dict:
        rows = self.store.all(
            f"""SELECT g.year, COUNT(*) AS games,
                      SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS notes
               FROM games g LEFT JOIN matches m ON m.key=g.key LEFT JOIN items i ON i.qid=m.qid
               LEFT JOIN articles a ON a.title=i.enwiki
               WHERE g.hidden=0 AND g.year IS NOT NULL{copies.shown_sql(self.store)}{adult.game_sql(self.store, "g")}
               GROUP BY g.year ORDER BY g.year""")
        if not rows and not follow.has_library(self.store):
            rows = self._explored_years()
        firsts = {}
        for s in systems.SYSTEMS:
            firsts.setdefault(s.year, []).append(s.name)
        present = set(follow.followed(self.store))
        launches = [{"year": s.year, "name": s.name, "id": s.id} for s in systems.SYSTEMS
                    if s.id in present]
        out = {"years": rows, "launches": sorted(launches, key=lambda l: l["year"])}
        try:  # the years' headlines and the machines on sale (years.py); the list stands without them
            out.update(self._year_stories())
        except Exception as e:
            self.store.log("history", f"The Timeline's year stories could not be told: {e}")
        return out

    def _year_stories(self) -> dict:
        """``{stories, machines}`` for the Timeline, made again only when what they read changes,
        and while a sync keeps changing it, at most every STORIES_EVERY."""
        mark = tuple(tuple((self.store.one(sql) or {}).values()) for sql in (
            "SELECT COUNT(*) AS n, MAX(fetched_at) AS at FROM articles WHERE title LIKE '% in video games'",
            "SELECT COUNT(*) AS n FROM catalog", "SELECT MAX(linked_at) AS at FROM dump_state",
            "SELECT COUNT(*) AS n, MAX(seen_at) AS at FROM games WHERE hidden = 0",
            "SELECT COUNT(*) AS n, MAX(matched_at) AS at FROM matches", "SELECT COUNT(*) AS n, MAX(fetched_at) AS at FROM machines")) + (
                adult.hiding(self.store), adult.mark(self.store), tuple(follow.picked(self.store)))
        cached = getattr(self, "_stories_cache", None)
        # What the owner chose (the last three) shows at once; what a sync brings may wait.
        if cached and (cached[0] == mark or (cached[0][-3:] == mark[-3:] and time.time() - cached[2] < STORIES_EVERY)):
            return cached[1]
        told = {"stories": years.stories(self.store), "machines": years.alive(self.store)}
        self._stories_cache = (mark, told, time.time())
        return told

    def year_review(self, year: int) -> dict:
        """A year's page (years.py): its story, calendar, machines and best-known games as cards.
        The database only."""
        r = years.review(self.store, int(year))
        cards = self._band_cards([tuple(p) for p in r["best"]] + [tuple(e["game"]) for e in r["calendar"] if e["game"]])
        best, rest = cards[:len(r["best"])], iter(cards[len(r["best"]):])
        cal = [{**{k: v for k, v in e.items() if k != "game"}, "card": next(rest) if e["game"] else None}
               for e in r["calendar"]]
        name = {s: {"system": s, "name": systems.display(s), "short": systems.short(s),
                    "maker": systems.get(s).maker if systems.get(s) else ""}
                for s in set(r["alive"]) | set(r["launched"]) | set(r["retired"]) | {e["machine"] for e in cal if e["machine"]}}
        return {**r, "best": best, "calendar": cal, "machines": name}

    def fit(self, key: str) -> dict:
        """Where a game fits (fits.py), its series and its machine's games as cards. The database only."""
        f = fits.fit(self.store, key)
        if "series" in f:
            cards = self._band_cards([tuple(p) for p in f["series"].pop("pairs")])
            if adult.hiding(self.store):
                cards = [c for c in cards if not c.get("adult")]
            f["series"]["games"] = cards
        return f

    def behind(self, key: str) -> dict:
        """How a game was made and how it sounds (making.py), its inspirations as cards. The
        database only."""
        b = making.behind(self.store, key)
        for w in (b.get("making") or {}).get("works", []):
            cards = self._band_cards([tuple(p) for p in w.pop("pairs")])
            if adult.hiding(self.store):
                cards = [c for c in cards if not c.get("adult")]
            w["games"] = cards
        return b

    def covers(self, key: str) -> dict:
        """The covers the game `key` had around the world, when they differ (boxart.regions):
        ``{system, qid, regions: [{region, title, url}]}``. The database only; each picture is
        fetched from libretro-thumbnails when the page shows it."""
        g = self.store.one("SELECT g.system, m.qid FROM games g JOIN matches m ON m.key = g.key WHERE g.key = ?", (key,))
        if not g or not g["qid"]:
            return {"regions": []}
        rows = boxart.regions(self.store, g["system"], g["qid"])
        q = urllib.parse.quote
        return {"system": g["system"], "qid": g["qid"],
                "regions": [{**r, "url": f"/media/box?system={q(g['system'])}&qid={q(g['qid'])}&region={q(r['region'])}"}
                            for r in rows]}

    def person(self, q: str) -> dict:
        """The person a search names (fits.py), their games as cards; their article is read now
        when it was never read, and ``reading`` says so, so the page can ask again. A search that
        names a technique (techniques.py), an engine (engines.py) or a studio (studios.py) gets its
        card instead, ``kind`` "technique", "engine" or "studio"."""
        tid = techniques.find(q)
        t = techniques.told(self.store, tid) if tid else None
        kind = "technique"
        if not t:
            eid = engines.find(q)
            t, kind = (engines.told(self.store, eid) if eid else None), "engine"
        if not t and (sid := studios.find(self.store, q)):
            t, kind = studios.told(self.store, sid), "studio"
        if t:  # a technique, an engine or a studio, not a person
            years = t.pop("years")
            games = [{**c, "year": y or c.get("year")} for c, y in zip(self._band_cards(t["games"]), years)]
            if adult.hiding(self.store):
                games = [c for c in games if not c.get("adult")]
            return {**t, "kind": kind, "games": games}
        p = fits.person(self.store, (q or "")[:120])
        if not p:
            return {}
        if p["kind"] == "credit":
            cards = self._band_cards([tuple(x) for x in p["games"]])
            games = [{**c, "year": y or c.get("year")} for c, y in zip(cards, p.pop("years"))]  # the year it came out
            if adult.hiding(self.store):
                games = [c for c in games if not c.get("adult")]
            p["games"] = games
        title = p.get("title")
        if title and not p["lead"] and self.contact() \
                and not self.store.one("SELECT 1 AS x FROM articles WHERE title = ?", (title,)) \
                and not history.failed_recently(self.store, "article", title):
            def read(job, title=title):
                try:
                    history.save_article(self.store, title, wikipedia.fetch(self.client().interactive(), title))
                except (wclient.Unavailable, wclient.Stopped):
                    raise
                except Exception as e:
                    history.record_failure(self.store, "article", title, e)
            self.jobs.submit(NOW_LANE, f"person:{title}", "Reading about a person", read, key=f"person:{title}")
            p["reading"] = True
        return p

    def _explored(self) -> tuple[str, list]:
        """The catalogue games of the systems picked to explore, one row per game (its best-known
        system's): SQL over ``catalog c`` and its arguments, for the Timeline with no library. Only
        those a dump backs there (``catalog.dumped`` not 0), as everywhere games are told of."""
        ids = follow.picked(self.store) or [""]
        return (f"""SELECT * FROM (SELECT c.*, ROW_NUMBER() OVER (PARTITION BY c.qid ORDER BY c.links DESC, c.system) AS one
                    FROM catalog c WHERE c.system IN ({','.join('?' * len(ids))}) AND COALESCE(c.kind, '') = ''
                    AND c.dumped IS NOT 0 AND c.year IS NOT NULL{adult.catalog_sql(self.store, "c")}) c WHERE c.one = 1""", ids)

    def _explored_years(self) -> list[dict]:
        """The Timeline's years with no library: the followed systems' games by year, those with an
        article read counted as with notes."""
        sql, args = self._explored()
        return self.store.all(f"""SELECT c.year, COUNT(*) AS games,
                                         SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS notes
                                  FROM ({sql}) c LEFT JOIN items i ON i.qid = c.qid
                                  LEFT JOIN articles a ON a.title = COALESCE(i.enwiki, c.enwiki)
                                  GROUP BY c.year ORDER BY c.year""", args)

    def year(self, year: int, to: int | None = None, best: int = 0) -> dict:
        """The games first released in a year, or in year..to (both included) for a run of quiet years, and
        how many there are. `best` keeps that many, the best known first and each once, for the Timeline.
        With no library, the followed systems' games of those years, best known first, as want cards."""
        to = max(int(year), int(to)) if to else int(year)
        if not follow.has_library(self.store):
            sql, args = self._explored()
            rows = self.store.all(f"SELECT * FROM ({sql}) c WHERE c.year BETWEEN ? AND ? "
                                  "ORDER BY c.links DESC, c.label LIMIT ?", (*args, int(year), to, best or -1))
            total = self.store.one(f"SELECT COUNT(*) AS n FROM ({sql}) c WHERE c.year BETWEEN ? AND ?", (*args, int(year), to))
            out = {"year": year, "total": total["n"],
                   "games": self._want_cards([{**r, "systems": [r["system"]]} for r in rows])}
            if to != year:
                out["to"] = to
            return out
        once = copies.shown_sql(self.store) + adult.game_sql(self.store, "g") + " AND g.year BETWEEN ? AND ?"
        if best:
            out = {"year": year, "games": self._best_known(" AND g.year BETWEEN ? AND ?", [int(year), to], best),
                   "total": self.store.one(f"SELECT COUNT(*) AS n FROM games g WHERE g.hidden = 0{once}", (int(year), to))["n"]}
        else:
            rows = self.store.all(f"{self.CARD_SQL}{once} ORDER BY g.year, g.released, g.sort_name", (int(year), to))
            out = {"year": year, "games": self._cards(self._gather(rows)), "total": len(rows)}
        if to != year:
            out["to"] = to
        return out

    def best_known(self, system: str, n: int = 18) -> dict:
        """The games you have on a system that the most Wikipedias write about, each once: a row for its page."""
        return {"games": self._best_known(" AND m.qid IS NOT NULL AND g.system = ?", [system], max(1, min(n, 60)))}

    def _best_known(self, where: str, args: list, n: int) -> list[dict]:
        """Cards for the best-known games on the shelf that pass `where`, each once: of the files matched to
        one game (Pac-Man, Ninja Pac Man, 3D-Man) the one that goes by its name. A clone with a name of its
        own comes after the rest: it is not what the world knows."""
        rows = self.store.all(f"""{self.CARD_SQL.replace("SELECT g.key", f"SELECT i.label, {self.FAME} AS fame, g.key", 1)}
                                  {copies.shown_sql(self.store)}{adult.game_sql(self.store, "g")}{where}
                                  ORDER BY fame DESC, m.qid, g.cover = '', g.sort_name LIMIT ?""", [*args, n * 12])
        best: dict[str, tuple] = {}
        for r in rows:
            name, label = match.tokens(r["name"]), match.tokens(r["label"] or r["name"])
            alike = 2 if name == label else 1 if set(name) & set(label) - match.STOP else 0
            q = r["rank_qid"] or r["key"]
            if q not in best or alike > best[q][0]:
                best[q] = (alike, r)
        picked = [r for a, r in sorted(best.values(), key=lambda x: x[0] == 0)]  # stable: best known first
        return self._shelf_cards(self._gather(picked))[:n]

    # -- one game -----------------------------------------------------------------------------

    def game(self, key: str) -> dict | None:
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not g:
            return None
        # A game someone looks at has its article read early by the next sync.
        # Known to the hour: opening it again doesn't wait for whatever is writing.
        seen = self.store.one("SELECT at FROM opened WHERE key=?", (key,))
        if not seen or not 0 <= time.time() - seen["at"] < 3600:
            self.store.run("INSERT OR REPLACE INTO opened(key, at) VALUES(?,?)", (key, time.time()))
        m = self.store.one("SELECT * FROM matches WHERE key=?", (key,))
        item = article = None
        sysdef = systems.get(g["system"])
        if m and m["qid"]:
            item = self.store.one("SELECT * FROM items WHERE qid=?", (m["qid"],))
        facts, releases, links = self._credits(item, g["system"], key)
        if item and item["enwiki"]:
            article = self.store.one("SELECT * FROM articles WHERE title=?", (item["enwiki"],))
        self._further_reading(links, article)
        cands = json.loads(m["candidates"]) if m and m["candidates"] else []
        on = self.store.all(
            """SELECT d.id, d.name, MIN(f.path) AS path FROM device_files f JOIN devices d ON d.id=f.device_id
               WHERE f.game_key=? GROUP BY d.id ORDER BY d.name""", (key,))
        transfers = self.store.all(
            """SELECT t.*, d.name AS device FROM transfers t JOIN devices d ON d.id=t.device_id
               WHERE t.game_key=? ORDER BY t.id DESC LIMIT 5""", (key,))
        art = self._article_view(article)
        need = needs.of_game(self.store, g)
        devices_ = [{"id": d["id"], "name": d["name"],
                     "fit": needs.fit(needs.levels(need), g["system"], needs.profile(d["profile"]))}
                    for d in self.store.all("SELECT id, name, profile FROM devices ORDER BY name")]
        rank: dict = self._rank_fields({})
        if m and m["qid"]:
            rank = self._standing(g["system"], m["qid"])
        return {
            "key": g["key"], "name": g["name"], "system": g["system"],
            "system_name": systems.display(g["system"]), "path": g["path"],
            "year": g["year"], "released": g["released"], "developer": g["developer"],
            "publisher": g["publisher"], "genre": g["genre"], "players": g["players"],
            "description": g["description"], "size": g["size"],
            "cover": bool(g["cover"] or self._copy_cover(key)), "shots": len(json.loads(g["screenshots"] or "[]")),
            **self._pictures(g, m),
            "match": {"qid": m["qid"] if m else None, "method": m["method"] if m else None,
                      "score": m["score"] if m else None, "candidates": cands,
                      "label": item["label"] if item else None,
                      "description": item["description"] if item else None,
                      "enwiki": self._enwiki(g["system"], m, item, cands)},
            "history": self._history_state(m, item, article),
            "fetching": self._read_on_open(m, item, article, key),
            "also": self._also(g, m["qid"] if m else None),
            "pieces": pieces.of_game(self.store, key), "piece_of": pieces.home(self.store, key),
            "collection": series.of_game(self.store, key),
            "facts": facts, "releases": releases, "article": art, "links": links,
            "further": self._go_further(item, g["system"], (item or {}).get("label") or g["name"]),
            "pictures_from": self._pictures_from(g),
            "local_links": self._local_links(art, key), "on_devices": on, "transfers": transfers,
            "devices": devices_, "has_header": bool(sysdef and sysdef.header),
            "needs": needs.shown(need), "needs_cleared": needs.cleared(self.store, key),
            "need_kinds": [{"id": n.id, "label": n.label, "group": n.group} for n in needs.NEEDS.values()],
            "contact": bool(self.contact()), **rank,
            "dumps": self._game_dumps(g, m["qid"] if m else None, (item or {}).get("label") or g["name"]),
            "corrected": corrections.of_game(self.store, g["system"], m["qid"] if m else None),
            "known_dump": self._known_dump(g),
            "old_credits": next(iter(gamelists.old_credits(self.store, key)), None),
            "adult": adult.is_adult_game(self.store, key),
            "adult_content": adult.mode(self.store),
            "adult_subject": self._adult_subject(key, m),
        }

    def _adult_subject(self, key: str, m: dict | None) -> str:
        if m and m.get("qid"):
            return m["qid"]
        c = self.store.one("SELECT sha1 FROM cartridge WHERE key = ? AND sha1 IS NOT NULL AND sha1 != ''", (key,))
        if c:
            return "sha1:" + c["sha1"].lower()
        f = self.store.one("SELECT sha1 FROM folder_files WHERE key = ? AND sha1 IS NOT NULL AND sha1 != '' "
                           "ORDER BY place LIMIT 1", (key,))
        return "sha1:" + f["sha1"].lower() if f else ""

    def _known_dump(self, g: dict) -> dict | None:
        """The verified dump a library file is ({name, source}), for the picker to say that a pin
        says which game that dump is too (_pin_dump); None when it is none, or its system has no
        catalogue to correct."""
        sysdef = systems.get(g["system"])
        d = dumps.of_key(self.store, g["key"]) if sysdef and sysdef.platforms else None
        return {"name": d["name"], "source": dumps.SOURCE_NAMES.get(d["source"], d["source"])} if d else None

    def _game_dumps(self, g: dict, qid: str | None, name: str) -> dict | None:
        """What the dump lists say of a library game on its system (dumps.facts): of its Wikidata
        game, else of the game its file's sha1 is a dump of."""
        if qid:
            got = dumps.facts(self.store, g["system"], name, qid=qid)
            if got:
                return got
        tid = dumps.of_file(self.store, g["key"])
        return dumps.facts(self.store, g["system"], name, title_id=tid) if tid else None

    def _credits(self, item: dict | None, system: str, key: str = "") -> tuple[list, list, list]:
        """A Wikidata item's credits (facts), its releases, and links to it (Wikidata and the
        sites it names). Values that are games in this library, other than `key`, carry its key."""
        facts: list[dict] = []
        releases: list[dict] = []
        links: list[dict] = []
        if not item:
            return facts, releases, links
        sysdef = systems.get(system)
        data = json.loads(item["facts"] or "{}")
        raw = data.get("facts", {})
        names = {r["qid"]: r for r in self._labels(raw)}
        for prop in FACT_ORDER:
            if prop not in raw or prop == "P577":
                continue
            vals = []
            seen = set()
            for v in raw[prop]:
                if "id" in v:
                    lab = names.get(v["id"], {})
                    val = {"text": lab.get("label") or v["id"], "qid": v["id"],
                           "wiki": lab.get("enwiki")}
                elif "text" in v:
                    val = {"text": v["text"]}
                else:
                    continue
                # One statement per release often names the same publisher again.
                if (val.get("qid"), val["text"]) not in seen:
                    seen.add((val.get("qid"), val["text"]))
                    vals.append(val)
            if vals:
                facts.append({"prop": prop, "label": wikidata.FACTS[prop], "values": vals,
                              "group": "people" if prop in PEOPLE else
                              "companies" if prop in COMPANIES else "work"})
        here = set(sysdef.platforms) if sysdef else set()
        for v in raw.get("P577", []):
            if v.get("date"):
                places = [names.get(p, {}).get("label") or p for p in v.get("places", [])]
                plat = names.get(v.get("platform"), {}).get("label") if v.get("platform") else None
                releases.append({"date": v["date"], "places": places, "platform": plat,
                                 "platform_qid": v.get("platform"),
                                 "here": bool(v.get("platform")) and v.get("platform") in here})
        self._local_values(facts, key, system)
        releases.sort(key=lambda r: r["date"])
        links.append({"label": "Wikidata", "url": f"https://www.wikidata.org/wiki/{item['qid']}"})
        return facts, releases, links

    def _linked(self, key: str) -> str:
        """The SQL clause for the games ``g`` that a game's page may link to: those of the shelf, and
        no hidden adult game unless the page is one's."""
        return " AND g.hidden=0" + ("" if key and adult.is_adult_game(self.store, key) else adult.game_sql(self.store))

    @staticmethod
    def _further_reading(links: list[dict], article: dict | None) -> None:
        """Wikipedia first, when its article is read."""
        if article:
            links.insert(0, {"label": "Wikipedia", "url": wikipedia.page_url(article["title"])})

    @staticmethod
    def _go_further(item: dict | None, system: str, title: str) -> dict:
        """The sites that know the game, by what a visit gives you, and searches where they have
        no id for it (further.links)."""
        data = json.loads(item["facts"] or "{}") if item else None
        sysdef = systems.get(system)
        return further.links(data, system, title, sysdef.platforms if sysdef else ())

    def _article_view(self, article: dict | None) -> dict | None:
        """A stored article as the page shows it, signed with its title and revision, and the month
        of the pressing it came from while it is that pressing's copy."""
        if not article:
            return None
        return {"title": article["title"], "revid": article["revid"],
                "pressing": pressing.article_month(self.store, article["title"], article["revid"]),
                "url": wikipedia.page_url(article["title"]),
                "revision_url": wikipedia.revision_url(article["title"], article["revid"]),
                "lead": article["lead"], "sections": json.loads(article["sections"] or "[]"),
                "words": article["words"], "fetched_at": article["fetched_at"]}

    def _local_links(self, art: dict | None, key: str = "") -> dict:
        """Links inside the article that are other games in this library: title -> a game's key."""
        local: dict = {}
        if not art:
            return local
        titles = set()
        for h in [art["lead"]] + [s["html"] for s in art["sections"]]:
            titles.update(re.findall(r'data-wiki="([^"]+)"', h))
        if titles:
            import html as _html
            titles = {_html.unescape(t) for t in titles}
            qmarks = ",".join("?" * len(titles))
            for r in self.store.all(
                    f"""SELECT i.enwiki, MIN(g.key) AS key FROM items i
                        JOIN matches m ON m.qid=i.qid JOIN games g ON g.key=m.key
                        WHERE i.enwiki IN ({qmarks}){self._linked(key)} GROUP BY i.enwiki""", list(titles)):
                if r["key"] != key:
                    local[r["enwiki"]] = r["key"]
        return local

    def _standing(self, system: str, qid: str) -> dict:
        """A matched game's crest and stamp, with the stamp chosen by hand if any, for its page."""
        rk = self.store.one("SELECT * FROM ranks WHERE system=? AND qid=?", (system, qid))
        rank = self._rank_fields({**(rk or {}), "qid": qid})
        chosen = self.store.one("SELECT stamp FROM stamp_overrides WHERE system=? AND qid=?", (system, qid))
        rank["stamp_chosen"] = None if chosen is None else (chosen["stamp"] or "none")
        rank["stamps"] = [{"id": x, "name": ranking.STAMP_NAMES[x]} for x in ranking.STAMPS]
        return rank

    # -- a game you don't have -------------------------------------------------------------------

    def item(self, system: str, qid: str, open_: bool = False) -> dict | None:
        """The page for a catalogue game you don't have on this system: its article, credits,
        pictures and request. None when the system's catalogue doesn't list it. When the library
        has it on this system, only {"owned": its key}, for the page to go there instead.

        Only `open_` (the page itself, opened or refreshed) reads its history from Wikimedia; any
        other look (a preview on a card) reads nothing, and only says whether a read is under way."""
        if not re.fullmatch(r"Q\d+", qid or "") or not systems.get(system):
            return None
        owned = self.store.one(
            """SELECT g.key FROM matches m JOIN games g ON g.key = m.key
               WHERE m.qid = ? AND g.system = ? AND g.hidden = 0 ORDER BY g.sort_name, g.key LIMIT 1""",
            (qid, system))
        if owned:
            return {"owned": owned["key"]}
        cat = self.store.one("""SELECT c.*, b.name AS box FROM catalog c
                                LEFT JOIN boxart b ON b.system = c.system AND b.qid = c.qid
                                WHERE c.system = ? AND c.qid = ?""", (system, qid))
        if not cat:
            return None
        item = self.store.one("SELECT * FROM items WHERE qid=?", (qid,))
        facts, releases, links = self._credits(item, system)
        article = None
        if item and item["enwiki"]:
            article = self.store.one("SELECT * FROM articles WHERE title=?", (item["enwiki"],))
        fixed = corrections.of_game(self.store, system, qid)
        # A name you corrected wins over the item's own (catalog.label holds the corrected one).
        name = cat["label"] if "label" in fixed["fixed"] else (item or {}).get("label") or cat["label"]
        m = {"qid": qid}
        enwiki = self._enwiki(system, m, item, [])
        self._further_reading(links, article)
        if enwiki and not article:  # the page leads to the article before it is read, too
            links.insert(0, {"label": "Wikipedia", "url": wikipedia.page_url(enwiki)})
        notes = self._article_view(article)
        out = {
            "qid": qid, "system": system, "system_name": systems.display(system),
            "short": systems.short(system), "name": name, "year": cat["year"],
            "links_count": cat["links"] or 0,
            "box": self._box_tag(cat["box"]),
            **self._item_pictures(system, qid),
            "match": {"qid": qid, "label": item["label"] if item else None,
                      "description": item["description"] if item else None,
                      "enwiki": enwiki},
            "history": self._history_state(m, item, article),
            "fetching": self._read_on_open(m, item, article) if open_
            else self.jobs.pending(read_key(qid), NOW_LANE) is not None,
            "elsewhere": self._elsewhere(qid, system),
            "facts": facts, "releases": releases, "article": notes, "links": links,
            "further": self._go_further(item, system, name),
            "local_links": self._local_links(notes), "contact": bool(self.contact()),
            "not_interested": bool(self.store.one("SELECT 1 AS x FROM not_interested WHERE qid=?", (qid,))),
            "dumped": cat["dumped"], "dumps": dumps.facts(self.store, system, name, qid=qid), "corrected": fixed,
            "adult": adult.is_adult_item(self.store, system, qid),
            "adult_content": adult.mode(self.store),
            "adult_subject": qid,
            **self._rank_fields({**(self.store.one("SELECT * FROM ranks WHERE system=? AND qid=?",
                                                  (system, qid)) or {}), "qid": qid}),
        }
        out["request"] = self._item_request(system, qid)
        return out

    def _item_request(self, system: str, qid: str) -> dict | None:
        """The last request for this game on this system that wasn't cancelled: its state, progress
        and what was last said of it."""
        r = self.store.one("SELECT id, system, state, progress, detail FROM requests WHERE system=? AND qid=? "
                           "AND state != 'cancelled' ORDER BY id DESC LIMIT 1", (system, qid))
        return self._request_view(r, full=True) if r else None

    def item_request(self, system: str, qid: str, ref: str = "") -> dict:
        """How the request on an item page is going, for the page to watch while a plugin works on
        it. `ref` names a dump-only game's page."""
        if ref:
            t = dumps.resolve(self.store, system, ref)
            if not t:
                raise KeyError(ref)
            self.plugins.emit("requests.viewed")
            return {"request": self._dump_request(system, t)}
        if not re.fullmatch(r"Q\d+", qid or ""):
            raise KeyError(qid)
        self.plugins.emit("requests.viewed")
        return {"request": self._item_request(system, qid)}

    def _dump_request(self, system: str, t: dict) -> dict | None:
        """The last request for a dump-only game that wasn't cancelled: by any of its dumps' sha1, or
        one made by its name alone."""
        shas = dumps.sha1s(self.store, t["id"])
        r = self.store.one(
            f"""SELECT id, system, state, progress, detail FROM requests WHERE system = ? AND state != 'cancelled'
                AND (sha1 IN ({",".join("?" * len(shas))}) OR (qid IS NULL AND sha1 IS NULL AND lower(title) = lower(?)))
                ORDER BY id DESC LIMIT 1""", (system, *shas, names.display(t["name"])))
        return self._request_view(r, full=True) if r else None

    # What a dump-only game's page says it is, when it is no game as sold (titles.kind).
    DUMP_KINDS = {"proto": "A prototype: every known dump of it is unreleased.",
                  "demo": "A demo: every known dump of it is one.",
                  "not_game": "Not a game: an add-on, a utility or a system's own software.",
                  "compilation": "A compilation of other games.",
                  "pirate": "A pirate cartridge.",
                  "aftermarket": "An aftermarket release, made after the system's day.",
                  "unlicensed": "An unlicensed release."}

    def dump_item(self, system: str, ref: str) -> dict | None:
        """The page for a game only the dump lists know (#/item/<system>/d-<sha1>): what its dumps
        say (dumps.facts), its year, makers and genre from libretro's rdb, its request and whether
        you passed on it. Any of its dumps' sha1 names it. None when no dump here has that sha1.
        {"item": qid} once it has joined a Wikidata game, for the page to go there; {"owned": key}
        when a library file is one of its dumps. Nothing is read from the network."""
        if not systems.get(system):
            return None
        t = dumps.resolve(self.store, system, ref)
        if not t:
            return None
        # Joined: its item's page, once the system's catalogue lists it (a correction can join an item
        # it doesn't list yet: this page stays until a catalogue read files it here).
        if t["qid"] and self.store.one("SELECT 1 AS x FROM catalog WHERE system = ? AND qid = ?", (system, t["qid"])):
            return {"item": t["qid"]}
        have = dumps.owned(self.store, system, t["id"])
        if have:
            return {"owned": have}
        name = names.display(t["name"])
        shas = dumps.sha1s(self.store, t["id"])
        said = dumps.facts(self.store, system, name, title_id=t["id"])
        langs = sorted({x for r in self.store.all("SELECT langs FROM dumps WHERE title = ?", (t["id"],))
                        for x in (r["langs"] or "").split(",") if x})
        marks = ",".join("?" * len(shas))
        out = {"ref": dumps.ref(shas[0]), "sha1": shas[0], "system": system, "system_name": systems.display(system),
               "corrected": corrections.of_dump(self.store, system, t["id"]), "joined": t["qid"],
               "short": systems.short(system), "name": name, "year": t["year"], "month": t["month"],
               "developer": t["developer"] or "", "publisher": t["publisher"] or "", "genre": t["genre"] or "",
               "kind": t["kind"] or "", "kind_note": self.DUMP_KINDS.get(t["kind"] or "", ""),
               "langs": ",".join(langs), "dumps": said, "links": [],
               "further": self._go_further(None, system, name), "contact": bool(self.contact()),
               "not_interested": bool(self.store.one(
                   f"SELECT 1 AS x FROM not_interested WHERE system = ? AND sha1 IN ({marks})", (system, *shas))),
               "request": self._dump_request(system, t),
               "adult": bool(adult.adult_sha1s(self.store, system, shas)),
               "adult_content": adult.mode(self.store),
               "adult_subject": "sha1:" + shas[0],
               **self._take_views(system, frames.of_title(self.store, self.config.data / "frames", system, t["id"],
                                                          every=True))}
        self._add_languages([out])
        out["language_names"] = [names.LANGUAGE_NAMES.get(x, x) for x in langs]
        return out

    def _item_pictures(self, system: str, qid: str) -> dict:
        """An item page's art tag, Picture Disc's takes for the game (through its title in the dump
        lists, frames.of_item) and the fetched pictures to ask /media/item for: a title screen and a
        snap no take fills, under the name boxart.py found for the item. The tag names the pictures
        here, so it changes when one arrives, and when pictures are forgotten."""
        ikey = art.item_key(system, qid)
        shown = self._take_views(system, frames.of_item(self.store, self.config.data / "frames", system, qid,
                                                        every=True))
        view = art.item_view(self.store, system, qid)
        view["fill"] = [k for k in view["fill"] if k not in {t["kind"] for t in shown["frames"]}]
        return {"art": _art(*art.files(self.store, ikey), era=self._era), **view, **shown}

    def _take_views(self, system: str, every: list[dict]) -> dict:
        """A page's Picture Disc takes, from every take of its dump: ``frames``, those it shows (less
        those you said are wrong), and ``frame_fix``, what "A picture is wrong" offers (frames.fix)."""
        found = frames.keep(every, system, corrections.pictures(self.store))
        return {"frames": [frames.view(t) for t in found], "frame_fix": frames.fix(self.store, system, every)}

    def item_frame(self, system: str, qid: str, ref: str, take: str) -> Path | None:
        """One of Picture Disc's takes for a game you don't have: a Wikidata game's (`qid`) or a
        dump-only game's (`ref`, its page key)."""
        folder = self.config.data / "frames"
        # Every take, those you said are wrong too: "A picture is wrong" shows them to take back.
        if re.fullmatch(r"Q\d+", qid or ""):
            found = frames.of_item(self.store, folder, system, qid, every=True)
        else:
            t = dumps.resolve(self.store, system, ref)
            found = frames.of_title(self.store, folder, system, t["id"], every=True) if t else []
        return next((frames.path(folder, t) for t in found if t["take"] == take), None)

    def _add_frames(self, games: list[dict]) -> None:
        """A card's stand-in for a box it lacks, for games you don't have: the first of Picture Disc's
        takes for the game (its title screen, else its gameplay), as `frame`. Only on systems the
        frames cover, so a library with none asks nothing."""
        folder = self.config.data / "frames"
        have = frames.systems(folder)
        for g in games:
            if g.get("box") or g.get("system") not in have:
                continue
            found = frames.of_item(self.store, folder, g["system"], g["qid"]) if g.get("qid") else \
                frames.of_dump(self.store, folder, g["system"], g["sha1"]) if g.get("sha1") else []
            if found:
                g["frame"] = found[0]["take"]

    def _elsewhere(self, qid: str, system: str) -> list[dict]:
        """The same Wikidata item in the library on other systems: no hidden adult game, unless it is one here."""
        shown = "" if adult.is_adult_item(self.store, system, qid) else adult.game_sql(self.store)
        rows = self.store.all(
            f"""SELECT g.key, g.name, g.system FROM matches m JOIN games g ON g.key = m.key
                WHERE m.qid = ? AND g.hidden = 0{shown} ORDER BY g.sort_name, g.key""", (qid,))
        out, seen = [], set()
        for r in rows:
            if r["system"] not in seen:
                seen.add(r["system"])
                out.append({"key": r["key"], "name": r["name"], "system": r["system"],
                            "system_name": systems.display(r["system"])})
        return out

    def _pictures(self, g: dict, m: dict | None) -> dict:
        """The game page's art tag, Picture Disc's takes for its file, and which fetched pictures to
        show where the library has none and no take fills the slot."""
        lacks = any(art.lacks(g, k) for k in art.KINDS)
        every = self._frames(g)
        found = frames.keep(every, g["system"], corrections.pictures(self.store))
        view = art.view(self.store, {**g, "qid": m["qid"] if m else None})
        borrowed = "" if g["cover"] else self._copy_cover(g["key"])
        view["fill"] = [k for k in view["fill"] if k not in {t["kind"] for t in found} and not (borrowed and k == "box")]
        if found:  # a take written into the library shows as the library's own, not twice
            copied = gamelists.held(self.store, g["key"], json.loads(g["screenshots"] or "[]"), g["folder"])
            found = [t for t in found if t["take"] not in copied]
        return {"art": _art(g["cover"] or borrowed, g["screenshots"], *art.files(self.store, g["key"]),
                            *[t["take"] for t in found], era=self._era if lacks else 0),
                **view, "frames": [frames.view(t) for t in found],
                "frame_fix": frames.fix(self.store, g["system"], every)}

    def _copy_cover(self, key: str) -> str:
        """The library cover of the copy that lends this game its own ('' for none): copies.box."""
        r = self.store.one("SELECT b.cover FROM copies c JOIN games b ON b.key = c.box WHERE c.key = ? AND b.key != c.key", (key,))
        return r["cover"] if r else ""

    def _frames(self, g: dict) -> list[dict]:
        """A library game's Picture Disc takes (frames.of_game), every one, those you said are wrong too. A
        file of a system the frames cover that no one has hashed yet is hashed now, while the page
        waits, when it is small (FRAMES_HASH_NOW); a larger one waits for read_cartridges."""
        folder = self.config.data / "frames"
        if g["system"] not in frames.systems(folder):
            return []
        if frames.sha1_of(self.store, g["key"]) is None and (g.get("size") or 0) <= FRAMES_HASH_NOW and g.get("library"):
            try:
                self._cartridge_facts(g)
            except OSError:
                pass
        return frames.of_game(self.store, folder, g["key"], every=True)

    def _pictures_from(self, g: dict) -> list[str]:
        """Where a library game's own pictures came from, for the line under the page: the library
        (its scraper's), and IGDB when Liner Notes wrote IGDB's into the gamelist for it. What
        libretro-thumbnails fills in is credited apart (art.view)."""
        if not g["cover"] and not json.loads(g["screenshots"] or "[]"):
            return []
        out = ["library"]
        ig = self.store.one("SELECT i.data FROM igdb i JOIN written w ON w.key = i.key "
                            "WHERE i.key = ? AND i.game IS NOT NULL", (g["key"],))
        data = json.loads(ig["data"] or "{}") if ig else {}
        if data.get("cover") or data.get("screenshots"):
            out.append("igdb")
        return out

    def _enwiki(self, system: str, m: dict | None, item: dict | None, cands: list[dict]) -> str | None:
        """The English Wikipedia title of the matched item, from whatever has been read so far."""
        if not m or not m["qid"]:
            return None
        if item and item.get("fetched_at") and item.get("label") is not None:
            return item["enwiki"]  # the item itself, once read, is the last word
        row = self.store.one("SELECT enwiki FROM catalog WHERE system=? AND qid=?", (system, m["qid"]))
        if row and row["enwiki"]:
            return row["enwiki"]
        return next((c.get("enwiki") for c in cands if c.get("qid") == m["qid"] and c.get("enwiki")), None)

    def _read_on_open(self, m: dict | None, item: dict | None, article: dict | None, key: str = "") -> bool:
        """Opening a matched game whose credits or article are missing or stale
        reads them now, ahead of any sync. Returns whether a read for this game
        is queued or running, so the page can say so and refresh when it ends.

        The read is the Wikidata item's, whichever page asked: its job and its 15-minute memory
        go by ``read_key(qid)``, so an item opened on three systems, or as a game you have and
        one you don't, is read once. `key`, a library game's, also counts its pin's read."""
        qid = m["qid"] if m else None
        rkey = read_key(qid) if qid else ""
        # Only a read counts: a send to a handheld carries the game's key too.
        if (key and self.jobs.pending(key, NOW_LANE)) or (rkey and self.jobs.pending(rkey, NOW_LANE)):
            return True
        if not qid or not self.contact():
            return False
        now = time.time()
        facts_due = history.facts_due(item, now)
        title = item["enwiki"] if item else None
        article_due = bool(title) and not history.failed_recently(self.store, "article", title, now) \
            and (not article or (article["checked_at"] or 0) < now - history.ARTICLE_CHECK_DAYS * history.DAY)
        if not (facts_due or article_due):
            return False
        try:
            if self.client().gate.closed_until > time.time():
                return False  # Wikimedia asked for quiet; the page says history comes later
        except (wclient.ContactMissing, ValueError):
            return False
        # Under the lock, so of two loads at once one queues the read and the
        # other sees it queued.
        with self._lock:
            # A read that came back with nothing (Wikidata down, no such item)
            # must not turn every refresh of the page into another request.
            if now - self._opened.get(rkey, 0) < OPEN_AGAIN:
                return self.jobs.pending(rkey, NOW_LANE) is not None
            if len(self._opened) > 1000:
                self._opened = {k: t for k, t in self._opened.items() if now - t < OPEN_AGAIN}
            self._opened[rkey] = now
            self.jobs.submit(NOW_LANE, f"open:{rkey}", "Reading this game's history",
                             lambda job: history.refresh_item(self.store, self.client().interactive(), qid),
                             key=rkey)
            # Clicking through twenty pages must not leave twenty reads
            # running after the person has moved on: keep the newest few.
            # A dropped page reads again when it is opened again.
            waiting = [j for j in self.jobs.queued(NOW_LANE) if j.name.startswith("open:")]
            for j in waiting[:-OPEN_QUEUED]:
                self.jobs.cancel(j.id)
                self._opened.pop(j.key, None)
        return True

    def _history_state(self, m: dict | None, item: dict | None, article: dict | None) -> dict:
        """What has been read for this game so far, so the page never claims more or less."""
        enwiki = item["enwiki"] if item else None
        return {
            "matched": bool(m and m["qid"]),
            "facts_fetched": bool(item),
            "article_fetched": bool(article),
            "article_failed": bool(enwiki and not article and
                                   history.failed_recently(self.store, "article", enwiki)),
            "read_at": history.read_at(item, article if enwiki else None),
        }

    def _local_values(self, facts: list[dict], key: str, system: str) -> None:
        """Give fact values that are games in this library (a sequel, a source) the key of one."""
        qids = {v["qid"] for f in facts for v in f["values"] if v.get("qid")}
        if not qids:
            return
        q = ",".join("?" * len(qids))
        found: dict[str, str] = {}
        rows = self.store.all(
            f"""SELECT m.qid, g.key, g.system FROM matches m JOIN games g ON g.key=m.key
                WHERE g.key != ? AND m.qid IN ({q}){self._linked(key)}
                ORDER BY g.system != ?, g.sort_name, g.key""", [key, *qids, system])
        for r in rows:
            found.setdefault(r["qid"], r["key"])
        for f in facts:
            for v in f["values"]:
                if v.get("qid") in found:
                    v["key"] = found[v["qid"]]

    def _also(self, g: dict, qid: str | None, limit: int = 24) -> list[dict]:
        """The same game elsewhere in the library: the same Wikidata item, or the same name.

        A same-name game only counts when nothing says it is a different game: not when both are
        matched to different Wikidata items (Top Gun on ZX and on NES are separate games), nor
        when their release years are more than three years apart (Batman, 1986 and 1993).
        """
        from . import match
        rows = []
        if qid:
            rows += self.store.all(
                """SELECT g.key, g.name, g.system, g.year, g.cover FROM matches m JOIN games g ON g.key=m.key
                   WHERE m.qid=? AND g.key != ? AND g.hidden=0""", (qid, g["key"]))
        # "Acme's Harbor Lights" is Harbor Lights, but "Bonk's Adventure" is not Kirby's (match.keys).
        want, wants = match.key(g["name"]), match.keys(g["name"])
        words = sorted(match.tokens(match.POSSESSIVE_RE.sub("", g["name"])), key=len, reverse=True)
        if want and words and len(words[0]) >= 3:
            for r in self.store.all(
                    """SELECT g.key, g.name, g.system, g.year, g.cover, m.qid FROM games g
                       LEFT JOIN matches m ON m.key = g.key
                       WHERE g.hidden=0 AND g.key != ? AND g.name LIKE ?""", (g["key"], f"%{words[0]}%")):
                if match.key(r["name"]) not in wants and want not in match.keys(r["name"]):
                    continue
                if qid and r["qid"] and r["qid"] != qid:
                    continue
                if g.get("year") and r["year"] and abs(int(g["year"]) - int(r["year"])) > 3:
                    continue
                rows.append(r)
        # What was found to be a copy of it, whatever its name (copies.py): first, so the limit spares them.
        twins = self.store.all("""SELECT o.key, o.name, o.system, o.year, o.cover FROM copies m JOIN copies c ON c.grp = m.grp
                                  JOIN games o ON o.key = c.key WHERE m.key = ? AND o.key != m.key""", (g["key"],))
        rows += twins
        out, seen = [], {p["key"] for p in pieces.of_game(self.store, g["key"])}  # those are listed by themselves
        if adult.hiding(self.store) and not adult.is_adult_game(self.store, g["key"]):
            seen |= adult.adult_games(self.store, [r["key"] for r in rows])
        first = {r["key"] for r in twins}
        for r in sorted(rows, key=lambda r: (r["key"] not in first, systems.display(r["system"]), r["key"])):
            if r["key"] in seen:
                continue
            seen.add(r["key"])
            out.append({"key": r["key"], "name": r["name"], "system": r["system"],
                        "system_name": systems.display(r["system"]), "year": r["year"],
                        "cover": bool(r["cover"])})
        return out[:limit]

    def _labels(self, raw: dict) -> list[dict]:
        ids = set()
        for vals in raw.values():
            for v in vals:
                if v.get("id"):
                    ids.add(v["id"])
                for p in v.get("places", []):
                    ids.add(p)
                if v.get("platform"):
                    ids.add(v["platform"])
        if not ids:
            return []
        q = ",".join("?" * len(ids))
        return self.store.all(f"SELECT qid, label, enwiki FROM labels WHERE qid IN ({q})", list(ids))

    def cartridge(self, key: str) -> dict:
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not g or not self.config.library(g["library"]):
            return {}
        sysdef = systems.get(g["system"])
        out = self._cartridge_facts(g)
        if out is None:
            return {"facts": [], "note": "This game is a folder of files, not a single cartridge image."}
        if self.dats and sysdef and sysdef.dat and out.get("crc32"):
            hit = self.dats.lookup(sysdef.dat, out)
            if hit:
                out["dat"] = hit
        if out.get("crc32") and not out.get("dat"):
            d = dumps.find(self.store, g["system"], out)  # the verified lists the names pass read
            if d:
                out["dump"] = {"name": d["name"], "source": d["source"]}
            elif t := self.store.one("SELECT listed FROM file_names WHERE system = ? AND sha1 = ?",
                                     (g["system"], out.get("sha1") or "")):
                out["dump"] = {"name": t["listed"], "source": "tosec"}
        return {**out, "evidence": corrections.evidence(out)}  # for Something wrong?'s How do you know?

    def _cartridge_facts(self, g: dict) -> dict | None:
        """A game's cartridge.describe, kept in the cartridge table while the file is unchanged; None
        for a game that is a folder of files (remembered as read, with no facts; a computer's game goes by
        the files in it, ``_folder_facts``)."""
        lib = self.config.library(g["library"])
        sysdef = systems.get(g["system"])
        path = cartridge.file_for(lib.path, g["folder"], g["path"]) if lib else None
        if not path:
            if lib and g["system"] in tosec.PREFIXES and (lib.path / g["folder"] / g["path"]).is_dir():
                return self._folder_facts(g, lib.path / g["folder"] / g["path"])
            self.store.run("INSERT OR REPLACE INTO cartridge(key, size, mtime, facts) VALUES(?, NULL, NULL, '{}')", (g["key"],))
            return None
        size, mtime = cartridge.stat_key(path)
        cached = self.store.one("SELECT * FROM cartridge WHERE key=?", (g["key"],))
        if cached and cached["size"] == size and cached["mtime"] == mtime:
            return json.loads(cached["facts"])
        with self._cartridges:
            out = cartridge.describe(path, sysdef.header if sysdef else "")
        self.store.run("INSERT OR REPLACE INTO cartridge(key, size, mtime, crc32, sha1, facts) "
                       "VALUES(?,?,?,?,?,?)", (g["key"], size, mtime, out.get("crc32"),
                                               out.get("sha1"), json.dumps(out)))
        return out

    def _folder_facts(self, g: dict, folder: Path) -> None:
        """Hash the files of a computer game that is a folder of them (``Jigsaw/`` with its tape and two
        snapshots) into folder_files, and let the first stand for the game in the cartridge table until
        TOSEC's lists say which should (tosec.settle_folders). Nothing is hashed while the folder is as
        the library last read it."""
        cached = self.store.one("SELECT size, mtime, facts FROM cartridge WHERE key = ?", (g["key"],))
        if cached and cached["facts"] != "{}" and (cached["size"], cached["mtime"]) == (g["size"], g["mtime"]):
            return
        found, read = [], 0
        for p in sorted(p for p in folder.rglob("*") if p.is_file() and not p.is_symlink() and not p.name.startswith(".")
                        and p.suffix.lower() not in tosec.DOCS):
            size = p.stat().st_size
            if size > FOLDER_FILE_MAX or read + size > FOLDER_MAX or len(found) >= FOLDER_FILES:
                continue
            read += size
            with self._cartridges:
                found.append((p.relative_to(folder).as_posix(), hashlib.sha1(p.read_bytes()).hexdigest()))
        found.sort(key=lambda f: tosec.folder_order(f[0]))
        with self.store.connect() as db:
            db.execute("DELETE FROM folder_files WHERE key = ?", (g["key"],))
            db.executemany("INSERT INTO folder_files(key, place, path, sha1) VALUES(?,?,?,?)",
                           [(g["key"], i, *f) for i, f in enumerate(found)])
            db.execute("INSERT OR REPLACE INTO cartridge(key, size, mtime, sha1, facts) VALUES(?,?,?,?,?)",
                       (g["key"], g["size"], g["mtime"], found[0][1] if found else None, '{"facts": [], "folder": true}'))

    def read_cartridges(self, limit: int = CARTRIDGE_ROUND):
        """Read the headers of the cartridges no one has opened yet, and hash them, `limit` at a time
        until none is left: for Inside the cartridge (bands.py), which reads only the cartridge table,
        and for knowing a cartridge by its verified dump (dumps.identify), which a round's systems are
        matched by again. One job in its own lane, at the lowest CPU priority and resting between
        files (CARTRIDGE_REST): the library's own use comes first. It only reads the library. A file
        that won't read is remembered as read, with no facts. The insides of disk images come first
        (pieces.read), as they take minutes where the hashing may take hours."""
        heads = _hashed_systems(self.config.data, self.config.dats)

        def work(job):
            _lowest_priority()
            marks = ",".join("?" * len(heads))
            done = matched = 0
            if pieces.read(self.store, self.config, job.stop, lambda m: setattr(job, "progress", m)):
                self.rerank()
            while not job.stop.is_set():  # a round at a time until every header is read
                rows = self.store.all(f"""SELECT g.* FROM games g LEFT JOIN cartridge c ON c.key = g.key
                                          WHERE g.hidden = 0 AND c.key IS NULL AND g.system IN ({marks})
                                          ORDER BY g.system, g.sort_name LIMIT ?""", (*heads, limit))
                if not rows:
                    break
                for g in rows:
                    if job.stop.is_set():
                        break
                    job.progress = f"{done:,} read"
                    began = time.monotonic()
                    try:
                        self._cartridge_facts(g)
                    except OSError as e:
                        self.store.run("INSERT OR REPLACE INTO cartridge(key, size, mtime, facts) VALUES(?, NULL, NULL, ?)",
                                       (g["key"], json.dumps({"facts": [], "note": str(e)})))
                    done += 1
                    took = time.monotonic() - began
                    rest = max(CARTRIDGE_REST, took * (1 / CARTRIDGE_SHARE - 1))
                    job.stop.wait(max(rest, CARTRIDGE_REST_ACTIVE) if self._someone_here() else rest)
                for sid in dict.fromkeys(g["system"] for g in rows):
                    matched += history.match_system(self.store, sid, only_new=True).get("dumps", 0)
            if not job.stop.is_set():  # and the files read before, once their dumps are read
                for sid in [s for s in history.library_systems(self.store) if s in heads]:
                    matched += history.match_system(self.store, sid, only_new=True).get("dumps", 0)
            named = [] if job.stop.is_set() else self.name_files(job.stop)
            if done or matched or named:
                self.settle_ranks()  # and the adult marks: a file may be known for one only by its hash
            return {"read": done, **({"by_dump": matched} if matched else {}), **({"named": named} if named else {})}
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("cartridges", "cartridges", "Reading cartridge headers", work)

    def name_files(self, stop=None) -> list[str]:
        """Name the computers' files by TOSEC's lists in the DAT folder or the pressing (tosec.py) and match the systems
        whose names changed again. Cheap when neither the lists nor the files did. Returns them."""
        changed = sorted(tosec.refresh(self.store, self.config.dats, stop, self.config.data / pressing.TOSEC))
        for sid in changed:
            history.match_system(self.store, sid)
            n = tosec.apply(self.store, system=sid)
            self.store.log("library", f"{systems.display(sid)}: {n} files named by TOSEC's lists")
        if changed:
            library.borrow_years(self.store)
        return changed

    def _someone_here(self) -> bool:
        """Whether someone used the page in the last couple of minutes (wclient.ACTIVE_FOR)."""
        client = self._client
        gate = client.gate if client is not None else wclient.GATE
        return time.monotonic() - gate.active_at < wclient.ACTIVE_FOR

    def read_machines(self):
        """Read the machines on the shelf that are due (machines.py): Wikidata, the article and its
        infobox, and the engineers' articles. One job in its own lane, paced by Wikimedia's gate."""
        def work(job):
            client = self.client()
            job.pause = client.gate.pause
            with wclient.stop_on(job.stop):
                try:
                    return machines.read(self.store, client, stop=job.stop,
                                         progress=lambda m: setattr(job, "progress", m))
                except (wclient.Unavailable, wclient.Stopped) as e:
                    return {"stopped": str(e) or type(e).__name__}
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("machines", "machines", "Reading about your machines", work)

    def read_years(self):
        """Read the year articles that are due (years.py), one job in its own lane."""
        def work(job):
            client = self.client()
            job.pause = client.gate.pause
            with wclient.stop_on(job.stop):
                try:
                    return years.read(self.store, client, stop=job.stop,
                                      progress=lambda m: setattr(job, "progress", m))
                except (wclient.Unavailable, wclient.Stopped) as e:
                    return {"stopped": str(e) or type(e).__name__}
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("years", "years", "Reading about the years", work)

    def read_engines(self):
        """Read which games each engine was built with (engines.py), one job in its own lane."""
        def work(job):
            client = self.client()
            job.pause = client.gate.pause
            with wclient.stop_on(job.stop):
                try:
                    return engines.read(self.store, client, stop=job.stop,
                                        progress=lambda m: setattr(job, "progress", m))
                except (wclient.Unavailable, wclient.Stopped) as e:
                    return {"stopped": str(e) or type(e).__name__}
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("engines", "engines", "Reading which games were built with which engines", work)

    def _read_engines_soon(self) -> None:
        """Start ``read_engines`` when the engines are due and background reading may run."""
        if not welcome.done(self.store) or not self.store.setting("auto_history", True) \
                or not self.contact() or self.paused or self.jobs.going("engines"):
            return
        if engines.due(self.store):
            try:
                self.read_engines()
            except Paused:
                pass

    def read_studios(self):
        """Read the studios' Wikidata items that are due (studios.py), one job in its own lane."""
        def work(job):
            client = self.client()
            job.pause = client.gate.pause
            with wclient.stop_on(job.stop):
                try:
                    return studios.read(self.store, client, stop=job.stop,
                                        progress=lambda m: setattr(job, "progress", m))
                except (wclient.Unavailable, wclient.Stopped) as e:
                    return {"stopped": str(e) or type(e).__name__}
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("studios", "studios", "Reading about the studios", work)

    def _read_studios_soon(self) -> None:
        """Start ``read_studios`` when a studio is due and background reading may run."""
        if not welcome.done(self.store) or not self.store.setting("auto_history", True) \
                or not self.contact() or self.paused or self.jobs.going("studios"):
            return
        if studios.due(self.store):
            try:
                self.read_studios()
            except Paused:
                pass

    def _index_techniques(self) -> None:
        """Bring the techniques' index (techniques.py) up to the articles read since its last pass.
        The database only; a failure waits for the next pass."""
        try:
            techniques.index(self.store)
        except Exception as e:
            self.store.log("history", f"The techniques could not be indexed: {type(e).__name__}: {e}")

    def _read_years_soon(self) -> None:
        """Start ``read_years`` when a year is due and background reading may run."""
        if not welcome.done(self.store) or not self.store.setting("auto_history", True) \
                or not self.contact() or self.paused or self.jobs.going("years"):
            return
        if years.due(self.store):
            try:
                self.read_years()
            except Paused:
                pass

    def _read_machines_soon(self) -> None:
        """Start ``read_machines`` when a machine is due and background reading may run."""
        if not welcome.done(self.store) or not self.store.setting("auto_history", True) \
                or not self.contact() or self.paused or self.jobs.going("machines"):
            return
        if machines.due(self.store):
            try:
                self.read_machines()
            except Paused:
                pass

    def machines_view(self, now: float | None = None) -> dict:
        """The Systems page's stories (machines.py): the Family tree and the bands, each with
        something to tell. A part that fails is left out and logged. The database only."""
        day = history.today_window(now)[0]
        out: dict = {}
        for name, fn in (("tree", lambda: machines.tree(self.store)),
                         ("engineers", lambda: machines.engineers(self.store, day)),
                         ("chips", lambda: machines.chips(self.store, day)),
                         ("rivals", lambda: machines.rivals(self.store, day))):
            try:
                out[name] = fn()
            except Exception as e:
                self.store.log("history", f"The {name} story on Systems could not be told: {e}")
        return out

    def machine(self, system: str) -> dict | None:
        """A system's page: its sleeve, Under the hood and What the carts carried (machines.py),
        How it sounded (sounds.py) and What the screen could hold (screens.py)."""
        if not systems.get(system):
            return None
        try:
            out = machines.sleeve(self.store, system)
            c = sounds.chip(system)
            if out is not None and c:  # How it sounded: the chip and who wrote for it
                out["sound"] = {**c, "writers": [{**w, "name": fits._label(self.store, w["qid"])}
                                                 for w in sounds.writers(self.store, system)]}
            scr = screens.screen(system)
            if out is not None and scr:  # What the screen could hold
                out["screen"] = scr
            return out
        except Exception as e:
            self.store.log("history", f"The {systems.display(system)} sleeve could not be told: {e}")
            return {}

    def _read_cartridges_soon(self) -> None:
        """Start ``read_cartridges`` when some cartridge is unread and background work may run."""
        if self.paused or self.jobs.going("cartridges") or not welcome.done(self.store):
            return
        heads = _hashed_systems(self.config.data, self.config.dats)
        marks = ",".join("?" * len(heads))
        if pieces.due(self.store) or self.store.one(f"""SELECT 1 AS x FROM games g LEFT JOIN cartridge c ON c.key = g.key
                              WHERE g.hidden = 0 AND c.key IS NULL AND g.system IN ({marks}) LIMIT 1""", heads):
            try:
                self.read_cartridges()
            except Paused:
                pass

    def media(self, key: str, which: str) -> Path | None:
        """A library picture: "cover" or a screenshot's number. Where the library has no cover,
        "cover" is its copy's (copies.py), else the fetched box; "box", "title" and "snap" are only ever fetched ones, and
        "pd-<take>" one of Picture Disc's takes for the game's file (frames.py)."""
        if which in art.KINDS:
            return self.picture(key, which)
        if which.startswith("pd-"):
            folder = self.config.data / "frames"
            return next((frames.path(folder, t) for t in frames.of_game(self.store, folder, key, every=True)
                         if t["take"] == which[3:]), None)
        g = self.store.one("SELECT library, cover, screenshots FROM games WHERE key=?", (key,))
        if not g:
            return None
        lib = self.config.library(g["library"])
        if not lib:
            return None
        if which == "cover":
            rel = g["cover"]
            if not rel:
                lent = self.store.one("SELECT box FROM copies WHERE key = ? AND box NOT IN ('', key)", (key,))
                return (self.media(lent["box"], "cover") if lent else None) or self.picture(key, "box")
        else:
            shots = json.loads(g["screenshots"] or "[]")
            try:
                rel = shots[int(which)]
            except (ValueError, IndexError):
                return None
        if not rel:
            return None
        p = (lib.path / rel)
        try:
            p.resolve().relative_to(lib.path.resolve())
        except ValueError:
            return None
        return p if p.is_file() else None

    def candidates(self, key: str, text: str = "") -> list[dict]:
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not g:
            return []
        if text:
            if not self.contact():
                raise wclient.ContactMissing("Add a contact under Settings to search Wikidata.")
            # The search runs inside the page's request: past a short wait it says so instead.
            return wikidata.search(self.client().interactive(patience=wclient.PATIENCE), text)
        cat = history.load_catalog(self.store, g["system"])
        from . import match
        return match.Index(cat).candidates(dict(g), limit=8) if cat else []

    def new_item(self, key: str = "", system: str = "", title: str = "") -> dict:
        """A Wikidata item drafted for a game Wikidata doesn't have (newitem.py), for its owner to make
        in QuickStatements: a game of yours by its key, or one libretro-database names by system and
        title. ``exists`` instead when it has an item after all."""
        if key:
            g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
            if not g:
                raise KeyError(key)
            m = self.store.one("SELECT qid FROM matches WHERE key=?", (key,))
            if m and m["qid"]:
                return {"exists": m["qid"]}
            return newitem.draft(self.store, g["system"], g["name"], g)
        if not title.strip():
            raise KeyError(title)
        return newitem.draft(self.store, systems.canonical(system) or system, title.strip())

    def pin(self, key: str, qid: str | None) -> dict:
        """Pin a library file to a Wikidata game (`qid`), to none (None), or with "auto" let Liner
        Notes match it again. When the file is a known dump, the pin says which game that dump is
        too: an is of yours, which a new pin replaces and "auto" or none takes back (_pin_dump)."""
        g = self.store.one("SELECT system FROM games WHERE key=?", (key,))
        if not g:
            raise KeyError(key)
        was = self.store.one("SELECT qid, method FROM matches WHERE key=?", (key,))
        old = was["qid"] if was and was["method"] == "pinned" else None
        before = self._matched(g["system"])
        if qid == "auto":
            history.unpin(self.store, key)
            fixed = self._pin_dump(key, g["system"], old, None)
            history.match_system(self.store, g["system"])
        else:
            history.pin(self.store, key, qid or None)
            fixed = self._pin_dump(key, g["system"], old, qid or None)
        after = self._matched(g["system"])
        keys = [k for k in before.keys() | after.keys() if before.get(k) != after.get(k)]
        qids = {m.get(k) for m in (before, after) for k in keys} - {None}
        self.rerank(g["system"], qids)
        if adult.touches(self.store, keys, qids):
            adult.rebuild(self.store, self.config.data / "frames")
        out: dict = {"ok": True}
        if fixed:
            self._write_mirror()
            out["correction"] = fixed.get("correction") or fixed.get("undone")
            out["job"] = self.rejoin(g["system"]).name
        if self.contact():
            now = self.store.one("SELECT qid FROM matches WHERE key=?", (key,))
            if now and now["qid"]:
                with self._lock:
                    self._opened.pop(read_key(now["qid"]), None)  # a new match deserves a fresh read

            def read(job):
                out = history.refresh_game(self.store, self.client().interactive(), key)
                self.rerank(g["system"], [now["qid"]])  # the article's length and lead move its rank and stamp
                return out
            self.jobs.submit(NOW_LANE, f"pin:{key}", "Reading the chosen article", read, key=key)
        return out

    def _matched(self, system: str) -> dict[str, str]:
        """key -> the Wikidata item each of a system's games is matched to."""
        return {r["key"]: r["qid"] for r in self.store.all(
            "SELECT m.key, m.qid FROM matches m JOIN games g ON g.key = m.key WHERE g.system = ? "
            "AND m.qid IS NOT NULL", (system,))}

    def _pin_dump(self, key: str, system: str, old: str | None, new: str | None) -> dict | None:
        """What a pin says of the dump its file is (corrections.md, section 3): pinned to `new`, the
        dump is that game, an is of yours, unless its game is joined to it already; moved off `old`,
        the is of yours saying the dump is `old` goes. None when nothing changed: the file is no
        known dump, or its system has no catalogue. Else what corrections.save or undo returned."""
        sysdef = systems.get(system)
        d = dumps.of_key(self.store, key) if sysdef and sysdef.platforms else None
        if not d:
            return None
        subject, out = "sha1:" + d["sha1"], None

        def mine(qid):
            return self.store.one("SELECT id FROM corrections WHERE source = 'yours' AND aside = 0 AND system = ? "
                                  "AND kind = 'is' AND subject = ? AND value = ?", (system, subject, qid))
        if old and old != new and (c := mine(old)):
            out = corrections.undo(self.store, c["id"])
        if new and new not in (d["qid"], d["work_qid"]) and not mine(new):
            facts = self.store.one("SELECT facts FROM cartridge WHERE key = ?", (key,))
            try:
                got = json.loads(facts["facts"] or "{}") if facts else {}
            except ValueError:
                got = {}
            got = got if isinstance(got, dict) else {}
            said = corrections.evidence({**got, "dump": {"name": d["name"], "source": d["source"]}})
            out = corrections.save(self.store, system, "is", subject, new, said)
        return out

    # -- devices --------------------------------------------------------------------------------

    def devices(self) -> list[dict]:
        out = []
        for d in self.store.all("SELECT * FROM devices ORDER BY name"):
            counts = self.store.all(
                "SELECT system, COUNT(*) n, SUM(CASE WHEN game_key IS NOT NULL THEN 1 ELSE 0 END) known "
                "FROM device_files WHERE device_id=? GROUP BY system ORDER BY n DESC", (d["id"],))
            d["systems"] = [{"id": c["system"], "name": systems.display(c["system"]), "games": c["n"],
                             "known": c["known"]} for c in counts]
            d["folders"] = json.loads(d["folders"] or "{}")
            d["has_password"] = bool(d.pop("password", ""))
            prof = needs.profile(d["profile"])
            d["profile"] = json.loads(d["profile"] or "{}") if (d["profile"] or "").startswith("{") else {}
            d["model"] = prof.name if prof else ""
            d["has"] = needs.describe(prof)
            d["status"] = json.loads(d["status"] or "{}") if (d["status"] or "").startswith("{") else {}
            self._disk_games(d)
            out.append(d)
        return out

    def _disk_games(self, d: dict) -> None:
        """Beside each card a check found on the device: how many games the last scan saw on
        it, and its page on Storage when it is a card Liner Notes knows."""
        disks = d["status"].get("disks") or []
        if not disks:
            return
        roots = {r["root"] or "": r["n"] for r in self.store.all(
            "SELECT root, COUNT(*) n FROM device_files WHERE device_id=? GROUP BY root", (d["id"],))}
        known = {r["id"] for r in self.store.all("SELECT id FROM cards")}
        for disk in disks:
            disk["games"] = roots.get("", 0) if disk.get("main") else sum(
                n for r, n in roots.items() if r and r.rsplit("/", 1)[0] == disk.get("path"))
            card = disk.get("card") or {}
            disk["known"] = card.get("id") in known

    def save_device(self, body: dict, device_id: int | None = None) -> dict:
        name = str(body.get("name") or "").strip()[:60]
        host = str(body.get("host") or "").strip()
        if not name or not host:
            raise ValueError("A device needs a name and a host (its address on your network).")
        port = int(body.get("port") or 22)
        user = str(body.get("user") or "root").strip() or "root"
        roms = str(body.get("roms_path") or "/userdata/roms").strip() or "/userdata/roms"
        folders = body.get("folders") or {}
        if not isinstance(folders, dict):
            raise ValueError("folders must be an object")
        for v in folders.values():
            devices.safe_rel(str(v))
        # The page never gets a password back: an empty field keeps the
        # saved one, forget_password clears it.
        password = str(body.get("password") or "")
        if len(password) > 200 or any(c in password for c in "\0\r\n"):
            raise ValueError("The password should be one line, at most 200 characters.")
        profile = json.dumps(needs.clean_profile(body.get("profile")))
        probe = {"host": host, "user": user, "port": port, "roms_path": roms}
        self.knulli.ssh_args(probe)
        self.knulli.roms(probe)
        if device_id:
            old = self.store.one("SELECT * FROM devices WHERE id=?", (device_id,))
            if old:
                self.knulli.disconnect(old)
            self.store.run("UPDATE devices SET name=?, host=?, port=?, user=?, roms_path=?, folders=?, profile=? "
                           "WHERE id=?", (name, host, port, user, roms, json.dumps(folders), profile, device_id))
            if body.get("forget_password"):
                self.store.run("UPDATE devices SET password='' WHERE id=?", (device_id,))
            elif password:
                self.store.run("UPDATE devices SET password=? WHERE id=?", (password, device_id))
        else:
            device_id = self.store.insert(
                "INSERT INTO devices(name, kind, host, port, user, roms_path, folders, added_at, password, profile) "
                "VALUES(?, 'knulli', ?, ?, ?, ?, ?, ?, ?, ?)",
                (name, host, port, user, roms, json.dumps(folders), time.time(), password, profile))
        return {"id": device_id}

    def device_models(self) -> dict:
        """The device form's choices: the models known, and what a custom one may say it has."""
        return {"models": [{"id": k, "name": m.name, "has": needs.describe(m)} for k, m in needs.MODELS.items()],
                "custom": needs.CUSTOM}

    def set_need(self, key: str, need: str, level) -> dict:
        """Set what a game needs by hand (required, optional or none), or hand it back (None)."""
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not g:
            raise KeyError(key)
        needs.set_override(self.store, key, need, level if level in (needs.REQUIRED, needs.OPTIONAL, needs.NONE) else None)
        return {"needs": needs.shown(needs.of_game(self.store, g)), "cleared": needs.cleared(self.store, key)}

    def device_plan(self, device_id: int, skip: tuple[str, ...] = ()) -> dict:
        """What of the library suits a device, by its profile: each game that plays fine or awkwardly
        (with the device folder it goes in), and per system how many games and bytes that is and how
        many are left out because they won't work. Systems in `skip` are left out whole. Of games that
        go to one path there (MAME's sets share a folder), the one whose library folder has that
        folder's name goes, else the first; `doubles` counts the rest."""
        d = self._device(device_id)
        model = needs.profile(d["profile"])
        found = needs.Found(self.store)
        titles = needs.titles(self.store)
        per: dict[str, dict] = {}
        games_out = []
        rows = self.store.all("SELECT key, system, folder, path, size, name FROM games WHERE hidden=0 "
                              "ORDER BY system, sort_name")
        folders = {where: devices.folder_for(d, *where) for where in {(g["system"], g["folder"]) for g in rows}}
        spots: dict[tuple[str, str], str] = {}  # (folder, path) on the device -> the game that goes there
        for g in sorted(rows, key=lambda g: g["folder"] != folders[g["system"], g["folder"]]):
            spots.setdefault((folders[g["system"], g["folder"]], devices.on_device(g)), g["key"])
        for g in rows:
            where = (g["system"], g["folder"])
            s = per.get(g["system"])
            if s is None:
                s = per[g["system"]] = {"id": g["system"], "name": systems.display(g["system"]),
                                        "folder": folders[where],
                                        "games": 0, "bytes": 0, "awkward": 0, "left_out": 0, "doubles": 0,
                                        "skipped": g["system"] in skip, "why": collections.Counter()}
            f = needs.fit(needs.levels(found.for_game(g, titles.get(g["key"]))), g["system"], model)
            verdict = f["verdict"] if f else needs.FINE
            if verdict == needs.NO or s["skipped"]:
                s["left_out"] += 1
                for r in (f or {}).get("reasons", [])[:1]:
                    s["why"][r] += 1
                continue
            if spots[folders[where], devices.on_device(g)] != g["key"]:
                s["doubles"] += 1
                continue
            s["games"] += 1
            s["bytes"] += g["size"] or 0
            s["awkward"] += verdict == needs.AWKWARD
            games_out.append({"key": g["key"], "system": g["system"], "folder": folders[where],
                              "path": g["path"], "size": g["size"] or 0, "verdict": verdict})
        for s in per.values():
            s["why"] = [{"reason": r, "games": n} for r, n in s["why"].most_common(3)]
        return {"device": {"id": d["id"], "name": d["name"], "model": model.name if model else ""},
                "systems": sorted(per.values(), key=lambda s: s["name"]), "games": games_out,
                "bytes": sum(g["size"] for g in games_out)}

    # -- storage: the library and the cards -----------------------------------------------

    def storage(self) -> dict:
        """The Storage page: the library as the home copy, and every card as last seen."""
        names = {d["id"]: d["name"] for d in self.store.all("SELECT id, name FROM devices")}
        cards = [self._card_out(c, names) for c in self.store.all("SELECT * FROM cards ORDER BY name")]
        return {"library": storage.library_view(self), "cards": cards,
                "devices": [{"id": i, "name": n} for i, n in sorted(names.items(), key=lambda x: x[1])]}

    def _card_out(self, c: dict, names: dict) -> dict:
        used = self.store.one("SELECT COALESCE(SUM(size), 0) b, COUNT(*) n FROM card_files WHERE card=?", (c["id"],))
        return {**c, "used": used["b"], "files": used["n"], "device": names.get(c["device_id"], "")
                if c["device_id"] else ""}

    def _card(self, card_id: str) -> dict:
        c = self.store.one("SELECT * FROM cards WHERE id=?", (storage.check_id(card_id),))
        if not c:
            raise KeyError(card_id)
        return c

    def _card_files(self, card_id: str) -> dict[str, int]:
        return {r["path"]: r["size"] for r in self.store.all("SELECT path, size FROM card_files WHERE card=?",
                                                              (card_id,))}

    def card(self, card_id: str) -> dict:
        """A card's page: what is on it as last seen and, when it is filled for a device, how that
        compares with its plan now."""
        c = self._card(card_id)
        names = {d["id"]: d["name"] for d in self.store.all("SELECT id, name FROM devices")}
        out = self._card_out(c, names)
        files = self._card_files(c["id"])
        out["label"] = storage.label(c)
        out["devices"] = [{"id": i, "name": n} for i, n in sorted(names.items(), key=lambda x: x[1])]
        m = self.manifests.get(c["device_id"]) if c["device_id"] in names else None
        out["plan"] = self._compare(c, m, files, read=False) if m else None
        if out["plan"]:
            out["plan"].pop("_copy")
        out["tracks"] = storage.tracks(files, m)
        return out

    def _compare(self, c: dict, m, files: dict, read: bool) -> dict:
        d = storage.diff(m, files, read, self.store.setting("card_lists", {}).get(c["id"], {}))
        games = len(m.games) - len(d["missing"]) + len(d["gone"])
        self.store.run("UPDATE cards SET games=?, missing=?, gone=? WHERE id=?",
                       (games, len(d["missing"]), len(d["gone"]), c["id"]))

        def some(items):
            per: dict[str, dict] = {}
            for i in items:
                x = per.setdefault(i["system"], {"name": i["system"], "games": 0, "bytes": 0})
                x["games"] += 1
                x["bytes"] += i["bytes"]
            return {"count": len(items), "bytes": sum(i["bytes"] for i in items), "items": items[:40],
                    "systems": sorted(per.values(), key=lambda x: (-x["games"], x["name"]))}

        def named(keys):
            return some([{"name": m.games[k]["name"], "system": systems.display(m.games[k]["system"]),
                          "bytes": m.games[k]["size"]} for k in keys])
        left = [{"name": s["name"], "games": s["left_out"], "why": s["why"][0]["reason"] if s["why"] else ""}
                for s in m.plan["systems"] if s["left_out"]]
        left.sort(key=lambda s: -s["games"])
        return {"games": len(m.games), "bytes": sum(e.size for e in m.files.values()),
                "missing": named(d["missing"]), "outdated": named(d["outdated"]),
                "gone": some([{"name": g["name"], "system": systems.display(g["system"]), "bytes": g["bytes"]}
                              for g in d["gone"]]),
                "left_out": left, "copy_bytes": d["bytes"], "copy_files": len(d["copy"]), "_copy": d["copy"]}

    def save_card(self, body: dict, card_id: str | None = None) -> dict:
        """Name a card, or change its name, colour, size or what it is filled for. A new card gets
        its id here; the page writes the label file with it."""
        old = self._card(card_id) if card_id else None
        name = str(body.get("name", old["name"] if old else "") or "").strip()[:40]
        if not name:
            raise ValueError("A card needs a name, the one on its label.")
        hue = storage._hue(body.get("hue", old["hue"] if old else 214))
        capacity = storage._capacity(body.get("capacity", old["capacity"] if old else 0))
        device = body.get("device_id", old["device_id"] if old else None)
        if device not in (None, ""):
            device = int(device)
            self._device(device)
        else:
            device = None
        if old:
            self.store.run("UPDATE cards SET name=?, hue=?, capacity=?, device_id=? WHERE id=?",
                           (name, hue, capacity, device, old["id"]))
            return self.card(old["id"])
        new = storage.check_id(body["id"]) if body.get("id") else storage.new_id()
        if self.store.one("SELECT id FROM cards WHERE id=?", (new,)):
            raise ValueError("A card with that label is already known.")
        self.store.run("INSERT INTO cards(id, name, hue, capacity, device_id, created_at) VALUES(?,?,?,?,?,?)",
                       (new, name, hue, capacity, device, time.time()))
        return self.card(new)

    def forget_card(self, card_id: str) -> None:
        """Forget a card here. Nothing on the card is touched."""
        c = self._card(card_id)
        self.store.run("DELETE FROM card_files WHERE card=?", (c["id"],))
        self.store.run("DELETE FROM cards WHERE id=?", (c["id"],))
        self.store.set_setting("card_lists", {k: v for k, v in self.store.setting("card_lists", {}).items() if k != c["id"]})
        self._fills.pop(c["id"], None)

    def read_card(self, card_id: str, body: dict) -> dict:
        """A browser has read a card: keep what is on it and say what filling it would copy."""
        c = self._card(card_id)
        files = storage.clean_files(body.get("files"))
        where = str(body.get("where") or "a browser").strip()[:40]
        self._keep_files(c["id"], files)
        self.store.run("UPDATE cards SET seen_at=?, seen_by='browser', seen_where=? WHERE id=?",
                       (time.time(), where, c["id"]))
        c = self._card(c["id"])
        out = self.card(c["id"]) if not c["device_id"] else None
        if c["device_id"]:
            m = self.manifests.get(c["device_id"], fresh=True)
            plan = self._compare(c, m, files, read=True)
            self._fills[c["id"]] = {"device": c["device_id"], "copy": set(plan["_copy"]), "lists": {}}
            out = self.card(c["id"])
            out["plan"] = plan
            out["copy"] = [[p, m.files[p].size] for p in plan.pop("_copy")
                           if library._utf8(p)]  # a page can neither be told nor write such a name
            out["folders"] = {f: systems.display(sid) for f, sid in m.folders.items()}
        return out

    def _keep_files(self, card_id: str, files: dict[str, int]) -> None:
        with self.store._write_lock, self.store.connect() as db:
            db.execute("DELETE FROM card_files WHERE card=?", (card_id,))
            db.executemany("INSERT INTO card_files(card, path, size) VALUES(?,?,?)",
                           [(card_id, p, n) for p, n in files.items()])

    def card_source(self, card_id: str, path: str):
        """The file a browser filling `card_id` copies to `path`: only one its last read asked for."""
        fill = self._fills.get(storage.check_id(card_id))
        if not fill or path not in fill["copy"]:
            raise KeyError(path)
        return self.manifests.get(fill["device"], any_age=True).files[path]

    def card_list(self, card_id: str, path: str, theirs: str) -> dict:
        """A gamelist.xml a fill copies, with what the card's own (`theirs`) says beyond it."""
        entry = self.card_source(card_id, path)
        if entry.kind != "list":
            raise KeyError(path)
        text = storage.merged(theirs, entry.src, path.split("/")[-2])
        self._fills[storage.check_id(card_id)]["lists"][path] = [entry.size, len(text)]
        return {"text": text.decode()}

    def card_filled(self, card_id: str, body: dict) -> dict:
        """A browser has finished filling a card (or stopped): what it copied is on the card now."""
        c = self._card(card_id)
        fill = self._fills.pop(c["id"], None)
        if not fill:
            raise ValueError("Read the card again before saying it is filled.")
        failed = set(p for p in (body.get("failed") or []) if isinstance(p, str))
        done = set(p for p in (body.get("copied") or []) if isinstance(p, str)) & fill["copy"]
        m = self.manifests.get(fill["device"], any_age=True)
        files = self._card_files(c["id"])
        files.update({p: m.files[p].size for p in done - failed if p in m.files})
        lists = {p: v for p, v in fill["lists"].items() if p in done - failed}
        files.update({p: size for p, (_ours, size) in lists.items()})
        self._keep_files(c["id"], files)
        kept = self.store.setting("card_lists", {})
        self.store.set_setting("card_lists", {**kept, c["id"]: {**kept.get(c["id"], {}), **lists}})
        where = str(body.get("where") or "a browser").strip()[:40]
        self.store.run("UPDATE cards SET filled_at=?, filled_where=?, seen_at=?, seen_by='browser', seen_where=? "
                       "WHERE id=?", (time.time(), where, time.time(), where, c["id"]))
        self._compare(c, m, files, read=False)
        return self.card(c["id"])

    def delete_device(self, device_id: int) -> None:
        old = self.store.one("SELECT * FROM devices WHERE id=?", (device_id,))
        if old:
            self.knulli.disconnect(old)
        for t in self.store.all("SELECT id FROM transfers WHERE device_id=? AND state IN ('queued','waiting','sending')",
                                (device_id,)):
            self.cancel_transfer(t["id"])  # nothing more is copied to a device you forgot
        self.store.run("DELETE FROM device_files WHERE device_id=?", (device_id,))
        self.store.run("DELETE FROM transfers WHERE device_id=?", (device_id,))
        self.store.run("UPDATE cards SET device_id=NULL WHERE device_id=?", (device_id,))
        self.store.run("DELETE FROM devices WHERE id=?", (device_id,))

    def _device(self, device_id: int) -> dict:
        d = self.store.one("SELECT * FROM devices WHERE id=?", (device_id,))
        if not d:
            raise KeyError(device_id)
        return d

    def probe_device(self, device_id: int):
        d = self._device(device_id)

        def work(job):
            try:
                st = self.knulli.probe(d)
                st["online"] = True
                self.store.run("UPDATE devices SET seen_at=?, status=? WHERE id=?",
                               (time.time(), json.dumps(st), device_id))
            except devices.DeviceError as e:
                st = {"online": False, "error": str(e)}
                self.store.run("UPDATE devices SET status=? WHERE id=?", (json.dumps(st), device_id))
            return st
        return self.jobs.submit("device", f"probe:{device_id}", f"Checking {d['name']}", work)

    def scan_device(self, device_id: int):
        d = self._device(device_id)

        def work(job):
            files = self.knulli.scan(d)
            # A folder's own size doesn't say which of two sets' games it is: its files' does.
            twice = {r["path"] for r in self.store.all("SELECT path FROM games GROUP BY system, path HAVING COUNT(*) > 1")}
            for f in files:
                if f["dir"] and not f["root"] and f["path"] in twice:
                    f["size"] = self.knulli.size(d, f["folder"], f["path"]) or f["size"]
            rows = []
            # The device's own ROM folder first: a game on both cards is removed from that one.
            for f in sorted(files, key=lambda f: f["root"] != ""):
                sid = systems.canonical(f["folder"])
                if sid:
                    rows.append((device_id, sid, f["path"], f["size"], f["folder"], f["root"]))
            with self.store._write_lock, self.store.connect() as db:
                if not db.execute("SELECT 1 FROM devices WHERE id=?", (device_id,)).fetchone():
                    return {"files": 0}  # forgotten while it was read
                # The scan lists each system folder's top level: a game sent into a folder that is still
                # there ("Hacks/Game.d64") stays.
                dirs = {(f["root"], f["folder"], f["path"]) for f in files if f["dir"]}
                rows += [r for r in map(tuple, db.execute(
                    "SELECT device_id, system, path, size, folder, root FROM device_files WHERE device_id=? "
                    "AND instr(path, '/') > 0", (device_id,))) if (r[5] or "", r[4], r[2].split("/", 1)[0]) in dirs]
                db.execute("DELETE FROM device_files WHERE device_id=?", (device_id,))
                db.executemany("INSERT OR IGNORE INTO device_files(device_id, system, path, size, folder, root) "
                               "VALUES(?,?,?,?,?,?)", rows)
            devices.link_files(self.store, device_id)
            self.store.run("UPDATE devices SET scanned_at=?, seen_at=? WHERE id=?",
                           (time.time(), time.time(), device_id))
            return {"files": len(rows)}
        return self.jobs.submit("device", f"scan:{device_id}", f"Looking at {d['name']}", work)

    def send(self, key: str, device_id: int) -> dict:
        d = self._device(device_id)
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not g:
            raise KeyError(key)
        tid = self.store.insert(
            "INSERT INTO transfers(device_id, game_key, state, created_at, updated_at) "
            "VALUES(?,?, 'queued', ?, ?)", (device_id, key, time.time(), time.time()))
        self._queue_transfer(tid)
        return {"id": tid, "device": d["name"]}

    def _fail_transfer(self, tid: int, why: str) -> None:
        self.store.run("UPDATE transfers SET state='failed', detail=?, updated_at=? WHERE id=?",
                       (why, time.time(), tid))

    def _queue_transfer(self, tid: int):
        t = self.store.one("SELECT * FROM transfers WHERE id=?", (tid,))
        if not t:
            return None
        try:
            d = self._device(t["device_id"])
        except KeyError:
            return self._fail_transfer(tid, "The device was removed.")
        g = self.store.one("SELECT * FROM games WHERE key=?", (t["game_key"],))
        lib = self.config.library(g["library"]) if g else None
        if not g or not lib:
            return self._fail_transfer(tid, "The game is no longer in the library.")

        def work(job):
            if self._offline.get(d["id"], 0) > job.created:  # found asleep since this was queued: one try a round
                self.store.run("UPDATE transfers SET state='waiting', detail=?, updated_at=? "
                               "WHERE id=? AND state='queued'",
                               (f"Waiting for {d['name']} to come online", time.time(), tid))
                return {"waiting": True}
            if not self.store.run("UPDATE transfers SET state='sending', detail='', updated_at=? "
                                  "WHERE id=? AND state IN ('queued','waiting')", (time.time(), tid)):
                return {"cancelled": True}  # cancelled, or its device forgotten, before its turn

            def progress(done, total):
                job.progress = f"{done * 100 // max(total, 1)}%"
                if done == total or done % (1 << 20) < 65536:
                    self.store.run("UPDATE transfers SET bytes=?, detail=?, updated_at=? WHERE id=?",
                                   (done, job.progress, time.time(), tid))
            try:
                self._spot_free(d, g)
                sent = self.knulli.send(d, g, lib.path, progress=progress, stop=job.stop)
            except devices.Offline as e:
                self._offline[d["id"]] = time.time()
                self.store.run("UPDATE transfers SET state='waiting', detail=?, updated_at=? "
                               "WHERE id=? AND state='sending'",
                               (f"Waiting for {d['name']} to come online ({e})", time.time(), tid))
                return {"waiting": True}
            except devices.Cancelled:
                if self._stop.is_set():
                    return {"waiting": True}  # cut off by a restart: left as sending, so the next start sends it again
                # Stopped from the jobs list too, not only through cancel_transfer.
                self.store.run("UPDATE transfers SET state='failed', detail='Cancelled', updated_at=? "
                               "WHERE id=? AND state IN ('queued','waiting','sending')",
                               (time.time(), tid))
                return {"cancelled": True}
            except devices.DeviceError as e:
                self._fail_transfer(tid, str(e))
                self.notify(f"Could not send **{_md(g['name'])}** to **{_md(d['name'])}**: {_md(str(e))}")
                raise
            except Exception as e:  # a missing ssh, an unreadable file: never leave it "sending"
                self._fail_transfer(tid, f"{type(e).__name__}: {e}")
                self.notify(f"Could not send **{_md(g['name'])}** to **{_md(d['name'])}**: {type(e).__name__}")
                raise
            self._is_there(d, g)
            self.store.run("UPDATE transfers SET state='done', bytes=?, detail='', updated_at=? WHERE id=?",
                           (sent, time.time(), tid))
            self.notify(f"**{_md(g['name'])}** ({systems.display(g['system'])}) is on **{_md(d['name'])}**.")
            return {"sent": sent}
        return self.jobs.submit("device", f"transfer:{tid}", f"Sending {g['name']} to {d['name']}", work,
                                key=g["key"])

    def _is_there(self, d: dict, g: dict) -> None:
        """Note that a game is on a device, where a send puts it (nothing, once the device is forgotten)."""
        folder = devices.folder_for(d, g["system"], g["folder"])
        self.store.run("INSERT OR REPLACE INTO device_files(device_id, system, path, size, game_key, folder) "
                       "SELECT id, ?, ?, ?, ?, ? FROM devices WHERE id=?",
                       (systems.canonical(folder) or g["system"], devices.on_device(g), g["size"], g["key"], folder,
                        d["id"]))

    def _spot_free(self, d: dict, g: dict) -> None:
        """Refuse a send that would write over another library game on the device: MAME's sets share a
        folder there and their files' names, not what is in them."""
        folder, path = devices.folder_for(d, g["system"], g["folder"]), devices.on_device(g)
        other = self.store.one("SELECT o.name, o.folder FROM device_files f JOIN games o ON o.key = f.game_key "
                               "WHERE f.device_id=? AND f.folder=? AND f.path=? AND f.root='' AND o.key != ? "
                               "AND o.size IS NOT ?", (d["id"], folder, path, g["key"], g["size"]))
        if not other and not self.store.one("SELECT 1 AS x FROM device_files WHERE device_id=? AND folder=? AND path=? "
                                            "AND root=''", (d["id"], folder, path)):
            # A card filled here may have put one there since the device was last read.
            rivals = [o for o in self.store.all("SELECT * FROM games WHERE path=? AND key != ? AND size IS NOT ?",
                                                (path, g["key"], g["size"]))
                      if devices.folder_for(d, o["system"], o["folder"]) == folder]
            size = self.knulli.size(d, folder, path) if rivals else None
            other = next((o for o in rivals if o["size"] == size), None)
            if other:
                self._is_there(d, other)  # so it can be removed
        if other:
            raise devices.DeviceError(f"{other['name']} from the library's {other['folder']} folder is there under the "
                                      "same file name. Remove it from the device first.")

    def retry_waiting(self):
        for t in self.store.all("SELECT id FROM transfers WHERE state IN ('waiting', 'queued')"):
            self._queue_transfer(t["id"])

    def remove_from_device(self, key: str, device_id: int) -> object:
        d = self._device(device_id)
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        f = g and self.store.one(  # where a send puts it first: another file of that name may be there too
            "SELECT * FROM device_files WHERE device_id=? AND game_key=? "
            "ORDER BY folder=? DESC, path=? DESC, root LIMIT 1",
            (device_id, key, devices.folder_for(d, g["system"], g["folder"]), devices.on_device(g)))
        if not f or not g:
            raise KeyError(key)

        def work(job):
            lib = self.config.library(g["library"])
            if lib and Path(g["path"]).suffix.lower() in library.INDEX_EXT and not (lib.path / g["folder"] / g["path"]).exists():
                raise devices.DeviceError(f"The library's {g['folder']} folder can't be read just now, and it says which "
                                          "files go with this game. Nothing was removed.")
            parts = library.referenced(lib.path / g["folder"], g["path"]) if lib else []
            if parts:  # not a track another game there plays too
                others = self.store.all(
                    "SELECT o.library, o.folder, o.path FROM device_files x JOIN games o ON o.key = x.game_key "
                    "WHERE x.device_id=? AND x.folder=? AND x.root=? AND o.key != ?",
                    (device_id, f["folder"], f["root"], key))
                kept = {o["path"] for o in others}
                for o in others:
                    if olib := self.config.library(o["library"]):
                        kept.update(library.referenced(olib.path / o["folder"], o["path"]))
                parts = [p for p in parts if p not in kept]
            shared = any(devices.stems(r["path"]) & devices.stems(f["path"]) for r in self.store.all(
                "SELECT path FROM device_files WHERE device_id=? AND folder=? AND root IS ? AND path!=? "
                "AND NOT (game_key IS ? AND instr(?, path || '/') = 1)",  # the folder that holds only it
                (device_id, f["folder"], f["root"], f["path"], key, f["path"])) if r["path"] not in parts)
            self.knulli.remove(d, g["system"], g["folder"], f["path"], device_folder=f["folder"],
                               parts=parts, root=f["root"] or "", pictures=not shared)
            self.store.run("DELETE FROM device_files WHERE device_id=? AND folder=? AND root IS ? AND "
                           "(path=? OR game_key=? AND instr(?, path || '/') = 1)",  # and the folder that held only it
                           (device_id, f["folder"], f["root"], f["path"], key, f["path"]))
            return {"removed": f["path"]}
        return self.jobs.submit("device", f"remove:{device_id}:{key}",
                                f"Removing {g['name']} from {d['name']}", work, key=key)

    def cancel_transfer(self, tid: int) -> None:
        for j in self.jobs.list():
            if j["name"] == f"transfer:{tid}" and j["state"] in ("queued", "running"):
                self.jobs.cancel(j["id"])
        self.store.run("UPDATE transfers SET state='failed', detail='Cancelled', updated_at=? "
                       "WHERE id=? AND state IN ('queued','waiting','sending')", (time.time(), tid))

    def transfers(self) -> list[dict]:
        return self.store.all(
            """SELECT t.*, d.name AS device, g.name AS game FROM transfers t
               JOIN devices d ON d.id=t.device_id LEFT JOIN games g ON g.key=t.game_key
               ORDER BY t.id DESC LIMIT 50""")

    # -- requests -----------------------------------------------------------------------------
    # A list of the games you want. A request waits until the game turns up in the library, however
    # it gets there (settle_wanted). A plugin may work on one through states of its own (plugins.py).

    def requestable_systems(self) -> list[dict]:
        """Every system a game can be asked for on."""
        return [{"id": s.id, "name": s.name, "year": s.year}
                for s in sorted(systems.SYSTEMS, key=lambda s: (s.year, s.name))]

    def _open_request(self, sid: str, title: str, qid: str | None,
                      states: tuple[str, ...] | None = None) -> dict | None:
        """The request for this game on this system in one of these states (default: any not
        closed): the same Wikidata item, or for a game asked for by name alone, the same name."""
        if states:
            marks = ",".join("?" * len(states))
            where, args = f"state IN ({marks})", tuple(states)
        else:
            marks = ",".join("?" * len(CLOSED_REQUEST))
            where, args = f"state NOT IN ({marks})", CLOSED_REQUEST
        if qid:
            hit = self.store.one(f"SELECT * FROM requests WHERE system=? AND qid=? AND {where} "
                                 "ORDER BY id DESC LIMIT 1", (sid, qid, *args))
            if hit:
                return hit
        return self.store.one(f"SELECT * FROM requests WHERE system=? AND lower(title)=lower(?) "
                              f"AND (qid IS NULL OR ? IS NULL OR qid=?) AND {where} "
                              "ORDER BY id DESC LIMIT 1", (sid, title, qid, qid, *args))

    def want(self, body: dict) -> dict:
        """Put a game on the list of games you want. The request stays until the game turns up in
        the library (settle_wanted), a plugin files it, or you take it off."""
        sysdef = systems.get(str(body.get("system") or ""))
        if not sysdef:
            raise ValueError("Pick a system.")
        title = " ".join(str(body.get("title") or "").split())[:120]
        if len(title) < 2:
            raise ValueError("Type the game's name.")
        qid = str(body.get("qid") or "") or None
        if qid and not re.fullmatch(r"Q\d+", qid):
            raise ValueError("That is not a Wikidata id.")
        sha1, dumped = None, None  # a game only the dump lists know, by its page key
        if body.get("ref") and not qid:
            dumped = dumps.resolve(self.store, sysdef.id, str(body["ref"]))
            if not dumped:
                raise ValueError("No such game in that system's dump lists.")
            sha1 = dumps.sha1s(self.store, dumped["id"])[0]
        device_id = int(body["device"]) if body.get("device") else None
        if device_id is not None:
            self._device(device_id)
        with self._want_lock:
            return self._want(sysdef, title, qid, sha1, dumped, device_id)

    def _want(self, sysdef, title: str, qid: str | None, sha1: str | None, dumped: dict | None, device_id: int | None) -> dict:
        have = self._in_library(sysdef.id, title, qid) or (dumped and dumps.owned(self.store, sysdef.id, dumped["id"]))
        if have:
            raise ValueError(f"{title} is already in your library.")
        open_ = self._dump_request(sysdef.id, dumped) if dumped else None
        open_ = open_ if open_ and open_["state"] not in CLOSED_REQUEST else None
        open_ = open_ or self._open_request(sysdef.id, title, qid)
        if open_:
            return {"id": open_["id"], "state": open_["state"], "already": True}
        self._need_dump(sysdef.id, qid, title)
        now = time.time()
        rid = self.store.insert(
            "INSERT INTO requests(system, title, qid, sha1, state, detail, device_id, created_at, updated_at) "
            "VALUES(?,?,?,?, 'wanted', '', ?,?,?)", (sysdef.id, title, qid, sha1, device_id, now, now))
        self.store.log("requests", f"Requested {title} ({sysdef.name})")
        self.notify(f"Requested **{_md(title)}** ({systems.display(sysdef.id)}).")
        return {"id": rid, "state": "wanted"}

    def _need_dump(self, sid: str, qid: str | None, title: str) -> None:
        """A request is made only for a game some dump backs on the system: no dump list has one it
        doesn't (catalog.dumped 0), so nothing could fill it; nor for one you said never came out
        there (corrections.py). A game asked for by name alone, or on a system whose dumps don't
        decide, can always be asked for."""
        if qid and self.store.one("SELECT 1 AS x FROM catalog WHERE system=? AND qid=? AND dumped = 0", (sid, qid)):
            raise ValueError(f"No dump of {title} is known for the {systems.display(sid)}, "
                             "so there is nothing a request could find.")
        if qid and self.store.one("SELECT 1 AS x FROM catalog WHERE system=? AND qid=? AND kind = ?",
                                  (sid, qid, corrections.ELSEWHERE)):
            raise ValueError(f"You said {title} never came out on the {systems.display(sid)}.")

    def _in_library(self, sid: str, title: str, qid: str | None) -> str | None:
        """The key of a library game on this system that is this game: matched to its Wikidata item,
        or with the same name."""
        if qid:
            hit = self.store.one("SELECT g.key FROM matches m JOIN games g ON g.key=m.key "
                                 "WHERE m.qid=? AND g.system=? AND g.hidden=0 ORDER BY g.added_at LIMIT 1",
                                 (qid, sid))
            if hit:
                return hit["key"]
        want = names.name_key(title)
        if not want:
            return None
        for g in self.store.all("SELECT g.key, g.name, m.qid FROM games g LEFT JOIN matches m ON m.key=g.key "
                                "WHERE g.system=? AND g.hidden=0 ORDER BY g.added_at", (sid,)):
            if names.name_key(g["name"]) == want and not (qid and g["qid"] and g["qid"] != qid):
                return g["key"]
        return None

    def settle_wanted(self) -> int:
        """Games you asked for that have since turned up in the library, however they got there:
        their requests are done, and a game asked for with a device goes on to it."""
        done = 0
        for r in self.store.all("SELECT * FROM requests WHERE state='wanted'"):
            key = self._in_library(r["system"], r["title"], r["qid"])
            if not key and r.get("sha1"):  # a game only the dump lists know: a file that is one of its dumps
                t = self.store.one("SELECT title FROM dumps WHERE system=? AND sha1=?", (r["system"], r["sha1"]))
                key = dumps.owned(self.store, r["system"], t["title"]) if t else None
            if not key or not self.store.run(
                    "UPDATE requests SET state='done', detail='Arrived in the library', game_key=?, updated_at=? "
                    "WHERE id=? AND state='wanted'", (key, time.time(), r["id"])):
                continue
            done += 1
            self.store.log("requests", f"{r['title']} ({systems.display(r['system'])}) arrived in the library")
            try:
                self.notify(f"**{_md(r['title'])}** ({systems.display(r['system'])}) is in the library.")
                if r["device_id"]:
                    self.send(key, r["device_id"])
            except KeyError:
                pass  # the device was forgotten meanwhile
            except Exception as e:
                self.store.log("requests", f"{r['title']} arrived, but the follow-up failed: "
                               f"{type(e).__name__}: {e}")
        return done

    def _request_view(self, r: dict, full: bool = False, claimed: dict | None = None) -> dict:
        """A request as the page sees it. A state a loaded plugin claims carries the plugin's
        `label`; one no plugin claims (its plugin is gone) reads as wanted. With `full`, what each
        plugin adds for the page, under `ext`."""
        claimed = self.plugins.claimed() if claimed is None else claimed
        out = {"id": r["id"], "state": r["state"], "progress": r.get("progress") or 0,
               "detail": r.get("detail") or ""}
        if r["state"] in claimed:
            out["label"] = claimed[r["state"]][1]
        elif r["state"] not in ("wanted", *CLOSED_REQUEST):
            out["state"] = "wanted"
        if full:
            out["ext"] = self.plugins.fields({**r, **out, "state": r["state"]}) if r["state"] in claimed \
                or out["state"] == "wanted" else {}
        return out

    def requests(self) -> list[dict]:
        self.plugins.emit("requests.viewed")
        claimed = self.plugins.claimed()
        rows = self.store.all(
            """SELECT r.id, r.system, r.title, r.qid, r.sha1, r.state, r.detail, r.progress, r.device_id,
                      r.game_key, r.created_at, r.updated_at,
                      d.name AS device, g.name AS game, g.cover AS game_cover, b.name AS box FROM requests r
               LEFT JOIN devices d ON d.id=r.device_id LEFT JOIN games g ON g.key=r.game_key
               LEFT JOIN boxart b ON b.system=r.system AND b.qid=r.qid
               ORDER BY r.id DESC LIMIT 100""")
        for r in rows:
            r.update(self._request_view(r, full=True, claimed=claimed))
            r["system_name"] = systems.display(r["system"])
            own = r.pop("game_cover", None)
            r["art"] = _art(own, era=0 if own else self._era)
            r["box"] = self._box_tag(r["box"])
        return rows

    def cancel_request(self, rid: int) -> None:
        """Take a request off the list. One a plugin is working on is handed to the plugin to stop
        (the game stays wanted); one in a state no loaded plugin claims goes back to wanted."""
        r = self.store.one("SELECT * FROM requests WHERE id=?", (rid,))
        if not r:
            raise KeyError(rid)
        if r["state"] in ("wanted", *CLOSED_REQUEST):
            self.store.run("DELETE FROM requests WHERE id=?", (rid,))  # clears it from the list
            return
        if self.plugins.cancel(r):
            return
        self.store.run("UPDATE requests SET state='wanted', progress=0, updated_at=? WHERE id=? AND state=?",
                       (time.time(), rid, r["state"]))

    # -- pictures (art.py) -------------------------------------------------------------------------

    def picture(self, key: str, kind: str) -> Path | None:
        """A fetched picture for a library game without one of its own, fetched now if need be.

        This runs while a page waits: it waits at most two seconds for a slot or for another fetch
        of the same picture, and four in all, then answers None, so the page shows the sleeve."""
        g = self.store.one("""SELECT g.key, g.system, g.path, g.cover, g.screenshots, m.qid FROM games g
                              LEFT JOIN matches m ON m.key = g.key WHERE g.key=?""", (key,))
        if not g:
            return None
        return self._on_view(f"the {kind} picture for {key}", lambda fetch, deadline: art.get(
            self.store, self.config.data / "art", g, kind, fetch, self.github, timeout=boxart.SLOT_WAIT,
            deadline=deadline))

    def item_picture(self, system: str, qid: str, kind: str) -> Path | None:
        """A picture for a game you don't have, fetched now if need be: "box" is Discover's cover
        (boxart.py), "title" and "snap" come as for library games (art.item_get), whatever
        ``picture_kinds`` says. Waits no longer than ``picture`` does."""
        if kind == "box":
            return self.boxart_image(system, qid)
        if kind not in art.ITEM_KINDS or not re.fullmatch(r"Q\d+", qid or "") or system not in boxart.REPOS:
            return None
        return self._on_view(f"the {kind} picture for {qid} ({systems.display(system)})",
                             lambda fetch, deadline: art.item_get(
                                 self.store, self.config.data / "art", system, qid, kind, fetch, self.github,
                                 timeout=boxart.SLOT_WAIT, deadline=deadline))

    def _on_view(self, what: str, get) -> Path | None:
        """Run `get(fetch, deadline)` for a page waiting on a picture: (path, downloaded just now).
        None for anything that went wrong, said in the log where it is news."""
        fetch, deadline = self._view()
        try:
            path, new = get(fetch, deadline)
        except boxart.NotNow:
            return None  # a 429 is logged once, when the gate closes; a busy slot is not news
        except boxart.Unwritable as e:
            self._cannot_save(e)
            return None
        except Exception as e:
            if not boxart.transient(e):  # passing trouble is logged once per outage, by the gate
                self.store.log("pictures", f"Could not fetch {what}: {e}")
            return None
        if new:
            self._save_failing = False
            self._disk_changed()
        return path

    def _view(self):
        """A page view's fetcher and deadline (on the gate's clock): everything it asks of GitHub,
        every name and link, ends VIEW_DEADLINE seconds after it began."""
        end = self.github.now() + boxart.VIEW_DEADLINE
        f = self.boxart_bytes
        if f is boxart.fetch_bytes:
            return (lambda url: f(url, timeout=max(0.1, end - self.github.now()))), end
        return f, end

    def _cannot_save(self, e: Exception) -> None:
        if not self._save_failing:
            self._save_failing = True
            self.store.log("pictures", f"Could not save a picture in the data folder ({e}). "
                           "Said once until one saves.")

    def fill_pictures(self):
        """Pictures in the background: first the box, title screen and snap of the games on this day
        (art.fill_today), then title screens and snaps for games without screenshots (art.fill).
        When the games on this day are read while the second part runs, it makes way for them at
        its next game, and then goes on."""
        def work(job):
            progress = lambda m: setattr(job, "progress", m)  # noqa: E731
            either = _Either(job.stop, self._today_due)
            report = {"games": 0, "fetched": 0, "missing": 0, "failed": 0, "stopped": "", "error": "",
                      "today": 0}
            while True:
                self._today_due.clear()
                today = self._fill_today(job, progress)
                report["today"] += today["fetched"]
                last = today
                if today["stopped"] == "" and not job.stop.is_set():
                    last = art.fill(self.store, self.config.data / "art", self.boxart_bytes, self.github,
                                    stop=either, progress=progress)
                    for k in ("games", "fetched", "missing", "failed"):
                        report[k] += last[k]
                report.update(stopped=last["stopped"], error=last["error"])
                # Made way for the games on this day (or they came as it ended): them, then the rest.
                if not (self._today_due.is_set() and last["stopped"] in ("", "stopped")
                        and not job.stop.is_set()):
                    break
            if report["stopped"] == "cannot save":
                self._cannot_save(report["error"])
            elif report["fetched"]:
                self._save_failing = False
            if report["fetched"]:
                self._disk_changed()
            if report["fetched"] or report["stopped"] not in ("", "cannot save"):
                self.store.log("pictures", f"Pictures from libretro-thumbnails: {report['fetched']} fetched, "
                               f"{report['missing']} not there, {report['failed']} failed" +
                               (f", stopped ({report['stopped']})" if report["stopped"] else ""))
            return report
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("art", "pictures", "Fetching title screens and snaps", work)

    def _fill_today(self, job, progress) -> dict:
        """The pictures of the games on this day: their systems' cover names first (read once, so
        mostly none asked), then each picture, paced as the fill is. Logs what it fetched."""
        games = history.on_this_day(self.store)
        self.refresh_boxart(sorted({s for g in games for s in g["systems"]}), job=job)
        report = art.fill_today(self.store, self.config.data / "art", self.config.data / "boxart",
                                self.boxart_bytes, self.github, stop=job.stop, progress=progress, games=games)
        if report["fetched"]:
            self._save_failing = False
            self._disk_changed()
            self.store.log("pictures", f"Pictures for the games on this day: {report['fetched']} fetched, "
                           f"{report['missing']} not there, {report['failed']} failed")
        elif report["stopped"] == "cannot save":
            self._cannot_save(report["error"])
        return report

    def forget_pictures(self, wait: float = 30.0) -> dict:
        """Forget fetched pictures: delete them, for the room they take. A running picture fill stops
        first: the forgetting takes its turn in the art lane, after it. Waits up to `wait` seconds
        for it; "done" is False when it is still going (it finishes on its own), and "stopped" says
        it was cancelled before it began."""
        self._picture_folders()  # refused at once, before a fill is stopped for nothing
        with self._background:
            for j in self.jobs.list():
                if j["state"] in ("queued", "running") and (j["lane"], j["name"]) in (
                        ("art", "pictures"), ("gems", "gems")):
                    self.jobs.cancel(j["id"])
            job = self.jobs.submit("art", "forget", "Forgetting fetched pictures", self._forget)
        end = time.monotonic() + wait
        while job.state in ("queued", "running") and time.monotonic() < end:
            time.sleep(0.02)
        if job.state == "failed":
            raise ValueError(f"Could not forget every picture: {job.error}")
        if isinstance(job.result, dict):
            return {"done": True, **job.result}  # cancelled from the jobs list or not, it ran to the end
        if job.state == "stopped":
            return {"done": False, "stopped": True}  # cancelled before it began: nothing was deleted
        return {"done": False}

    def _forget(self, job) -> dict:
        """Delete the pictures for library games and item pages, the games on this day's among them
        (data/art and their rows in ``art``), and Discover's covers (data/boxart). The library's own art is never touched. What libretro doesn't have,
        and failures still waiting to be tried again, stay remembered, so forgetting pictures sends
        GitHub no requests for pictures it never had."""
        art_dir, boxart_dir = self._picture_folders()
        # A hidden gems round was stopped with the fill; it may be inside a fetch, so let it end first.
        end = time.monotonic() + FORGET_WAITS
        while self.jobs.busy("gems") and time.monotonic() < end and not job.stop.is_set():
            time.sleep(0.05)
        # The tag moves first: should a picture refuse to go, no card keeps the tag a browser
        # cached it under, and the next view asks for it again.
        self._era += 1
        self.store.set_setting("pictures_era", self._era)
        rows = self.store.run("DELETE FROM art WHERE file IS NOT NULL")
        try:
            pictures, size, kept, why = _delete_pngs(art_dir)
            covers, more, kept_covers, why_covers = _delete_pngs(boxart_dir)
        finally:
            self._disk_changed()
            self.store.run("UPDATE gems SET warmed = NULL")  # gems without pictures now: warm them again
        failed = kept + kept_covers
        self.store.log("pictures", f"Forgot {_count(pictures, 'fetched picture')} and "
                       f"{_count(covers, 'cover')} for games you don't have ({_size(size + more)}). "
                       "They come back as pages show them and as the background fills them in." +
                       (f" {_count(failed, 'picture')} could not be deleted: {why or why_covers}." if failed else ""))
        return {"rows": rows, "pictures": pictures, "covers": covers, "bytes": size + more, "failed": failed}

    def _forgetting(self) -> bool:
        """Fetched pictures are being forgotten: nothing new should fetch them meanwhile."""
        return any(j["lane"] == "art" and j["name"] == "forget" and j["state"] in ("queued", "running")
                   for j in self.jobs.list())

    def _picture_folders(self) -> tuple[Path, Path]:
        """data/art and data/boxart, the folders a forget deletes pictures from. Either one being a
        link is refused: a forget never deletes anything through a link into some other folder."""
        folders = (self.config.data / "art", self.config.data / "boxart")
        for folder in folders:
            if folder.is_symlink():
                raise ValueError(f"{folder} is a link to another folder, so Liner Notes won't delete "
                                 "pictures through it. Delete them there yourself.")
        return folders

    def _github_paused(self, host: str, seconds: float) -> None:
        until = dt.datetime.now() + dt.timedelta(seconds=seconds)
        self.store.log("pictures", f"GitHub ({host}) asked Liner Notes to slow down: nothing more from it "
                       f"until {until.strftime('%H:%M')}.")

    def _github_trouble(self, host: str, error: Exception) -> None:
        self.store.log("pictures", f"Could not reach GitHub ({host}) for pictures: {error}. "
                       "Said once until it answers again.")

    def refresh_boxart(self, system_ids: list[str], force: bool = False, job=None,
                       since: float | None = None) -> dict:
        """Read libretro-thumbnails' cover names for the systems: once, then for a refresh that
        began at `since` (boxart.refresh)."""
        out = {}
        for sid in system_ids:
            if job is not None and job.stop.is_set():
                break
            if sid not in boxart.REPOS:
                continue
            if job is not None:
                job.progress = f"Box art names: {systems.display(sid)}"
            try:
                out[sid] = boxart.refresh(self.store, sid, self.boxart_fetch, force=force, gate=self.github,
                                          since=since)
            except boxart.RateLimited:
                break  # the rest wait for the next sync
            except Exception as e:  # GitHub down or rate limited: the next sync tries again
                self.store.log("history", f"Box art names for {systems.display(sid)} failed: {e}")
        return out

    def refresh_names(self, system_ids: list[str], force: bool = False, job=None,
                      since: float | None = None) -> dict:
        """Read libretro-database's game names for the systems (names.refresh): once, a month
        later, or for a refresh that began at `since`; and join them to catalogues read since.
        The verified dump lists of the consoles and handhelds come with them (dumps.py)."""
        out = {}
        for sid in system_ids:
            if job is not None and job.stop.is_set():
                break
            if not names.databases(sid):
                continue
            if job is not None:
                job.progress = f"Game names: {systems.display(sid)}"
            try:
                out[sid] = names.refresh(self.store, sid, self.names_fetch, gate=self.github, since=since,
                                         force=force, clonelists=self.config.data / "clonelists",
                                         dumps_fetch=self.dumps_fetch)
                if dumps.trusted(sid) and history.match_system(self.store, sid, only_new=True).get("dumps"):
                    self.rerank()  # a cartridge's dump joined another Wikidata game
            except boxart.RateLimited:
                break  # the rest wait for the next pass
            except Exception as e:  # GitHub down, or a file that would not read: the next pass tries again
                self.store.log("history", f"Game names for {systems.display(sid)} failed: {e}")
        return out

    def settle_shared(self) -> None:
        """Read the shared list of corrections this version brings, where it changed
        (corrections.settle_shared); the ranks follow when it did."""
        try:
            if corrections.settle_shared(self.store, self.shared_dir):
                self.rerank()
                adult.rebuild(self.store, self.config.data / "frames")
        except Exception as e:  # a bad file must not stop the start
            self.store.log("corrections", f"Reading the shared list failed: {type(e).__name__}: {e}")

    def refresh_shared(self, job=None) -> list[str]:
        """Read GitHub's copy of the shared list of corrections when it is due, monthly
        (corrections.fetch_shared); the ranks follow when a system's rows changed."""
        if not self._shared_due():
            return []
        if job is not None:
            job.progress = "Liner Notes' shared list of corrections"
        try:
            changed = corrections.fetch_shared(self.store, history.followed_systems(self.store), self.shared_fetch,
                                               self.github)
        except boxart.NotNow:  # the gate is closed: the next pass asks again
            return []
        except Exception as e:  # GitHub down: it waits, then the next pass tries again
            self.store.log("corrections", f"Reading the shared list failed: {e}")
            return []
        if changed:
            self.rerank()
            adult.rebuild(self.store, self.config.data / "frames")
        return changed

    def refresh_pressing(self, job=None) -> dict | None:
        """Read the monthly pressing when it is due (pressing.fetch): its index, then the files of
        the systems followed that changed, each checked and merged; the ranks follow when any
        merged. With nothing published, switched off or any trouble, the install reads every
        source itself as before; trouble is logged once inside and waits there."""
        if not self._pressing_due():
            return None
        if job is not None:
            job.progress = "Looking for this month's pressing"
        with self._pressing_lock:  # setup's merge and the history sync's first step never run twice
            return self._refresh_pressing(job)

    def _refresh_pressing(self, job=None) -> dict | None:
        if not self._pressing_due():
            return None
        followed = history.system_order(self.store, history.followed_systems(self.store))

        def progress(text):
            if job is not None:
                job.progress = text
        progress("Looking for this month's pressing")
        try:
            if pressing.settle_owed(self.store, progress)[0]:  # merged before a stop: joined whatever the index says now
                self.rerank()
                adult.rebuild(self.store, self.config.data / "frames")
            out = pressing.fetch(self.store, self.config.pressings, followed, self.config.data / "pressing",
                                 self.pressing_fetch, self.github, progress=progress, stop=getattr(job, "stop", None),
                                 frames_dir=self.config.data / "frames")
        except boxart.NotNow:  # the gate is closed: the next pass asks again
            return None
        except Exception as e:  # a bug, never the host's trouble (fetch keeps that): said, and the sync goes on
            self.store.log("pressing", f"Merging the pressing failed: {type(e).__name__}: {e}")
            return None
        if out and (out.get("joined") or any(not r.get("already") for r in out.get("files", ()))):
            self.rerank()
            adult.rebuild(self.store, self.config.data / "frames")
        return out

    def _pressing_due(self) -> bool:
        return pressing.due(self.store, self.config.pressings, history.followed_systems(self.store))

    def gather_names(self):
        """Read the monthly pressing when it is due, then the game names of every library system
        that is due, in the background, and the shared list of corrections when it is due."""
        def work(job):
            self.refresh_pressing(job)
            self.refresh_shared(job)
            report = self.refresh_names(history.system_order(self.store, history.followed_systems(self.store)),
                                        job=job)
            read = {k: v for k, v in report.items() if v}
            if read:
                self.store.log("history", f"Game names: {sum(read.values()):,} names for {len(read)} "
                               f"system{'' if len(read) == 1 else 's'} from libretro-database")
            return report
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("names", "names", "Reading game names", work)

    def read_needs(self, sources: list[str] | None = None):
        """Read what games need from MAME and Wikipedia (needs.py), the sources due or `sources`, in
        the background. Wikipedia waits for a contact; MAME, from GitHub, doesn't."""
        def work(job):
            due = sources if sources is not None else needs.due(self.store)
            client = None
            if "wikipedia" in due:
                try:
                    client = self.client() if self.contact() else None
                except wclient.ContactMissing:
                    client = None
                if client is None:
                    due = [x for x in due if x != "wikipedia"]
                else:
                    job.pause = client.gate.pause
            job.progress = "Reading what games need"
            with wclient.stop_on(job.stop):
                try:
                    report = needs.refresh(self.store, client, self.needs_fetch, due, job.stop)
                except (wclient.Unavailable, wclient.Stopped) as e:
                    return {"stopped": str(e) or type(e).__name__}
            for err in report.get("errors", []):
                self.store.log("history", f"Reading what games need failed: {err}")
            return report
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("needs", "needs", "Reading what games need", work)

    def _needs_due(self) -> bool:
        due = needs.due(self.store)
        return "mame" in due or ("wikipedia" in due and bool(self.contact()))

    def _shared_due(self) -> bool:
        return corrections.shared_due(self.store)

    def _names_due(self) -> bool:
        return self._pressing_due() or self._shared_due() or any(
            names.due(self.store, s) for s in history.followed_systems(self.store))

    def boxart_image(self, sid: str, qid: str, region: str = "") -> Path | None:
        if not re.fullmatch(r"Q\d+", qid or "") or (region and region not in boxart.REGIONS):
            return None
        fetch, deadline = self._view()
        began = time.time()
        try:
            path = boxart.image(self.store, self.config.data / "boxart", sid, qid, fetch,
                                self.github, timeout=boxart.SLOT_WAIT, deadline=deadline, region=region or None)
            if path is not None and path.stat().st_mtime >= began - 1:
                self._disk_changed()  # saved just now
            return path
        except boxart.NotNow:
            return None
        except boxart.Unwritable as e:
            self._cannot_save(e)
            return None
        except Exception as e:
            if not boxart.transient(e):
                self.store.log("history", f"Could not fetch the cover for {qid}: {e}")
            return None

    def suggest_systems(self) -> list[dict]:
        """The systems Discover may suggest games from: every one with a catalogue, each with
        its switch in Settings."""
        quiet = set(self.store.setting("quiet_systems", []) or [])
        rows = self.store.all("SELECT system FROM catalog_state")
        out = [{"id": r["system"], "name": systems.display(r["system"]), "on": r["system"] not in quiet,
                "year": (systems.get(r["system"]).year if systems.get(r["system"]) else 9999)} for r in rows]
        return sorted(out, key=lambda x: (x["year"], x["name"]))

    def _other_languages(self) -> bool:
        """Whether Missing and Discover list games in languages you don't read too. Before
        languages were read from the dumps this was "show_japan"."""
        return bool(self.store.setting("other_languages", self.store.setting("show_japan", False)))

    def _add_languages(self, games: list[dict]) -> None:
        """Each card's ``language``: a note when the game never came out in a language you read
        ("Japanese only: English fan translation"), else ''."""
        said = names.language_of(self.store, [(g.get("system"), g.get("qid")) for g in games])
        who = names.readers(self.store)
        for g in games:
            got = said.get((g.get("system"), g.get("qid")))
            if got is None and g.get("langs") is not None:  # a name only libretro knows
                got = {"langs": [x for x in g.pop("langs").split(",") if x],
                       "fan": [x for x in g.pop("fan_langs", "").split(",") if x]}
            g.pop("langs", None)
            g.pop("fan_langs", None)
            g["language"] = names.language_note(who, got["langs"], got["fan"]) if got else ""

    def _missing_where(self, sid: str = "", q: str = "", nodump: bool = False, passed: bool = False) -> tuple[str, list]:
        """The catalogue games that count as missing: not owned on any system, a real release,
        not passed on, in a language you read unless the settings ask for every game (names.
        unreadable_sql), and backed by a dump on that system (``catalog.dumped``; NULL, a system
        whose dumps don't decide, counts). Across all systems,
        only the systems switched on for suggestions; a system's own page lists all of its games.

        `nodump`: the "No known dump" group instead, the same games that no dump backs there: across
        all systems, those no dump backs on any of them, so a game is in one group or the other.
        `passed`: the games passed on too."""
        where = [f"c.qid NOT IN ({self.OWNED_SQL})", "COALESCE(c.kind, '') = ''"]
        if not passed:
            where.append("c.qid NOT IN (SELECT qid FROM not_interested)")
        hide_adult = adult.catalog_sql(self.store, "c")
        if hide_adult:
            where.append(hide_adult.removeprefix(" AND "))
        args: list = []
        if not self._other_languages():
            cond, more = names.unreadable_sql(self.store)
            where.append(f"NOT {cond}")
            args += more
        if sid:
            where.append("c.system = ?")
            args.append(sid)
        else:
            quiet = [x for x in (self.store.setting("quiet_systems", []) or []) if isinstance(x, str)]
            if quiet:
                where.append(f"c.system NOT IN ({','.join('?' * len(quiet))})")
                args += quiet
        if q.strip():
            asked = match.looks_for(q.strip())
            where.append("(" + " OR ".join(["searchable(c.label) LIKE ? ESCAPE '\\'"] * len(asked))
                         + " OR c.aliases LIKE ? ESCAPE '\\')")
            args += asked + [f"%{match.literal(q.strip())}%"]
        if not nodump:
            return " AND ".join(where + ["c.dumped IS NOT 0"]), args
        base = " AND ".join(where)
        if sid:  # one row a game on one system
            return f"{base} AND c.dumped = 0", args
        return (f"{base} AND c.dumped = 0 AND c.qid NOT IN "
                f"(SELECT c.qid {self.MISSING_FROM} WHERE {base} AND c.dumped IS NOT 0)"), args + args

    MISSING_FROM = """FROM catalog c LEFT JOIN boxart b ON b.system = c.system AND b.qid = c.qid
                      LEFT JOIN ranks rk ON rk.system = c.system AND rk.qid = c.qid"""

    def missing_counts(self) -> dict[str, int]:
        """For each system whose catalogue has been read: the games on it the library has nowhere."""
        return self._missing_tally()[0]

    def _missing_tally(self) -> tuple[dict[str, int], int]:
        """(``missing_counts``, how many games that is in all, each once): one look at the catalogues."""
        where, args = self._missing_where()
        counts = {r["system"]: 0 for r in self.store.all("SELECT system FROM catalog_state")}
        games = set()
        for r in self.store.all(f"SELECT c.system, c.qid {self.MISSING_FROM} WHERE {where}", args):
            counts[r["system"]] = counts.get(r["system"], 0) + 1
            games.add(r["qid"])
        return counts, len(games)

    def missing(self, sid: str = "", q: str = "", offset: int = 0, sort: str = "mixed",
                limit: int = 120, covers_only: bool = False, stamp: str = "", nodump: bool = False) -> dict:
        """Games Wikidata lists that the library has on no system.

        With no system, every catalogue at once, each game once. `sort`: "mixed" takes turns
        between systems, each system's best known game first, so the 2000s (which more
        Wikipedias write about) don't bury the NES; "rank" is by rank tier, best first;
        "known" is best known overall; "name". `stamp` keeps one stamp ("none": unstamped).
        `nodump`: the games no dump backs (_missing_where), listed apart and never requested."""
        sysdef = systems.get(sid) if sid else None
        if sid and not sysdef:
            raise KeyError(sid)
        where, args = self._missing_where(sid, q, nodump, passed=True)
        if covers_only:
            where += " AND b.name IS NOT NULL"
        if stamp in ranking.STAMPS:
            where += " AND rk.stamp = ?"
            args = args + [stamp]
        elif stamp == "none":
            where += " AND rk.stamp IS NULL"
        order = {"name": "c.label COLLATE NOCASE",
                 "rank": "c.rank IS NULL, c.rank DESC, c.score DESC, c.label COLLATE NOCASE",
                 "known": "c.links DESC, c.label COLLATE NOCASE"}.get(
            sort, "c.rk, c.score DESC, c.links DESC, c.label COLLATE NOCASE")
        # Grouped by item: a game on three systems is one card, shown where it has a cover.
        inner = f"""SELECT c.qid, c.label, c.year, c.enwiki, c.links, c.system, c.dumped, b.name AS box,
                           rk.rank, rk.score, rk.stamp, rk.rank_reason, rk.stamp_reason,
                           MAX(b.name IS NOT NULL) AS has_box,
                           c.qid IN (SELECT qid FROM not_interested) AS passed
                    {self.MISSING_FROM} WHERE {where} GROUP BY c.qid"""
        # A game passed on keeps its turn, so the rest keep their places and the next page starts where this one ended.
        ranked = f"""SELECT *, SUM(NOT passed) OVER () AS total, ROW_NUMBER() OVER (PARTITION BY system
                                ORDER BY score DESC, links DESC, label COLLATE NOCASE, qid) AS rk FROM ({inner})"""
        rows = self.store.all(f"SELECT * FROM ({ranked}) c WHERE NOT c.passed ORDER BY {order}, c.qid LIMIT ? OFFSET ?",
                              args + [max(1, min(limit, 200)), max(0, offset)])
        total = rows[0]["total"] if rows else \
            self.store.one(f"SELECT COUNT(*) AS n FROM ({inner}) WHERE NOT passed", args)["n"] if offset > 0 else 0  # a page past the end
        games = [self._want_card(r) for r in rows]
        a_qids = adult.adult_qid_pairs(self.store, [(g["system"], g["qid"]) for g in games])
        for g in games:
            g["adult"] = (g["system"], g["qid"]) in a_qids
        self._add_request_state(games)
        self._add_languages(games)
        self._add_frames(games)
        return {"system": {"id": sysdef.id, "name": sysdef.name} if sysdef else None,
                "total": total, "games": games,
                "catalog": bool(self.store.one(
                    "SELECT 1 AS x FROM catalog_state" + (" WHERE system=?" if sid else " LIMIT 1"),
                    (sid,) if sid else ()))}

    def dump_only(self, sid: str, q: str = "", offset: int = 0, limit: int = 60) -> dict:
        """A system's games that only the dump lists know (dumps.unlisted): sold there, verified by
        a dump, joined to no Wikidata game, so a followed system's page shows its whole library
        (the Famicom's Japan-only games too). By name, those in a language you read first; the
        rest carry a note on the card. ``foreign`` counts the rest. Games you passed on are left
        out, as are demo, magazine and cheat discs, which are no game sold (dumps.named). Cards as
        ``known``'s for a name only libretro knows, with ``ref``, the key of their page (dump_item)."""
        sysdef = systems.get(sid)
        if not sysdef:
            raise KeyError(sid)
        rows = dumps.unlisted(self.store, sid, (q or "")[:120])
        yours = set(names.readers(self.store)[0])
        foreign = [bool(r["langs"]) and not yours & set(r["langs"].split(",")) for r in rows]
        rows = [r for _, r in sorted(zip(foreign, rows), key=lambda p: p[0])]  # stable: by name within each
        page = rows[max(0, offset):max(0, offset) + max(1, min(limit, 120))]
        adults = adult.adult_sha1s(self.store, sid, [r["sha1"] for r in page])
        games = [{"qid": None, "name": r["name"], "label": r["name"], "year": r["year"], "enwiki": None,
                  "links": 0, "system": sid, "system_name": systems.display(sid), "short": systems.short(sid),
                  "box": "", "developer": r["developer"] or "", "publisher": r["publisher"] or "",
                  "genre": r["genre"] or "", "langs": r["langs"], "fan_langs": "",
                  "ref": r["ref"], "sha1": r["sha1"], "adult": r["sha1"].lower() in adults} for r in page]
        self._add_request_state(games)
        self._add_languages(games)
        self._add_frames(games)
        return {"system": {"id": sysdef.id, "name": sysdef.name}, "total": len(rows),
                "foreign": sum(foreign), "games": games}

    def known(self, q: str = "", offset: int = 0, limit: int = 60) -> dict:
        """Games you don't have whose names match the text: every name the dump lists (or, on a
        computer, libretro-database) and the Wikidata catalogues know for the library's systems
        (names.search), best match first, without the games the library has on that system. One
        Wikidata knows opens its page, and one only the dump lists know opens its own."""
        rows = names.search(self.store, q)
        owned_keys = self._owned_keys()
        owned = {(r["system"], r["qid"]) for r in self.store.all(
            "SELECT g.system, m.qid FROM matches m JOIN games g ON g.key = m.key "
            "WHERE g.hidden = 0 AND m.qid IS NOT NULL")}
        have = {s: self._owned_titles(s) for s in {r["system"] for r in rows if r["title_id"] and not r["qid"]}}
        # A game you said never came out on a system is not offered there.
        gone = {(r["system"], r["qid"]) for r in self.store.all(
            "SELECT c.system, c.qid FROM corrections k JOIN catalog c ON c.system = k.system AND c.qid = k.subject "
            "WHERE k.kind = 'not_on' AND c.kind = ?", (corrections.ELSEWHERE,))}
        keep = [r for r in rows if (r["system"], r["key"]) not in owned_keys
                and (r["system"], r["qid"]) not in gone
                and not (r["qid"] and (r["system"], r["qid"]) in owned)
                and not (r["title_id"] and not r["qid"] and r["title_id"] in have[r["system"]])]
        # Games in a language you don't read stay findable, after the rest, with a note on the card.
        said = names.language_of(self.store, [(r["system"], r["qid"]) for r in keep])
        who = names.readers(self.store)

        def foreign(r: dict) -> bool:
            got = said.get((r["system"], r["qid"])) or {
                "langs": [x for x in (r.get("langs") or "").split(",") if x],
                "fan": [x for x in (r.get("fan_langs") or "").split(",") if x]}
            return not names.readable(who, got["langs"], got["fan"])
        keep.sort(key=foreign)
        page = keep[max(0, offset):max(0, offset) + max(1, min(limit, 120))]
        games = [self._known_card(r) for r in page]
        a_qids = adult.adult_qid_pairs(self.store, [(r["system"], r["qid"]) for r in page if r["qid"]])
        tids_by_sys: dict[str, list[int]] = {}
        for r in page:
            if r.get("title_id") is not None:
                tids_by_sys.setdefault(r["system"], []).append(int(r["title_id"]))
        a_tids = {(s, t) for s, ts in tids_by_sys.items() for t in adult.adult_titles(self.store, s, ts)}
        for r, g in zip(page, games):
            g["adult"] = (bool(r["qid"]) and (r["system"], r["qid"]) in a_qids) or (
                r.get("title_id") is not None and (r["system"], int(r["title_id"])) in a_tids)
        self._add_request_state(games)
        self._add_languages(games)
        self._add_frames(games)
        return {"total": len(keep), "games": games, "source": names.SOURCE,
                "read": bool(self.store.one("SELECT 1 AS x FROM known_state LIMIT 1"))}

    def _known_card(self, r: dict) -> dict:
        c = None
        if r["qid"]:
            c = self.store.one(f"""SELECT c.qid, c.label, c.year, c.enwiki, c.links, c.system, c.dumped, b.name AS box,
                                          rk.rank, rk.score, rk.stamp, rk.rank_reason, rk.stamp_reason
                                   {self.MISSING_FROM} WHERE c.system = ? AND c.qid = ?""",
                               (r["system"], r["qid"]))
        card = self._want_card(c) if c else {
            "qid": None, "name": r["title"], "label": r["title"], "year": r["year"], "enwiki": None,
            "links": 0, "system": r["system"], "system_name": systems.display(r["system"]),
            "short": systems.short(r["system"]), "box": "", **self._rank_fields({})}
        if not c and r.get("title_id"):  # a game only the dump lists know: its page, and its request by sha1
            d = self.store.one("SELECT MIN(sha1) AS sha1 FROM dumps WHERE title = ?", (r["title_id"],))
            if d and d["sha1"]:
                card.update(ref=dumps.ref(d["sha1"]), sha1=d["sha1"])
        card.update(year=card["year"] or r["year"], developer=r["developer"] or "",
                    publisher=r["publisher"] or "", genre=r["genre"] or "", source=r["source"],
                    request=card.get("request"), requested=card.get("requested"),
                    langs=r.get("langs") or "", fan_langs=r.get("fan_langs") or "")
        return card

    def _owned_titles(self, sid: str) -> set[int]:
        """The games of the system's dump lists a library file is one of (dumps.owned_titles), worked
        out again only when the library, its hashes or the lists change."""
        mark = (tuple(self.store.one("SELECT COUNT(*) AS n, MAX(seen_at) AS s, MAX(added_at) AS a "
                                     "FROM games WHERE system = ? AND hidden = 0", (sid,)).values()),
                tuple(self.store.one("SELECT COUNT(*) AS n, MAX(rowid) AS r FROM cartridge").values()),
                tuple((self.store.one("SELECT fetched_at, linked_at FROM dump_state WHERE system = ?", (sid,))
                       or {}).values()))
        seen, ids = self._owned_titles_cache.get(sid, (None, set()))
        if seen != mark:
            ids = dumps.owned_titles(self.store, sid)
            self._owned_titles_cache[sid] = (mark, ids)
        return ids

    def _owned_keys(self) -> set[tuple[str, str]]:
        """(system, names.name_key) of every game in the library, worked out again only when the
        library changes."""
        mark = tuple(self.store.one("SELECT COUNT(*) AS n, MAX(seen_at) AS s, MAX(added_at) AS a "
                                    "FROM games WHERE hidden = 0").values())
        seen, keys = self._owned_keys_cache
        if seen != mark:
            keys = {(r["system"], names.name_key(r["name"]))
                    for r in self.store.all("SELECT system, name FROM games WHERE hidden = 0")}
            self._owned_keys_cache = (mark, keys)
        return keys

    def _want_card(self, r: dict) -> dict:
        return {"qid": r["qid"], "name": r["label"], "label": r["label"], "year": r["year"],
                "enwiki": r["enwiki"], "links": r["links"] or 0, "system": r["system"],
                "system_name": systems.display(r["system"]), "short": systems.short(r["system"]),
                "box": self._box_tag(r["box"]), "dumped": r.get("dumped"), **self._rank_fields(r)}

    def _box_tag(self, name: str | None) -> str:
        """A Discover cover's tag: its picture's name, and how often pictures were forgotten."""
        if not name:
            return ""
        return boxart.version(name if not self._era else f"{name}\n{self._era}")

    def _add_request_state(self, games: list[dict]) -> None:
        """What became of the last request for each game, if any: by its Wikidata item, or for a game
        only a name list knows, by system and name."""
        qids = [g["qid"] for g in games if g.get("qid")]
        claimed = self.plugins.claimed()
        asked: dict[str, dict] = {}
        for i in range(0, len(qids), 400):
            chunk = qids[i:i + 400]
            for r in self.store.all(
                    f"SELECT id, qid, state, progress FROM requests WHERE qid IN ({','.join('?' * len(chunk))}) "
                    "AND state != 'cancelled' ORDER BY id", chunk):
                asked[r["qid"]] = self._request_view(r, claimed=claimed)
        by_sha: dict[tuple[str, str], dict] = {}
        if any(g.get("sha1") for g in games):
            for r in self.store.all("SELECT id, system, sha1, state, progress FROM requests "
                                    "WHERE sha1 IS NOT NULL AND state != 'cancelled' ORDER BY id"):
                by_sha[(r["system"], r["sha1"])] = self._request_view(r, claimed=claimed)
        by_name: dict[tuple[str, str], dict] = {}
        if any(not g.get("qid") for g in games):
            for r in self.store.all("SELECT id, system, title, state, progress FROM requests "
                                    "WHERE qid IS NULL AND state != 'cancelled' ORDER BY id"):
                by_name[(r["system"], names.name_key(r["title"]))] = self._request_view(r, claimed=claimed)
        for g in games:
            g["request"] = asked.get(g["qid"]) if g.get("qid") else \
                by_sha.get((g.get("system"), g.get("sha1"))) or \
                by_name.get((g.get("system"), names.name_key(g.get("name") or "")))
            g["requested"] = g["request"]["state"] if g["request"] else None

    def not_interested(self, qid: str, on: bool = True, system: str = "", ref: str = "") -> dict:
        """Pass on a game, or take it back: a Wikidata game by `qid`, a game only the dump lists know
        by its system and page key (`ref`), kept as the least sha1 of its dumps."""
        if ref:
            t = dumps.resolve(self.store, system, ref)
            if not t:
                raise ValueError("No such game in that system's dump lists.")
            shas = dumps.sha1s(self.store, t["id"])
            if on:
                self.store.run("INSERT OR REPLACE INTO not_interested(qid, at, system, sha1) VALUES(?,?,?,?)",
                               (f"{system}:{shas[0]}", time.time(), system, shas[0]))
            else:
                self.store.run(f"DELETE FROM not_interested WHERE system = ? AND sha1 IN ({','.join('?' * len(shas))})",
                               (system, *shas))
            return {"ok": True}
        if not re.fullmatch(r"Q\d+", qid or ""):
            raise ValueError("Not a Wikidata item.")
        if on:
            self.store.run("INSERT OR REPLACE INTO not_interested(qid, at) VALUES(?, ?)", (qid, time.time()))
        else:
            self.store.run("DELETE FROM not_interested WHERE qid=?", (qid,))
        return {"ok": True}

    # -- credits from an earlier wrong match (gamelists.find_old_credits) -------------------------

    def old_credits(self) -> list[dict]:
        return gamelists.old_credits(self.store)

    def settle_old_credits(self, body: dict) -> dict:
        """The owner's word on games listed as holding credits from an earlier wrong match: `take`
        them out (the next write does it, at once), or keep them as the game's own."""
        keys = body.get("keys")
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
            raise ValueError("keys takes a list of games.")
        if not isinstance(body.get("take"), bool):
            raise ValueError("take takes true or false.")
        n = gamelists.settle_old_credits(self.store, keys, body["take"])
        if n and body["take"]:
            self._write_soon()
        return {"settled": n, "left": len(gamelists.old_credits(self.store))}

    # -- corrections (corrections.py) ------------------------------------------------------------

    def correct(self, body: dict) -> dict:
        """Save a correction of yours (system, kind, subject, value, evidence), with `undo` (its id)
        take one back, or with `aside` (a shared one's id) set the shared list's aside. Each applies
        at once, and the ranks follow, since they read the kind."""
        if body.get("aside") not in (None, "", False):
            try:
                cid = int(body["aside"])
            except (TypeError, ValueError):
                raise ValueError("Not a correction.") from None
            out = corrections.set_aside(self.store, cid)
        elif body.get("undo") not in (None, "", False):
            try:
                cid = int(body["undo"])
            except (TypeError, ValueError):
                raise ValueError("Not a correction.") from None
            out = corrections.undo(self.store, cid)
        else:
            out = corrections.save(self.store, str(body.get("system") or ""), str(body.get("kind") or ""),
                                   str(body.get("subject") or ""), body.get("value"),
                                   str(body.get("evidence") or ""))
        changed_kind = (out.get("correction") or out.get("undone") or {}).get("kind")
        # corrections marks the adult games itself, and a frame ranks nothing.
        if changed_kind not in ("adult", "picture"):
            said = [x for x in (out.get("correction"), out.get("undone"), out.get("shared"), *(out.get("replaced") or ())) if x]
            about = {str(x.get(k) or "") for x in said for k in ("subject", "value")}
            where = {x.get("system") for x in said}
            if len(where) == 1 and (sid := where.pop()):
                self.rerank(sid, [q for q in about if adult.QID_RE.fullmatch(q)])
            else:
                self.rerank()
        elif changed_kind == "picture":
            self._write_soon()  # a frame written into the library that you turned down comes out
        self._write_mirror()
        if out.get("rejoin"):
            c = out.get("correction") or out.get("undone") or {}
            out["job"] = self.rejoin(c["system"]).name
        return out

    def rejoin(self, system: str):
        """Join a system's dumps to its catalogue again in the background, from what is kept, after a
        correction of its dumps (names.rejoin); then the library's files their dumps name, and the
        ranks. Keyed ``rejoin:<system>``, so a page of that system's games shows the result."""
        def work(job):
            job.progress = f"Joining the {systems.display(system)}'s dumps again"
            names.rejoin(self.store, system)
            if dumps.trusted(system):
                history.match_system(self.store, system, only_new=True)
            self.settle_ranks()  # and the adult marks, which spread along the joins
        return self.jobs.submit("corrections", f"rejoin:{system}",
                                f"Joining the {systems.display(system)}'s games again", work, key=f"rejoin:{system}")

    def same_game(self, system: str, ref: str, q: str = "") -> list[dict]:
        """The games a dump-only game (`ref`) may be the same as, for its Something wrong?: the
        system's Wikidata games (an is) and its other games only the dump lists know (a same),
        whose names hold every word of `q`, the name itself first, then the best known. At most 20,
        each {qid, sha1, name, year, dumped}."""
        if not systems.get(system):
            raise KeyError(system)
        t = dumps.resolve(self.store, system, ref) if ref else None
        words = list(dict.fromkeys(w for w in re.split(r"\W+", (q or "").lower()) if w))[:8]
        if not words:
            return []

        def find(ws):
            like = " AND ".join("(lower(c.label) LIKE ? ESCAPE '\\' OR lower(c.aliases) LIKE ? ESCAPE '\\')" for _ in ws)
            cat = self.store.all(f"""SELECT c.qid, c.label AS name, c.year, c.dumped, c.links FROM catalog c
                                     WHERE c.system = ? AND COALESCE(c.kind, '') NOT IN ('elsewhere', 'not_game')
                                     AND {like} ORDER BY c.links DESC LIMIT 40""",
                                 (system, *[x for w in ws for x in [f"%{match.literal(w)}%"] * 2]))
            tlike = " AND ".join("lower(t.name) LIKE ? ESCAPE '\\'" for _ in ws)
            own = self.store.all(f"""SELECT t.name, t.year, (SELECT MIN(d.sha1) FROM dumps d WHERE d.title = t.id) AS sha1
                                     FROM titles t WHERE t.system = ? AND t.gone_at IS NULL AND t.qid IS NULL
                                     AND t.id != ? AND {tlike} ORDER BY t.sort_name LIMIT 20""",
                                 (system, t["id"] if t else -1, *[f"%{match.literal(w)}%" for w in ws]))
            return cat, own
        cat, own = find(words)
        if not cat and not own and len(words) > 1:
            # A word the other has not ("DreamWorks Kung Fu Panda" for Kung Fu Panda): each word left out in turn.
            seen_q, seen_t = set(), set()
            for i in range(len(words)):
                c2, o2 = find(words[:i] + words[i + 1:])
                cat += [r for r in c2 if r["qid"] not in seen_q and not seen_q.add(r["qid"])]
                own += [r for r in o2 if r["sha1"] not in seen_t and not seen_t.add(r["sha1"])]
        key = names.name_key(q)
        out = [{"qid": r["qid"], "sha1": None, "name": r["name"], "year": r["year"], "dumped": r["dumped"],
                "rank": (names.name_key(r["name"]) != key, -(r["links"] or 0))} for r in cat]
        out += [{"qid": None, "sha1": r["sha1"], "name": names.display(r["name"]), "year": r["year"], "dumped": 1,
                 "rank": (names.name_key(r["name"]) != key, 1)} for r in own if r["sha1"]]
        out.sort(key=lambda r: r["rank"])
        return [{k: v for k, v in r.items() if k != "rank"} for r in out[:20]]

    def system_corrections(self, system: str, who: str = "", q: str = "", offset: int = 0, limit: int = 50) -> dict:
        """A system page's corrections (corrections.of_system): with no `limit` only how many, for the
        line under its games; else a page of them for its list."""
        if not systems.get(system):
            raise KeyError(system)
        if who not in corrections.WHO:
            raise ValueError("Not a list of corrections.")
        return corrections.of_system(self.store, system, who, q, offset, limit)

    def export_corrections(self) -> str:
        """Every correction of yours as a file in the shared list's format (corrections.export)."""
        return corrections.export(self.store)

    def import_corrections(self, body: dict) -> dict:
        """Read an exported file of corrections ({text}) into yours, or with `preview` say what it
        would do and save nothing (corrections.import_text)."""
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Pick a file of corrections to import.")
        preview = bool(body.get("preview"))
        out = corrections.import_text(self.store, text, preview=preview)
        if not preview:
            self.store.log("corrections", f"Imported a file of corrections: {out['said']}")
            if out["systems"]:
                self.rerank()
                adult.rebuild(self.store, self.config.data / "frames")
                self._write_mirror()
            for system in out["rejoin"]:
                self.rejoin(system)
        return out

    def _settle_mirror(self) -> bool:
        """Bring back your corrections from the data folder's mirror into a new database, or write
        the mirror the first time (corrections.settle_mirror). Whether any came back."""
        try:
            return bool(corrections.settle_mirror(self.store, self.config.data))
        except Exception as e:  # a bad file must not stop the start
            self.store.log("corrections", f"Reading {corrections.MIRROR} failed: {type(e).__name__}: {e}")
            return False

    def _write_mirror(self) -> None:
        """After each change: your corrections, written to the data folder, so a database made anew
        gets them back."""
        try:
            corrections.write_mirror(self.store, self.config.data)
        except OSError as e:
            self.store.log("corrections", f"Writing {corrections.MIRROR} into the data folder failed: {e}")

    def share_correction(self, cid) -> dict:
        """What Share opens for a correction of yours (corrections.share): a draft for the user's own
        browser and account. Liner Notes sends nothing."""
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            raise ValueError("Not a correction.") from None
        return corrections.share(self.store, cid, __import__("linernotes").__version__)

    # -- story bands (bands.py) -----------------------------------------------------------------

    def bands(self, now: float | None = None, stale: bool = False) -> dict:
        """Discover's story bands (bands.py): ``{bands: [{id, items}]}``, only those with something
        to tell, each subject's games turned into the cards Discover shows. A band that fails is
        left out and logged; Discover never waits on one. The database only, never the network.

        With ``stale`` (Discover's own request), bands out of date are answered with the ones last
        told while they are told again in the background: telling them all takes seconds on a NAS
        (4.5 s on rime, 13 s beside a catalogue read, 2026-12-15), and a sync, a scan or a write
        into the library changes what they read. Only the first, with none told yet, waits. Each
        card's request is read fresh every time, so a request's progress shows at once. What the owner
        chose (adult games, stamps, the systems followed) shows at once too: a game just hidden is never told."""
        day, context, told_mark = self._bands_marks(now)
        told = getattr(self, "_bands_told", None)
        if told is None or (told[0] != told_mark and (not stale or told[0][0][3:7] != told_mark[0][3:7])):
            out = self._tell_bands(day, context, told_mark)
        else:
            out = told[1]
            if told[0] != told_mark:
                self._tell_bands_soon(day, context, told_mark)
        self._read_cartridges_soon()
        return {"bands": self._band_requests(out)}

    def _bands_marks(self, now: float | None = None) -> tuple:
        """(day, context, told_mark): the day whose bands to tell, what each band is told with, and
        what telling them read, for knowing when the told ones are out of date."""
        day = history.today_window(now)[0]
        # The subjects are drawn once a day, and again when what they read changes (a sync, a scan, a
        # rerank).
        context = {"canon": {"missing": (self.MISSING_FROM, *self._missing_where())}}  # what counts as missing follows the settings
        mark = (day.isoformat(), tuple(bands.BANDS), repr(context),
                adult.mode(self.store), adult.mark(self.store), tuple(follow.picked(self.store)),
                getattr(self, "_stamped", 0), tuple(  # bands(): [3:7]
            tuple((self.store.one(sql) or {}).values()) for sql in (
                "SELECT COUNT(*) AS n, MAX(fetched_at) AS at FROM items",
                "SELECT COUNT(*) AS n, MAX(matched_at) AS at FROM matches",
                "SELECT COUNT(*) AS n, MAX(added_at) AS at FROM games WHERE hidden = 0",
                "SELECT COUNT(*) AS n, SUM(rank) AS at FROM ranks",
                "SELECT COUNT(*) AS n, TOTAL(CAST(substr(qid, 2) AS INTEGER)) AS at FROM ranks WHERE stamp = 'infamous'",  # Famous flops
                "SELECT COUNT(*) AS n FROM not_interested",
                "SELECT COUNT(*) AS n FROM catalog",
                "SELECT MAX(linked_at) AS at FROM dump_state",  # which games a dump backs
                "SELECT COUNT(*) AS n FROM cartridge",
                "SELECT MAX(id) AS n FROM known_names",  # their chips, for Inside the cartridge with no library
                "SELECT COUNT(*) AS n FROM article_tags",
                "SELECT COUNT(*) AS n, MAX(fetched_at) AS at FROM studios")))
        # The cards too are kept, while the subjects and the last few minutes hold (a picture
        # fetched meanwhile shows on the next): some two hundred cards cost seconds.
        return day, context, (mark, int(time.time() // BANDS_CARDS_FOR))

    def _tell_bands(self, day, context: dict, told_mark: tuple) -> list[dict]:
        """Draw the bands' subjects (when what they read changed) and make their cards, one telling
        at a time; kept as ``_bands_told``. A telling that finds the bands already told for this
        mark (another request's, just done) uses those."""
        with self._bands_lock:
            told = getattr(self, "_bands_told", None)
            if told and told[0] == told_mark:
                return told[1]
            mark = told_mark[0]
            cached = getattr(self, "_bands_cache", None)
            if not cached or cached[0] != mark:
                drawn = {}
                for bid, choose in bands.BANDS.items():
                    try:
                        drawn[bid] = choose(self.store, day, **context.get(bid, {}))
                    except Exception as e:  # one band's trouble must not take Discover's others with it
                        self.store.log("history", f"The {bid} band could not be drawn: {type(e).__name__}: {e}")
                cached = self._bands_cache = (mark, drawn)
            out = []
            for bid, items in cached[1].items():
                try:
                    carded = [{**it, "games": self._band_cards(it["games"])} for it in items]
                except Exception as e:
                    self.store.log("history", f"The {bid} band could not be drawn: {type(e).__name__}: {e}")
                    continue
                if carded:
                    out.append({"id": bid, "items": carded})
            self._bands_told = (told_mark, out)
            return out

    def _tell_bands_soon(self, day, context: dict, told_mark: tuple) -> None:
        """Tell the bands again in the background, unless a telling is under way."""
        if self._bands_lock.locked():
            return

        def tell():
            try:
                self._tell_bands(day, context, told_mark)
            except Exception as e:  # the next request asks again
                self.store.log("history", f"The story bands could not be told: {type(e).__name__}: {e}")
        self._bands_thread = threading.Thread(target=tell, daemon=True, name="bands")
        self._bands_thread.start()

    def _band_requests(self, told: list[dict]) -> list[dict]:
        """The told bands with each want card's request as it is now (copies: the told ones are
        kept for the next request)."""
        out = [{**b, "items": [{**it, "games": [dict(g) for g in it["games"]]} for it in b["items"]]}
               for b in told]
        wants = [g for b in out for it in b["items"] for g in it["games"] if "request" in g]
        self._add_request_state(wants)
        self._add_frames(wants)
        return out

    def _band_cards(self, pairs: list) -> list[dict]:
        """Cards for (system, qid) pairs, in order: your copy on that system (a library card, with
        ``qid``), else the catalogue's game there (a want card, with its request), else a bare
        ``{qid, name, year}`` for a game no catalogue of yours lists."""
        pairs = [tuple(p) for p in pairs]
        yours: dict[tuple, str] = {}  # (system, qid) -> your copy there, the first by name
        listed: dict[tuple, dict] = {}  # and the catalogue's game there
        qids = list(dict.fromkeys(q for s, q in pairs if s and q))
        for i in range(0, len(qids), 400):
            part = qids[i:i + 400]
            marks = ",".join("?" * len(part))
            for r in self.store.all("SELECT g.key, g.system, m.qid FROM matches m JOIN games g ON g.key = m.key "
                                    f"WHERE g.hidden = 0 AND m.qid IN ({marks}) ORDER BY g.sort_name, g.key", part):
                yours.setdefault((r["system"], r["qid"]), r["key"])
            for r in self.store.all(f"SELECT * FROM catalog WHERE qid IN ({marks})", part):
                listed[(r["system"], r["qid"])] = r
        mine = [p for p in dict.fromkeys(pairs) if p in yours]
        rows = {r["key"]: r for r in self._rows([yours[p] for p in mine])}
        mine = [p for p in mine if yours[p] in rows]
        cards = {p: {**c, "qid": p[1]} for p, c in zip(mine, self._cards([rows[yours[p]] for p in mine]))}
        want = [p for p in dict.fromkeys(pairs) if p not in cards and p in listed]
        cards.update(zip(want, self._want_cards([{**listed[p], "systems": [p[0]]} for p in want])))
        out: list[dict] = []
        for system, qid in pairs:
            if (system, qid) in cards:
                out.append(dict(cards[(system, qid)]))  # a card each: the same game may be told of twice
                continue
            label = (self.store.one("SELECT label FROM items WHERE qid = ?", (qid,))
                     or self.store.one("SELECT label FROM labels WHERE qid = ?", (qid,)) or {}).get("label")
            out.append({"qid": qid, "name": label or qid, "year": None, "bare": True,
                        "adult": adult.is_adult_item(self.store, system, qid)})
        return out

    # -- hidden gems (gems.py) -----------------------------------------------------------------

    def gems(self) -> dict:
        """Discover's Hidden gems: up to gems.DRAW ready gems, drawn a system first, each with its
        pictures, two lines of story and why it counts. Reads the database and the picture folders
        only, never the network. The first one counts as shown, which may queue one more warm-up."""
        ready = gems.ready(self.store, self.config.data)
        drawn = gems.draw(ready)
        out = [self._gem_card(r) for r in drawn]
        if drawn:
            gems.shown(self.store, drawn[0]["title"])
            drawn[0]["shown"] = time.time()  # the same row as in `ready`, which the warm-up counts from
        self._warm_gems_soon(ready)
        return {"gems": out}

    def gem_seen(self, title: str) -> dict:
        """"Another" showed this gem: it no longer counts as one kept ready ahead."""
        gems.shown(self.store, str(title or "")[:300])
        self._warm_gems_soon()
        return {"ok": True}

    def _gem_card(self, r: dict) -> dict:
        """A ready gem as the band shows it: the URLs of its pictures (your copy's own, else those
        fetched as its item page fetches them), its story and why it counts."""
        a, pics, key = r["article"], r["pictures"], r["key"]
        why = gems.why(self.store, r, a)
        q = urllib.parse.quote
        item = f"system={q(r['system'])}&qid={q(r['qid'])}"
        cover = shot = ""
        shots: list[str] = []  # every screen, gameplay first, for the wide band's wall
        if key:  # your copy's pictures, the scraper's or those art.py fetched for it, as its page shows them
            g = self.store.one("SELECT cover, screenshots FROM games WHERE key=?", (key,)) or {}
            fetched = any(str(p).startswith("own-") for p in pics.values())
            tag = _art(g.get("cover"), g.get("screenshots"), *art.files(self.store, key),
                       era=self._era if fetched else 0)
            mine = f"/media?key={q(key, safe='')}&v={tag}&i="
            which = {"library": "cover", "own-box": "box"}.get(pics["cover"])
            cover = mine + which if which else ""
            which = {"library": "0", "own-snap": "snap", "own-title": "title"}.get(pics["shot"])
            shot = mine + which if which else ""
            if pics["shot"] == "disc":  # Picture Disc's takes, gameplay first
                shots = [mine + i for i in frames.shots(frames.of_game(self.store, self.config.data / "frames", key))]
                shot = shots[0] if shots else ""
            if pics["shot"] == "library":
                have = [str(i) for i, rel in enumerate(json.loads(g.get("screenshots") or "[]")) if rel]
                shots = [mine + i for i in have[1:] + have[:1]]  # the first is usually the title screen
        if pics["cover"] == "box":
            cover = f"/media/box?{item}&v={self._box_tag(r['box'])}"
        if pics["shot"] in art.ITEM_KINDS:
            tag = _art(*art.files(self.store, art.item_key(r["system"], r["qid"])), era=self._era)
            shot = f"/media/item?{item}&i={pics['shot']}&v={tag}"
        if pics["shot"] == "item-disc":  # Picture Disc's takes for a game you don't have, gameplay first
            found = frames.of_item(self.store, self.config.data / "frames", r["system"], r["qid"])
            shots = [f"/media/item?{item}&i={i}&v={i[3:]}" for i in frames.shots(found)]  # a take never changes
            shot = shots[0] if shots else ""
        if not shots and shot:  # fetched screens: the snap, then the title screen, those on disk
            own = (pics["shot"] or "").startswith("own-")
            have = self._fetched_kinds(key if own else art.item_key(r["system"], r["qid"]))
            base = shot.rsplit("&i=", 1)[0] + "&i=" if own else shot.split("&i=")[0] + "&i="
            tail = "" if own else shot[shot.index("&v="):]
            shots = [base + k + tail for k in ("snap", "title") if k in have] or [shot]
        name = r["label"]
        wide, _ = self._wide(self.store.one("SELECT * FROM items WHERE qid=?", (r["qid"],)),
                             r["system"], r["qid"], name, a["lead"])
        return {"qid": r["qid"], "system": r["system"], "system_name": systems.display(r["system"]),
                "short": systems.short(r["system"]), "name": name, "year": r["year"], "key": key,
                "cover": cover, "shot": shot, "shots": shots, **wide,
                "lead": gems.story(a["lead"], why), "why": why,
                "wiki": a["title"], "wiki_url": wikipedia.revision_url(a["title"], a["revid"]),
                "title": r["title"],  # the gem's own key, which "Another" marks shown
                "adult": adult.is_adult_game(self.store, key) if key
                else adult.is_adult_item(self.store, r["system"], r["qid"])}

    def _fetched_kinds(self, key: str) -> set[str]:
        """The kinds of fetched picture on disk for an art key."""
        return {r["kind"] for r in self.store.all("SELECT kind, file FROM art WHERE key=? AND file IS NOT NULL", (key,))
                if (self.config.data / "art" / r["file"]).is_file()}

    def warm_gems(self):
        """The hidden gems' background work (gems.py): the monthly search when it is due, then a few
        gems warmed ahead. One job in its own lane, so it neither waits behind a long history sync nor
        holds one up; Wikimedia's gate paces the two as one stream."""
        def work(job):
            client = self.client()
            job.pause = client.gate.pause
            report: dict = {}
            with wclient.stop_on(job.stop):
                try:
                    try:
                        report["found"] = gems.refresh(self.store, client)
                    except (wclient.Unavailable, wclient.Stopped):
                        raise
                    except Exception as e:  # last month's set stays; the warm-up still runs on it
                        self.store.log("history", f"The search for hidden gems failed: {e}")
                    report.update(gems.warm(self.store, client, self._gem_pictures, self.config.data,
                                            stop=job.stop, progress=lambda m: setattr(job, "progress", m)))
                except (wclient.Unavailable, wclient.Stopped, boxart.NotNow) as e:
                    report["stopped"] = str(e) or type(e).__name__  # the next round goes on from here
                except boxart.Unwritable as e:
                    self._cannot_save(e)
                    report["stopped"] = "cannot save"
            return report
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("gems", "gems", "Finding hidden gems", work)

    def _warm_gems_soon(self, ready: list[dict] | None = None) -> None:
        """Start ``warm_gems`` when it has something to do and background reading may run: setup
        done, a contact, the history sync switched on, nothing stopped for now."""
        if not welcome.done(self.store) or not self.store.setting("auto_history", True) \
                or not self.contact() or self.paused or self.jobs.going("gems") or self._forgetting():
            return
        try:
            if gems.due(self.store, self.config.data, ready):
                self.warm_gems()
        except Paused:
            pass  # stopped just now: the schedule looks again once they resume

    def _gem_pictures(self, system: str, qid: str, key: str | None = None, pace: float = art.PACE) -> None:
        """A gem's cover and one screen, fetched ahead: the cover, then a snap, or the title screen when
        libretro has no snap. A game you have gets them as the library's pictures (art.get, so
        ``picture_kinds`` holds), one you don't through ``art.item_fetches``, as its item page and the
        games on this day do. Each picture waits its turn like the background fill's (`pace`, art.PACE
        unless the spotlight's warm-up has setup waiting on it, and art.FLOOR between one picture's
        requests). GitHub's pause and a data folder that won't take a picture stop the round."""
        data = self.config.data
        game = self.store.one("""SELECT g.key, g.system, g.path, g.cover, g.screenshots, m.qid FROM games g
                                 LEFT JOIN matches m ON m.key = g.key WHERE g.key=?""", (key,)) if key else None
        if game:
            calls = {k: functools.partial(art.get, self.store, data / "art", game, k, self.boxart_bytes,
                                          self.github, pace, art.FLOOR) for k in art.KINDS}
        else:
            calls = dict(art.item_fetches(self.store, data / "art", data / "boxart", system, qid,
                                          self.boxart_bytes, self.github, pace, art.FLOOR))

        def one(kind: str) -> bool:
            if kind not in calls:
                return False  # here already, or nothing to ask for
            try:
                return bool(calls[kind]()[0])
            except (boxart.NotNow, boxart.Unwritable):
                raise
            except Exception as e:
                if not boxart.transient(e):
                    self.store.log("pictures", f"Could not fetch a picture for {qid} "
                                   f"({systems.display(system)}): {e}")
                return False
        try:
            one("box")
            if not one("snap"):
                one("title")
        finally:
            self._disk_changed()

    # -- notifications --------------------------------------------------------------------------

    def notify(self, message: str) -> None:
        url = self.store.setting("discord")
        if not url:
            return
        body = json.dumps({"content": message[:1900], "username": "Liner Notes",
                           "allowed_mentions": {"parse": []}}).encode()
        req = urllib.request.Request(url, data=body, headers={
            "Content-Type": "application/json", "User-Agent": "LinerNotes"})
        try:
            urllib.request.urlopen(req, timeout=10).close()
        except OSError as e:
            self.store.log("discord", f"Discord post failed: {e}")

    # -- IGDB and writing into the library --------------------------------------------------

    def igdb_keys(self) -> tuple[str, str]:
        """The IGDB client id and secret: the server's (LINER_NOTES_IGDB_ID and _SECRET), else the ones
        saved from the page."""
        if self.config.igdb_id and self.config.igdb_secret:
            return self.config.igdb_id, self.config.igdb_secret
        kept = self.store.setting("igdb")
        if isinstance(kept, dict):
            return str(kept.get("id") or ""), str(kept.get("secret") or "")
        return "", ""

    def igdb_client(self) -> igdb.Client | None:
        """A client for IGDB, or None when there are no keys or Twitch turned these down."""
        cid, secret = self.igdb_keys()
        if not (cid and secret) or self.store.setting("igdb_refused") == cid:
            return None
        return igdb.Client(self.store, cid, secret, post=self.igdb_post)

    def igdb_hint(self, games: list[str]) -> dict:
        """For the "No known dump" group, on an install with IGDB set up: the name IGDB lists each of
        these games (``system:qid``) by on its system, for those it lists (igdb_hint.py). Shown as a
        hint while reviewing, never stored."""
        client = self.igdb_client()
        if client is None:
            return {"on": False, "known": {}}
        return {"on": True, "known": igdb_hint.known(self.store, client, self.config.data, games)}

    def igdb_info(self) -> dict:
        """For the page: whether IGDB is set up, by whom, and whether Twitch refused the keys. Never the
        secret, and only the start of the client id."""
        cid, secret = self.igdb_keys()
        return {"on": bool(cid and secret), "from_server": bool(self.config.igdb_id and self.config.igdb_secret),
                "client_id": f"{cid[:4]}…" if cid else "",
                "refused": bool(cid) and self.store.setting("igdb_refused") == cid,
                "matched": self.store.one("SELECT COUNT(*) AS n FROM igdb WHERE game IS NOT NULL")["n"]}

    def set_igdb(self, cid: str, secret: str) -> None:
        """Save IGDB keys from the page, once Twitch has said they work; both empty forgets them."""
        cid, secret = cid.strip(), secret.strip()
        if self.config.igdb_id and self.config.igdb_secret:
            raise ValueError("The server sets the IGDB keys (LINER_NOTES_IGDB_ID and LINER_NOTES_IGDB_SECRET).")
        if not cid and not secret:
            self.store.set_setting("igdb", None)
            self.store.set_setting("igdb_token", None)
            return
        if not cid or not secret:
            raise ValueError("Give both the client id and the client secret.")
        if len(cid) > 100 or len(secret) > 100 or not (cid + secret).isascii():
            raise ValueError("That doesn't look like a Twitch client id and secret.")
        try:
            igdb.Client(self.store, cid, secret, post=self.igdb_post).token(fresh=True)
        except igdb.Refused:
            raise ValueError("Twitch did not accept that client id and secret. Copy both again from "
                             "dev.twitch.tv/console.") from None
        except Exception as e:
            if not igdb.transient(e):
                raise
            raise ValueError(f"Twitch could not be reached to check the keys ({e}). Try again in a moment.") from None
        self.store.set_setting("igdb", {"id": cid, "secret": secret})
        self.store.set_setting("igdb_refused", None)
        self.store.log("pictures", "IGDB is set up: games without pictures get its box art and screenshots.")
        if welcome.done(self.store) and gamelists.on(self.store) and self.writable_libraries():
            try:
                self.write_library()
            except Paused:
                self._held.add("write")

    def _igdb_refused(self, e: Exception) -> None:
        cid, _secret = self.igdb_keys()
        self.store.set_setting("igdb_refused", cid)
        self.store.log("pictures", f"{e} IGDB is not asked again until the keys change (Settings).")

    def _write_soon(self) -> None:
        """Have the schedule's next look (within a minute) write into the library."""
        if getattr(self, "_last", None) is not None:
            self._last["write"] = 0.0

    def writable_libraries(self) -> dict[str, Path]:
        return {l.name: l.path for l in self.config.libraries if gamelists.writable(l.path)}

    def write_library(self):
        """Pictures and history into the library's gamelists (gamelists.py), for games with a gap that
        something new can fill: their IGDB match first, when IGDB is set up, then system by system,
        CHUNK games a write, each system read again after."""
        def work(job):
            progress = lambda m: setattr(job, "progress", m)  # noqa: E731
            roots = self.writable_libraries()
            report = {"games": 0, "written": 0, "pictures": 0, "matched": 0, "stopped": "", "error": ""}
            client = self.igdb_client()
            igdb.forget_old_names(self.store)
            gamelists.adopt(self.store)
            gamelists.find_old_credits(self.store)
            shots = self.config.data / "frames"
            with_frames = gamelists.frames_on(self.store)
            games = gamelists.todo(self.store, client is not None, set(roots), shots, with_frames)
            if client is not None:
                redo = igdb.stale_matches(self.store, set(roots))
                want = gamelists.to_match(self.store, games, redo)
                try:
                    if self.store.setting("igdb_fields") != igdb.FIELDS:
                        progress("Reading the IGDB games matched so far again")
                        igdb.refresh(self.store, client, job.stop)
                        dropped = gamelists.drop_rough_days(self.store, roots)
                        if dropped:
                            self.store.log("library", f"Took {dropped} release dates out of the library that IGDB "
                                                      "knows only to the month or year")
                        self.store.set_setting("igdb_fields", igdb.FIELDS)
                    if want:
                        # What a match made again leaves no trace of: credits that were word for word its.
                        gamelists.note_old_igdb(self.store, redo)
                        found = igdb.match(self.store, client, self.config.data, want, job.stop, progress)
                        report["matched"] = found["wikidata"] + found["name"]
                except igdb.Stopped:
                    report["stopped"] = "stopped"
                    return report
                except igdb.Refused as e:
                    self._igdb_refused(e)
                    client = None
                except Exception as e:
                    if not igdb.transient(e):
                        raise
                    report.update(stopped="IGDB unreachable", error=str(e))
                    client = None  # what can be written without it is; IGDB's part comes next time
                finally:
                    library.borrow_years(self.store)  # IGDB's years for the games with no date of their own
                    adult.rebuild(self.store, self.config.data / "frames")
                if want:
                    games = gamelists.todo(self.store, client is not None, set(roots), shots, with_frames)
            report["games"] = len(games)
            pictures = gamelists.Pictures(self.igdb_get, stop=job.stop) if client is not None else None
            groups: dict[tuple[str, str], list[dict]] = {}
            for g in games:
                groups.setdefault((g["library"], g["folder"]), []).append(g)
            for (lib, folder), group in sorted(groups.items()):
                sdir = roots[lib] / folder
                touched = 0
                for i in range(0, len(group), gamelists.CHUNK):
                    if job.stop.is_set():
                        report["stopped"] = "stopped"
                        break
                    progress(f"Writing into {folder}: {i} of {len(group)} games")
                    fills, done = [], []
                    try:
                        for g in group[i:i + gamelists.CHUNK]:
                            fills.append(gamelists.plan(self.store, g, sdir, self.config.data / "art", pictures,
                                                         shots))
                            done.append((g, fills[-1]))
                    except igdb.Stopped:
                        report["stopped"] = "stopped"
                    except Exception as e:
                        if igdb.transient(e):
                            report.update(stopped="IGDB unreachable", error=str(e))
                        elif isinstance(e, OSError):
                            report.update(stopped="cannot write", error=f"{sdir}: {e}")
                        else:
                            raise
                    try:
                        touched += gamelists.apply(sdir, fills)
                    except gamelists.Unreadable as e:
                        self.store.log("library", f"Left {e} alone: it isn't a gamelist Liner Notes can read.")
                        gamelists.discard(sdir, fills)
                        break
                    except OSError as e:
                        report.update(stopped="cannot write", error=f"{sdir}: {e}")
                        gamelists.discard(sdir, fills)
                    else:
                        gamelists.remember(self.store, done)
                    if report["stopped"]:
                        break
                if touched:
                    report["written"] += touched
                    library.save(self.store, lib, roots[lib], folders=[folder])
                    adult.rebuild(self.store, self.config.data / "frames")
                if report["stopped"]:
                    break
            report["pictures"] = pictures.fetched if pictures is not None else 0
            if report["written"] or report["stopped"]:
                self.store.log("library", f"Wrote pictures and history into the library for {report['written']} games"
                               + (f", {report['pictures']} pictures from IGDB" if report["pictures"] else "")
                               + (f", stopped ({report['stopped']}{': ' + report['error'] if report['error'] else ''})"
                                  if report["stopped"] else ""))
            return report
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("write", "write", "Writing pictures and history into the library", work)

    # -- schedule ---------------------------------------------------------------------------

    def start_schedule(self):
        threading.Thread(target=self._schedule, daemon=True, name="schedule").start()

    def _schedule(self):
        last_scan = 0.0
        last_retry = 0.0
        if not self.store.one("SELECT 1 AS x FROM games LIMIT 1"):
            self.scan_library()
            last_scan = time.time()
        self._last = {"scan": last_scan, "retry": last_retry,
                      # Pictures wait ten minutes after a start, so a restart doesn't mean a burst.
                      "art": time.time() - ART_EVERY + ART_FIRST,
                      "write": time.time() - WRITE_EVERY + WRITE_FIRST,
                      "day": ""}  # the games on this day are looked at on the first tick, then daily
        self.settle_shared()  # a new version may bring new lines of the shared list
        if self._refilled:
            self.rerank()  # corrections brought back from the mirror say what some games are
        self.rerank_if_stale()  # a new version may rank by new rules
        if welcome.done(self.store):  # Discover's first visit after a start finds its bands told
            try:
                self._tell_bands(*self._bands_marks())
            except Exception as e:
                self.store.log("schedule", f"The story bands could not be told: {type(e).__name__}: {e}")
        while not self._stop.wait(60):
            quiet = time.monotonic() - self.store.used > 30  # no page open and no job at work
            try:
                self._tick()
            except Exception as e:  # the schedule must outlive any one bad pass
                self.store.log("schedule", f"Scheduled work failed: {type(e).__name__}: {e}")
            self.plugins.tick()  # each plugin's own work, each in its own try
            if quiet:
                self.store.rest()

    def _tick(self) -> None:
        # Times live on self, so a pass that fails half way still counts.
        hours = int(self.store.setting("auto_library_hours", 6))
        now = time.time()
        back = self._last.get("tick", now) - now
        if back > 0:  # the clock was set back: what was an hour away still is
            self._last = {k: v - back if isinstance(v, float) else v for k, v in self._last.items()}
        self._last["tick"] = now
        # A new install reads nothing from the web on its own until its owner has finished the welcome.
        ready = welcome.done(self.store)
        shot = frozenset(frames.systems(self.config.data / "frames"))
        if ready and shot != self._last.get("frames"):  # new frames: hash the files of their systems once
            self._last["frames"] = shot
            if shot:
                self._read_cartridges_soon()
        if hours and now - self._last["scan"] > hours * 3600 and not self.jobs.busy("library"):
            self._last["scan"] = now
            self.scan_library()
            if ready and self.store.setting("auto_history", True) and self.contact() \
                    and not self.jobs.busy("wiki"):
                try:
                    self.sync_history()
                except wclient.ContactMissing:
                    pass
                except Paused:
                    self._restart("history")  # held: this sync comes when they resume
        if now - self._last.get("wanted", 0) > 60 and not self.jobs.busy("library"):
            self._last["wanted"] = now
            self.settle_wanted()
        day = wclient._day(now)  # the day the Wikimedia gate counts its ceiling by
        if ready and day != self._last.get("day", day):
            self._last["day"] = day
            self._new_day()
        # The games on this day asked for pictures, and no fill took them (one was just ending).
        if ready and self._today_due.is_set() and not self.paused and not self.jobs.busy("art") \
                and not self.github.closed(boxart.RAW_HOST):
            try:
                self.fill_pictures()
            except Paused:
                pass  # stopped just now: resume starts the fill
        if ready and now - self._last.get("art", now) > ART_EVERY and not self.paused \
                and not self.jobs.busy("art") \
                and not self.github.closed(boxart.RAW_HOST):
            self._last["art"] = now
            if self._today_wanted() or art.order(self.store):
                try:
                    self.fill_pictures()
                except Paused:
                    self._last["art"] = 0.0  # stopped just now: look again once they resume
        if ready and now - self._last.get("write", now) > WRITE_EVERY and not self.paused \
                and not self.jobs.busy("write") and not self.jobs.busy("library") \
                and gamelists.on(self.store) and self.writable_libraries():
            self._last["write"] = now
            try:
                self.write_library()
            except Paused:
                self._last["write"] = 0.0  # stopped just now: look again once they resume
        if ready and now - self._last.get("names", 0) > NAMES_EVERY and not self.paused \
                and not self.jobs.busy("names") and not self.jobs.busy("wiki") \
                and not self.github.closed(boxart.RAW_HOST):
            self._last["names"] = now
            if self._names_due():
                try:
                    self.gather_names()
                except Paused:
                    self._last["names"] = 0.0  # stopped just now: look again once they resume
        if ready and now - self._last.get("needs", 0) > NEEDS_EVERY and not self.paused \
                and not self.jobs.busy("needs"):
            self._last["needs"] = now
            if self._needs_due():
                try:
                    self.read_needs()
                except Paused:
                    self._last["needs"] = 0.0  # stopped just now: look again once they resume
        if ready and now - self._last.get("machines", 0) > MACHINES_EVERY:
            self._last["machines"] = now
            self._read_machines_soon()
            self._read_years_soon()
            self._read_engines_soon()
            self._read_studios_soon()
            self._index_techniques()
        if ready and now - self._last.get("gems", 0) > GEMS_EVERY:
            self._last["gems"] = now
            self._warm_gems_soon()
        if now - self._last["retry"] > 300:
            self._last["retry"] = now
            if self.store.one("SELECT 1 AS x FROM transfers WHERE state='waiting' LIMIT 1"):
                self.retry_waiting()

    def _new_day(self) -> None:
        """The first tick of a day: the games released today and the next two, read and pictured
        ahead of the rest. Only what is still missing; held like the rest while stopped."""
        with self._background:
            if self._paused:
                self._held.add("today")  # resume looks again: nothing, if it has all been read meanwhile
                return
        # Not held back by "also after each library read" (auto_history): that is about syncing after
        # scans, and Discover's spotlight needs the day's games, about 45 requests a day.
        if self.contact() and history.on_this_day_due(self.store):
            self._restart("today")  # the pictures first (they need no credits), then the reading
        else:
            self._today_pictures()

    def stop(self):
        self._stop.set()

    def close(self, timeout: float = 10) -> bool:
        """Stop and wait until no work of this service is still writing to its data folder: what a
        test calls before its temporary folder is removed."""
        self.stop()
        drained = self.jobs.drain(timeout)
        if not self.plugins.close(timeout):  # a plugin's own work, started by the page
            drained = False
        self.store.close()
        return drained


def _hashed_systems(data: Path | None = None, dats: Path | None = None) -> list[str]:
    """The systems whose library files are read in the background (read_cartridges): those with a
    header to read (cartridge.py), the cartridges whose verified dump lists are read (dumps.py), those
    Picture Disc's frames in `data` cover (frames.py), whose files are known by their sha1, and the
    computers the DAT folder or the pressing has TOSEC's lists for (tosec.py), which name their files
    by it."""
    shot = (frames.systems(data / "frames") if data else set()) | \
        tosec.systems(dats, data / pressing.TOSEC if data else None)
    return [s.id for s in systems.SYSTEMS if s.header or (s.dat and dumps.trusted(s.id)) or s.id in shot]


def _lowest_priority() -> None:
    """Run this thread at the lowest CPU priority, where the system allows it (Linux: per thread)."""
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
    except (AttributeError, OSError):
        pass


def _scope_id(scope: str, system: str | None = None) -> str:
    """A refresh's name in the setting "refreshed" and the jobs list: "all", "library", "system:nes"."""
    return f"system:{system}" if scope == "system" else scope


class _Either:
    """Set when any of its events is: a stop for a fill that also makes way for other work."""

    def __init__(self, *events: threading.Event):
        self.events = events

    def is_set(self) -> bool:
        return any(e.is_set() for e in self.events)


def read_key(qid: str) -> str:
    """The key a page-open read of a Wikidata item carries in the jobs list (and the page looks for)."""
    return f"qid:{qid}"


def _md(text: str) -> str:
    """Text safe to drop into a Discord message: no markdown, no links."""
    import re
    text = re.sub(r"([\\*_~`|>#\[\]()<:-])", r"\\\1", str(text))
    return text.replace("://", ":\u2060//")[:200]


def _art(*paths: str | None, era: int = 0) -> str:
    """A short tag for a game's art files. Image URLs carry it, so a browser that cached the old
    pictures asks for the new ones when a scraper changes them. `era` counts the times fetched
    pictures were forgotten, for games that may show one."""
    return format(zlib.crc32("\n".join([p or "" for p in paths] + ([f"era {era}"] if era else [])).encode()),
                  "08x")


def _pngs(folder: Path):
    """Every picture file under `folder` (none when it doesn't exist), with its size."""
    for root, _dirs, names in os.walk(folder):
        for name in names:
            if name.endswith(".png"):
                p = Path(root) / name
                try:
                    yield p, p.stat().st_size
                except OSError:
                    continue  # gone meanwhile


def _delete_pngs(folder: Path) -> tuple[int, int, int, str]:
    """Delete the pictures under `folder`: (how many, bytes, how many would not go, the first
    reason). Folders and other files stay: a picture being saved right now finishes, and .miss
    and .err notes keep what they remember. One picture that won't go doesn't stop the rest."""
    count = size = failed = 0
    why = ""
    for p, n in list(_pngs(folder)):
        try:
            p.unlink()
        except FileNotFoundError:
            continue
        except OSError as e:
            failed += 1
            why = why or f"{p.parent}: {e.strerror or e}"
            continue
        count += 1
        size += n
    return count, size, failed, why


def _count(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def _size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" or n >= 10 else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def _lead_text(html_text: str) -> str:
    """An article's lead as plain text: its paragraphs one after another, a space between them."""
    import re
    return re.sub(r"</(?:p|li|div|h\d)>|<br\s*/?>", " ", html_text or "")


def _lead_paragraphs(html_text: str, limit: int = SPOT_STORY) -> list[str]:
    """An article's lead as plain paragraphs, as many whole ones as fit in `limit` characters (the
    first always, cut at a sentence when it alone is longer)."""
    import html as _html
    import re
    out: list[str] = []
    used = 0
    for part in re.split(r"</p>|<br\s*/?>\s*<br\s*/?>", html_text or ""):
        text = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", "", part))).strip()
        if not text:
            continue
        if out and used + len(text) > limit:
            break
        if not out and len(text) > limit:
            text = text[:limit].rsplit(". ", 1)[0].rstrip(".") + "."
        out.append(text)
        used += len(text)
    return out


def _first_per_place(releases: list[dict], n: int = SPOT_PLACES) -> list[dict]:
    """The first release date in each place, earliest first, at most `n` dates: ``[{date, place}]``.
    Places that got it the same day share one line ("United States, North America"). Releases on
    the game's own system count when Wikidata names any, else all of them. A release that names
    no place counts as one place, "Released"."""
    mine = [r for r in releases if r["here"]] or releases
    seen: dict[str, str] = {}
    for r in sorted(mine, key=lambda r: r["date"]):
        for place in r["places"] or ["Released"]:
            seen.setdefault(place, r["date"])
    days: dict[str, list[str]] = {}
    for place, date in sorted(seen.items(), key=lambda x: x[1]):
        days.setdefault(date, []).append(place)
    return [{"date": d, "place": ", ".join(ps)} for d, ps in days.items()][:n]


def _blurb(lead: str | None, description: str | None) -> str:
    """A card's hover text: the article's first sentences, else the box's own words, cut short."""
    text = _first_sentences(lead or "", 2) or _first_sentences(description or "", 2)
    return text if len(text) <= 240 else text[:237].rsplit(" ", 1)[0] + "…"


def _first_sentences(html_text: str, n: int) -> str:
    import html as _html
    import re
    text = _html.unescape(re.sub(r"<[^>]+>", "", html_text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", text)
    return " ".join(parts[:n])[:420]
