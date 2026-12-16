"""Box art for games you don't have, from libretro-thumbnails.

libretro-thumbnails (github.com/libretro-thumbnails) keeps a repository per
system with a front cover for most commercial releases, named after the
No-Intro or Redump entry: ``Mega Man 2 (USA).png``. Liner Notes asks GitHub
for each system's list of names once (one API call), and again only when
someone refreshes the system or everything, or its catalogue was read again;
it matches the names against the system's Wikidata catalogue and keeps one
picture name per game.

A picture is fetched only when a page shows it, then kept in the data folder.
The names also say where a game came out: a game whose every name carries
(Japan) and no Western region is marked Japan-only, which Discover hides
unless you ask for it.

Every request to GitHub, here and in art.py, goes through one ``Gate``: at
most two at once, and none at all for a while after GitHub answers 429.
"""

from __future__ import annotations

import http.client
import json
import math
import posixpath
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from contextlib import contextmanager
from pathlib import Path

from . import __version__, match, systems

TREE = "https://api.github.com/repos/libretro-thumbnails/{repo}/git/trees/master:Named_Boxarts"
RAW = "https://raw.githubusercontent.com/libretro-thumbnails/{repo}/master/{path}"
MAX_BYTES = 8 * 1024 * 1024
NAMES_RETRY_DAYS = (1, 7, 30)  # a system's list of names refused once, twice, more: asked again after
AGENT = f"LinerNotes/{__version__} (+https://github.com/Deep-Cuts/liner-notes)"
SLOTS = 2  # GitHub asks for requests one after another; RetroArch makes one at a time
TIMEOUT = 30  # seconds for a request in the background
VIEW_DEADLINE = 4  # a page view gives up on GitHub this long after it began, across every name and link
SLOT_WAIT = 2  # how long a page view waits for a free slot (or a picture's lock) before showing the sleeve
RAW_HOST = "raw.githubusercontent.com"  # where pictures come from; api.github.com has the lists
BACKOFF = (60.0, 3600.0)  # a 429 without Retry-After closes the gate this long, doubling to the most

# The libretro repositories for each system, in the order to prefer a cover.
REPOS: dict[str, tuple[str, ...]] = {
    "nes": ("Nintendo_-_Nintendo_Entertainment_System",),
    "fds": ("Nintendo_-_Family_Computer_Disk_System",),
    "snes": ("Nintendo_-_Super_Nintendo_Entertainment_System",),
    "n64": ("Nintendo_-_Nintendo_64",),
    "gb": ("Nintendo_-_Game_Boy",),
    "gbc": ("Nintendo_-_Game_Boy_Color",),
    "gba": ("Nintendo_-_Game_Boy_Advance",),
    "virtualboy": ("Nintendo_-_Virtual_Boy",),
    "gamecube": ("Nintendo_-_GameCube",),
    # Wikidata files DSi games under the DS.
    "nds": ("Nintendo_-_Nintendo_DS", "Nintendo_-_Nintendo_DSi"),
    "3ds": ("Nintendo_-_Nintendo_3DS",),
    "wii": ("Nintendo_-_Wii",),
    "wiiu": ("Nintendo_-_Wii_U",),
    "megadrive": ("Sega_-_Mega_Drive_-_Genesis",),
    "mastersystem": ("Sega_-_Master_System_-_Mark_III",),
    "gamegear": ("Sega_-_Game_Gear",),
    "sg1000": ("Sega_-_SG-1000",),
    "sega32x": ("Sega_-_32X",),
    "segacd": ("Sega_-_Mega-CD_-_Sega_CD",),
    "saturn": ("Sega_-_Saturn",),
    "dreamcast": ("Sega_-_Dreamcast",),
    "psx": ("Sony_-_PlayStation",),
    "ps2": ("Sony_-_PlayStation_2",),
    "psp": ("Sony_-_PlayStation_Portable",),
    "ps3": ("Sony_-_PlayStation_3",),
    "vita": ("Sony_-_PlayStation_Vita",),
    "xbox": ("Microsoft_-_Xbox",),
    "xbox360": ("Microsoft_-_Xbox_360",),
    # Wikidata files PC Engine CD games under the PC Engine.
    "pcengine": ("NEC_-_PC_Engine_-_TurboGrafx_16", "NEC_-_PC_Engine_CD_-_TurboGrafx-CD"),
    "atari2600": ("Atari_-_2600",),
    "atari5200": ("Atari_-_5200",),
    "atari7800": ("Atari_-_7800",),
    "lynx": ("Atari_-_Lynx",),
    "jaguar": ("Atari_-_Jaguar", "Atari_-_Jaguar_CD"),
    "atari800": ("Atari_-_8-bit_Family",),
    "atarist": ("Atari_-_ST",),
    "colecovision": ("Coleco_-_ColecoVision",),
    "intellivision": ("Mattel_-_Intellivision",),
    "vectrex": ("GCE_-_Vectrex",),
    "odyssey2": ("Magnavox_-_Odyssey2", "Philips_-_Videopac"),
    "ngp": ("SNK_-_Neo_Geo_Pocket",),
    "ngpc": ("SNK_-_Neo_Geo_Pocket_Color",),
    "wonderswan": ("Bandai_-_WonderSwan",),
    "wonderswancolor": ("Bandai_-_WonderSwan_Color",),
    "neogeo": ("SNK_-_Neo_Geo",),
    "arcade": ("MAME",),
    "zxspectrum": ("Sinclair_-_ZX_Spectrum",),
    "c64": ("Commodore_-_64",),
    "amiga": ("Commodore_-_Amiga",),
    "amstradcpc": ("Amstrad_-_CPC",),
    "msx": ("Microsoft_-_MSX", "Microsoft_-_MSX2"),
    "dos": ("DOS",),
}

