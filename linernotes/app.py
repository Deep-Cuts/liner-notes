"""The service: what the web page asks for, and the work behind it."""

from __future__ import annotations

import calendar
import collections
import datetime as dt
import functools
import json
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

from . import (art, bands, boxart, cartridge, clones, corrections, dat, devices, downloads, dumps, follow, gamelists, gems, history, igdb, igdb_hint,
               engines, fits, library, machines, making, screens, sounds, techniques, match, names, needs, newitem, ranking, romsets, screen, spotlight, storage, studios, systems,
               welcome, years)
from .config import Config
from .jobs import Runner
from .store import Store
from .wiki import client as wclient
from .wiki import wikidata, wikipedia

# A request's states. Wanted: on the list, nothing fetched. Fetching: a release is on its way or
# being filed. A failed or stopped fetch goes back to wanted; done means it is in the library.
FETCHING = ("downloading", "importing", "choose")
OPEN_REQUEST = ("wanted", *FETCHING)

FACT_ORDER = list(wikidata.FACTS)
ART_EVERY = 3600  # how often the schedule looks for pictures to fill in the background
ART_FIRST = 600  # and how long after a start it first looks
EXAMPLE_CONTACT = "you@example.org"  # the contact screen's placeholder, in the User-Agent it shows
WRITE_EVERY = 600  # how often the schedule looks for pictures and history to write into the library
WRITE_FIRST = 300  # and how long after a start it first looks
PEOPLE = {"P170", "P287", "P57", "P162", "P943", "P86"}
COMPANIES = {"P178", "P123"}
# Computers whose games MyAbandonware lists (its platform menu, checked 2026-12-14): their pages
# link to its search.
MYABANDONWARE_SYSTEMS = {"dos", "amiga", "c64", "amstradcpc", "macintosh", "zxspectrum"}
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
CARTRIDGE_READING = 2  # raised when what is read of a file changes, to read the files it left out again
BANDS_CARDS_FOR = 300  # seconds the story bands' cards are kept while nothing they show changes  # regions in the wide spotlight's release dates
WARM_TRIES = 3  # games setup's warm-up reads, best known first, until one is ready for the spotlight
# The background work "Stop for now" holds, by lane: the history sync, the daily read of the games
# on this day, the spotlight's warm-up after setup, the picture fill, writing into the library and the
# hidden gems' search and warm-up. Reads a person waits on (NOW_LANE, pins, searches, pictures fetched
# on view) never stop.
BACKGROUND = {"wiki": ("history", "today", "spotlight"), "art": ("pictures",), "gems": ("gems",),
              "names": ("names",), "needs": ("needs",), "write": ("write",), "cartridges": ("cartridges",)}


class Paused(ValueError):
    """Background reading and pictures are stopped for now; nothing new starts until they resume."""

    def __init__(self):
        super().__init__("Background reading is stopped for now. Resume it under Settings first.")


