"""A polite HTTP client for Wikimedia sites.

Wikimedia asks every automated client (see the README's "Being a good
guest" section, the Robot policy and API:Etiquette) to:

- send a User-Agent that names the client and gives a way to contact its
  operator; without one a client is held to 10 requests a minute, and a
  generic one ("Python-urllib") is refused;
- send one Action API request at a time, wait 5 s after a request that took
  over a second, ask for gzip, and back off on 429 and 503, honouring
  Retry-After;
- pass ``maxlag`` to the Action API so bulk readers yield when the
  database replicas are behind.

Every ``Polite`` in a process shares one ``Gate``: one request at a time,
background work at least ``min_interval`` seconds apart (never less than
0.5 s), whatever the settings page changes mid-sync. Background work also
slows to one request in 3 s while someone is using the page, runs at half
pace for an hour after a 429 or 503, rests after each query service
request, and stops for the day after 10,000 requests. A request made while
a person waits (a page opening, a pin, a search) is interactive: it goes
ahead of queued background requests, needs only the 0.5 s floor, sends no
``maxlag`` and is not counted. When Wikimedia asks for a long pause,
refuses the client (403), or keeps failing, the gate closes for a while and
every request, interactive or not, raises ``Unavailable`` instead of being
sent. It refuses to run without a contact, so nothing reaches Wikimedia
anonymously.
"""

from __future__ import annotations

import collections
import contextlib
import datetime
import email.utils
import http.client
import json
import math
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

from .. import __version__

MIN_INTERVAL_FLOOR = 0.5
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_PAUSE = 600.0  # a Retry-After longer than this closes the gate instead
MAX_BYTES = 32 * 1024 * 1024  # no article or query result comes near this
SLOW_REQUEST = 1.0  # an Action API request slower than this ...
SLOW_PAUSE = 5.0  # ... is followed by this long a pause (Robot policy)
BACKOFF = 5.0  # the least anyone waits after a 429 or 503 (Wikimedia rate limits)
MAX_CLOSED = 6 * 3600.0  # never stay quiet longer than this on one answer
REFUSED = "Wikimedia refused"
GIVE_UPS = 3  # requests in a row that fail after every retry close the gate
CLOSED_AFTER_FAILURES = 3600.0
CLOSED_AFTER_403 = 6 * 3600.0
PATIENCE = 15.0  # a request made inside a page load waits no longer than this for its turn
ACTIVE_FOR = 120.0  # someone used the page this recently ...
ACTIVE_PACE = 3.0  # ... so background requests go no faster than one in this many seconds
SLOWED_BY = frozenset({429, 503})  # after one of these ...
SLOW_FOR = 3600.0  # ... background work runs at half pace this long once the wait is over
DAILY_CEILING = 10_000  # background requests a day; after that, the rest wait for tomorrow
QUERY_SERVICE = "query.wikidata.org"
QUERY_PAUSE = 5.0  # after a query service request, background work waits this long or as long as it took
# The query service works on a query up to 60 s, and goes on working when the client hangs up: a
# query service request waits this long for its answer, whatever the client's timeout. At 30 s, a
# read of PlayStation 2's catalogue (28 to 39 s, 2026-12-15) was given up and sent again until
# it came in 187 s.
QUERY_TIMEOUT = 70.0
PAUSE_SHOWN = 10.0  # a hold longer than this is a pause worth explaining on the page
BUDGET_KEY = "wiki_budget"  # the store setting that keeps the day's count and the half pace
SAVE_EVERY = 20  # the count is written to the store every this many requests ...
SAVE_SECONDS = 30.0  # ... or this often, whichever comes first, and at once on Spent or a slow-down


class ContactMissing(RuntimeError):
    """Raised when a request is attempted before a contact is configured."""


class WikiError(RuntimeError):
    pass


class Unavailable(RuntimeError):
    """Wikimedia asked for a long pause, refused us, or keeps failing.

    Not a WikiError, so code that skips one bad page still stops for this."""


class Busy(Unavailable):
    """The next turn is further off than an impatient caller will wait."""


class Stopped(Exception):
    """The background job that asked was stopped while it waited for its turn: nothing was sent."""


_local = threading.local()


@contextlib.contextmanager
def stop_on(event: threading.Event):
    """Background requests made in this thread while inside give up their turn unsent once
    `event` is set: a stopped job sends nothing more, however long its last wait for a turn."""
    before = getattr(_local, "stop", None)
    _local.stop = event
    try:
        yield
    finally:
        _local.stop = before