# Dumps that are not the game as sold.
SKIP_TAGS = {"unl", "beta", "proto", "prototype", "demo", "sample", "hack", "pirate", "aftermarket",
             "homebrew", "program", "kiosk", "debug", "bootleg", "test program"}
ASIA = {"Japan", "Asia", "Korea", "Taiwan", "China", "Hong Kong"}
PREFER = {"USA": 0, "World": 1, "Europe": 2, "Japan": 4}
GROUP_RE = re.compile(r"\(([^()]*)\)")


def parse(filename: str) -> dict | None:
    """A No-Intro style picture name as {title, regions, tags}, or None to skip it.

    TOSEC names ("Thexder (1985-12-19)(Square)(JP).png") and anything with a
    [flag] are skipped: they are dumps with dates and publishers, not releases.
    """
    stem = filename[:-4] if filename.lower().endswith(".png") else filename
    if "[" in stem or ")(" in stem:
        return None
    cut = stem.find(" (")
    if cut <= 0:
        return None
    title, rest = stem[:cut].strip(), stem[cut:]
    groups = GROUP_RE.findall(rest)
    if not groups:
        return None
    regions = [r.strip() for r in groups[0].split(",")]
    tags = [g.strip() for g in groups[1:]]
    if any(t.lower() in SKIP_TAGS or t.lower().startswith(("beta", "proto", "demo")) for t in tags):
        return None
    return {"title": title, "regions": regions, "tags": tags}


def rank(p: dict) -> tuple:
    best = min((PREFER.get(r, 3) for r in p["regions"]), default=3)
    return (best, len(p["tags"]))


class NotNow(Exception):
    """No request was made: try again later. Never remembered as a missing picture."""


class RateLimited(NotNow):
    """GitHub asked us to slow down, or did lately: no requests to that host until it opens."""


class Busy(NotNow):
    """Both slots stayed taken for longer than a page view may wait."""


class Incomplete(ConnectionError):
    """The connection closed before the whole file came."""


class Unwritable(Exception):
    """The data folder would not take a picture (no room, no permission). Not the network's fault."""


def transient(e: BaseException) -> bool:
    """A failure that says nothing about the picture: the network, a timeout, GitHub having a bad minute.
    A file system error is not one: that is ours, and saying so matters."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code >= 500 or e.code == 408
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException))


def _number(value) -> float | None:
    """A finite float, or None for anything else (a corrupt setting, a header of "nan")."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


