"""Box art for games you don't have, from libretro-thumbnails.

libretro-thumbnails (github.com/libretro-thumbnails) keeps a repository per
system with a front cover for most commercial releases, named after the
No-Intro or Redump entry: ``Mega Man 2 (USA).png``. Liner Notes asks GitHub
once a month for each system's list of names (one API call), matches the names
against the system's Wikidata catalogue, and keeps one picture name per game.

A picture is fetched only when a page shows it, then kept in the data folder.
The names also say where a game came out: a game whose every name carries
(Japan) and no Western region is marked Japan-only, which Discover hides
unless you ask for it.

Every request to GitHub, here and in art.py, goes through one ``Gate``: at
most two at once, and none at all for a while after GitHub answers 429.
"""

from __future__ import annotations

import json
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
DAYS = 30
MAX_BYTES = 8 * 1024 * 1024
MISS_DAYS = 30  # a picture GitHub doesn't have is asked for again after this long
AGENT = f"LinerNotes/{__version__} (+https://github.com/NathanielInman/liner-notes)"
SLOTS = 2  # GitHub asks for requests one after another; RetroArch makes one at a time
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


class RateLimited(Exception):
    """GitHub asked us to slow down, or did lately: no requests until the gate opens."""


class Gate:
    """Every request to GitHub: at most ``SLOTS`` at once, an optional pause
    between a caller's requests, and a stop after a 429.

    A 429 (or a 403 that says the hourly API allowance is spent) closes the
    gate for its Retry-After or rate-limit reset, at least a minute, doubling
    with each 429 in a row up to an hour. While closed, every caller gets
    ``RateLimited`` at once and nothing reaches GitHub.
    """

    def __init__(self, slots: int = SLOTS, clock=time.monotonic, sleep=time.sleep, on_close=None):
        self._slots = threading.BoundedSemaphore(slots)
        self._lock = threading.Lock()
        self._clock = clock
        self._sleep = sleep
        self._last = None
        self._backoff = BACKOFF[0]
        self.closed_until = 0.0  # on the gate's clock
        self.on_close = on_close  # called with the seconds it stays closed

    def closed(self) -> float:
        """Seconds until the gate opens again; 0 when open."""
        return max(0.0, self.closed_until - self._clock())

    @contextmanager
    def turn(self, pace: float = 0.0):
        """One request. ``pace`` waits until that long after the last request began."""
        if self.closed():
            raise RateLimited()
        if pace:
            with self._lock:
                wait = 0.0 if self._last is None else self._last + pace - self._clock()
            if wait > 0:
                self._sleep(wait)
        with self._slots:
            if self.closed():
                raise RateLimited()
            with self._lock:
                self._last = self._clock()
            yield

    def get(self, fetch, url: str, pace: float = 0.0):
        with self.turn(pace):
            try:
                data = fetch(url)
            except urllib.error.HTTPError as e:
                if limited(e):
                    self.close(e.headers)
                    raise RateLimited() from e
                raise
        with self._lock:
            self._backoff = BACKOFF[0]
        return data

    def close(self, headers=None) -> None:
        headers = headers or {}
        wait = 0.0
        try:
            wait = float(headers.get("Retry-After") or 0)
        except (TypeError, ValueError):
            pass
        try:
            reset = float(headers.get("X-RateLimit-Reset") or 0)
            wait = max(wait, reset - time.time()) if reset else wait
        except (TypeError, ValueError):
            pass
        with self._lock:
            wait = min(max(wait, self._backoff), 24 * 3600)
            self._backoff = min(self._backoff * 2, BACKOFF[1])
            self.closed_until = self._clock() + wait
        if self.on_close:
            self.on_close(wait)


def limited(e: urllib.error.HTTPError) -> bool:
    """GitHub's answer for too many requests: 429, or 403 once the API allowance is spent."""
    if e.code == 429:
        return True
    return e.code == 403 and str((e.headers or {}).get("X-RateLimit-Remaining", "")) == "0"


GATE = Gate()  # for callers that don't bring their own; the service keeps one of its own


def fetch_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("picture too large")
    return data


def names(repo: str, fetch=fetch_json, gate: Gate | None = None) -> list[str]:
    doc = (gate or GATE).get(fetch, TREE.format(repo=repo))
    return [t["path"] for t in doc.get("tree", []) if t.get("type") == "blob" and t["path"].endswith(".png")]