class Spent(Unavailable):
    """Background work has sent today's share of requests; ``until`` (wall
    clock) is when the next day starts."""

    def __init__(self, message: str, until: float):
        super().__init__(message)
        self.until = until


class Gate:
    """Turns at Wikimedia, shared by every client in a process.

    One request is in flight at a time. A caller takes a place in line,
    waits until it is first and its time has come, sends one request, and
    gives the turn back saying how long the next ones must wait. Interactive
    callers (a person is waiting) are served before background ones; within
    each kind, first come first served. The lock is held only to look at the
    line and claim the turn: every wait (pacing, back-off) is slept outside
    it, so a background caller sleeping out its interval or a back-off holds
    nothing an interactive caller needs, and finds it has lost its place
    when it wakes.

    Two holds: ``next_at`` binds everyone (the floor between requests,
    Retry-After, the pause after a slow Action API call, the least wait
    after a 429 or 503); ``background_at`` binds only background work
    (maxlag, a full back-off, the rest after a query service request). A
    closed gate refuses everyone.

    Background work also keeps a pace, counted from the end of the last
    request of either kind (``_ready``): the configured interval, at least
    ``ACTIVE_PACE`` while someone has used the page in the last two minutes
    (``touch``), doubled for an hour after a 429 or 503 (``slow_down``), and
    never under the floor. It is checked again after every wait, so a
    person arriving mid-wait slows the next request. Background requests
    are counted per day of the server's time zone; past ``ceiling`` they
    raise ``Spent``. Interactive requests are neither paced nor counted.
    ``remember`` keeps the count and the half pace in the store, so a
    restart resets neither; the count is written after the turn is given
    back, and only every ``SAVE_EVERY`` requests or ``SAVE_SECONDS``, so no
    request waits on the database.
    """

    def __init__(self, floor: float = MIN_INTERVAL_FLOOR):
        self.cond = threading.Condition()
        self.floor = floor
        self.next_at = 0.0  # monotonic clock
        self.background_at = 0.0  # monotonic clock
        self.closed_until = 0.0  # wall clock
        self.reason = ""
        self.give_ups = 0
        self.busy = False  # a request is in flight
        self.ceiling = DAILY_CEILING
        self.active_at = -math.inf  # monotonic clock: someone last used the page
        self.last_done = -math.inf  # monotonic clock: the last request ended
        self.slow_until = 0.0  # wall clock: background work runs at half pace until then
        self.day = ""  # the local date `spent` counts for
        self.spent = 0  # background requests sent that day
        self.why = ""  # why background work is held back, for the jobs line
        self.store = None  # where the count and the half pace are kept, if anywhere
        self._saving = threading.Lock()
        self._saved = ("", 0, -math.inf)  # (day, spent, monotonic time) of the last save
        self._now: collections.deque = collections.deque()  # interactive callers in line
        self._later: collections.deque = collections.deque()  # background callers in line

    def close(self, seconds: float, reason: str, wall=time.time):
        with self.cond:
            self.closed_until = max(self.closed_until, wall() + seconds)
            self.reason = reason
            self.cond.notify_all()  # callers in line give up at once

    def check_open(self, wall=time.time):
        if self.closed_until - wall() > 0:
            until = time.strftime("%H:%M", time.localtime(self.closed_until))
            raise Unavailable(f"{self.reason} Liner Notes will not ask again until {until}.")

    def waiting(self) -> tuple[int, int]:
        """How many (interactive, background) callers are in line."""
        with self.cond:
            return len(self._now), len(self._later)

    def _first(self):
        return self._now[0] if self._now else self._later[0] if self._later else None

    def touch(self, clock=time.monotonic) -> None:
        """Someone is using the page: background work slows down for a while."""
        self.active_at = clock()

    def pace(self, interval: float, clock=time.monotonic, wall=time.time) -> float:
        """Seconds between background requests right now, for a configured `interval`."""
        if clock() - self.active_at < ACTIVE_FOR:
            interval = max(interval, ACTIVE_PACE)
        if wall() < self.slow_until:
            interval *= 2
        return max(interval, self.floor)

    def _ready(self, interactive: bool, interval: float = 0.0, clock=time.monotonic,
               wall=time.time) -> float:
        if interactive:
            return self.next_at
        return max(self.next_at, self.background_at,
                   self.last_done + self.pace(interval, clock, wall))

    def _count(self, wall=time.time) -> int:
        """Background requests sent today. A later date starts a new count; a
        clock set back a little keeps the one it has, and a count kept for
        a day that is not even tomorrow (the clock was wrong) is dropped."""
        day = _day(wall())
        if day > self.day or self.day > _day(wall() + 86400):
            self.day, self.spent = day, 0
        return self.spent

    def today(self, wall=time.time) -> tuple[str, int]:
        """Today's date (the server's time zone) and the background requests sent on it."""
        with self.cond:
            spent = self._count(wall)
            return self.day, spent

    def _check_budget(self, wall=time.time) -> None:
        if self._count(wall) >= self.ceiling:
            until = _next_day(wall())
            raise Spent(f"Liner Notes has sent Wikimedia {self.ceiling:,} background requests "
                        "today, its daily limit. It goes on at midnight, server time.", until)

    def acquire(self, interactive: bool, clock=time.monotonic, sleep=time.sleep,
                wall=time.time, patience: float | None = None, interval: float = 0.0) -> None:
        """Wait for the turn to send one request; `release` gives it back.

        A background caller keeps `interval` seconds between requests (see
        ``pace``) and raises ``Spent`` when today's requests are used up.
        With `patience`, raise ``Busy`` instead of waiting when everyone is
        held back longer than that (a Retry-After, a back-off), or once that
        long has gone by behind another request."""
        place = object()
        line = self._now if interactive else self._later
        try:
            self._claim(place, line, interactive, clock, sleep, wall, patience, interval)
        except Spent:
            self._save(clock, force=True)
            raise

    def _claim(self, place, line, interactive, clock, sleep, wall, patience, interval) -> None:
        # A request in flight says nothing of how long it will take: the caller's patience is timed here.
        until = None if patience is None else time.monotonic() + patience
        with self.cond:
            line.append(place)
            try:
                while True:
                    self.check_open(wall)
                    if not interactive:
                        self._check_budget(wall)
                    _impatient(patience, self.next_at - clock())
                    if self.busy or self._first() is not place:
                        left = None if until is None else until - time.monotonic()
                        if left is not None and left <= 0:
                            raise Busy("Liner Notes is still waiting for Wikimedia's answer to another question. "
                                       "Try again in a moment.")
                        self.cond.wait(left)
                        continue
                    delay = self._ready(interactive, interval, clock, wall) - clock()
                    if delay <= 1e-6:
                        self.busy = True
                        if not interactive:
                            self.spent += 1
                            self.why = ""
                        break
                    # Sleep with the lock released: an interactive caller
                    # arriving meanwhile goes ahead of a background one.
                    self.cond.release()
                    try:
                        sleep(delay)
                    finally:
                        self.cond.acquire()
            finally:
                line.remove(place)
                self.cond.notify_all()

    def hold(self, clock=time.monotonic, everyone: float = 0.0, background: float = 0.0,
             why: str = "") -> None:
        """Keep the next requests back: all of them, or only background ones.
        `why` explains the hold on the jobs line while it lasts."""
        with self.cond:
            now = clock()
            self.next_at = max(self.next_at, now + everyone)
            self.background_at = max(self.background_at, now + background)
            if why:
                self.why = why
            self.cond.notify_all()

    def release(self, clock=time.monotonic, everyone: float = 0.0, background: float = 0.0,
                why: str = "") -> None:
        """Give the turn back after a request (sent or not), then note the
        day's count in the store if it is due."""
        with self.cond:
            self.busy = False
            self.last_done = clock()
            self.hold(clock, max(self.floor, everyone), background, why)
        self._save(clock)

    def slow_down(self, seconds: float, wall=time.time, clock=time.monotonic) -> None:
        """Run background work at half pace for the next `seconds`."""
        with self.cond:
            self.slow_until = max(self.slow_until, wall() + seconds)
        self._save(clock, force=True)

    def pause(self, clock=time.monotonic, wall=time.time) -> tuple[str, float] | None:
        """Why background work is held back now, and until when (wall
        clock), or None if it is not. The page puts the time in words in
        the reader's own time zone."""
        with self.cond:
            if self._count(wall) >= self.ceiling:
                return (f"Today's {self.ceiling:,} background requests to Wikimedia are used up",
                        _next_day(wall()))
            wait = max(self.next_at, self.background_at) - clock()
            if self.why and wait > PAUSE_SHOWN:
                return self.why, wall() + wait
        return None

    # -- kept across restarts --------------------------------------------------

    def remember(self, store, wall=time.time) -> None:
        """Keep the day's count and the half pace in `store`'s settings, and
        pick up what an earlier run left there, within reason."""
        saved = store.setting(BUDGET_KEY, {})
        saved = saved if isinstance(saved, dict) else {}
        with self.cond:
            self.store = store
            day, spent = saved.get("day"), saved.get("spent")
            if isinstance(day, str) and isinstance(spent, int) and not isinstance(spent, bool):
                if day > self.day:
                    self.day, self.spent = day, max(0, spent)
                elif day == self.day:
                    self.spent = max(self.spent, spent)
            slow = saved.get("slow_until")
            if isinstance(slow, (int, float)) and math.isfinite(slow):
                # No longer than the longest wait plus the hour after it.
                slow = min(float(slow), wall() + MAX_CLOSED + SLOW_FOR)
                self.slow_until = max(self.slow_until, slow)
            self._saved = (self.day, self.spent, -math.inf)

    def _save(self, clock=time.monotonic, force: bool = False) -> None:
        """Write the count and the half pace to the store: when forced, or
        every SAVE_EVERY requests or SAVE_SECONDS. Never called with the
        turn held, so no request waits on the database."""
        if self.store is None:
            return
        # One save at a time, each with the newest numbers, so an older
        # count never lands after a newer one.
        with self._saving:
            now = clock()
            with self.cond:
                state = {"day": self.day, "spent": self.spent, "slow_until": self.slow_until}
                day, spent, at = self._saved
                due = force or (state["day"], state["spent"]) != (day, spent) and (
                    state["day"] != day or state["spent"] - spent >= SAVE_EVERY
                    or now - at >= SAVE_SECONDS)
            if not due:
                return
            try:
                self.store.set_setting(BUDGET_KEY, state)
            except Exception:  # a busy database must not stop requests; the count is kept here
                return
            self._saved = (state["day"], state["spent"], now)