class Gate:
    """Every request to GitHub: at most ``SLOTS`` at once, pacing for the
    background, and a stop after a 429.

    A 429 (or a 403 that says the hourly API allowance is spent) closes the
    host that said it (api.github.com and raw.githubusercontent.com count
    apart) for its Retry-After or rate-limit reset, at least a minute,
    doubling with each 429 in a row up to an hour. While a host is closed,
    every caller gets ``RateLimited`` at once and nothing reaches it.

    ``on_close(host, seconds)`` hears of each stop once; ``on_trouble(host,
    error)`` of the first network failure since the last request that worked;
    ``on_change(state)`` of anything worth keeping across a restart.
    """

    def __init__(self, slots: int = SLOTS, clock=time.monotonic, sleep=time.sleep, wall=time.time,
                 on_close=None, on_trouble=None, on_change=None):
        self._slots = threading.BoundedSemaphore(slots)
        self._lock = threading.Lock()
        self._clock = clock
        self._sleep = sleep
        self._wall = wall
        self._last = None  # when the last request began
        self._picture = None  # when the last picture's first request began
        self._until: dict[str, float] = {}  # host -> closed until, on the gate's clock
        self._wait: dict[str, float] = {}  # host -> how long its stop was when it began
        self._backoff: dict[str, float] = {}
        self._down: set[str] = set()
        self.on_close = on_close
        self.on_trouble = on_trouble
        self.on_change = on_change

    def now(self) -> float:
        return self._clock()

    def sleep(self, seconds: float) -> None:
        self._sleep(seconds)

    def closed(self, host: str | None = None) -> float:
        """Seconds until the host opens again (the longest of any host when None); 0 when open.
        A URL with no host ("") has no stop."""
        with self._lock:
            hosts = list(self._until) if host is None else [host]
            return max([0.0] + [self._until.get(h, 0.0) - self._clock() for h in hosts])

    def state(self) -> dict:
        """What to keep across a restart: each stop still running (its end as wall-clock time, and
        how long it was), and each host's backoff."""
        with self._lock:
            now, wall = self._clock(), self._wall()
            out = {}
            for h in sorted(set(self._until) | set(self._backoff)):
                out[h] = {"backoff": self._backoff.get(h, BACKOFF[0])}
                left = self._until.get(h, 0.0) - now
                if left > 0:
                    out[h].update(until=wall + left, wait=self._wait.get(h, left))
            return out

    def restore(self, state) -> None:
        """Take back what ``state`` kept. A stop never comes back longer than it first was, so a
        clock that is wrong after a restart can't close GitHub for longer than GitHub asked."""
        if not isinstance(state, dict):
            return
        with self._lock:
            now, wall = self._clock(), self._wall()
            for host, v in state.items():
                if not isinstance(host, str) or not isinstance(v, dict):
                    continue
                backoff = _number(v.get("backoff"))
                if backoff is not None:
                    self._backoff[host] = min(max(backoff, BACKOFF[0]), BACKOFF[1])
                until, wait = _number(v.get("until")), _number(v.get("wait"))
                if until is None or wait is None or wait <= 0 or until <= wall:
                    continue
                self._until[host] = now + min(until - wall, wait)
                self._wait[host] = wait

    def pace(self, seconds: float) -> None:
        """Wait until `seconds` after the last picture began (see ``turn``), holding nothing."""
        with self._lock:
            wait = self._picture + seconds - self._clock() if seconds and self._picture is not None else 0.0
        if wait > 0:
            self._sleep(wait)

    def left(self, timeout: float | None, deadline: float | None) -> float | None:
        """How long a caller may still wait: `timeout`, cut to what is left before `deadline` (on
        this gate's clock). ``Busy`` once the deadline has passed."""
        if deadline is None:
            return timeout
        left = deadline - self._clock()
        if left <= 0:
            raise Busy()
        return left if timeout is None else min(timeout, left)

    @contextmanager
    def turn(self, url: str, pace: float = 0.0, floor: float = 0.0, timeout: float | None = None,
             deadline: float | None = None):
        """One request to `url`.

        ``pace``: this request starts a picture; wait until that long after
        the last picture began. ``floor``: wait until that long after the
        last request began. ``timeout``: give up on a slot after this long
        (``Busy``). ``deadline``: give up at this time on the gate's clock."""
        host = urllib.parse.urlsplit(url).hostname or ""
        if self.closed(host):
            raise RateLimited()
        with self._lock:
            now = self._clock()
            wait = 0.0
            if pace and self._picture is not None:
                wait = max(wait, self._picture + pace - now)
            if floor and self._last is not None:
                wait = max(wait, self._last + floor - now)
        if wait > 0:
            self._sleep(wait)
        if not self._slots.acquire(timeout=self.left(timeout, deadline)):
            raise Busy()
        try:
            if self.closed(host):
                raise RateLimited()
            with self._lock:
                self._last = self._clock()
                if pace:
                    self._picture = self._last
            yield host
        finally:
            self._slots.release()

    def get(self, fetch, url: str, pace: float = 0.0, floor: float = 0.0, timeout: float | None = None,
            deadline: float | None = None):
        with self.turn(url, pace, floor, timeout, deadline) as host:
            try:
                data = fetch(url)
            except urllib.error.HTTPError as e:
                if limited(e):
                    self.close(host, e.headers)
                    raise RateLimited() from e
                self._trouble(host, e)
                raise
            except Exception as e:
                self._trouble(host, e)
                raise
        with self._lock:
            self._down.discard(host)
            reset = self._backoff.pop(host, BACKOFF[0]) != BACKOFF[0]
        if reset and self.on_change:
            self.on_change(self.state())
        return data

    def _trouble(self, host: str, e: Exception) -> None:
        if not transient(e):
            if isinstance(e, urllib.error.HTTPError):
                with self._lock:
                    self._down.discard(host)  # a 404 is an answer: GitHub is back
            return
        with self._lock:
            first = host not in self._down
            self._down.add(host)
        if first and self.on_trouble:
            self.on_trouble(host, e)

    def close(self, host: str, headers=None) -> None:
        headers = headers or {}
        wait = _number(headers.get("Retry-After") or 0) or 0.0
        reset = _number(headers.get("X-RateLimit-Reset") or 0)
        if reset:
            wait = max(wait, reset - self._wall())
        with self._lock:
            now = self._clock()
            if self._until.get(host, 0.0) > now:
                return  # another request in flight already closed it
            backoff = self._backoff.get(host, BACKOFF[0])
            if not math.isfinite(backoff):
                backoff = BACKOFF[0]
            wait = min(max(wait, backoff), 24 * 3600)
            self._backoff[host] = min(backoff * 2, BACKOFF[1])
            self._until[host] = now + wait
            self._wait[host] = wait
        if self.on_close:
            self.on_close(host, wait)
        if self.on_change:
            self.on_change(self.state())


