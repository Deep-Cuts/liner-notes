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
at least ``min_interval`` seconds apart (never less than 0.5 s), whatever
the settings page changes mid-sync. When Wikimedia asks for a long pause,
refuses the client (403), or keeps failing, the gate closes for a while
and requests raise ``Unavailable`` instead of being sent. It refuses to run
without a contact, so nothing reaches Wikimedia anonymously.
"""

from __future__ import annotations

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
MAX_CLOSED = 6 * 3600.0  # never stay quiet longer than this on one answer
REFUSED = "Wikimedia refused"
GIVE_UPS = 3  # requests in a row that fail after every retry close the gate
CLOSED_AFTER_FAILURES = 3600.0
CLOSED_AFTER_403 = 6 * 3600.0


class ContactMissing(RuntimeError):
    """Raised when a request is attempted before a contact is configured."""


class WikiError(RuntimeError):
    pass


class Unavailable(RuntimeError):
    """Wikimedia asked for a long pause, refused us, or keeps failing.

    Not a WikiError, so code that skips one bad page still stops for this."""


class Gate:
    """Pacing shared by every client in a process."""

    def __init__(self):
        self.lock = threading.RLock()
        self.next_at = 0.0  # monotonic clock
        self.closed_until = 0.0  # wall clock
        self.reason = ""
        self.give_ups = 0

    def close(self, seconds: float, reason: str, wall=time.time):
        self.closed_until = max(self.closed_until, wall() + seconds)
        self.reason = reason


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

    # -- core -------------------------------------------------------------

    def _wait_turn(self):
        now = self._clock()
        if now < self.gate.next_at:
            self._sleep(self.gate.next_at - now)

    def _hold(self, seconds: float):
        self.gate.next_at = max(self.gate.next_at, self._clock() + seconds)

    def _check_open(self):
        left = self.gate.closed_until - self._wall()
        if left > 0:
            until = time.strftime("%H:%M", time.localtime(self.gate.closed_until))
            raise Unavailable(f"{self.gate.reason} Liner Notes will not ask again until {until}.")

    def _close(self, seconds: float, reason: str):
        self.gate.close(seconds, reason, self._wall)
        self._check_open()

    def get(self, url: str, params: dict | None = None,
            accept: str = "application/json", data: bytes | None = None,
            retry: frozenset = RETRY_STATUSES) -> tuple[bytes, dict]:
        """Fetch `url`, returning (body, headers). Retries politely."""
        if params:
            url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        headers = {"User-Agent": self.agent, "Accept": accept,
                   "Accept-Encoding": "gzip", "Api-User-Agent": self.agent}
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        action_api = "/w/api.php" in url
        wait = 5.0
        last: Exception | None = None
        with self.gate.lock:
            self._check_open()
            for attempt in range(self.max_tries):
                self._wait_turn()
                req = urllib.request.Request(url, data=data, headers=headers)
                self.requests += 1
                started = self._clock()
                try:
                    with self._open(req, timeout=self.timeout) as resp:
                        body = resp.read(MAX_BYTES + 1)
                        hdrs = {k.lower(): v for k, v in resp.headers.items()}
                    took = self._clock() - started
                    self._hold(SLOW_PAUSE if action_api and took > SLOW_REQUEST else self.min_interval)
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
                        self._hold(self.min_interval)
                        raise WikiError(f"HTTP {e.code} for {url}") from e
                    pause = _retry_after(e.headers.get("Retry-After") if e.headers else None,
                                         wait, self._wall)
                    if pause > MAX_PAUSE:
                        pause = min(pause, MAX_CLOSED)
                        self._close(pause, f"Wikimedia asked Liner Notes to wait {int(pause // 60)} minutes.")
                except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                    last = e
                    pause = wait
                self._hold(pause + random.uniform(0, 1.0))
                wait = min(wait * 2, 300.0)
            self.gate.give_ups += 1
            if self.gate.give_ups >= GIVE_UPS:
                self.gate.give_ups = 0
                self._close(CLOSED_AFTER_FAILURES,
                            f"Wikimedia failed {GIVE_UPS} requests in a row ({last}).")
            raise WikiError(f"gave up after {self.max_tries} tries: {url}: {last}")

    def json(self, url: str, params: dict | None = None, data: dict | None = None,
             retry: frozenset = RETRY_STATUSES) -> dict:
        body = urllib.parse.urlencode(data).encode() if data else None
        params = dict(params or {})
        for attempt in range(self.max_tries):
            raw, _ = self.get(url, params, data=body, retry=retry)
            try:
                doc = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as e:
                raise WikiError(f"not JSON from {url}") from e
            err = doc.get("error") if isinstance(doc, dict) else None
            if err and err.get("code") == "maxlag":
                # The servers are behind; the API asks bulk clients to wait.
                with self.gate.lock:
                    self._hold(min(max(5.0, float(err.get("lag", 5))), 60.0))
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