GATE = Gate()


def user_agent(contact: str, name: str = "LinerNotes", home: str = "") -> str:
    """The User-Agent: `name` and the version, then `home` (the pressings build names its
    repository) and the operator's contact."""
    contact = (contact or "").strip()
    if not contact:
        raise ContactMissing(
            "Set a contact (an email address or a URL) under Settings before "
            "fetching from Wikipedia or Wikidata. Wikimedia asks every client "
            "for one.")
    if any(c in contact for c in "\r\n()"):
        raise ValueError("The contact must be one line without parentheses.")
    # One contact, or several joined by ";" ("User:Name; you@example.org").
    parts = [c.strip() for c in contact.split(";")]
    if len(parts) > 3 or not all(
            re.fullmatch(r"[^@\s;]+@[^@\s;]+\.[^@\s;]+", c)
            or re.fullmatch(r"https?://[^\s;]+\.[^\s;]+", c)
            or re.fullmatch(r"User:[^\s;][^;]{0,80}", c) for c in parts):
        raise ValueError("The contact should be an email address, a full web address "
                         "(https://...) or a wiki user page (User:Name), or up to three "
                         "of them separated by ';', so Wikimedia can reach you.")
    contact = "; ".join(parts)
    # The contact is the operator's: an install never adds an address or a URL of
    # its own, so each install is identified by whoever runs it. Only the pressings
    # build names its repository beside its operator's contact.
    return (f"{name}/{__version__} ({'+' + home + '; ' if home else ''}{contact}) "
            f"Python-urllib/{urllib.request.__version__}")


