"""A polite HTTP client for Wikimedia sites.

Wikimedia asks every automated client to (see the README's "Being a good
guest" section):

- send a User-Agent that names the client and gives a way to contact its
  operator; without one a client is held to 10 requests a minute, and a
  generic one ("Python-urllib") is refused;
- keep to 3 or fewer requests at a time, and back off on 429 and 503,
  honouring Retry-After;
- pass ``maxlag`` to the Action API so bulk readers yield when the
  database replicas are behind.

This client sends one request at a time across the whole process, waits at
least ``min_interval`` seconds between requests (never less than 0.5 s), and
retries 429, 503 and network errors with growing waits. It refuses to run
without a contact, so nothing reaches Wikimedia anonymously.
"""

from __future__ import annotations

import json
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .. import __version__

MIN_INTERVAL_FLOOR = 0.5
RETRY_STATUSES = {429, 500, 502, 503, 504}


class ContactMissing(RuntimeError):
    """Raised when a request is attempted before a contact is configured."""


class WikiError(RuntimeError):
    pass


def user_agent(contact: str) -> str:
    contact = (contact or "").strip()
    if not contact:
        raise ContactMissing(
            "Set a contact (an email address or a URL) under Settings before "
            "fetching from Wikipedia or Wikidata. Wikimedia asks every client "
            "for one.")
    if any(c in contact for c in "\r\n()"):
        raise ValueError("The contact must be one line without parentheses.")
    # The contact is the operator's: this program never adds an address or a
    # URL of its own, so each install is identified by whoever runs it.
    return (f"LinerNotes/{__version__} ({contact}) "
            f"Python-urllib/{urllib.request.__version__}")


class Polite:
    """Serialises and paces every request this process sends to Wikimedia."""

    def __init__(self, contact: str, min_interval: float = 1.0,
                 timeout: float = 30.0, max_tries: int = 6,
                 opener=None, sleep=time.sleep, clock=time.monotonic):
        self.agent = user_agent(contact)
        self.min_interval = max(float(min_interval), MIN_INTERVAL_FLOOR)
        self.timeout = timeout
        self.max_tries = max_tries
        self._open = opener or urllib.request.urlopen
        self._sleep = sleep
        self._clock = clock
        self._lock = threading.Lock()
        self._next_at = 0.0
        self.requests = 0

    # -- core -------------------------------------------------------------

    def _wait_turn(self):
        now = self._clock()
        if now < self._next_at:
            self._sleep(self._next_at - now)

    def _hold(self, seconds: float):
        self._next_at = max(self._next_at, self._clock() + seconds)

    def get(self, url: str, params: dict | None = None,
            accept: str = "application/json", data: bytes | None = None) -> tuple[bytes, dict]:
        """Fetch `url`, returning (body, headers). Retries politely."""
        if params:
            url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        headers = {"User-Agent": self.agent, "Accept": accept,
                   "Accept-Encoding": "identity", "Api-User-Agent": self.agent}
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        wait = 5.0
        last: Exception | None = None
        with self._lock:
            for attempt in range(self.max_tries):
                self._wait_turn()
                req = urllib.request.Request(url, data=data, headers=headers)
                self.requests += 1
                try:
                    with self._open(req, timeout=self.timeout) as resp:
                        body = resp.read()
                        hdrs = {k.lower(): v for k, v in resp.headers.items()}
                    self._hold(self.min_interval)
                    return body, hdrs
                except urllib.error.HTTPError as e:
                    last = e
                    if e.code not in RETRY_STATUSES:
                        self._hold(self.min_interval)
                        raise WikiError(f"HTTP {e.code} for {url}") from e
                    pause = _retry_after(e.headers.get("Retry-After"), wait)
                except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                    last = e
                    pause = wait
                pause = min(pause, 600.0) + random.uniform(0, 1.0)
                self._hold(pause)
                wait = min(wait * 2, 300.0)
            raise WikiError(f"gave up after {self.max_tries} tries: {url}: {last}")

    def json(self, url: str, params: dict | None = None, data: dict | None = None) -> dict:
        body = urllib.parse.urlencode(data).encode() if data else None
        params = dict(params or {})
        for attempt in range(self.max_tries):
            raw, _ = self.get(url, params, data=body)
            doc = json.loads(raw.decode("utf-8"))
            err = doc.get("error") if isinstance(doc, dict) else None
            if err and err.get("code") == "maxlag":
                # The servers are behind; the API asks bulk clients to wait.
                with self._lock:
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


def _retry_after(value: str | None, default: float) -> float:
    if not value:
        return default
    try:
        return max(float(value), 1.0)
    except ValueError:
        return default