def assign(catalog: list[dict], listing: list[tuple[str, str]]) -> dict[str, dict]:
    """Pick a picture per catalogue game: {qid: {repo, name, japan}}.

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
        out[qid] = {"repo": hits[0][2], "name": hits[0][3],
                    "japan": "Japan" in regions and regions <= ASIA}
    return out


def refresh(store, system_id: str, fetch=fetch_json, force: bool = False,
            gate: Gate | None = None) -> int | None:
    """Read the system's picture names again when they are a month old."""
    repos = REPOS.get(system_id)
    if not repos:
        return None
    state = store.one("SELECT * FROM boxart_state WHERE system=?", (system_id,))
    cat_state = store.one("SELECT fetched_at FROM catalog_state WHERE system=?", (system_id,))
    if not cat_state:
        return None  # nothing to match against yet
    if state and not force and time.time() - state["fetched_at"] < DAYS * 86400 \
            and state["fetched_at"] >= cat_state["fetched_at"]:
        return state["count"]
    listing = []
    for repo in repos:
        try:
            listing += [(repo, n) for n in names(repo, fetch, gate)]
        except urllib.error.HTTPError as e:
            if e.code != 404 or repo == repos[0]:
                raise
            # A second repository with no box art yet (Atari_-_Jaguar_CD): the first one still counts.
    catalog = [{"qid": r["qid"], "names": json.loads(r["aliases"]), "year": r["year"], "enwiki": r["enwiki"]}
               for r in store.all("SELECT qid, aliases, year, enwiki FROM catalog WHERE system=?", (system_id,))]
    picked = assign(catalog, listing)
    with store._write_lock, store.connect() as db:
        db.execute("DELETE FROM boxart WHERE system=?", (system_id,))
        db.executemany("INSERT INTO boxart(system, qid, repo, name, japan) VALUES(?,?,?,?,?)",
                       [(system_id, q, v["repo"], v["name"], int(v["japan"])) for q, v in picked.items()])
        db.execute("INSERT OR REPLACE INTO boxart_state(system, fetched_at, count) VALUES(?,?,?)",
                   (system_id, time.time(), len(picked)))
    return len(picked)


def version(name: str | None) -> str:
    return format(zlib.crc32((name or "").encode()), "08x") if name else ""


_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def lock(name: str) -> threading.Lock:
    """One lock per picture, so two views of it make one request."""
    with _locks_guard:
        return _locks.setdefault(name, threading.Lock())


def image(store, cache_dir: Path, system_id: str, qid: str, fetch=fetch_bytes,
          gate: Gate | None = None) -> Path | None:
    """The cover for a catalogue game, fetched once and kept in `cache_dir`.

    Raises ``RateLimited`` while GitHub has asked for a pause; that is not
    remembered as a miss."""
    row = store.one("SELECT repo, name FROM boxart WHERE system=? AND qid=?", (system_id, qid))
    if not row or systems.get(system_id) is None:
        return None
    path = cache_dir / system_id / f"{qid}-{version(row['name'])}.png"
    miss = path.with_suffix(".miss")
    if path.is_file():
        return path
    if miss.is_file() and time.time() - miss.stat().st_mtime < MISS_DAYS * 86400:
        return None
    with lock(str(path)):
        if path.is_file():
            return path
        data = follow(row["repo"], "Named_Boxarts/" + row["name"], fetch, gate)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not data or not data.startswith(b"\x89PNG"):
            miss.touch()  # remembered, so every view doesn't ask GitHub again
            return None
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(path)
        miss.unlink(missing_ok=True)
    return path


def follow(repo: str, rel: str, fetch, gate: Gate | None = None, pace: float = 0.0) -> bytes | None:
    """A file from the repository, through up to three git symlinks.

    raw.githubusercontent.com serves a symlink as a short text file holding the
    target's path, relative to the link's folder: "Final Fantasy VII (USA) (Disc 1).png"
    holds "Final Fantasy VII (USA).png". None when GitHub has no such file.
    """
    for _ in range(4):
        try:
            data = (gate or GATE).get(fetch, RAW.format(repo=repo, path=urllib.parse.quote(rel)), pace)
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