class Polite:
    """Serialises and paces every request this process sends to Wikimedia."""

    def __init__(self, contact: str, min_interval: float = 1.0,
                 timeout: float = 30.0, max_tries: int = 6,
                 opener=None, sleep=time.sleep, clock=time.monotonic, wall=time.time,
                 gate: Gate | None = None, name: str = "LinerNotes", home: str = ""):
        self.agent = user_agent(contact, name, home)
        self.min_interval = max(float(min_interval), MIN_INTERVAL_FLOOR)
        self.timeout = timeout
        self.max_tries = max_tries
        self._open = opener or urllib.request.urlopen
        self._sleep = sleep
        self._clock = clock
        self._wall = wall
        # Real clients share the process-wide gate; tests with a fake opener
        # get their own so they cannot slow each other down.
        self.gate = gate or (GATE if opener is None else Gate())
        self.requests = 0

    def configure(self, contact: str, min_interval: float) -> None:
        agent = user_agent(contact)
        if agent != self.agent and self.gate.reason.startswith(REFUSED):
            self.gate.closed_until = 0.0  # the fix the 403 message asked for
        self.agent = agent
        self.min_interval = max(float(min_interval), MIN_INTERVAL_FLOOR)

    def interactive(self, patience: float | None = None) -> "Interactive":
        """This client for a request a person is waiting on. With `patience`,
        a request that would wait longer than that raises ``Busy`` instead."""
        return Interactive(self, patience)

    # -- core -------------------------------------------------------------

    def _check_open(self):
        self.gate.check_open(self._wall)

    def _close(self, seconds: float, reason: str):
        self.gate.close(seconds, reason, self._wall)
        self._check_open()

    def get(self, url: str, params: dict | None = None,
            accept: str = "application/json", data: bytes | None = None,
            retry: frozenset = RETRY_STATUSES, interactive: bool = False,
            patience: float | None = None) -> tuple[bytes, dict]:
        """Fetch `url`, returning (body, headers). Retries politely."""
        if params:
            url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        headers = {"User-Agent": self.agent, "Accept": accept,
                   "Accept-Encoding": "gzip", "Api-User-Agent": self.agent}
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        action_api = "/w/api.php" in url
        query_service = urllib.parse.urlsplit(url).netloc == QUERY_SERVICE
        wait = BACKOFF
        last: Exception | None = None
        mine = 0.0  # this caller's own back-off before its next try
        for attempt in range(self.max_tries):
            # A retry sleeps out its own back-off before it joins the line,
            # so it neither holds the turn nor stands at the front of the
            # line meanwhile: a search is not kept waiting behind a page
            # read that keeps failing.
            if mine > self._clock():
                _impatient(patience, mine - self._clock())
                self._sleep(mine - self._clock())
            self.gate.acquire(interactive, self._clock, self._sleep, self._wall, patience,
                              self.min_interval)
            stop = None if interactive else getattr(_local, "stop", None)
            if stop is not None and stop.is_set():  # stopped during the wait: send nothing
                with self.gate.cond:
                    self.gate.spent = max(0, self.gate.spent - 1)  # nor count it
                self.gate.release(self._clock)
                raise Stopped()
            # The pace between requests is the gate's; these are holds on top.
            everyone, background, why = 0.0, 0.0, ""
            started = self._clock()
            try:
                req = urllib.request.Request(url, data=data, headers=headers)
                self.requests += 1
                try:
                    with self._open(req, timeout=max(self.timeout, QUERY_TIMEOUT) if query_service
                                    else self.timeout) as resp:
                        body = resp.read(MAX_BYTES + 1)
                        hdrs = {k.lower(): v for k, v in resp.headers.items()}
                    # read(n) says nothing of a connection that closed early: the length does.
                    length = hdrs.get("content-length") or ""
                    if length.isdigit() and len(body) < min(int(length), MAX_BYTES):
                        raise ConnectionError(f"got {len(body)} of {length} bytes")
                    if action_api and self._clock() - started > SLOW_REQUEST:
                        everyone = SLOW_PAUSE
                    self.gate.give_ups = 0
                    try:
                        return _decoded(body, hdrs), hdrs
                    except zlib.error as e:
                        raise WikiError(f"a garbled response for {url}") from e
                except urllib.error.HTTPError as e:
                    last = e
                    e.close()  # it holds the connection open otherwise
                    if e.code == 403:
                        self._close(CLOSED_AFTER_403,
                                    f"{REFUSED} Liner Notes (HTTP 403). Check that the contact "
                                    "on the Settings page is right.")
                    if e.code not in retry:
                        raise WikiError(f"HTTP {e.code} for {url}") from e
                    asked = e.headers.get("Retry-After") if e.headers else None
                    pause = _retry_after(asked, wait, self._wall)
                    if e.code in SLOWED_BY:
                        pause = max(pause, BACKOFF)
                        why = "Wikimedia asked for a pause"
                        self.gate.slow_down(pause + SLOW_FOR, self._wall, self._clock)
                    else:
                        why = f"Wikimedia answered HTTP {e.code}"
                    if pause > MAX_PAUSE:
                        pause = min(pause, MAX_CLOSED)
                        self._close(pause, f"Wikimedia asked Liner Notes to wait {int(pause // 60)} minutes.")
                    if asked:
                        everyone = pause  # Wikimedia's own answer binds every caller
                except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
                    last = e
                    pause = wait
                    why = "Wikimedia did not answer"
                pause += random.uniform(0, 1.0)
                # Everyone waits the documented least; background work and
                # this caller's own retry wait out the whole back-off.
                everyone = max(everyone, min(pause, BACKOFF))
                background = max(background, pause)
                mine = self._clock() + pause
                wait = min(wait * 2, 300.0)
            finally:
                if query_service:
                    # The query service allows 60 s of work a minute: rest at
                    # least as long as the query took before the next one.
                    background = max(background, QUERY_PAUSE, self._clock() - started)
                    why = why or "Giving the Wikidata query service a rest"
                self.gate.release(self._clock, everyone, background, why)
        with self.gate.cond:
            self.gate.give_ups += 1
            closing = self.gate.give_ups >= GIVE_UPS
            if closing:
                self.gate.give_ups = 0
        if closing:
            self._close(CLOSED_AFTER_FAILURES,
                        f"Wikimedia failed {GIVE_UPS} requests in a row ({last}).")
        raise WikiError(f"gave up after {self.max_tries} tries: {url}: {last}")

    def json(self, url: str, params: dict | None = None, data: dict | None = None,
             retry: frozenset = RETRY_STATUSES, interactive: bool = False,
             patience: float | None = None) -> dict:
        body = urllib.parse.urlencode(data).encode() if data else None
        params = dict(params or {})
        if interactive:
            # Manual:Maxlag: a request a person is waiting for may leave it out.
            params.pop("maxlag", None)
        for attempt in range(self.max_tries):
            raw, _ = self.get(url, params, data=body, retry=retry, interactive=interactive,
                              patience=patience)
            try:
                doc = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as e:
                raise WikiError(f"not JSON from {url}") from e
            err = doc.get("error") if isinstance(doc, dict) else None
            if err and err.get("code") == "maxlag":
                # The servers are behind; the API asks bulk clients to wait.
                self.gate.hold(self._clock, background=min(max(5.0, float(err.get("lag", 5))), 60.0),
                               why="Wikimedia's servers are behind")
                if err.get("type") == "wikibase-queryservice":
                    # Wikidata also reports the query service's lag, which
                    # exists to slow bots that edit. A read adds nothing to
                    # it, so after one wait the read goes ahead without it.
                    params.pop("maxlag", None)
                continue
            if err:
                raise WikiError(f"{err.get('code')}: {err.get('info')}")
            return doc
        raise WikiError("replication lag stayed high; try again later")