def limited(e: urllib.error.HTTPError) -> bool:
    """GitHub's answer for too many requests: 429, or 403 once the API allowance is spent."""
    if e.code == 429:
        return True
    return e.code == 403 and str((e.headers or {}).get("X-RateLimit-Remaining", "")) == "0"


GATE = Gate()  # for callers that don't bring their own; the service keeps one of its own


def fetch_json(url: str, timeout: float = TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def fetch_bytes(url: str, timeout: float = TIMEOUT) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(MAX_BYTES + 1)
        length = r.headers.get("Content-Length")
    if len(data) > MAX_BYTES:
        raise ValueError("picture too large")
    if length and length.isdigit() and len(data) < int(length):
        raise Incomplete(f"got {len(data)} of {length} bytes")
    return data


IEND = b"\0\0\0\0IEND\xaeB`\x82"  # the closing chunk, whole: no data, so its length and CRC never change


def is_png(data: bytes | None) -> bool:
    """A whole PNG: the signature at the start and the closing IEND chunk after it. Bytes after
    IEND (some tools append a comment or a second file) don't matter."""
    return bool(data) and data.startswith(b"\x89PNG\r\n\x1a\n") and data.find(IEND, 8) != -1


def names(repo: str, fetch=fetch_json, gate: Gate | None = None) -> list[str]:
    doc = (gate or GATE).get(fetch, TREE.format(repo=repo))
    return [t["path"] for t in doc.get("tree", []) if t.get("type") == "blob" and t["path"].endswith(".png")]


# -- the picture-name index ----------------------------------------------------------------------
# A pressing carries which names each repository has (art_names, docs/design/shared-data.md
# section 9): where it does, no tree is listed and no name it lacks is asked for.

def indexed(store, repo: str) -> bool:
    """Whether the repository's picture names are in the index."""
    return bool(store.one("SELECT 1 AS x FROM art_names_state WHERE repo = ?", (repo,)))


def indexed_names(store, repo: str, kind: str = "box") -> list[str] | None:
    """The repository's names of a kind ("box": Named_Boxarts), as ``names`` lists them, from the
    index; None when the index doesn't hold the repository."""
    if not indexed(store, repo):
        return None
    return [r["name"] for r in store.all("SELECT name FROM art_names WHERE repo = ? AND kind = ? ORDER BY name",
                                         (repo, kind))]


def file_for(store, repo: str, kind: str, name: str) -> str | None:
    """The file to ask GitHub for to get a picture name: the name, or the file its link leads to.
    None when the index holds the repository and lacks the name: no request would find it."""
    if not indexed(store, repo):
        return name
    row = store.one("SELECT target FROM art_names WHERE repo = ? AND kind = ? AND name = ?", (repo, kind, name))
    return None if row is None else (row["target"] or name)


REGIONS = ("Japan", "USA", "Europe")  # the covers around the world a game page sets side by side


def assign(catalog: list[dict], listing: list[tuple[str, str]]) -> dict[str, dict]:
    """Pick a picture per catalogue game: {qid: {repo, name, japan, regions}}, regions the best
    picture for each of REGIONS that has one, ``{region: (repo, name)}``, kept only when they are
    two pictures or more.

    `listing` is (repo, filename) pairs, best repository first.
    """
    index = match.Index(catalog)
    found: dict[str, list] = {}
    for order, (repo, filename) in enumerate(listing):
        p = parse(filename)
        if not p:
            continue
        item, _ = index.match({"name": p["title"], "path": filename})
        if item:
            found.setdefault(item["qid"], []).append((rank(p), order, repo, filename, p["regions"]))
    out = {}
    for qid, hits in found.items():
        hits.sort()
        regions = {r for h in hits for r in h[4]}
        around = {}
        for region in REGIONS:
            best = next((h for h in hits if region in h[4]), None)
            if best:
                around[region] = (best[2], best[3])
        out[qid] = {"repo": hits[0][2], "name": hits[0][3],
                    "japan": "Japan" in regions and regions <= ASIA,
                    "regions": around if len({v for v in around.values()}) >= 2 else {}}
    return out


def refresh(store, system_id: str, fetch=fetch_json, force: bool = False,
            gate: Gate | None = None, since: float | None = None) -> int | None:
    """Read the system's picture names: never read, read before its catalogue was, or (a
    refresh, `since`) read before the refresh began. `force` reads them whatever. A list that
    failed is not asked for again until its wait is over (``_names_failure``), unless a refresh
    asks."""
    repos = REPOS.get(system_id)
    if not repos:
        return None
    state = store.one("SELECT * FROM boxart_state WHERE system=?", (system_id,))
    cat_state = store.one("SELECT fetched_at FROM catalog_state WHERE system=?", (system_id,))
    if not cat_state:
        return None  # nothing to match against yet
    # A list that failed lately waits its turn; a refresh (`since`) asks again: someone asked for it.
    if not force and (not _names_due(state, cat_state, since)
                      or (since is None and _names_failed(store, system_id))):
        return state["count"] if state else None
    listing = []
    try:
        for repo in repos:
            known = indexed_names(store, repo)
            if known is not None:  # a pressing's index: no request
                listing += [(repo, n) for n in known]
                continue
            try:
                listing += [(repo, n) for n in names(repo, fetch, gate)]
            except urllib.error.HTTPError as e:
                if e.code != 404 or repo == repos[0]:
                    raise
                # A second repository with no box art yet (Atari_-_Jaguar_CD): the first one still counts.
    except NotNow:
        raise  # a 429's stop is the gate's to keep, per host
    except Exception as e:
        _names_failure(store, system_id, e)
        raise
    store.run("DELETE FROM wiki_failures WHERE kind = ? AND key = ?", (NAMES_FAILED, system_id))
    catalog = [{"qid": r["qid"], "names": json.loads(r["aliases"]), "year": r["year"], "enwiki": r["enwiki"]}
               for r in store.all("SELECT qid, aliases, year, enwiki FROM catalog WHERE system=?", (system_id,))]
    picked = assign(catalog, listing)
    with store._write_lock, store.connect() as db:
        db.execute("DELETE FROM boxart WHERE system=?", (system_id,))
        db.executemany("INSERT INTO boxart(system, qid, repo, name, japan) VALUES(?,?,?,?,?)",
                       [(system_id, q, v["repo"], v["name"], int(v["japan"])) for q, v in picked.items()])
        db.execute("DELETE FROM boxart_regions WHERE system=?", (system_id,))
        db.executemany("INSERT INTO boxart_regions(system, qid, region, repo, name) VALUES(?,?,?,?,?)",
                       [(system_id, q, r, repo, name) for q, v in picked.items()
                        for r, (repo, name) in v.get("regions", {}).items()])
        db.execute("INSERT OR REPLACE INTO boxart_state(system, fetched_at, count) VALUES(?,?,?)",
                   (system_id, time.time(), len(picked)))
    return len(picked)


NAMES_FAILED = "boxart names"  # the wiki_failures kind for a system's list of names that failed


def _names_failed(store, system_id: str) -> bool:
    row = store.one("SELECT retry_at FROM wiki_failures WHERE kind = ? AND key = ?", (NAMES_FAILED, system_id))
    return bool(row) and row["retry_at"] > time.time()


def _names_failure(store, system_id: str, e: Exception) -> None:
    """Remember a list of names that failed, as a picture's failure is remembered (art._failed):
    trouble that passes waits ten minutes, doubling with each failure in a row up to a day; a
    refusal waits a day, then a week, then a month."""
    row = store.one("SELECT tries FROM wiki_failures WHERE kind = ? AND key = ?", (NAMES_FAILED, system_id))
    tries = (row["tries"] if row else 0) + 1
    if transient(e):
        wait = min(RETRY_SOON * 2 ** (tries - 1), 86400)
    else:
        wait = NAMES_RETRY_DAYS[min(tries, len(NAMES_RETRY_DAYS)) - 1] * 86400
    store.run("INSERT OR REPLACE INTO wiki_failures(kind, key, tries, retry_at, error) VALUES(?,?,?,?,?)",
              (NAMES_FAILED, system_id, tries, time.time() + wait, str(e)[:300] or type(e).__name__))


def _names_due(state: dict | None, cat_state: dict, since: float | None = None) -> bool:
    return not state or state["fetched_at"] < cat_state["fetched_at"] \
        or (since is not None and state["fetched_at"] < since)


def names_due(store, system_id: str) -> bool:
    """Whether ``refresh`` would ask GitHub for the system's picture names: it has a catalogue to
    match them against, they were never read or were read before it, and no failure is
    remembered."""
    if not REPOS.get(system_id):
        return False
    cat_state = store.one("SELECT fetched_at FROM catalog_state WHERE system=?", (system_id,))
    if not cat_state or _names_failed(store, system_id):
        return False
    return _names_due(store.one("SELECT * FROM boxart_state WHERE system=?", (system_id,)), cat_state)


def version(name: str | None) -> str:
    return format(zlib.crc32((name or "").encode()), "08x") if name else ""


RETRY_SOON = 600  # a picture that failed for a reason that passes is asked for again after this long
_locks: dict[str, list] = {}  # name -> [lock, holders]; an entry goes once nobody holds or waits for it
_locks_guard = threading.Lock()


@contextmanager
def lock(name: str, timeout: float | None = None):
    """One lock per name (a picture's file), so two views of it make one request. ``Busy`` when
    it isn't free within `timeout` seconds (None waits as long as it takes)."""
    with _locks_guard:
        entry = _locks.setdefault(name, [threading.Lock(), 0])
        entry[1] += 1
    try:
        if not entry[0].acquire(timeout=-1 if timeout is None else max(timeout, 0.0)):
            raise Busy()
        try:
            yield
        finally:
            entry[0].release()
    finally:
        with _locks_guard:
            entry[1] -= 1
            if not entry[1]:
                _locks.pop(name, None)


def save(path: Path, data: bytes) -> None:
    """Write a picture whole or not at all. ``Unwritable`` when the folder won't take it."""
    tmp = path.with_suffix(f".{threading.get_ident()}.part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        tmp.replace(path)
    except OSError as e:
        raise Unwritable(f"{path.parent}: {e.strerror or e}") from e
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _fresh(marker: Path, seconds: float) -> bool:
    try:
        return time.time() - marker.stat().st_mtime < seconds
    except OSError:
        return False


def _mark(marker: Path) -> None:
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
    except OSError:
        pass  # a folder that takes nothing; save() says so


def _cover(store, cache_dir: Path, system_id: str, qid: str, region: str | None = None) -> tuple[Path | None, dict | None]:
    """``cover_path``, and the name's row; with `region`, its cover there (``regions``)."""
    if region:
        row = store.one("SELECT repo, name FROM boxart_regions WHERE system=? AND qid=? AND region=?", (system_id, qid, region))
        path = cover_at(cache_dir, system_id, f"{qid}-{region.lower()}", row["name"]) if row else None
    else:
        row = store.one("SELECT repo, name FROM boxart WHERE system=? AND qid=?", (system_id, qid))
        path = cover_at(cache_dir, system_id, qid, row["name"]) if row else None
    return (path, row) if path else (None, None)


def regions(store, system_id: str, qid: str) -> list[dict]:
    """The covers a game had around the world, when they differ: ``[{region, title}]`` in REGIONS'
    order, title as the picture's name gives it ("Rockman 2: Dr. Wily no Nazo"); [] for one cover."""
    rows = {r["region"]: r["name"] for r in store.all("SELECT region, name FROM boxart_regions WHERE system=? AND qid=?",
                                                         (system_id, qid))}
    out = []
    for region in REGIONS:
        if region in rows:
            p = parse(rows[region]) or {"title": rows[region][:-4]}
            out.append({"region": region, "title": p["title"].replace(" - ", ": ")})
    return out if len(out) >= 2 else []


def cover_at(cache_dir: Path, system_id: str, qid: str, name: str) -> Path | None:
    """``cover_path`` for a libretro name already read from ``boxart``: for callers that read many."""
    if systems.get(system_id) is None:
        return None
    return cache_dir / system_id / f"{qid}-{version(name)}.png"


def cover_path(store, cache_dir: Path, system_id: str, qid: str) -> Path | None:
    """Where ``image`` keeps the cover for a catalogue game in `cache_dir`, whether it is there yet or
    not; None when libretro has no name for it. Asks nothing of GitHub."""
    return _cover(store, cache_dir, system_id, qid)[0]


def cover_settled(store, cache_dir: Path, system_id: str, qid: str) -> bool:
    """Nothing to fetch for this cover: it is here, libretro has no name for it, GitHub lacked or
    refused it (until a refresh forgets that), or a passing failure is recent (``image`` would
    return at once). Asks nothing of GitHub."""
    path = cover_path(store, cache_dir, system_id, qid)
    return path is None or path.is_file() or path.with_suffix(".miss").is_file() \
        or _fresh(path.with_suffix(".err"), RETRY_SOON)


def image(store, cache_dir: Path, system_id: str, qid: str, fetch=fetch_bytes,
          gate: Gate | None = None, timeout: float | None = None, deadline: float | None = None,
          pace: float = 0.0, floor: float = 0.0, region: str | None = None) -> Path | None:
    """The cover for a catalogue game, fetched once and kept in `cache_dir`.

    A cover GitHub lacks or refuses is remembered until a refresh forgets it
    (a ``.miss`` file; ``forget_misses``), one that failed for a passing reason (the network, a timeout, a 5xx, a file
    cut short, a folder that wouldn't take it) for ten minutes (``.err``). Raises
    ``NotNow`` (a 429 pause, no free slot or lock within `timeout`, past `deadline`),
    which is not remembered, and ``Unwritable``. `pace` and `floor` space a background
    fetch as ``follow`` does; a cover already here waits for neither. With `region`, the
    game's cover there (``regions``)."""
    path, row = _cover(store, cache_dir, system_id, qid, region)
    if path is None:
        return None
    gate = gate or GATE
    miss, err = path.with_suffix(".miss"), path.with_suffix(".err")
    if path.is_file():
        return path
    if miss.is_file() or _fresh(err, RETRY_SOON):
        return None
    with lock(str(path), gate.left(timeout, deadline)):
        if path.is_file():
            return path
        file = file_for(store, row["repo"], "box", row["name"])
        if file is None:
            _mark(miss)  # the index says libretro has no such name
            return None
        try:
            data = follow(row["repo"], "Named_Boxarts/" + file, fetch, gate, pace, floor, timeout=timeout,
                          deadline=deadline)
        except NotNow:
            raise
        except Exception as e:
            # Passing trouble is tried again soon; a cover over 8 MB or a refusal is as good as none.
            _mark(err if transient(e) else miss)
            raise
        if data and data.startswith(b"\x89PNG") and not is_png(data):
            _mark(err)  # cut short with nothing to say how long it was: likely the connection, not the file
            return None
        if not is_png(data):
            _mark(miss)  # none, or not a picture: remembered, so every view doesn't ask again
            return None
        try:
            save(path, data)
        except Unwritable:
            _mark(err)
            raise
        miss.unlink(missing_ok=True)
        err.unlink(missing_ok=True)
    return path


def forget_misses(cache_dir: Path, system_id: str | None = None, qid: str | None = None,
                  before: float | None = None) -> int:
    """A refresh: forget the covers GitHub lacked (``.miss``) and those waiting after a failure
    (``.err``), for one game, a system, or every system, so they are asked for on the next view.
    Covers here stay. Only notes older than `before` (when a refresh began). Returns how many."""
    folders = [cache_dir / system_id] if system_id else [p for p in cache_dir.glob("*") if p.is_dir()]
    n = 0
    for folder in folders:
        for note in [*folder.glob(f"{qid or ''}*.miss"), *folder.glob(f"{qid or ''}*.err")]:
            if qid and not note.name.startswith(f"{qid}-"):
                continue  # Q12 is not Q123
            try:
                if before is not None and note.stat().st_mtime >= before:
                    continue
                note.unlink()
                n += 1
            except OSError:
                continue
    return n


def follow(repo: str, rel: str, fetch, gate: Gate | None = None, pace: float = 0.0,
           floor: float = 0.0, timeout: float | None = None, deadline: float | None = None) -> bytes | None:
    """A file from the repository, through up to three git symlinks.

    raw.githubusercontent.com serves a symlink as a short text file holding the
    target's path, relative to the link's folder: "Final Fantasy VII (USA) (Disc 1).png"
    holds "Final Fantasy VII (USA).png". None when GitHub has no such file.
    ``pace`` goes to the first request only (it starts a picture), ``floor``,
    ``timeout`` and ``deadline`` to each (see ``Gate.turn``).
    """
    for hop in range(4):
        try:
            data = (gate or GATE).get(fetch, RAW.format(repo=repo, path=urllib.parse.quote(rel)),
                                      pace if hop == 0 else 0.0, floor, timeout, deadline)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        if data.startswith(b"\x89PNG") or len(data) > 512:
            return data
        target = data.decode("utf-8", "replace").strip()
        rel = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target))
        if not target or rel.startswith(("../", "/")) or rel == "..":
            return None  # not a link inside the repository
    return None
