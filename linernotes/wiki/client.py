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
0.5 s), whatever the settings page changes mid-sync. A request made while a
person waits (a page opening, a pin, a search) is interactive: it goes
ahead of queued background requests, needs only the 0.5 s floor and sends
no ``maxlag``. When Wikimedia asks for a long pause, refuses the client
(403), or keeps failing, the gate closes for a while and every request,
interactive or not, raises ``Unavailable`` instead of being sent. It
refuses to run without a contact, so nothing reaches Wikimedia anonymously.
"""

from __future__ import annotations

import collections
import email.utils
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


class ContactMissing(RuntimeError):
    """Raised when a request is attempted before a contact is configured."""


class WikiError(RuntimeError):
    pass


class Unavailable(RuntimeError):
    """Wikimedia asked for a long pause, refused us, or keeps failing.

    Not a WikiError, so code that skips one bad page still stops for this."""


class Busy(Unavailable):
    """The next turn is further off than an impatient caller will wait."""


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
    after a 429 or 503); ``background_at`` binds only background work (the
    configured interval, maxlag, a full back-off). A closed gate refuses
    everyone. Background-only pacing (a slower pace while someone is using
    the app, a daily ceiling) belongs in ``_ready``.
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

    def _ready(self, interactive: bool) -> float:
        return self.next_at if interactive else max(self.next_at, self.background_at)

    def acquire(self, interactive: bool, clock=time.monotonic, sleep=time.sleep,
                wall=time.time, patience: float | None = None) -> None:
        """Wait for the turn to send one request; `release` gives it back.

        With `patience`, raise ``Busy`` instead of waiting when everyone is
        held back longer than that (a Retry-After, a back-off)."""
        place = object()
        line = self._now if interactive else self._later
        with self.cond:
            line.append(place)
            try:
                while True:
                    self.check_open(wall)
                    _impatient(patience, self.next_at - clock())
                    if self.busy or self._first() is not place:
                        self.cond.wait()
                        continue
                    delay = self._ready(interactive) - clock()
                    if delay <= 1e-6:
                        self.busy = True
                        return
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

    def hold(self, clock=time.monotonic, everyone: float = 0.0, background: float = 0.0) -> None:
        """Keep the next requests back: all of them, or only background ones."""
        with self.cond:
            now = clock()
            self.next_at = max(self.next_at, now + everyone)
            self.background_at = max(self.background_at, now + background)
            self.cond.notify_all()

    def release(self, clock=time.monotonic, everyone: float = 0.0, background: float = 0.0) -> None:
        """Give the turn back after a request (sent or not)."""
        with self.cond:
            self.busy = False
            self.hold(clock, max(self.floor, everyone), background)


GATE = Gate()


def user_agent(contact: str) -> str:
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
    # The contact is the operator's: this program never adds an address or a
    # URL of its own, so each install is identified by whoever runs it.
    return (f"LinerNotes/{__version__} ({contact}) "
            f"Python-urllib/{urllib.request.__version__}")


class Polite:
    """Serialises and paces every request this process sends to Wikimedia."""

    def __init__(self, contact: str, min_interval: float = 1.0,
                 timeout: float = 30.0, max_tries: int = 6,
                 opener=None, sleep=time.sleep, clock=time.monotonic, wall=time.time,
                 gate: Gate | None = None):
        self.agent = user_agent(contact)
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
            self.gate.acquire(interactive, self._clock, self._sleep, self._wall, patience)
            everyone, background = 0.0, self.min_interval
            try:
                req = urllib.request.Request(url, data=data, headers=headers)
                self.requests += 1
                started = self._clock()
                try:
                    with self._open(req, timeout=self.timeout) as resp:
                        body = resp.read(MAX_BYTES + 1)
                        hdrs = {k.lower(): v for k, v in resp.headers.items()}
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
                    if pause > MAX_PAUSE:
                        pause = min(pause, MAX_CLOSED)
                        self._close(pause, f"Wikimedia asked Liner Notes to wait {int(pause // 60)} minutes.")
                    if asked:
                        everyone = pause  # Wikimedia's own answer binds every caller
                except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                    last = e
                    pause = wait
                pause += random.uniform(0, 1.0)
                # Everyone waits the documented least; background work and
                # this caller's own retry wait out the whole back-off.
                everyone = max(everyone, min(pause, BACKOFF))
                background = max(background, pause)
                mine = self._clock() + pause
                wait = min(wait * 2, 300.0)
            finally:
                self.gate.release(self._clock, everyone, background)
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
                self.gate.hold(self._clock, background=min(max(5.0, float(err.get("lag", 5))), 60.0))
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