class Interactive:
    """A ``Polite`` for requests a person is waiting on: they go ahead of
    background work and send no maxlag, through the same gate."""

    def __init__(self, polite: Polite, patience: float | None = None):
        self.polite = polite
        self.patience = patience

    def get(self, url: str, params: dict | None = None, **kw) -> tuple[bytes, dict]:
        return self.polite.get(url, params, interactive=True, patience=self.patience, **kw)

    def json(self, url: str, params: dict | None = None, **kw) -> dict:
        return self.polite.json(url, params, interactive=True, patience=self.patience, **kw)


def _day(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _next_day(t: float) -> float:
    """When the local day after the one holding `t` starts."""
    d = datetime.date.fromtimestamp(t) + datetime.timedelta(days=1)
    return time.mktime((d.year, d.month, d.day, 0, 0, 0, 0, 0, -1))


def _impatient(patience: float | None, wait: float) -> None:
    if patience is not None and wait > patience:
        raise Busy(f"Wikimedia asked Liner Notes to hold off for {math.ceil(wait)} more seconds. "
                   "Try again then.")


def _decoded(body: bytes, headers: dict) -> bytes:
    if len(body) > MAX_BYTES:
        raise WikiError("response too large")
    if "gzip" in (headers.get("content-encoding") or "").lower():
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        body = d.decompress(body, MAX_BYTES + 1)
        if len(body) > MAX_BYTES or d.unconsumed_tail:
            raise WikiError("response too large")
        if not d.eof:
            raise zlib.error("cut short")
    return body


def _retry_after(value: str | None, default: float, wall=time.time) -> float:
    if not value:
        return default
    try:
        seconds = float(value)
        return min(max(seconds, 1.0), MAX_CLOSED) if math.isfinite(seconds) else default
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return default
    return min(max(when.timestamp() - wall(), 1.0), MAX_CLOSED)