class Service:
    def __init__(self, config: Config, store: Store | None = None, knulli=None,
                 prowlarr=None, sabnzbd=None):
        self.config = config
        self.store = store or Store(config.db)
        welcome.settle(self.store)  # before anything is read: an install in use never sees the welcome
        names.settle(self.store)  # names read by an older reading of their tags are read again
        self._refilled = self._settle_mirror()  # before the page can save one: a new database's corrections
        if int(self.store.setting("cartridge_reading", 1) or 1) < CARTRIDGE_READING:
            # Files too large to read whole were left unhashed: read_cartridges hashes them now.
            self.store.run("DELETE FROM cartridge WHERE crc32 IS NULL AND size IS NOT NULL")
            self.store.set_setting("cartridge_reading", CARTRIDGE_READING)
        self.jobs = Runner(self.store)
        self.keys = devices.Keys(config.data)
        self.knulli = knulli or devices.Knulli(self.keys)
        self.dats = dat.Index(config.dats) if config.dats else None
        self._client = None
        self._client_key = None
        # How box art reaches GitHub; tests swap these for fakes. Every request to GitHub, covers for
        # Discover and pictures for the library alike, takes a turn at one gate.
        self.boxart_fetch = boxart.fetch_json
        self.boxart_bytes = boxart.fetch_bytes
        self.names_fetch = names.fetch_bytes  # libretro-database's files, through the same gate
        self.clones_fetch = names.fetch_bytes  # Retool's clone lists, for set merges
        self.dumps_fetch = names.fetch_bytes  # No-Intro's and Redump's lists and their clone lists (dumps.py)
        self.shared_fetch = corrections.fetch_bytes  # the shared list of corrections on GitHub
        self.shared_dir = corrections.BUNDLED  # and the copy this version brings
        self.needs_fetch = None  # MAME's machine list, from GitHub (needs.py); tests swap in a fake
        self.manifests = storage.Manifests(self)  # what belongs on a card filled for each device
        self._fills: dict[str, dict] = {}  # a card being filled from a browser: what it was told to copy
        self.igdb_post = igdb.post  # IGDB's API and Twitch's tokens (igdb.py); tests swap in fakes
        self.igdb_get = igdb.get  # and IGDB's pictures
        self._owned_keys_cache: tuple = (None, set())
        self._owned_titles_cache: dict[str, tuple] = {}  # system -> (what it was worked out from, title ids)
        self.github = boxart.Gate(on_close=self._github_paused, on_trouble=self._github_trouble,
                                  on_change=lambda state: self.store.set_setting("github_gate", state))
        self.github.restore(self.store.setting("github_gate", {}))  # a 429's pause outlives a restart
        self._save_failing = False  # the data folder refused a picture; said once until one saves
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._cartridges = threading.BoundedSemaphore(2)  # each read can take 96 MB
        self.prowlarr = prowlarr
        self.sabnzbd = sabnzbd
        if config.requests:
            self.prowlarr = prowlarr or downloads.Prowlarr(config.prowlarr, config.prowlarr_key)
            self.sabnzbd = sabnzbd or downloads.Sabnzbd(config.sabnzbd, config.sabnzbd_key,
                                                        config.sab_category)
        self._found: dict[str, tuple[float, dict]] = {}  # search token -> (expires, result)
        self._opened: dict[str, float] = {}  # read_key(qid) -> when opening a page last asked Wikimedia
        self._poll_lock = threading.Lock()
        self._polled = 0.0
        self._poll_error = ("", 0.0)  # last SABnzbd error logged, and when
        self._rank_lock = threading.Lock()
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
            "write_library": gamelists.on(self.store),
            "writable": {l.name: gamelists.writable(l.path) for l in self.config.libraries},
            "igdb": self.igdb_info(),
            "setup_done": welcome.done(self.store),
            "not_interested": self.store.one("SELECT COUNT(*) AS n FROM not_interested")["n"],
            "corrections": self.store.one("SELECT COUNT(*) AS n FROM corrections WHERE source = 'yours'")["n"],
            "suggest_systems": self.suggest_systems(),
            "libraries": [{"name": l.name, "path": str(l.path)} for l in self.config.libraries],
            "dats": str(self.config.dats) if self.config.dats else "",
            "requests": self._requests_info(),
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
            self.store.set_setting("interval", max(wclient.MIN_INTERVAL_FLOOR, float(body["interval"])))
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
        if "write_library" in body:
            if not isinstance(body["write_library"], bool):
                raise ValueError("write_library takes true or false.")
            self.store.set_setting("write_library", body["write_library"])
        if "igdb_id" in body or "igdb_secret" in body:
            self.set_igdb(str(body.get("igdb_id") or ""), str(body.get("igdb_secret") or ""))
        if "setup_done" in body:
            was = welcome.done(self.store)
            self.store.set_setting("setup_done", body["setup_done"])
            if body["setup_done"] and not was:
                self._setup_finished()
        if body.get("clear_not_interested"):
            self.store.run("DELETE FROM not_interested")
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
        """Setup has just ended: Discover's spotlight is read now (``warm_spotlight``)."""
        try:
            self.warm_spotlight()
        except Exception as e:  # finishing setup must not fail on it
            self.store.log("history", f"Could not start reading for the spotlight: {type(e).__name__}: {e}")

    def touch(self) -> None:
        """Someone is using the page: the history sync slows down for a while."""
        client = self._client
        (client.gate if client is not None else wclient.GATE).touch()

    def welcome(self) -> dict:
        """What the first-run screens (#/welcome) show: the library, the choices so far, and how long
        the first reading will take at the configured pace (welcome.py)."""
        counts = self.store.one("SELECT COUNT(*) AS games, COUNT(DISTINCT system) AS systems "
                                "FROM games WHERE hidden = 0")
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
            "estimate": welcome.estimate(self.store, interval, self._ceiling()),
        }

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
            if self.contact():
                for sid in history.library_systems(self.store):
                    history.match_system(self.store, sid, only_new=True)
            self.rerank()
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
            self.rerank()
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
            since = (self._stamps().get(sid) or {}).get("began") or time.time()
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
        """Start the background job `name` ("history", "today", "spotlight", "pictures", "gems", "names", "needs",
        "write" or "cartridges")
        now, or hold it for resume while stopped; one step under the lock, so it is never lost between
        the two."""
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
                else:
                    self.fill_pictures()
            except wclient.ContactMissing:
                pass

    # -- queries ---------------------------------------------------------------------------

    # -- ranks and stamps (ranking.py) ---------------------------------------------------

    def rerank(self) -> dict:
        """Rank every game again from what is stored; quick (about a second for 30,000 games). The
        games with no date of their own take their year again first, as the matches now say."""
        with self._rank_lock:
            try:
                library.borrow_years(self.store)
                return ranking.rerank(self.store)
            except Exception as e:  # a bad rank must never stop a sync or a scan
                self.store.log("history", f"Ranking failed: {type(e).__name__}: {e}")
                return {}

    def rerank_if_stale(self) -> None:
        if self.store.setting("rank_version") != ranking.VERSION:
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
        stamp = (stamp or "").strip().lower()
        if stamp == "auto":
            self.store.run("DELETE FROM stamp_overrides WHERE system=? AND qid=?", (row["system"], row["qid"]))
        elif stamp in ("", "none") or stamp in ranking.STAMPS:
            self.store.run("INSERT OR REPLACE INTO stamp_overrides(system, qid, stamp, at) VALUES(?,?,?,?)",
                           (row["system"], row["qid"], "" if stamp == "none" else stamp, time.time()))
        else:
            raise ValueError("Not a stamp: " + stamp)
        self.rerank()
        return {"ok": True}

    def _cards(self, rows: list[dict]) -> list[dict]:
        out = []
        box_on = "box" in art.kinds_on(self.store)
        for r in rows:
            out.append({
                "key": r["key"], "name": r["name"], "system": r["system"],
                "system_name": systems.display(r["system"]), "year": r.get("year"),
                "cover": bool(r.get("cover")), "fill": art.card_box(r, box_on),
                "art": _art(r.get("cover"), *([r["art_file"]] if r.get("art_file") and not r.get("cover") else []),
                            era=0 if r.get("cover") else self._era),
                "notes": bool(r.get("article_title")),
                "words": r.get("words") or 0,
                "on": r.get("on_count") or 0,
                "on_names": r.get("on_names") or "",
                "short": systems.short(r["system"]),
                "developer": r.get("developer") or "",
                "blurb": _blurb(r.get("lead"), r.get("description")),
                **self._rank_fields(r),
            })
        return out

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
    # art_*: a fetched box for games the library has none for (art.card_box).
    CARD_SQL = """SELECT g.key, g.name, g.system, g.year, g.cover, g.developer, g.description,
                  a.title AS article_title, a.words, a.lead, m.qid AS rank_qid,
                  rk.rank, rk.score AS rank_score, rk.stamp, rk.rank_reason, rk.stamp_reason,
                  ab.file AS art_file, ab.retry_at AS art_retry, ab.error AS art_error, ab.via AS art_via,
                  bx.repo || '/' || bx.name AS art_now_via,
                  (SELECT COUNT(*) FROM devices d WHERE d.id IN
                     (SELECT f.device_id FROM device_files f WHERE f.game_key = g.key)) AS on_count,
                  (SELECT group_concat(d.name, ', ') FROM devices d WHERE d.id IN
                     (SELECT f.device_id FROM device_files f WHERE f.game_key = g.key)) AS on_names
                  FROM games g
                  LEFT JOIN matches m ON m.key = g.key
                  LEFT JOIN items i ON i.qid = m.qid
                  LEFT JOIN articles a ON a.title = i.enwiki
                  LEFT JOIN ranks rk ON rk.system = g.system AND rk.qid = m.qid
                  LEFT JOIN art ab ON ab.key = g.key AND ab.kind = 'box'
                  LEFT JOIN boxart bx ON bx.system = g.system AND bx.qid = m.qid
                  WHERE g.hidden = 0"""

    def home(self, now: float | None = None) -> dict:
        """Discover's shelves, in the order the page shows them, a tile per system, and the
        spotlight (``spotlight``), which leads the shelf of the games released on this day."""
        today = history.today_window(now)[0]
        pool = spotlight.day_games(self.store, today)  # read once, for the spotlight and its shelf
        spot = self.spotlight(now, pool)
        recent = self.store.all(self.CARD_SQL + " ORDER BY g.added_at DESC LIMIT 30")
        rich = self.store.all(self.CARD_SQL + " AND a.words > 1500 ORDER BY RANDOM() LIMIT 30")
        random_ = self.store.all(self.CARD_SQL + " AND g.cover != '' ORDER BY RANDOM() LIMIT 30")
        on_dev = self.store.all(self.CARD_SQL + " AND EXISTS (SELECT 1 FROM device_files f WHERE f.game_key = g.key)"
                                " ORDER BY g.sort_name LIMIT 30")
        counts = self.store.one(
            """SELECT COUNT(*) AS games, COUNT(DISTINCT g.system) AS systems,
                      SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS notes
               FROM games g LEFT JOIN matches m ON m.key=g.key LEFT JOIN items i ON i.qid=m.qid
               LEFT JOIN articles a ON a.title=i.enwiki WHERE g.hidden=0""")
        od = self.on_devices_summary()
        holders = [d for d in od["devices"] if d["games"]]
        shelves = [
            {"id": "recent", "title": "Recently added", "games": self._shelf_cards(recent),
             "link": "#/all?sort=added"},
            {"id": "devices", "title": f"On {holders[0]['name']}" if len(holders) == 1 else "On your devices",
             "games": self._shelf_cards(on_dev), "link": "#/on-devices"},
            self._day_shelf(today, pool, also=bool(spot and spot["kind"] == "today")),
            {"id": "rich", "title": "Long liner notes", "games": self._shelf_cards(rich),
             "link": "#/all?sort=notes"},
            {"id": "random", "title": "Pulled from the shelf", "games": self._shelf_cards(random_)},
        ]
        tiles = sorted(self.systems_list(), key=lambda t: -t["games"])
        want = self.missing(sort="mixed", limit=30, covers_only=True)
        return {"shelves": [s for s in shelves if s["games"]], "systems": tiles,
                "missing": {"games": want["games"], "total": self.missing(limit=1)["total"]} if want["catalog"] else None,
                "counts": counts, "needs_contact": not self.contact(), "on_devices": od,
                "setup_done": welcome.done(self.store), "spotlight": spot, "mode": self.mode()}

    # -- the spotlight (spotlight.py) ------------------------------------------------------

    def _day_shelf(self, day: dt.date, pool: list[dict], also: bool = False) -> dict:
        """The games first released on this day: every one of yours first, then up to DAY_SHELF of
        those you don't have, best known first. Yours are the catalogue's games of the day you have
        (`pool`, ``spotlight.day_games``), best known first, then those only the library's own
        dates put on it (a gamelist's 1999-12-12 where Wikidata knows just 1999), oldest first:
        your cards, each with ``qid``, one per item and per game. The rest are want cards."""
        title = f"{'Also released' if also else 'Released'} on {day.strftime('%B')} {day.day}"
        theirs = [g for g in pool if not g["owned"]][:DAY_SHELF]
        order = {g["qid"]: n for n, g in enumerate(g for g in pool if g["owned"])}
        first: dict[str, dict] = {}
        if order:
            q = ",".join("?" * len(order))
            for r in self.store.all(self.CARD_SQL + f" AND m.qid IN ({q}) ORDER BY g.sort_name, g.key", list(order)):
                first.setdefault(r["rank_qid"], r)
        rows = sorted(first.values(), key=lambda r: order[r["rank_qid"]])
        days = [f"%-{day.month:02d}-{day.day:02d}"]
        if (day.month, day.day) == (2, 28) and not calendar.isleap(day.year):
            days.append("%-02-29")  # as the catalogue's: 29 February's games have a day every year
        seen = {r["key"] for r in rows}
        for r in self.store.all(self.CARD_SQL + " AND (" + " OR ".join("g.released LIKE ?" for _ in days) + ")"
                                " ORDER BY g.year, g.sort_name, g.key", days):
            if r["key"] in seen or (r["rank_qid"] and r["rank_qid"] in first):
                continue
            seen.add(r["key"])
            if r["rank_qid"]:
                first[r["rank_qid"]] = r
            rows.append(r)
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
                           "revision_url": wikipedia.revision_url(g["article"]["title"], g["article"]["revid"])}}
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
        open_ = self.store.one("SELECT COUNT(*) AS n FROM requests WHERE state IN ('downloading', 'importing', 'choose')")
        online = sum(1 for d in self.store.all("SELECT status FROM devices")
                     if (d["status"] or "").startswith("{") and json.loads(d["status"]).get("online"))
        return {"requests": open_["n"], "devices": online, "setup": not welcome.done(self.store),
                **self.mode()}

    def mode(self) -> dict:
        """How the page presents itself: ``library`` (the server has games of its own), ``send``
        (Send and Devices, which need games), ``request`` (Request and Requests: a library to file
        into or downloads set up), ``exploring`` (the setup's choice) and the systems you follow."""
        v = follow.view(self.store)
        return {**v, "send": v["library"], "request": v["library"] or self.downloads_on()}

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

    def systems_list(self) -> list[dict]:
        rows = self.store.all(
            """SELECT g.system, COUNT(*) AS games,
                      SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS notes,
                      MIN(CASE WHEN g.cover != '' THEN g.key END) AS sample
               FROM games g LEFT JOIN matches m ON m.key=g.key LEFT JOIN items i ON i.qid=m.qid
               LEFT JOIN articles a ON a.title=i.enwiki
               WHERE g.hidden=0 GROUP BY g.system""")
        # The systems you follow with no games here have a tile too: the catalogue's count.
        have = {r["system"] for r in rows}
        picked = follow.picked(self.store)
        rows += [{"system": sid, "games": 0, "notes": 0, "sample": None} for sid in picked if sid not in have]
        missing = self.missing_counts()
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
                        AND json_extract(v.value, '$.id') IN (SELECT qid FROM labels WHERE label LIKE ?)"""
    CREDIT_PROPS = sorted(PEOPLE | COMPANIES)
    HAS_CREDITS_SQL = "EXISTS (SELECT 1 FROM json_each(i.facts, '$.facts') p WHERE p.key IN ({props}))"

    def games(self, system: str = "", q: str = "", decade: int | None = None,
              notes: bool = False, sort: str = "", offset: int = 0, limit: int = 120,
              shots: bool = False, credits: bool = False, matched: bool = False,
              letter: str = "", letters: bool = False, device: str = "",
              stamp: str = "", tier: int = 0) -> dict:
        """One page of cards. Without a sort, text is ranked by relevance and the rest by name.

        q matches every word in the name, developer or publisher, or the whole text in the
        name of anyone Wikidata credits. letter (A-Z, or # for the rest) keeps names that
        start with it; letters=1 also lists the initials there are, ignoring letter.
        device ("all" or a device id) keeps games that are on a device.
        stamp keeps games with that stamp ("none" for unstamped); tier keeps rank tier or above.
        """
        sql = self.CARD_SQL
        args: list = []
        props = ",".join("?" * len(self.CREDIT_PROPS))
        if device == "all":
            sql += " AND EXISTS (SELECT 1 FROM device_files f WHERE f.game_key = g.key)"
        elif device.isdigit():
            sql += " AND EXISTS (SELECT 1 FROM device_files f WHERE f.game_key = g.key AND f.device_id = ?)"
            args.append(int(device))
        if system:
            sql += " AND g.system = ?"
            args.append(system)
        q = " ".join(q.split())
        if q:
            words = q.split()[:6]
            by_name = " AND ".join("(g.name LIKE ? OR g.developer LIKE ? OR g.publisher LIKE ?)"
                                   for _ in words)
            for word in words:
                args += [f"%{word}%"] * 3
            if len(q) >= 3:
                sql += f" AND (({by_name}) OR m.qid IN ({self.CREDITED_SQL.format(props=props)}))"
                args += self.CREDIT_PROPS + [f"%{q}%"]
            else:
                sql += f" AND {by_name}"
        if decade:
            sql += " AND g.year >= ? AND g.year < ?"
            args += [decade, decade + 10]
        if notes:
            sql += " AND a.title IS NOT NULL"
        if shots:
            sql += " AND g.screenshots NOT IN ('', '[]')"
        if matched:
            sql += " AND m.qid IS NOT NULL"
        if stamp in ranking.STAMPS:
            sql += " AND rk.stamp = ?"
            args.append(stamp)
        elif stamp == "none":
            sql += " AND rk.rank IS NOT NULL AND rk.stamp IS NULL"
        if 1 <= tier <= 5:
            sql += " AND rk.rank >= ?"
            args.append(tier)
        if credits:
            sql += " AND " + self.HAS_CREDITS_SQL.format(props=props)
            args += self.CREDIT_PROPS
        initial = "CASE WHEN substr(g.sort_name, 1, 1) BETWEEN 'a' AND 'z' " \
                  "THEN upper(substr(g.sort_name, 1, 1)) ELSE '#' END"
        index = None
        if letters:
            index = [r["l"] for r in self.store.all(
                f"SELECT DISTINCT {initial} AS l FROM ({sql.replace('SELECT g.key', 'SELECT g.sort_name, g.key', 1)}) g "
                "ORDER BY l = '#', l", args)]
        letter = (letter or "").strip().upper()[:1]
        if letter and (letter == "#" or "A" <= letter <= "Z"):
            sql += f" AND {initial} = ?"
            args.append(letter)
        total = self.store.one(f"SELECT COUNT(*) AS n FROM ({sql})", args)["n"]
        if not sort:
            sort = "relevance" if q else "name"
        order_args: list = []
        if sort == "relevance" and q:
            # The exact title, then titles that start with it, then games with a history.
            key = library.sort_key(q)
            order = ("CASE WHEN g.sort_name = ? OR lower(g.name) = lower(?) THEN 0 "
                     "WHEN g.sort_name LIKE ? THEN 1 ELSE 2 END, "
                     "a.title IS NULL, i.enwiki IS NULL, m.qid IS NULL, "
                     "g.screenshots IN ('', '[]'), g.cover = '', g.sort_name, g.system")
            order_args = [key, q, key + "%"]
        else:
            order = {"name": "g.sort_name", "year": "g.year IS NULL, g.year, g.sort_name",
                     "added": "g.added_at DESC",
                     "rank": "rk.score IS NULL, rk.score DESC, g.sort_name",
                     "notes": "a.words IS NULL, a.words DESC"}.get(sort, "g.sort_name")
        rows = self.store.all(sql + f" ORDER BY {order} LIMIT ? OFFSET ?",
                              args + order_args + [max(1, min(limit, 500)), max(0, offset)])
        out = {"total": total, "games": self._cards(rows)}
        if index is not None:
            out["letters"] = index
        return out

    def timeline(self) -> dict:
        rows = self.store.all(
            """SELECT g.year, COUNT(*) AS games,
                      SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS notes
               FROM games g LEFT JOIN matches m ON m.key=g.key LEFT JOIN items i ON i.qid=m.qid
               LEFT JOIN articles a ON a.title=i.enwiki
               WHERE g.hidden=0 AND g.year IS NOT NULL GROUP BY g.year ORDER BY g.year""")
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
            "SELECT COUNT(*) AS n, MAX(matched_at) AS at FROM matches", "SELECT COUNT(*) AS n, MAX(fetched_at) AS at FROM machines"))
        cached = getattr(self, "_stories_cache", None)
        if cached and (cached[0] == mark or time.time() - cached[2] < STORIES_EVERY):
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
            f["series"]["games"] = self._band_cards([tuple(p) for p in f["series"].pop("pairs")])
        return f

    def behind(self, key: str) -> dict:
        """How a game was made and how it sounds (making.py), its inspirations as cards. The
        database only."""
        b = making.behind(self.store, key)
        for w in (b.get("making") or {}).get("works", []):
            w["games"] = self._band_cards([tuple(p) for p in w.pop("pairs")])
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
            return {**t, "kind": kind, "games": [{**c, "year": y or c.get("year")}
                                                 for c, y in zip(self._band_cards(t["games"]), years)]}
        p = fits.person(self.store, (q or "")[:120])
        if not p:
            return {}
        if p["kind"] == "credit":
            cards = self._band_cards([tuple(x) for x in p["games"]])
            p["games"] = [{**c, "year": y or c.get("year")} for c, y in zip(cards, p.pop("years"))]  # the year it came out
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
                    AND c.dumped IS NOT 0 AND c.year IS NOT NULL) c WHERE c.one = 1""", ids)

    def _explored_years(self) -> list[dict]:
        """The Timeline's years with no library: the followed systems' games by year, those with an
        article read counted as with notes."""
        sql, args = self._explored()
        return self.store.all(f"""SELECT c.year, COUNT(*) AS games,
                                         SUM(CASE WHEN a.title IS NOT NULL THEN 1 ELSE 0 END) AS notes
                                  FROM ({sql}) c LEFT JOIN items i ON i.qid = c.qid
                                  LEFT JOIN articles a ON a.title = COALESCE(i.enwiki, c.enwiki)
                                  GROUP BY c.year ORDER BY c.year""", args)

    def year(self, year: int, to: int | None = None) -> dict:
        """The games first released in a year, or in year..to (both included) for a run of quiet years.
        With no library, the followed systems' games of those years, best known first, as want cards."""
        to = max(int(year), int(to)) if to else int(year)
        if not follow.has_library(self.store):
            sql, args = self._explored()
            rows = self.store.all(f"SELECT * FROM ({sql}) c WHERE c.year BETWEEN ? AND ? "
                                  "ORDER BY c.links DESC, c.label LIMIT 200", (*args, int(year), to))
            out = {"year": year, "games": self._want_cards([{**r, "systems": [r["system"]]} for r in rows])}
            if to != year:
                out["to"] = to
            return out
        rows = self.store.all(self.CARD_SQL + " AND g.year BETWEEN ? AND ? ORDER BY g.year, g.released, g.sort_name",
                              (int(year), to))
        out = {"year": year, "games": self._cards(rows)}
        if to != year:
            out["to"] = to
        return out

    # -- one game -----------------------------------------------------------------------------

    def game(self, key: str) -> dict | None:
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not g:
            return None
        # A game someone looks at has its article read early by the next sync.
        self.store.run("INSERT OR REPLACE INTO opened(key, at) VALUES(?,?)", (key, time.time()))
        m = self.store.one("SELECT * FROM matches WHERE key=?", (key,))
        item = article = None
        sysdef = systems.get(g["system"])
        if m and m["qid"]:
            item = self.store.one("SELECT * FROM items WHERE qid=?", (m["qid"],))
        facts, releases, links = self._credits(item, g["system"], key)
        if item and item["enwiki"]:
            article = self.store.one("SELECT * FROM articles WHERE title=?", (item["enwiki"],))
        self._further_reading(links, article, (item or {}).get("label") or g["name"], g["system"])
        cands = json.loads(m["candidates"]) if m and m["candidates"] else []
        on = self.store.all(
            """SELECT d.id, d.name, f.path FROM device_files f JOIN devices d ON d.id=f.device_id
               WHERE f.game_key=?""", (key,))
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
            "cover": bool(g["cover"]), "shots": len(json.loads(g["screenshots"] or "[]")),
            **self._pictures(g, m),
            "match": {"qid": m["qid"] if m else None, "method": m["method"] if m else None,
                      "score": m["score"] if m else None, "candidates": cands,
                      "label": item["label"] if item else None,
                      "description": item["description"] if item else None,
                      "enwiki": self._enwiki(g["system"], m, item, cands)},
            "history": self._history_state(m, item, article),
            "fetching": self._read_on_open(m, item, article, key),
            "also": self._also(g, m["qid"] if m else None),
            "facts": facts, "releases": releases, "article": art, "links": links,
            "local_links": self._local_links(art, key), "on_devices": on, "transfers": transfers,
            "devices": devices_, "has_header": bool(sysdef and sysdef.header),
            "needs": needs.shown(need), "needs_cleared": needs.cleared(self.store, key),
            "need_kinds": [{"id": n.id, "label": n.label, "group": n.group} for n in needs.NEEDS.values()],
            "contact": bool(self.contact()), **rank,
            "dumps": self._game_dumps(g, m["qid"] if m else None, (item or {}).get("label") or g["name"]),
            "corrected": corrections.of_game(self.store, g["system"], m["qid"] if m else None),
            "known_dump": self._known_dump(g),
        }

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
        ids = data.get("identifiers", {})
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
        for prop, (label, fmt) in wikidata.IDENTIFIERS.items():
            if prop in ids and not any(l["label"] == label for l in links):
                links.append({"label": label, "url": fmt.format(ids[prop])})
        return facts, releases, links

    @staticmethod
    def _further_reading(links: list[dict], article: dict | None, title: str, system: str) -> None:
        """Add Wikipedia (first), then searches on the sites that have no id in Wikidata."""
        if article:
            links.insert(0, {"label": "Wikipedia", "url": wikipedia.page_url(article["title"])})
        quoted = urllib.request.quote(title)
        if not any(l["label"] == "MobyGames" for l in links):
            links.append({"label": "MobyGames (search)", "url": "https://www.mobygames.com/search/?q=" + quoted})
        if system in MYABANDONWARE_SYSTEMS:  # a link only: Liner Notes never fetches the site
            links.append({"label": "MyAbandonware (search)",
                          "url": "https://www.myabandonware.com/search?q=" + quoted})
        if system == "zxspectrum":
            links.append({"label": "Spectrum Computing (search)",
                          "url": "https://spectrumcomputing.co.uk/list?title=" + quoted})
            links.append({"label": "ZXInfo (search)", "url": "https://zxinfo.dk/search/" + quoted})
        links.append({"label": "The Cutting Room Floor (search)",
                      "url": "https://tcrf.net/index.php?search=" + quoted})

    @staticmethod
    def _article_view(article: dict | None) -> dict | None:
        """A stored article as the page shows it, signed with its title and revision."""
        if not article:
            return None
        return {"title": article["title"], "revid": article["revid"],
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
                        WHERE i.enwiki IN ({qmarks}) GROUP BY i.enwiki""", list(titles)):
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
        self._further_reading(links, article, name, system)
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
            "elsewhere": self._elsewhere(qid),
            "facts": facts, "releases": releases, "article": notes, "links": links,
            "local_links": self._local_links(notes), "contact": bool(self.contact()),
            "not_interested": bool(self.store.one("SELECT 1 AS x FROM not_interested WHERE qid=?", (qid,))),
            "dumped": cat["dumped"], "dumps": dumps.facts(self.store, system, name, qid=qid), "corrected": fixed,
            **self._rank_fields({**(self.store.one("SELECT * FROM ranks WHERE system=? AND qid=?",
                                                  (system, qid)) or {}), "qid": qid}),
        }
        out["request"] = self._item_request(system, qid)
        return out

    def _item_request(self, system: str, qid: str) -> dict | None:
        """The last request for this game on this system that wasn't cancelled: its state, progress
        and what SABnzbd last said."""
        r = self.store.one("SELECT id, state, progress, detail FROM requests WHERE system=? AND qid=? "
                           "AND state != 'cancelled' ORDER BY id DESC LIMIT 1", (system, qid))
        return {"id": r["id"], "state": r["state"], "progress": r["progress"] or 0, "detail": r["detail"] or "",
                "fetchable": self._fetchable(system)} if r else None

    def item_request(self, system: str, qid: str, ref: str = "") -> dict:
        """How the request on an item page is going, for the page to watch while it downloads. Asks
        SABnzbd in the background, as the Requests page does. `ref` names a dump-only game's page."""
        if ref:
            t = dumps.resolve(self.store, system, ref)
            if not t:
                raise KeyError(ref)
            self._poll_soon()
            return {"request": self._dump_request(system, t)}
        if not re.fullmatch(r"Q\d+", qid or ""):
            raise KeyError(qid)
        self._poll_soon()
        return {"request": self._item_request(system, qid)}

    def _dump_request(self, system: str, t: dict) -> dict | None:
        """The last request for a dump-only game that wasn't cancelled: by any of its dumps' sha1, or
        one made by its name alone."""
        shas = dumps.sha1s(self.store, t["id"])
        r = self.store.one(
            f"""SELECT id, state, progress, detail FROM requests WHERE system = ? AND state != 'cancelled'
                AND (sha1 IN ({",".join("?" * len(shas))}) OR (qid IS NULL AND sha1 IS NULL AND lower(title) = lower(?)))
                ORDER BY id DESC LIMIT 1""", (system, *shas, names.display(t["name"])))
        return {"id": r["id"], "state": r["state"], "progress": r["progress"] or 0, "detail": r["detail"] or "",
                "fetchable": self._fetchable(system)} if r else None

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
        links: list[dict] = []
        self._further_reading(links, None, name, system)
        marks = ",".join("?" * len(shas))
        out = {"ref": dumps.ref(shas[0]), "sha1": shas[0], "system": system, "system_name": systems.display(system),
               "corrected": corrections.of_dump(self.store, system, t["id"]), "joined": t["qid"],
               "short": systems.short(system), "name": name, "year": t["year"], "month": t["month"],
               "developer": t["developer"] or "", "publisher": t["publisher"] or "", "genre": t["genre"] or "",
               "kind": t["kind"] or "", "kind_note": self.DUMP_KINDS.get(t["kind"] or "", ""),
               "langs": ",".join(langs), "dumps": said, "links": links, "contact": bool(self.contact()),
               "not_interested": bool(self.store.one(
                   f"SELECT 1 AS x FROM not_interested WHERE system = ? AND sha1 IN ({marks})", (system, *shas))),
               "request": self._dump_request(system, t)}
        self._add_languages([out])
        out["language_names"] = [names.LANGUAGE_NAMES.get(x, x) for x in langs]
        return out

    def _item_pictures(self, system: str, qid: str) -> dict:
        """An item page's art tag and the fetched pictures to ask /media/item for: a title screen and a
        snap, under the name boxart.py found for the item. The tag names the pictures here, so it
        changes when one arrives, and when pictures are forgotten."""
        ikey = art.item_key(system, qid)
        return {"art": _art(*art.files(self.store, ikey), era=self._era),
                **art.item_view(self.store, system, qid)}

    def _elsewhere(self, qid: str) -> list[dict]:
        """The same Wikidata item in the library on other systems."""
        rows = self.store.all(
            """SELECT g.key, g.name, g.system FROM matches m JOIN games g ON g.key = m.key
               WHERE m.qid = ? AND g.hidden = 0 ORDER BY g.sort_name, g.key""", (qid,))
        out, seen = [], set()
        for r in rows:
            if r["system"] not in seen:
                seen.add(r["system"])
                out.append({"key": r["key"], "name": r["name"], "system": r["system"],
                            "system_name": systems.display(r["system"])})
        return out

    def _pictures(self, g: dict, m: dict | None) -> dict:
        """The game page's art tag, and which fetched pictures to show where the library has none."""
        lacks = any(art.lacks(g, k) for k in art.KINDS)
        return {"art": _art(g["cover"], g["screenshots"], *art.files(self.store, g["key"]),
                            era=self._era if lacks else 0),
                **art.view(self.store, {**g, "qid": m["qid"] if m else None})}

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
        facts_due = not item or (item["fetched_at"] or 0) < now - history.FACTS_DAYS * history.DAY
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
                WHERE g.hidden=0 AND g.key != ? AND m.qid IN ({q})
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
        name = match.POSSESSIVE_RE.sub("", g["name"])
        want = match.key(name)
        words = sorted(match.tokens(name), key=len, reverse=True)
        if want and words and len(words[0]) >= 3:
            for r in self.store.all(
                    """SELECT g.key, g.name, g.system, g.year, g.cover, m.qid FROM games g
                       LEFT JOIN matches m ON m.key = g.key
                       WHERE g.hidden=0 AND g.key != ? AND g.name LIKE ?""", (g["key"], f"%{words[0]}%")):
                if match.key(match.POSSESSIVE_RE.sub("", r["name"])) != want:
                    continue
                if qid and r["qid"] and r["qid"] != qid:
                    continue
                if g.get("year") and r["year"] and abs(int(g["year"]) - int(r["year"])) > 3:
                    continue
                rows.append(r)
        out, seen = [], set()
        for r in sorted(rows, key=lambda r: (systems.display(r["system"]), r["key"])):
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
        return {**out, "evidence": corrections.evidence(out)}  # for Something wrong?'s How do you know?

    def _cartridge_facts(self, g: dict) -> dict | None:
        """A game's cartridge.describe, kept in the cartridge table while the file is unchanged; None
        for a game that is a folder of files (remembered as read, with no facts)."""
        lib = self.config.library(g["library"])
        sysdef = systems.get(g["system"])
        path = cartridge.file_for(lib.path, g["folder"], g["path"]) if lib else None
        if not path:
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

    def read_cartridges(self, limit: int = CARTRIDGE_ROUND):
        """Read the headers of the cartridges no one has opened yet, and hash them, `limit` at a time
        until none is left: for Inside the cartridge (bands.py), which reads only the cartridge table,
        and for knowing a cartridge by its verified dump (dumps.identify), which a round's systems are
        matched by again. One job in its own lane, at the lowest CPU priority and resting between
        files (CARTRIDGE_REST): the library's own use comes first. It only reads the library. A file
        that won't read is remembered as read, with no facts."""
        heads = _hashed_systems()

        def work(job):
            _lowest_priority()
            marks = ",".join("?" * len(heads))
            done = matched = 0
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
            if matched:
                self.rerank()
            return {"read": done, **({"by_dump": matched} if matched else {})}
        with self._background:
            if self._paused:
                raise Paused()
            return self.jobs.submit("cartridges", "cartridges", "Reading cartridge headers", work)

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
                or not self.contact() or self.paused or self.jobs.busy("engines"):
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
                or not self.contact() or self.paused or self.jobs.busy("studios"):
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
                or not self.contact() or self.paused or self.jobs.busy("years"):
            return
        if years.due(self.store):
            try:
                self.read_years()
            except Paused:
                pass

    def _read_machines_soon(self) -> None:
        """Start ``read_machines`` when a machine is due and background reading may run."""
        if not welcome.done(self.store) or not self.store.setting("auto_history", True) \
                or not self.contact() or self.paused or self.jobs.busy("machines"):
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
        if self.paused or self.jobs.busy("cartridges") or not welcome.done(self.store):
            return
        heads = _hashed_systems()
        marks = ",".join("?" * len(heads))
        if self.store.one(f"""SELECT 1 AS x FROM games g LEFT JOIN cartridge c ON c.key = g.key
                              WHERE g.hidden = 0 AND c.key IS NULL AND g.system IN ({marks}) LIMIT 1""", heads):
            try:
                self.read_cartridges()
            except Paused:
                pass

    def media(self, key: str, which: str) -> Path | None:
        """A library picture: "cover" or a screenshot's number. Where the library has no cover,
        "cover" is the fetched box; "box", "title" and "snap" are only ever fetched ones."""
        if which in art.KINDS:
            return self.picture(key, which)
        g = self.store.one("SELECT library, cover, screenshots FROM games WHERE key=?", (key,))
        if not g:
            return None
        lib = self.config.library(g["library"])
        if not lib:
            return None
        if which == "cover":
            rel = g["cover"]
            if not rel:
                return self.picture(key, "box")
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
        if qid == "auto":
            history.unpin(self.store, key)
            fixed = self._pin_dump(key, g["system"], old, None)
            history.match_system(self.store, g["system"])
        else:
            history.pin(self.store, key, qid or None)
            fixed = self._pin_dump(key, g["system"], old, qid or None)
        self.rerank()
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
                self.rerank()  # the article's length and lead move its rank and stamp
                return out
            self.jobs.submit(NOW_LANE, f"pin:{key}", "Reading the chosen article", read, key=key)
        return out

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
        many are left out because they won't work. Systems in `skip` are left out whole."""
        d = self._device(device_id)
        model = needs.profile(d["profile"])
        found = needs.Found(self.store)
        titles = needs.titles(self.store)
        per: dict[str, dict] = {}
        games_out = []
        for g in self.store.all("SELECT key, system, folder, path, size, name FROM games WHERE hidden=0 "
                                "ORDER BY system, sort_name"):
            s = per.setdefault(g["system"], {"id": g["system"], "name": systems.display(g["system"]),
                                             "folder": devices.folder_for(d, g["system"], g["folder"]),
                                             "games": 0, "bytes": 0, "awkward": 0, "left_out": 0,
                                             "skipped": g["system"] in skip, "why": collections.Counter()})
            f = needs.fit(needs.levels(found.for_game(g, titles.get(g["key"]))), g["system"], model)
            verdict = f["verdict"] if f else needs.FINE
            if verdict == needs.NO or s["skipped"]:
                s["left_out"] += 1
                for r in (f or {}).get("reasons", [])[:1]:
                    s["why"][r] += 1
                continue
            s["games"] += 1
            s["bytes"] += g["size"] or 0
            s["awkward"] += verdict == needs.AWKWARD
            games_out.append({"key": g["key"], "system": g["system"], "folder": s["folder"],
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
        d = storage.diff(m, files, read)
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
            self._fills[c["id"]] = {"device": c["device_id"], "copy": set(plan["_copy"])}
            out = self.card(c["id"])
            out["plan"] = plan
            out["copy"] = [[p, m.files[p].size] for p in plan.pop("_copy")]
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
        self._keep_files(c["id"], files)
        where = str(body.get("where") or "a browser").strip()[:40]
        self.store.run("UPDATE cards SET filled_at=?, filled_where=?, seen_at=?, seen_by='browser', seen_where=? "
                       "WHERE id=?", (time.time(), where, time.time(), where, c["id"]))
        self._compare(c, m, files, read=False)
        return self.card(c["id"])

    def delete_device(self, device_id: int) -> None:
        old = self.store.one("SELECT * FROM devices WHERE id=?", (device_id,))
        if old:
            self.knulli.disconnect(old)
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
            rows = []
            # The device's own ROM folder first: a game on both cards is removed from that one.
            for f in sorted(files, key=lambda f: f["root"] != ""):
                sid = systems.canonical(f["folder"])
                if sid:
                    rows.append((device_id, sid, f["path"], f["size"], f["folder"], f["root"]))
            with self.store._write_lock, self.store.connect() as db:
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
            self.store.run("UPDATE transfers SET state='sending', detail='', updated_at=? WHERE id=?",
                           (time.time(), tid))

            def progress(done, total):
                job.progress = f"{done * 100 // max(total, 1)}%"
                if done == total or done % (1 << 20) < 65536:
                    self.store.run("UPDATE transfers SET bytes=?, detail=?, updated_at=? WHERE id=?",
                                   (done, job.progress, time.time(), tid))
            try:
                sent = self.knulli.send(d, g, lib.path, progress=progress, stop=job.stop)
            except devices.Offline as e:
                self.store.run("UPDATE transfers SET state='waiting', detail=?, updated_at=? WHERE id=?",
                               (f"Waiting for {d['name']} to come online ({e})", time.time(), tid))
                return {"waiting": True}
            except devices.Cancelled:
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
            folder = devices.folder_for(d, g["system"], g["folder"])
            self.store.run("INSERT OR REPLACE INTO device_files(device_id, system, path, size, game_key, folder) "
                           "VALUES(?,?,?,?,?,?)", (d["id"], systems.canonical(folder) or g["system"],
                                                   devices.on_device(g), g["size"], g["key"], folder))
            self.store.run("UPDATE transfers SET state='done', bytes=?, detail='', updated_at=? WHERE id=?",
                           (sent, time.time(), tid))
            self.notify(f"**{_md(g['name'])}** ({systems.display(g['system'])}) is on **{_md(d['name'])}**.")
            return {"sent": sent}
        return self.jobs.submit("device", f"transfer:{tid}", f"Sending {g['name']} to {d['name']}", work,
                                key=g["key"])

    def retry_waiting(self):
        for t in self.store.all("SELECT id FROM transfers WHERE state IN ('waiting', 'queued')"):
            self._queue_transfer(t["id"])

    def remove_from_device(self, key: str, device_id: int) -> object:
        d = self._device(device_id)
        f = self.store.one("SELECT * FROM device_files WHERE device_id=? AND game_key=?",
                           (device_id, key))
        g = self.store.one("SELECT * FROM games WHERE key=?", (key,))
        if not f or not g:
            raise KeyError(key)

        def work(job):
            lib = self.config.library(g["library"])
            parts = library.referenced(lib.path / g["folder"], g["path"]) if lib else []
            self.knulli.remove(d, g["system"], g["folder"], f["path"], device_folder=f["folder"],
                               parts=parts, root=f["root"] or "")
            self.store.run("DELETE FROM device_files WHERE device_id=? AND game_key=?", (device_id, key))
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

    def downloads_on(self) -> bool:
        """Whether requests can be fetched: Prowlarr, SABnzbd and a downloads folder are set up.
        Requests themselves, a list of the games you want, need none of them."""
        return bool(self.prowlarr and self.sabnzbd and self.config.downloads)

    def _requests_info(self) -> dict:
        import urllib.parse as up
        c = self.config
        missing = [n for n, v in (("LINER_NOTES_PROWLARR", c.prowlarr),
                                  ("LINER_NOTES_PROWLARR_KEY", c.prowlarr_key),
                                  ("LINER_NOTES_SABNZBD", c.sabnzbd),
                                  ("LINER_NOTES_SABNZBD_KEY", c.sabnzbd_key),
                                  ("LINER_NOTES_DOWNLOADS", c.downloads)) if not v]
        def where(url: str) -> str:
            try:
                u = up.urlparse(url)
                return f"{u.hostname}{':' + str(u.port) if u.port else ''}" if u.hostname else ""
            except ValueError:
                return ""
        return {"fetch": self.downloads_on(), "missing": missing,
                "prowlarr": where(c.prowlarr), "sabnzbd": where(c.sabnzbd),
                "category": c.sab_category, "downloads": str(c.downloads or ""),
                "library": c.libraries[0].name if c.libraries else ""}

    def _need_downloads(self) -> None:
        if not self.downloads_on():
            raise ValueError("Fetching is off: set up Prowlarr and SABnzbd first (see the README).")

    def requestable_systems(self) -> list[dict]:
        """Every system can be asked for; `fetch` says whether a release can be fetched for it."""
        return [{"id": s.id, "name": s.name, "year": s.year, "fetch": _files_requests(s.id)}
                for s in sorted(systems.SYSTEMS, key=lambda s: (s.year, s.name))]

    def _fetchable(self, sid: str) -> bool:
        return self.downloads_on() and _files_requests(sid)

    def _request_system(self, sid: str) -> systems.System:
        sysdef = systems.get(sid)
        if not sysdef:
            raise ValueError("Pick a system.")
        if not _files_requests(sysdef.id):
            raise ValueError(f"{sysdef.name} games are folders of files; requests can't file one.")
        return sysdef

    def find_releases(self, sid: str, title: str) -> list[dict]:
        """Releases of a game for one system, read for people. Any system can be searched, to see
        what is out there; a fetch (request) takes only those whose games are single files."""
        self._need_downloads()
        sysdef = systems.get(sid)
        if not sysdef:
            raise ValueError("Pick a system.")
        fetchable = self._fetchable(sysdef.id)
        title = " ".join(str(title or "").split())[:120]
        if len(title) < 2:
            raise ValueError("Type the game's name.")
        results = downloads.rank(self.prowlarr.search(downloads.search_words(title)), title, sysdef.id)
        now = time.time()
        with self._lock:
            for k in [k for k, (exp, _r) in self._found.items() if exp < now]:
                del self._found[k]
            while len(self._found) > 2000:
                self._found.pop(next(iter(self._found)))
            out = []
            for r in results:
                token = secrets.token_urlsafe(12)
                self._found[token] = (now + 3600, {**r, "system": sysdef.id})
                out.append({k: v for k, v in r.items() if not k.startswith("_")}
                           | {"token": token, "system_name": sysdef.name, "fetchable": fetchable})
        return out

    def _open_request(self, sid: str, title: str, qid: str | None, states: tuple[str, ...]) -> dict | None:
        """The request for this game on this system in one of these states: the same Wikidata item,
        or for a game asked for by name alone, the same name."""
        marks = ",".join("?" * len(states))
        if qid:
            hit = self.store.one(f"SELECT * FROM requests WHERE system=? AND qid=? AND state IN ({marks}) "
                                 "ORDER BY id DESC LIMIT 1", (sid, qid, *states))
            if hit:
                return hit
        return self.store.one(f"SELECT * FROM requests WHERE system=? AND lower(title)=lower(?) "
                              f"AND (qid IS NULL OR ? IS NULL OR qid=?) AND state IN ({marks}) "
                              "ORDER BY id DESC LIMIT 1", (sid, title, qid, qid, *states))

    def want(self, body: dict) -> dict:
        """Put a game on the list of games you want. Needs no Prowlarr or SABnzbd: the request stays
        until the game turns up in the library (settle_wanted), a fetch files it, or you take it off."""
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
        have = self._in_library(sysdef.id, title, qid) or (dumped and dumps.owned(self.store, sysdef.id, dumped["id"]))
        if have:
            raise ValueError(f"{title} is already in your library.")
        open_ = self._dump_request(sysdef.id, dumped) if dumped else None
        open_ = open_ if open_ and open_["state"] in OPEN_REQUEST else None
        open_ = open_ or self._open_request(sysdef.id, title, qid, OPEN_REQUEST)
        if open_:
            return {"id": open_["id"], "state": open_["state"], "already": True,
                    "fetchable": self._fetchable(sysdef.id)}
        self._need_dump(sysdef.id, qid, title)
        now = time.time()
        rid = self.store.insert(
            "INSERT INTO requests(system, title, qid, sha1, state, detail, device_id, created_at, updated_at) "
            "VALUES(?,?,?,?, 'wanted', '', ?,?,?)", (sysdef.id, title, qid, sha1, device_id, now, now))
        self.store.log("requests", f"Requested {title} ({sysdef.name})")
        self.notify(f"Requested **{_md(title)}** ({systems.display(sysdef.id)}).")
        return {"id": rid, "state": "wanted", "fetchable": self._fetchable(sysdef.id)}

    def request(self, body: dict) -> dict:
        """Fetch a release found by find_releases (its token) for a game. The release is fetched for the
        request named by `id`, else for the game's wanted request, else for a new request."""
        self._need_downloads()
        token = str(body.get("token") or "")
        with self._lock:
            hit = self._found.get(token)
        if not hit or hit[0] < time.time():
            raise ValueError("That search result has expired: search again.")
        r = hit[1]
        sysdef = self._request_system(r["system"])
        title = " ".join(str(body.get("title") or "").split())[:120] or r["title"]
        qid = str(body.get("qid") or "") or None
        if qid and not re.fullmatch(r"Q\d+", qid):
            raise ValueError("That is not a Wikidata id.")
        device_id = int(body["device"]) if body.get("device") else None
        if device_id is not None:
            self._device(device_id)
        if self._open_request(sysdef.id, title, qid, FETCHING):
            raise ValueError("That game is already on its way.")
        wanted = None
        if body.get("id"):
            wanted = self.store.one("SELECT * FROM requests WHERE id=? AND system=? AND state='wanted'",
                                    (int(body["id"]), sysdef.id))
            if not wanted:
                raise ValueError("That request is no longer waiting for a release.")
        wanted = wanted or self._open_request(sysdef.id, title, qid, ("wanted",))
        if not wanted:  # a request already made is fetched whatever the dumps say
            self._need_dump(sysdef.id, qid, title)
        now = time.time()
        if wanted:
            rid = wanted["id"]
            title, qid = wanted["title"], wanted["qid"] or qid
            if not self.store.run(
                    "UPDATE requests SET release=?, indexer=?, size=?, state='downloading', "
                    "detail='Sent to SABnzbd', progress=0, storage='', files='[]', nzo_id=NULL, qid=?, "
                    "device_id=coalesce(?, device_id), updated_at=? WHERE id=? AND state='wanted'",
                    (r["title"], r["indexer"], r["size"], qid, device_id, now, rid)):
                raise ValueError("That game is already on its way.")
        else:
            rid = self.store.insert(
                "INSERT INTO requests(system, title, qid, release, indexer, size, state, detail, "
                "device_id, created_at, updated_at) VALUES(?,?,?,?,?,?, 'downloading', 'Sent to SABnzbd', ?,?,?)",
                (sysdef.id, title, qid, r["title"], r["indexer"], r["size"], device_id, now, now))
        try:
            nzo = self.sabnzbd.add(r["_url"], downloads.safe_stem(f"{title} ({sysdef.name})"))
        except Exception as e:  # never leave a row "downloading" with nothing behind it
            why = str(e) if isinstance(e, downloads.DownloadError) else type(e).__name__
            self._fetch_failed(rid, why)
            raise ValueError(f"SABnzbd did not take it: {why}") from e
        self.store.run("UPDATE requests SET nzo_id=?, updated_at=? WHERE id=?", (nzo, time.time(), rid))
        with self._lock:
            self._found.pop(token, None)
        self.store.log("requests", f"Fetching {title} ({sysdef.name}): {r['title']}")
        self.notify(f"Fetching **{_md(title)}** ({systems.display(sysdef.id)}).")
        return {"id": rid}

    def _fetch_failed(self, rid: int, why: str) -> None:
        """A fetch that came to nothing: the game goes back on the list of games you want, saying why."""
        self._request_state(rid, "wanted", f"Last fetch failed: {why}", progress=0, nzo_id=None,
                            storage="", files="[]")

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
        for g in self.store.all("SELECT key, name FROM games WHERE system=? AND hidden=0 ORDER BY added_at",
                                (sid,)):
            if names.name_key(g["name"]) == want:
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

    def _request_state(self, rid: int, state: str, detail: str = "", **more) -> None:
        cols = ", ".join(f"{k}=?" for k in more)
        self.store.run(f"UPDATE requests SET state=?, detail=?, updated_at=?{', ' + cols if cols else ''} "
                       "WHERE id=?", (state, detail[:500], time.time(), *more.values(), rid))

    def requests(self) -> list[dict]:
        self._poll_soon()
        rows = self.store.all(
            """SELECT r.*, d.name AS device, g.name AS game, g.cover AS game_cover, b.name AS box FROM requests r
               LEFT JOIN devices d ON d.id=r.device_id LEFT JOIN games g ON g.key=r.game_key
               LEFT JOIN boxart b ON b.system=r.system AND b.qid=r.qid
               ORDER BY r.id DESC LIMIT 100""")
        for r in rows:
            r["files"] = json.loads(r["files"] or "[]")
            r["system_name"] = systems.display(r["system"])
            own = r.pop("game_cover", None)
            r["art"] = _art(own, era=0 if own else self._era)
            r["box"] = self._box_tag(r["box"])
            r["fetchable"] = self._fetchable(r["system"])
            r["set"] = self._set_for(r["system"])
        return rows

    def _poll_soon(self) -> None:
        """The page asks often while something is on its way; SABnzbd is asked
        in the background, so a slow or absent SABnzbd never holds the page."""
        if self.downloads_on() and time.time() - self._polled > 4 and not self._poll_lock.locked():
            threading.Thread(target=self._poll_quietly, daemon=True, name="requests-poll").start()

    def _poll_quietly(self) -> None:
        """The page's and the schedule's poll: skipped while another poll is under way."""
        if not self.downloads_on() or not self._poll_lock.acquire(blocking=False):
            return
        try:
            if self._poll_held():
                self._poll_error = ("", 0.0)
        except Exception as e:  # a down SABnzbd: say so now and then, try again later
            why = str(e) if isinstance(e, downloads.DownloadError) else f"{type(e).__name__}: {e}"
            self._polled = time.time() + 60
            last, at = self._poll_error
            if why != last or time.time() - at > 3600:
                self._poll_error = (why, time.time())
                self.store.log("requests", f"Could not ask SABnzbd: {why}")
        finally:
            self._poll_lock.release()

    def _recover_imports(self) -> None:
        """Requests left "importing" by a restart or a stopped job: file them again. Sets left
        "merging": merge them again."""
        running = {j["name"] for j in self.jobs.list() if j["state"] in ("queued", "running")}
        for r in self.store.all("SELECT id, updated_at FROM romsets WHERE state='merging'"):
            if f"set:{r['id']}" not in running and time.time() - r["updated_at"] > 60:
                self._queue_merge(r["id"])
        live = {j["name"].split(":")[1] for j in self.jobs.list()
                if j["name"].startswith("import:") and j["state"] in ("queued", "running")}
        for r in self.store.all("SELECT id, updated_at FROM requests WHERE state='importing'"):
            if str(r["id"]) not in live and time.time() - r["updated_at"] > 60:
                self._queue_import(r["id"])

    def poll_requests(self) -> bool:
        """Ask SABnzbd how the downloads are doing; file the finished ones.
        True when SABnzbd was asked and answered. A poll already under way may hold an answer
        from before a download finished, so this waits for it and then asks again."""
        if not self.downloads_on():
            return False
        with self._poll_lock:
            return self._poll_held()

    def _poll_held(self) -> bool:
        """poll_requests, for a caller holding _poll_lock."""
        self._polled = time.time()
        live = self.store.all("SELECT * FROM requests WHERE state='downloading' AND nzo_id IS NOT NULL")
        parts = self.store.all("SELECT * FROM romset_parts WHERE state='downloading' AND nzo_id IS NOT NULL")
        if not live and not parts:
            return False
        jobs = self.sabnzbd.jobs([r["nzo_id"] for r in live] + [p["nzo_id"] for p in parts])
        now = time.time()
        self._advance_sets(parts, jobs, now)
        for r in live:
            j = jobs.get(r["nzo_id"])
            if j is None:
                if now - r["updated_at"] > 600:
                    self._fetch_failed(r["id"], "SABnzbd no longer has this download.")
                continue
            if j["where"] == "queue":
                left = f", {j['timeleft']} left" if j.get("timeleft") and j["status"] == "Downloading" else ""
                self.store.run("UPDATE requests SET progress=?, detail=?, updated_at=? WHERE id=?",
                               (j["percentage"], f"{j['status']}{left}", now, r["id"]))
            elif j["status"] == "Completed":
                self._request_state(r["id"], "importing", "Downloaded; filing it", progress=100,
                                    storage=j.get("storage", ""))
                self._queue_import(r["id"])
            elif j["status"] == "Failed":
                why = j.get("fail") or "the download failed"
                self._fetch_failed(r["id"], f"SABnzbd: {why}")
                self.notify(f"Could not fetch **{_md(r['title'])}**: {_md(why)}")
            else:  # verifying, repairing, extracting, moving
                self.store.run("UPDATE requests SET progress=100, detail=?, updated_at=? WHERE id=?",
                               (j["status"], now, r["id"]))
        return True

    def _queue_import(self, rid: int, chosen: str | None = None):
        def work(job):
            return self._import(rid, chosen)
        # A pick is its own job: the look that asked for it may still be finishing.
        name = f"import:{rid}" if chosen is None else f"import:{rid}:{chosen}"
        return self.jobs.submit("library", name, "Filing a requested game", work)

    def _import(self, rid: int, chosen: str | None) -> dict:
        r = self.store.one("SELECT * FROM requests WHERE id=?", (rid,))
        if not r or r["state"] != "importing":
            return {"skipped": True}  # cancelled, or already filed
        sysdef = systems.get(r["system"])
        folder = downloads.local_folder(r["storage"], self.config.downloads, self.config.sab_downloads)
        if folder is None:
            self._fetch_failed(rid, downloads.why_not(
                r["storage"], self.config.downloads, self.config.sab_downloads))
            return {"failed": True}
        if r["system"] in library.PACKED_SYSTEMS:
            try:
                return self._file_packed(r, folder)
            except Exception as e:
                self._fetch_failed(rid, str(e) if isinstance(e, (ValueError, OSError)) else
                                   f"{type(e).__name__}: {e}")
                self.notify(f"Could not file **{_md(r['title'])}**: {_md(str(e))}")
                raise
        try:
            names = downloads.game_files(folder)
            files = []
            for rel in names[:200]:
                p = folder / rel if folder.is_dir() else folder
                dat_name = None
                if self.dats and sysdef and sysdef.dat and len(names) <= 60:
                    with self._cartridges:
                        facts = cartridge.describe(p, sysdef.header)
                    if facts.get("crc32"):
                        dat_name = self.dats.lookup(sysdef.dat, facts)
                files.append({"path": rel, "size": p.stat().st_size, "dat": dat_name})
            if not files:
                self._fetch_failed(rid, f"No {sysdef.name if sysdef else ''} game files came "
                                   "in that download.")
                self.notify(f"**{_md(r['title'])}** arrived with no game files in it.")
                return {"failed": True}
            choice = chosen or downloads.pick(files, r["title"])
            if choice is None:
                self._request_state(rid, "choose", f"{len(files)} games came in that download: pick one.",
                                    files=json.dumps(files))
                self.notify(f"**{_md(r['title'])}** arrived with {len(files)} games in it: "
                            "pick the one you wanted on the Requests page.")
                return {"choose": len(files)}
            f = next((x for x in files if x["path"] == choice), None)
            if f is None:
                raise ValueError("That file is not in the download.")
            return self._file(r, folder, f, by_hand=chosen is not None)
        except Exception as e:
            self._fetch_failed(rid, f"{type(e).__name__}: {e}" if not isinstance(
                e, (ValueError, OSError)) else str(e))
            self.notify(f"Could not file **{_md(r['title'])}**: {_md(str(e))}")
            raise

    def _system_folder(self, sid: str) -> tuple[str, Path]:
        """Where a filed game of system `sid` goes: the library folder most of its games are in."""
        lib = self.config.libraries[0]
        row = self.store.one("SELECT folder, COUNT(*) n FROM games WHERE library=? AND system=? "
                             "GROUP BY folder ORDER BY n DESC LIMIT 1", (lib.name, sid))
        sys_folder = row["folder"] if row else sid
        dest = lib.path / sys_folder
        try:
            dest.resolve().relative_to(lib.path.resolve())
        except ValueError as e:
            raise ValueError("The system folder is outside the library.") from e
        return sys_folder, dest

    def _file_packed(self, r: dict, folder: Path) -> dict:
        """A folder game (DOS): the download's tree, looked at file by file (screen.py), kept as one
        .zip that a device gets unpacked. A download refused as a fake post or for a virus is
        deleted, not kept."""
        sys_folder, dest = self._system_folder(r["system"])
        scanner = screen.Scanner(self.config.clamd) if self.config.clamd else None
        try:
            about = downloads.pack_into(folder, dest, downloads.title_stem(r["title"], folder.name), scanner)
        except screen.Refused as e:
            if e.delete:
                downloads.remove_job(folder, self.config.downloads)
            raise screen.Refused(f"Not filed: {e}" + (". The download was deleted." if e.delete else "."),
                                 e.delete) from e
        notes = [f"Kept packed: {about['files']:,} files. A device gets it unpacked."]
        if about["installer"]:
            notes.append("Taken out of its Windows installer, which was never run.")
        if about["left_out"]:
            kinds = sorted({k for _, k in about["left_out"]})
            shown = ", ".join(PurePosixPath(a).name for a, _ in about["left_out"][:3])
            more = len(about["left_out"]) - 3
            notes.append(f"Left out {len(about['left_out'])} "
                         f"{'/'.join('macOS' if k == 'mac' else k.capitalize() for k in kinds)} "
                         f"program{'s' if len(about['left_out']) != 1 else ''} DOSBox doesn't need ({shown}"
                         f"{f' and {more} more' if more > 0 else ''}).")
        if about["unsafe"]:
            notes.append(f"Left out {about['unsafe']} file{'s' if about['unsafe'] != 1 else ''} whose "
                         "names pointed outside the game's folder.")
        if about["scanned"]:
            notes.append(f"ClamAV scanned {about['scanned']:,} files and found nothing.")
        if about["archives"]:
            notes.append("It holds an archive inside that wasn't looked into.")
        if about["image"]:
            notes.append("It holds a disc image, so it may need installing in DOSBox first.")
        return self._filed(r, folder, sys_folder, about["name"], " ".join(notes), pin=True)

    def _file(self, r: dict, folder: Path, f: dict, by_hand: bool = False) -> dict:
        sid = r["system"]
        sys_folder, dest = self._system_folder(sid)
        # Named after its No-Intro entry, else after the game asked for: a
        # download's own file names are often scene shorthand or scrambled.
        # A file picked by hand from several keeps its own name: it may well
        # be another game than the one asked for.
        stem = f["dat"] or (None if by_hand else downloads.title_stem(r["title"], f["path"]))
        name = downloads.file_into(folder, f["path"], dest, stem=stem)
        verdict = ("A verified No-Intro dump." if f["dat"] else
                   "Not in the No-Intro DAT." if self.dats and systems.get(sid).dat else "")
        return self._filed(r, folder, sys_folder, name, verdict, pin=not by_hand)

    def _filed(self, r: dict, folder: Path, sys_folder: str, name: str, verdict: str, pin: bool) -> dict:
        """A game is in the library: scan its folder, match and pin it, close the request, tidy the
        download, and tell people (and its device)."""
        lib = self.config.libraries[0]
        sid = r["system"]
        library.save(self.store, lib.name, lib.path, folders=[sys_folder])
        key = f"{lib.name}/{sys_folder}/{name}"
        if not self.store.one("SELECT 1 AS x FROM games WHERE key=?", (key,)):
            key = None  # filed, but the scan does not see it as a game on its own
        history.match_system(self.store, sid, only_new=True)
        if key and r.get("qid") and pin:
            history.pin(self.store, key, r["qid"])
        if not self.store.run("UPDATE requests SET state='done', detail=?, game_key=?, files='[]', "
                              "updated_at=? WHERE id=? AND state='importing'",
                              (verdict, key, time.time(), r["id"])):
            self.store.log("requests", f"Filed {name}, though its request was cancelled meanwhile")
            return {"filed": name, "key": key}
        if not self.store.one("SELECT 1 AS x FROM requests WHERE storage=? AND id<>? AND state IN "
                              "('downloading','importing','choose')", (r["storage"], r["id"])):
            downloads.remove_job(folder, self.config.downloads)
        self.store.log("requests", f"Filed {name} in {sys_folder}")
        # The game is filed: nothing from here on may turn that into "failed".
        try:
            self.notify(f"**{_md(r['title'])}** ({systems.display(sid)}) is in the library. {verdict}".strip())
            self.rerank()  # its crest and stamp, before any sync
            if self.contact() and not self.jobs.busy("wiki"):
                try:
                    self.sync_history([sid])
                except Paused:
                    self._restart("history")  # stopped for now: its history comes on resume
            if key and r.get("device_id"):
                self.send(key, r["device_id"])
        except KeyError:
            pass  # the device was forgotten meanwhile
        except Exception as e:
            self.store.log("requests", f"Filed {name}, but the follow-up failed: {type(e).__name__}: {e}")
        return {"filed": name, "key": key}

    def choose_file(self, rid: int, path: str) -> None:
        r = self.store.one("SELECT * FROM requests WHERE id=?", (rid,))
        if not r or r["state"] != "choose":
            raise KeyError(rid)
        if path not in {f["path"] for f in json.loads(r["files"] or "[]")}:
            raise ValueError("That file is not in the download.")
        # Claimed in one step: a second click, or a Cancel, finds it taken.
        if not self.store.run("UPDATE requests SET state='importing', detail='Filing it', updated_at=? "
                              "WHERE id=? AND state='choose'", (time.time(), rid)):
            raise ValueError("That one is already being filed.")
        self._queue_import(rid, path)

    # -- ROM sets (romsets.py) ------------------------------------------------------------------

    def _set_for(self, sid: str) -> dict | None:
        """The set a system's games come in, and how it is doing, when sets can be fetched."""
        rs = romsets.for_system(sid)
        if not rs or not self.downloads_on() or not self.dats:
            return None
        row = self.store.one("SELECT state, progress FROM romsets WHERE id=?", (rs.id,)) or {}
        return {"id": rs.id, "name": " and ".join(systems.display(x) for x in rs.systems),
                "state": row.get("state", ""), "progress": row.get("progress", 0)}

    def romsets(self) -> list[dict]:
        """Every set Liner Notes knows, with how it is doing and what its merge did."""
        rows = {r["id"]: r for r in self.store.all("SELECT * FROM romsets")}
        out = []
        for rs in romsets.SETS:
            r = rows.get(rs.id) or {}
            marks = ",".join("?" * len(rs.systems))
            waiting = self.store.one(f"SELECT COUNT(*) AS n FROM requests WHERE state='wanted' AND system IN ({marks})",
                                     rs.systems)["n"]
            out.append({"id": rs.id, "systems": list(rs.systems), "note": rs.note,
                        "name": " and ".join(systems.display(x) for x in rs.systems),
                        "state": r.get("state", ""), "detail": r.get("detail", ""),
                        "progress": r.get("progress", 0), "size": r.get("size", 0),
                        "release": r.get("release", ""), "report": json.loads(r.get("report") or "{}"),
                        "updated_at": r.get("updated_at"), "waiting": waiting})
        return out

    def fetch_set(self, set_id: str, confirm: bool = False) -> dict:
        """Fetch a system's ROM set to merge into the library. A set over romsets.BIG answers
        {confirm, size} first and is fetched only when asked again with confirm. A set whose
        download finished but whose merge failed is merged again without downloading."""
        self._need_downloads()
        rs = romsets.BY_ID.get(str(set_id))
        if not rs:
            raise ValueError("No such set.")
        if not self.dats:
            raise ValueError("Merging a set needs the No-Intro DATs (LINER_NOTES_DATS).")
        row = self.store.one("SELECT * FROM romsets WHERE id=?", (rs.id,))
        if row and row["state"] in ("downloading", "merging"):
            raise ValueError("That set is already on its way.")
        parts = self.store.all("SELECT * FROM romset_parts WHERE set_id=? ORDER BY part", (rs.id,))
        if row and row["state"] == "failed" and parts and all(p["state"] == "done" for p in parts) and all(
                downloads.local_folder(p["storage"], self.config.downloads, self.config.sab_downloads)
                for p in parts):
            self.store.run("UPDATE romsets SET state='merging', detail='Merging it again', updated_at=? WHERE id=?",
                           (time.time(), rs.id))
            self._queue_merge(rs.id)
            return {"ok": True, "merging": True}
        if row and row["state"] == "failed" and parts and self._resume_set(rs.id, parts):
            return {"ok": True, "merging": True}
        chosen = None
        for release in rs.releases:
            found = []
            for part in release:
                hit = romsets.pick(self.prowlarr.search(part.replace(".", " ")), part)
                if not hit:
                    break
                found.append(hit)
            else:
                chosen = found
                break
        if not chosen:
            raise ValueError(f"None of the {rs.id} sets Liner Notes knows is on your indexers now.")
        size = sum(int(h.get("size") or 0) for h in chosen)
        title = chosen[0]["title"] + (f" (and {len(chosen) - 1} more parts)" if len(chosen) > 1 else "")
        if size > romsets.BIG and not confirm:
            return {"confirm": True, "size": size, "release": title}
        now = time.time()
        with self.store._write_lock, self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO romsets(id, state, release, size, detail, progress, report, updated_at) "
                       "VALUES(?, 'downloading', ?, ?, 'Sent to SABnzbd', 0, '{}', ?)", (rs.id, title, size, now))
            db.execute("DELETE FROM romset_parts WHERE set_id=?", (rs.id,))
            db.executemany("INSERT INTO romset_parts(set_id, part, release, state) VALUES(?,?,?, 'downloading')",
                           [(rs.id, i, h["title"]) for i, h in enumerate(chosen)])
        for i, h in enumerate(chosen):
            try:
                nzo = self.sabnzbd.add(h["downloadUrl"], downloads.safe_stem(f"Set {h['title']}"))
            except Exception as e:
                why = str(e) if isinstance(e, downloads.DownloadError) else type(e).__name__
                self._set_failed(rs.id, f"SABnzbd did not take it: {why}")
                raise ValueError(f"SABnzbd did not take it: {why}") from e
            self.store.run("UPDATE romset_parts SET nzo_id=? WHERE set_id=? AND part=?", (nzo, rs.id, i))
        self.store.log("requests", f"Fetching the {rs.id} set: {title}")
        self.notify(f"Fetching the **{_md(' and '.join(systems.display(x) for x in rs.systems))}** set "
                    f"({size / 1e9:.2f} GB) to merge into the library.")
        return {"ok": True, "size": size}

    def _set_failed(self, set_id: str, why: str) -> None:
        for p in self.store.all("SELECT nzo_id FROM romset_parts WHERE set_id=? AND state='downloading' "
                                "AND nzo_id IS NOT NULL", (set_id,)):
            try:
                self.sabnzbd.delete(p["nzo_id"])
            except Exception:
                pass
        self.store.run("UPDATE romset_parts SET state='failed' WHERE set_id=? AND state='downloading'", (set_id,))
        self.store.run("UPDATE romsets SET state='failed', detail=?, updated_at=? WHERE id=?",
                       (why[:500], time.time(), set_id))
        self.store.log("requests", f"The {set_id} set failed: {why}")

    def _advance_sets(self, parts: list[dict], jobs: dict, now: float) -> None:
        """Move each set part along with its SABnzbd job; a set whose parts are all down is merged."""
        touched = set()
        for p in parts:
            j = jobs.get(p["nzo_id"])
            touched.add(p["set_id"])
            if j is None:
                continue
            if j["where"] == "queue":
                self.store.run("UPDATE romset_parts SET progress=? WHERE set_id=? AND part=?",
                               (j["percentage"], p["set_id"], p["part"]))
            elif j["status"] == "Completed":
                self.store.run("UPDATE romset_parts SET state='done', progress=100, storage=? WHERE set_id=? AND part=?",
                               (j.get("storage", ""), p["set_id"], p["part"]))
            elif j["status"] == "Failed" and self._arrived(j.get("storage", "")):
                # SABnzbd fails a whole job for one stray file it couldn't join or unpack; what
                # did arrive is merged, since every ROM is checked against the DAT anyway.
                why = j.get("fail") or "the download failed"
                self.store.run("UPDATE romset_parts SET state='done', progress=100, storage=?, note=? "
                               "WHERE set_id=? AND part=?", (j["storage"], why, p["set_id"], p["part"]))
                self.store.log("requests", f"Part {p['part'] + 1} of the {p['set_id']} set came incomplete "
                                           f"(SABnzbd: {why}); merging what arrived")
            elif j["status"] == "Failed":
                self.store.run("UPDATE romset_parts SET state='failed' WHERE set_id=? AND part=?",
                               (p["set_id"], p["part"]))
                self._set_failed(p["set_id"], f"SABnzbd: {j.get('fail') or 'the download failed'}")
                self.notify(f"Could not fetch the {p['set_id']} set: {_md(j.get('fail') or 'the download failed')}")
            else:
                self.store.run("UPDATE romset_parts SET progress=100 WHERE set_id=? AND part=?",
                               (p["set_id"], p["part"]))
        for sid in touched:
            row = self.store.one("SELECT state FROM romsets WHERE id=?", (sid,))
            if not row or row["state"] != "downloading":
                continue
            ps = self.store.all("SELECT state, progress FROM romset_parts WHERE set_id=?", (sid,))
            if ps and all(p["state"] == "done" for p in ps):
                self.store.run("UPDATE romsets SET state='merging', progress=100, detail='Downloaded; merging it', "
                               "updated_at=? WHERE id=?", (now, sid))
                self._queue_merge(sid)
            else:
                pct = sum(p["progress"] or 0 for p in ps) / max(1, len(ps))
                self.store.run("UPDATE romsets SET progress=?, detail=?, updated_at=? WHERE id=?",
                               (pct, f"Downloading{f' {len(ps)} parts' if len(ps) > 1 else ''}", now, sid))

    def _resume_set(self, set_id: str, parts: list[dict]) -> bool:
        """Take up a failed set whose parts SABnzbd still holds, done or with files that arrived,
        rather than fetch it again. True when it is merging."""
        todo = [p for p in parts if p["state"] != "done"]
        try:
            jobs = self.sabnzbd.jobs([p["nzo_id"] for p in todo if p["nzo_id"]])
        except Exception:
            return False
        for p in todo:
            j = jobs.get(p["nzo_id"] or "")
            if not j or j["where"] != "history" or not (
                    j["status"] == "Completed" or (j["status"] == "Failed" and self._arrived(j.get("storage", "")))):
                return False
        self.store.run("UPDATE romsets SET state='downloading', detail='Picking up its parts', updated_at=? "
                       "WHERE id=?", (time.time(), set_id))
        self._advance_sets([dict(p) for p in todo], jobs, time.time())
        return True

    def _arrived(self, storage: str) -> bool:
        """Whether a failed SABnzbd job left a folder with files in it."""
        folder = downloads.local_folder(storage, self.config.downloads, self.config.sab_downloads)
        try:
            return bool(folder and folder.is_dir() and any(f.is_file() for f in folder.rglob("*")))
        except OSError:
            return False

    def _queue_merge(self, set_id: str):
        return self.jobs.submit("library", f"set:{set_id}", "Merging a ROM set", lambda job: self._merge_set(set_id))

    def _unverified(self, sid: str, folder: Path, paths: list[str]) -> set[str]:
        """The library's files of a system no DAT knows. A file named as the DAT names a dump is
        taken as that dump (the library was renamed to No-Intro's names); the rest are read."""
        sd = systems.get(sid)
        if not (self.dats and sd and sd.dat):
            return set()
        known = set(self.dats._for(sd.dat).values())
        if not known:
            return set()
        out = set()
        for rel in paths:
            if Path(rel).stem in known:
                continue
            facts = cartridge.describe(folder / rel, sd.header)
            if facts.get("crc32") and not self.dats.lookup(sd.dat, facts):
                out.add(rel)
        return out

    def _sure_qids(self, sid: str) -> set[str]:
        """The Wikidata items of a system's games matched by an exact title or alias, pinned, or named
        by their verified dump: a near match ("International Superstar Soccer" for ISS Advance) is no
        proof of a game."""
        out = set()
        for r in self.store.all("SELECT m.qid, m.method, m.candidates FROM matches m JOIN games g ON g.key=m.key "
                                "WHERE g.system=? AND m.qid IS NOT NULL", (sid,)):
            try:
                top = (json.loads(r["candidates"] or "[]") or [{}])[0]
            except ValueError:
                top = {}
            if r["method"] in ("pinned", "dump") or (top.get("qid") == r["qid"] and top.get("exact")):
                out.add(r["qid"])
        return out

    def _catalog_qid(self, sid: str):
        """No-Intro name -> (Wikidata item or None, its catalogue kind), as the library's games
        are matched (history.match_system)."""
        cat = history.load_catalog(self.store, sid)
        if not cat:
            return None
        index = match.Index(cat)
        kinds = {r["qid"]: r["kind"] or "" for r in self.store.all(
            "SELECT qid, kind FROM catalog WHERE system=?", (sid,))}

        def qid_for(name: str) -> tuple[str | None, str, bool]:
            best, _ = index.match({"name": names.parse_name(name) or name, "path": name, "year": None})
            return (best["qid"], kinds.get(best["qid"], ""), bool(best.get("exact"))) if best else (None, "", False)
        return qid_for

    def _merge_set(self, set_id: str) -> dict:
        """Merge a downloaded set into the library (romsets.merge), then delete what came."""
        rs = romsets.BY_ID[set_id]
        row = self.store.one("SELECT * FROM romsets WHERE id=?", (set_id,))
        if not row or row["state"] != "merging":
            return {"skipped": True}
        parts = self.store.all("SELECT * FROM romset_parts WHERE set_id=? ORDER BY part", (set_id,))
        try:
            folders = [downloads.local_folder(p["storage"], self.config.downloads, self.config.sab_downloads)
                       for p in parts]
            if not parts or any(f is None for f in folders):
                raise ValueError(downloads.why_not(parts[0]["storage"] if parts else "", self.config.downloads,
                                                   self.config.sab_downloads))
            lib = self.config.libraries[0]
            targets, sys_folders = {}, {}
            for sid in rs.systems:
                sys_folder, dest = self._system_folder(sid)
                sys_folders[sid] = sys_folder
                rows = self.store.all("SELECT path, name FROM games WHERE system=?", (sid,))
                exts = collections.Counter(os.path.splitext(r["path"])[1].lower() for r in rows
                                           if os.path.splitext(r["path"])[1])
                ext = exts.most_common(1)[0][0] if exts else romsets.DEFAULT_EXT.get(sid, ".bin")
                known = self.store.all("SELECT key, qid, year, developer, publisher FROM known_names "
                                       "WHERE system=? AND source='libretro'", (sid,))
                groups = clones.load(systems.get(sid).dat, self.config.data / "clonelists", self.clones_fetch)
                have, holders = set(), collections.defaultdict(set)
                for r in rows:
                    have |= romsets.library_keys(groups, r["path"], r["name"] or "")
                    # Which file a verified dump may replace goes by file names alone: a scraper's
                    # name, wrong, would point it at another game.
                    for k in romsets.library_keys(groups, r["path"]):
                        holders[k].add(r["path"])
                targets[sid] = romsets.Target(
                    sid=sid, dest=dest, ext=ext, have_keys=have,
                    have_qids=self._sure_qids(sid),
                    qid_of={r["key"]: r["qid"] for r in known if r["qid"]},
                    publisher_of={r["key"]: r["publisher"] or "" for r in known},
                    groups=groups,
                    described={r["key"] for r in known if r["year"] or r["developer"] or r["publisher"]}
                    if known else None,
                    qid_for=self._catalog_qid(sid),
                    holders=dict(holders), weak=self._unverified(sid, dest, [r["path"] for r in rows]))
                dest.mkdir(parents=True, exist_ok=True)
            scratch = self.config.downloads / ".liner-sets"
            scratch.mkdir(exist_ok=True)

            def put(src: Path, target: Path) -> None:
                tmp = downloads._part_for(target)
                try:
                    shutil.copyfile(src, tmp)
                    downloads._put_new(tmp, target)
                finally:
                    tmp.unlink(missing_ok=True)
            def replace(sid: str, old: str, src: Path, new: str) -> None:
                folder = targets[sid].dest
                if old == new:  # a bad dump under the verified one's name
                    tmp = downloads._part_for(folder / new)
                    try:
                        shutil.copyfile(src, tmp)
                        os.replace(tmp, folder / new)
                    finally:
                        tmp.unlink(missing_ok=True)
                    return
                put(src, folder / new)
                romsets.carry_over(folder, old, new)
                (folder / old).unlink(missing_ok=True)
            try:
                report = romsets.merge(rs, folders, targets, self.dats, names.readers(self.store)[0], scratch, put,
                                       replace)
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        except Exception as e:
            why = str(e) if isinstance(e, (ValueError, OSError, RuntimeError)) else f"{type(e).__name__}: {e}"
            self.store.run("UPDATE romsets SET state='failed', detail=?, updated_at=? WHERE id=?",
                           (f"The merge failed: {why}"[:500], time.time(), set_id))
            self.store.log("requests", f"The {set_id} set did not merge: {why}")
            raise
        for f in folders:
            downloads.remove_job(f, self.config.downloads)
        for p in parts:
            try:
                self.sabnzbd.delete(p["nzo_id"])  # its line in SABnzbd's history
            except Exception:
                pass
        for sid in rs.systems:
            library.save(self.store, lib.name, lib.path, folders=[sys_folders[sid]])
            history.match_system(self.store, sid, only_new=True)
        tot = collections.Counter()
        for c in report["systems"].values():
            tot.update(c)
        detail = (f"Added {tot['added']:,} games; "
                  + (f"put verified dumps in place of {tot['upgraded']:,} unverified ones; " if tot["upgraded"] else "")
                  + f"{tot['had']:,} you had; "
                  f"{tot['language']:,} not in your language; "
                  f"{tot['extras'] + report['unverified']:,} other versions, hacks, prototypes, homebrew and "
                  "unverified dumps left out. The download was deleted.")
        short = [p for p in parts if p["note"]]
        if short:
            detail += (f" {len(short)} of its {len(parts)} parts came incomplete (SABnzbd: {short[0]['note']}); "
                       "what arrived was merged.")
        try:
            self.settle_wanted()  # the requests it filled, before it reads as merged
        except Exception as e:
            self.store.log("requests", f"Merged the {set_id} set, but filling requests failed: {e}")
        self.store.run("UPDATE romsets SET state='merged', detail=?, report=?, updated_at=? WHERE id=?",
                       (detail, json.dumps(report), time.time(), set_id))
        self.store.log("requests", f"Merged the {set_id} set: {detail}")
        try:
            self.rerank()
            self.notify(f"Merged the **{_md(' and '.join(systems.display(x) for x in rs.systems))}** set. {detail}")
        except Exception as e:
            self.store.log("requests", f"Merged the {set_id} set, but the follow-up failed: {type(e).__name__}: {e}")
        return report

    def cancel_request(self, rid: int) -> None:
        """Take a request off the list, or, while its release is on its way, stop the fetch: the game
        stays wanted and what was downloaded is deleted."""
        r = self.store.one("SELECT * FROM requests WHERE id=?", (rid,))
        if not r:
            raise KeyError(rid)
        if r["state"] not in FETCHING:
            self.store.run("DELETE FROM requests WHERE id=?", (rid,))  # clears it from the list
            return
        if r["state"] == "importing" and any(
                j["name"].startswith("import:") and j["name"].split(":")[1] == str(rid)
                and j["state"] in ("queued", "running") for j in self.jobs.list()):
            raise ValueError("It is being filed right now; wait a moment.")
        if not self.store.run("UPDATE requests SET state='wanted', detail='Fetch stopped', progress=0, "
                              "nzo_id=NULL, storage='', files='[]', updated_at=? "
                              "WHERE id=? AND state IN ('downloading','choose','importing')",
                              (time.time(), rid)):
            return
        if r["nzo_id"] and self.sabnzbd:
            try:
                self.sabnzbd.delete(r["nzo_id"])  # also removes what it downloaded
            except downloads.DownloadError as e:
                self.store.log("requests", f"Could not tell SABnzbd to drop {r['title']}: {e}")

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
        return changed

    def gather_names(self):
        """Read the game names of every library system that is due, in the background, and the
        shared list of corrections when it is due."""
        def work(job):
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
        return self._shared_due() or any(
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
        for g in games:
            got = said.get((g.get("system"), g.get("qid")))
            if got is None and g.get("langs") is not None:  # a name only libretro knows
                got = {"langs": [x for x in g.pop("langs").split(",") if x],
                       "fan": [x for x in g.pop("fan_langs", "").split(",") if x]}
            g.pop("langs", None)
            g.pop("fan_langs", None)
            g["language"] = names.language_note(self.store, got["langs"], got["fan"]) if got else ""

    def _missing_where(self, sid: str = "", q: str = "", nodump: bool = False) -> tuple[str, list]:
        """The catalogue games that count as missing: not owned on any system, a real release,
        not passed on, in a language you read unless the settings ask for every game (names.
        unreadable_sql), and backed by a dump on that system (``catalog.dumped``; NULL, a system
        whose dumps don't decide, counts). Across all systems,
        only the systems switched on for suggestions; a system's own page lists all of its games.

        `nodump`: the "No known dump" group instead, the same games that no dump backs there: across
        all systems, those no dump backs on any of them, so a game is in one group or the other."""
        where = [f"c.qid NOT IN ({self.OWNED_SQL})", "COALESCE(c.kind, '') = ''",
                 "c.qid NOT IN (SELECT qid FROM not_interested)"]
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
            where.append("(c.label LIKE ? OR c.aliases LIKE ?)")
            args += [f"%{q.strip()}%"] * 2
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
        where, args = self._missing_where()
        rows = self.store.all(f"SELECT c.system, COUNT(*) AS n {self.MISSING_FROM} WHERE {where} "
                              "GROUP BY c.system", args)
        counts = {r["system"]: 0 for r in self.store.all("SELECT system FROM catalog_state")}
        counts.update({r["system"]: r["n"] for r in rows})
        return counts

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
        where, args = self._missing_where(sid, q, nodump)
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
                           MAX(b.name IS NOT NULL) AS has_box
                    {self.MISSING_FROM} WHERE {where} GROUP BY c.qid"""
        total = self.store.one(f"SELECT COUNT(*) AS n FROM ({inner})", args)["n"]
        ranked = f"""SELECT *, ROW_NUMBER() OVER (PARTITION BY system
                                ORDER BY score DESC, links DESC, label COLLATE NOCASE) AS rk FROM ({inner})"""
        rows = self.store.all(f"SELECT * FROM ({ranked}) c ORDER BY {order} LIMIT ? OFFSET ?",
                              args + [max(1, min(limit, 200)), max(0, offset)])
        games = [self._want_card(r) for r in rows]
        self._add_request_state(games)
        self._add_languages(games)
        return {"system": {"id": sysdef.id, "name": sysdef.name} if sysdef else None,
                "total": total, "games": games,
                "catalog": bool(self.store.one(
                    "SELECT 1 AS x FROM catalog_state" + (" WHERE system=?" if sid else " LIMIT 1"),
                    (sid,) if sid else ()))}

    def dump_only(self, sid: str, q: str = "", offset: int = 0, limit: int = 60) -> dict:
        """A system's games that only the dump lists know (dumps.unlisted): sold there, verified by
        a dump, joined to no Wikidata game, so a followed system's page shows its whole library
        (the Famicom's Japan-only games too). By name, those in a language you read first; the
        rest carry a note on the card. ``foreign`` counts the rest, ``promos`` the demo and magazine
        discs left out (dumps.PROMO_RE). Games you passed on are left out too. Cards as ``known``'s
        for a name only libretro knows, with ``ref``, the key of their page (dump_item)."""
        sysdef = systems.get(sid)
        if not sysdef:
            raise KeyError(sid)
        rows = dumps.unlisted(self.store, sid, (q or "")[:120])
        promos = sum(r["promo"] for r in rows)
        rows = [r for r in rows if not r["promo"]]
        yours = set(names.readers(self.store)[0])
        foreign = [bool(r["langs"]) and not yours & set(r["langs"].split(",")) for r in rows]
        rows = [r for _, r in sorted(zip(foreign, rows), key=lambda p: p[0])]  # stable: by name within each
        page = rows[max(0, offset):max(0, offset) + max(1, min(limit, 120))]
        games = [{"qid": None, "name": r["name"], "label": r["name"], "year": r["year"], "enwiki": None,
                  "links": 0, "system": sid, "system_name": systems.display(sid), "short": systems.short(sid),
                  "box": "", "developer": r["developer"] or "", "publisher": r["publisher"] or "",
                  "genre": r["genre"] or "", "langs": r["langs"], "fan_langs": "",
                  "ref": r["ref"], "sha1": r["sha1"]} for r in page]
        self._add_request_state(games)
        self._add_languages(games)
        return {"system": {"id": sysdef.id, "name": sysdef.name}, "total": len(rows),
                "foreign": sum(foreign), "promos": promos, "games": games}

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

        def foreign(r: dict) -> bool:
            got = said.get((r["system"], r["qid"])) or {
                "langs": [x for x in (r.get("langs") or "").split(",") if x],
                "fan": [x for x in (r.get("fan_langs") or "").split(",") if x]}
            return not names.readable(self.store, got["langs"], got["fan"])
        keep.sort(key=foreign)
        page = keep[max(0, offset):max(0, offset) + max(1, min(limit, 120))]
        games = [self._known_card(r) for r in page]
        self._add_request_state(games)
        self._add_languages(games)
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
        asked: dict[str, dict] = {}
        for i in range(0, len(qids), 400):
            chunk = qids[i:i + 400]
            for r in self.store.all(
                    f"SELECT id, qid, state, progress FROM requests WHERE qid IN ({','.join('?' * len(chunk))}) "
                    "AND state != 'cancelled' ORDER BY id", chunk):
                asked[r["qid"]] = {"id": r["id"], "state": r["state"], "progress": r["progress"] or 0}
        by_sha: dict[tuple[str, str], dict] = {}
        if any(g.get("sha1") for g in games):
            for r in self.store.all("SELECT id, system, sha1, state, progress FROM requests "
                                    "WHERE sha1 IS NOT NULL AND state != 'cancelled' ORDER BY id"):
                by_sha[(r["system"], r["sha1"])] = {"id": r["id"], "state": r["state"], "progress": r["progress"] or 0}
        by_name: dict[tuple[str, str], dict] = {}
        if any(not g.get("qid") for g in games):
            for r in self.store.all("SELECT id, system, title, state, progress FROM requests "
                                    "WHERE qid IS NULL AND state != 'cancelled' ORDER BY id"):
                by_name[(r["system"], names.name_key(r["title"]))] = {
                    "id": r["id"], "state": r["state"], "progress": r["progress"] or 0}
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
        self.rerank()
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
            self.rerank()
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
            like = " AND ".join("(lower(c.label) LIKE ? OR lower(c.aliases) LIKE ?)" for _ in ws)
            cat = self.store.all(f"""SELECT c.qid, c.label AS name, c.year, c.dumped, c.links FROM catalog c
                                     WHERE c.system = ? AND COALESCE(c.kind, '') NOT IN ('elsewhere', 'not_game')
                                     AND {like} ORDER BY c.links DESC LIMIT 40""",
                                 (system, *[x for w in ws for x in (f"%{w}%", f"%{w}%")]))
            tlike = " AND ".join("lower(t.name) LIKE ?" for _ in ws)
            own = self.store.all(f"""SELECT t.name, t.year, (SELECT MIN(d.sha1) FROM dumps d WHERE d.title = t.id) AS sha1
                                     FROM titles t WHERE t.system = ? AND t.gone_at IS NULL AND t.qid IS NULL
                                     AND t.id != ? AND {tlike} ORDER BY t.sort_name LIMIT 20""",
                                 (system, t["id"] if t else -1, *[f"%{w}%" for w in ws]))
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

    def bands(self, now: float | None = None) -> dict:
        """Discover's story bands (bands.py): ``{bands: [{id, items}]}``, only those with something
        to tell, each subject's games turned into the cards Discover shows. A band that fails is
        left out and logged; Discover never waits on one. The database only, never the network."""
        day = history.today_window(now)[0]
        # The subjects are drawn once a day, and again when what they read changes (a sync, a scan, a
        # rerank); their cards are made fresh each time, so a request's progress shows at once.
        context = {"canon": {"missing": (self.MISSING_FROM, *self._missing_where())}}  # what counts as missing follows the settings
        mark = (day.isoformat(), tuple(bands.BANDS), repr(context), tuple(
            tuple((self.store.one(sql) or {}).values()) for sql in (
                "SELECT COUNT(*) AS n, MAX(fetched_at) AS at FROM items",
                "SELECT COUNT(*) AS n, MAX(matched_at) AS at FROM matches",
                "SELECT COUNT(*) AS n, MAX(added_at) AS at FROM games WHERE hidden = 0",
                "SELECT COUNT(*) AS n, SUM(rank) AS at FROM ranks",
                "SELECT COUNT(*) AS n FROM not_interested",
                "SELECT COUNT(*) AS n FROM catalog",
                "SELECT MAX(linked_at) AS at FROM dump_state",  # which games a dump backs
                "SELECT COUNT(*) AS n FROM cartridge",
                "SELECT MAX(id) AS n FROM known_names",  # their chips, for Inside the cartridge with no library
                "SELECT COUNT(*) AS n FROM article_tags",
                "SELECT COUNT(*) AS n, MAX(fetched_at) AS at FROM studios")))
        cached = getattr(self, "_bands_cache", None)
        if not cached or cached[0] != mark:
            drawn = {}
            for bid, choose in bands.BANDS.items():
                try:
                    drawn[bid] = choose(self.store, day, **context.get(bid, {}))
                except Exception as e:  # one band's trouble must not take Discover's others with it
                    self.store.log("history", f"The {bid} band could not be drawn: {type(e).__name__}: {e}")
            cached = self._bands_cache = (mark, drawn)
        # The cards too are kept, while the subjects, the requests and the last few minutes hold
        # (a picture fetched meanwhile shows on the next): some two hundred cards cost seconds.
        told_mark = (mark, tuple((self.store.one("SELECT COUNT(*) AS n, MAX(updated_at) AS at FROM requests") or {}).values()),
                     int(time.time() // BANDS_CARDS_FOR))
        told = getattr(self, "_bands_told", None)
        if told and told[0] == told_mark:
            self._read_cartridges_soon()
            return told[1]
        out = []
        for bid, items in cached[1].items():
            try:
                told = [{**it, "games": self._band_cards(it["games"])} for it in items]
            except Exception as e:
                self.store.log("history", f"The {bid} band could not be drawn: {type(e).__name__}: {e}")
                continue
            if told:
                out.append({"id": bid, "items": told})
        self._bands_told = (told_mark, {"bands": out})
        self._read_cartridges_soon()
        return {"bands": out}

    def _band_cards(self, pairs: list) -> list[dict]:
        """Cards for (system, qid) pairs, in order: your copy on that system (a library card, with
        ``qid``), else the catalogue's game there (a want card, with its request), else a bare
        ``{qid, name, year}`` for a game no catalogue of yours lists."""
        out: list[dict] = []
        for system, qid in pairs:
            row = self.store.one(self.CARD_SQL + " AND m.qid = ? AND g.system = ? ORDER BY g.sort_name LIMIT 1",
                                 (qid, system)) if system else None
            if row:
                out.append({**self._cards([row])[0], "qid": qid})
                continue
            cat = self.store.one("SELECT * FROM catalog WHERE system = ? AND qid = ?", (system, qid)) if system else None
            if cat:
                out.append(self._want_cards([{**cat, "systems": [system]}])[0])
                continue
            label = (self.store.one("SELECT label FROM items WHERE qid = ?", (qid,))
                     or self.store.one("SELECT label FROM labels WHERE qid = ?", (qid,)) or {}).get("label")
            out.append({"qid": qid, "name": label or qid, "year": None, "bare": True})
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
            if pics["shot"] == "library":
                have = [str(i) for i, rel in enumerate(json.loads(g.get("screenshots") or "[]")) if rel]
                shots = [mine + i for i in have[1:] + have[:1]]  # the first is usually the title screen
        if pics["cover"] == "box":
            cover = f"/media/box?{item}&v={self._box_tag(r['box'])}"
        if pics["shot"] in art.ITEM_KINDS:
            tag = _art(*art.files(self.store, art.item_key(r["system"], r["qid"])), era=self._era)
            shot = f"/media/item?{item}&i={pics['shot']}&v={tag}"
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
                "title": r["title"]}  # the gem's own key, which "Another" marks shown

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
                or not self.contact() or self.paused or self.jobs.busy("gems") or self._forgetting():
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
            games = gamelists.todo(self.store, client is not None, set(roots))
            if client is not None:
                want = gamelists.to_match(self.store, games)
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
                if want:
                    games = gamelists.todo(self.store, client is not None, set(roots))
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
                            fills.append(gamelists.plan(self.store, g, sdir, self.config.data / "art", pictures))
                            done.append((g["key"], g["new_sig"]))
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
                        break
                    except OSError as e:
                        report.update(stopped="cannot write", error=f"{sdir}: {e}")
                    else:
                        gamelists.remember(self.store, done)
                    if report["stopped"]:
                        break
                if touched:
                    report["written"] += touched
                    library.save(self.store, lib, roots[lib], folders=[folder])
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
        while not self._stop.wait(60):
            try:
                self._tick()
            except Exception as e:  # the schedule must outlive any one bad pass
                self.store.log("schedule", f"Scheduled work failed: {type(e).__name__}: {e}")

    def _tick(self) -> None:
        # Times live on self, so a pass that fails half way still counts.
        hours = int(self.store.setting("auto_library_hours", 6))
        now = time.time()
        # A new install reads nothing from the web on its own until its owner has finished the welcome.
        ready = welcome.done(self.store)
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
        if self.downloads_on() and now - self._polled > 50:
            self._poll_quietly()
        if self.downloads_on() and now - self._last.get("recover", 0) > 60:
            self._last["recover"] = now
            self._recover_imports()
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
        if self._poll_lock.acquire(timeout=timeout):  # a requests poll started by the page
            self._poll_lock.release()
        else:
            drained = False
        return drained


def _hashed_systems() -> list[str]:
    """The systems whose library files are read in the background (read_cartridges): those with a
    header to read (cartridge.py), and the cartridges whose verified dump lists are read (dumps.py)."""
    return [s.id for s in systems.SYSTEMS if s.header or (s.dat and dumps.trusted(s.id))]


def _lowest_priority() -> None:
    """Run this thread at the lowest CPU priority, where the system allows it (Linux: per thread)."""
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
    except (AttributeError, OSError):
        pass


def _files_requests(sid: str) -> bool:
    """Whether a fetch can file this system's games: single files, or a folder game kept packed."""
    return sid not in library.FOLDER_GAME_SYSTEMS or sid in library.PACKED_SYSTEMS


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
