"""Box art and screenshots from IGDB, for games in the library that have none. Optional.

IGDB (igdb.com, run by Twitch) has a box and several screenshots for most
commercial games, retro ones included, where libretro-thumbnails has one title
screen and one snap and misses many. It needs a Twitch developer app: its client
id and secret, given during setup, on Settings, or as ``LINER_NOTES_IGDB_ID`` and
``LINER_NOTES_IGDB_SECRET``. Without them nothing here runs, and the library
still gets libretro's pictures (gamelists.py).

Which IGDB game a library game is:

1. its Wikidata item's IGDB id (P5794, a slug such as ``super-mario-land``), read
   with its credits: up to 100 of them in one request;
2. else its name, against every IGDB game on the system's platforms. That list
   is read 500 games a request, once a month per platform, and kept in the data
   folder (``igdb/platform-<id>.json``). A name is a match only when every word of
   it is in IGDB's name or one of its other names, none swapped for another
   (Yellow for Blue, Dogz for Catz), and the sequel numbers agree. IGDB may add a
   couple of words only to a title of three words or more, as a subtitle after a
   colon, or as an owner ("Disney's The Lion King"; on a home computer only for a
   title of three words or more). A one-word title must be IGDB's name exactly,
   and when two games fit as well, neither is taken. These rules began in romart,
   the scraper that filled the author's library before Liner Notes did it itself,
   and were made stricter for computer games, whose library names are often short
   folder names (CHUCKIE) or generic type-in titles (Bingo, Grand Prix) that a
   looser rule gave another game's pictures and history. When the rules change
   (``RULES``), name matches are made again.

A game with no match is looked for again after a month, or once its Wikidata
item has been read again. A match made by the item's IGDB id is made again once
the game's item no longer names it (``stale_matches``): a wrong Wikidata match
fixed must not leave the wrong game's IGDB match behind. What IGDB says of a
matched game is kept with the match; when ``FIELDS`` asks for more, the kept
games are read again (``refresh``).

IGDB dates a release it knows only to the year as 31 December of that year, and
one known to the month or quarter at its end, with ``date_format`` saying which.
A gamelist gets IGDB's first release only when it is known to the day.

IGDB allows four requests a second; Liner Notes sends at most three. Pictures
come from images.igdb.com: the box at ``t_cover_big_2x`` (528 x 748), screenshots as
they were uploaded (``t_original``): the sizes IGDB makes itself crop to 16:9 and
smooth the pixels, and a screenshot taken from the game is usually small. One
over ``MAX_BYTES``, or in a format a handheld can't show, comes at ``t_1080p``
instead, which keeps its shape.
"""

from __future__ import annotations

import difflib
import functools
import http.client
import json
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import __version__

API = "https://api.igdb.com/v4"
TOKEN = "https://id.twitch.tv/oauth2/token"
IMAGES = "https://images.igdb.com/igdb/image/upload"
AGENT = f"LinerNotes/{__version__} (+https://github.com/Deep-Cuts/liner-notes)"
GAP = 0.35  # seconds between API requests: IGDB allows 4 a second
IMAGE_GAP = 0.25  # and between pictures
TIMEOUT = 30
MAX_BYTES = 6 * 1024 * 1024  # a screenshot over this comes at t_1080p instead
SLUGS_PER_REQUEST = 100
PAGE = 500  # IGDB's most per request
LIST_DAYS = 30  # a platform's list of games is read again after this
AGAIN_DAYS = 30  # a game with no match is looked for again after this
RULES = 3  # the name rules' version: name matches made under older ones are made again
MIN_SCORE = 0.82  # romart's threshold for a name match
TIE = 0.005  # two games this close to the best: neither is taken
FIELDS = ("name,slug,summary,first_release_date,release_dates.date,release_dates.date_format,cover.image_id,"
          "screenshots.image_id,genres.name,themes.name,involved_companies.company.name,"
          "involved_companies.developer,involved_companies.publisher")
DAY = 0  # a release date's date_format when IGDB knows the day; 1 the month, 2 the year (dated 31 December)
LIST_FIELDS = "name,alternative_names.name,platforms"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# IGDB's platform ids for each system, its own first, then those its games also came out on
# (a Game Boy cartridge is listed under the Game Boy Color too). Checked against IGDB's
# platforms endpoint, 2026-12-14. Game & Watch and the SAM Coupé have none.
PLATFORMS: dict[str, tuple[int, ...]] = {
    "nes": (18, 99), "fds": (51, 99), "snes": (19, 58), "n64": (4,), "gb": (33, 22), "gbc": (22, 33),
    "gba": (24,), "virtualboy": (87,), "gamecube": (21,), "megadrive": (29,), "mastersystem": (64,),
    "gamegear": (35,), "sg1000": (84,), "sega32x": (30,), "segacd": (78,), "saturn": (32,),
    "dreamcast": (23,), "psx": (7,), "ps2": (8,), "psp": (38,), "pcengine": (86, 150),
    "atari2600": (59,), "atari5200": (66,), "atari7800": (60,), "lynx": (61,), "jaguar": (62,),
    "atari800": (65,), "atarist": (63,), "colecovision": (68,), "intellivision": (67,),
    "vectrex": (70,), "odyssey2": (133,), "ngp": (119, 120), "ngpc": (120, 119),
    "wonderswan": (57, 123), "wonderswancolor": (123, 57), "neogeo": (80, 79, 52), "arcade": (52, 79),
    "zxspectrum": (26,), "c64": (15,), "amiga": (16,), "amstradcpc": (25,), "msx": (27, 53),
    "apple2": (75,), "coco": (151,), "dragon": (153,), "dos": (13,), "macintosh": (14,), "pdp1": (95,),
    # Checked the same way on 2026-12-15, when these systems joined.
    "nds": (20, 159), "3ds": (37, 137), "wii": (5,), "wiiu": (41,), "xbox": (11,), "xbox360": (12,),
    "ps3": (9,), "vita": (46,),
}


# Home computers' IGDB platforms: TOSEC names and folder names, many generic type-in titles.
COMPUTERS = {PLATFORMS[s][0] for s in ("zxspectrum", "c64", "amiga", "amstradcpc", "msx", "apple2", "coco",
                                       "dragon", "dos", "macintosh", "atari800", "atarist", "pdp1")}


class NotSet(Exception):
    """No client id and secret: IGDB is not asked."""


class Refused(Exception):
    """Twitch or IGDB turned the keys down. Said once; asked again only when the keys change."""


def post(url: str, body: bytes, headers: dict, timeout: float = TIMEOUT) -> bytes:
    req = urllib.request.Request(url, body, {"User-Agent": AGENT, **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def get(url: str, timeout: float = TIMEOUT) -> bytes:
    """A picture, whole: refused past MAX_BYTES (``TooLarge``) or cut short."""
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(MAX_BYTES + 1)
        length = r.headers.get("Content-Length")
    if len(data) > MAX_BYTES:
        raise TooLarge(url)
    if length and length.isdigit() and len(data) < int(length):
        raise ConnectionError(f"got {len(data)} of {length} bytes")
    return data


class TooLarge(ValueError):
    pass


def transient(e: BaseException) -> bool:
    """A failure that passes: the network, a timeout, IGDB having a bad minute."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code >= 500 or e.code in (408, 429)
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException))


class Client:
    """IGDB's API with one app's keys, one request at a time and at most three a second.

    The token Twitch gives (about 60 days) is kept in the setting ``igdb_token`` with the client id
    it is for, so a restart doesn't ask for another. A 401 drops it and asks once more."""

    def __init__(self, store, client_id: str, secret: str, post=post, sleep=time.sleep, clock=time.time):
        self.store, self.client_id, self.secret = store, client_id, secret
        self.post, self.sleep, self.clock = post, sleep, clock
        self._lock = threading.Lock()
        self._last = 0.0

    def token(self, fresh: bool = False) -> str:
        kept = self.store.setting("igdb_token")
        if not fresh and isinstance(kept, dict) and kept.get("for") == self.client_id \
                and kept.get("expires", 0) > self.clock() + 3600 and kept.get("token"):
            return kept["token"]
        body = urllib.parse.urlencode({"client_id": self.client_id, "client_secret": self.secret,
                                       "grant_type": "client_credentials"}).encode()
        try:
            got = json.loads(self.post(TOKEN, body, {"Content-Type": "application/x-www-form-urlencoded"}))
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403):
                raise Refused("Twitch did not accept the IGDB client id and secret.") from e
            raise
        if not got.get("access_token"):
            raise Refused("Twitch gave no token for the IGDB client id and secret.")
        self.store.set_setting("igdb_token", {"for": self.client_id, "token": got["access_token"],
                                              "expires": self.clock() + float(got.get("expires_in") or 0)})
        return got["access_token"]

    def query(self, endpoint: str, text: str) -> list[dict]:
        """One Apicalypse query. Waits its turn; a 429 waits and tries again, up to four times."""
        fresh = False
        for attempt in range(5):
            with self._lock:
                wait = GAP - (self.clock() - self._last)
                if wait > 0:
                    self.sleep(wait)
                self._last = self.clock()
                headers = {"Client-ID": self.client_id, "Authorization": f"Bearer {self.token(fresh)}",
                           "Content-Type": "text/plain"}
                try:
                    return json.loads(self.post(f"{API}/{endpoint}", text.encode(), headers))
                except urllib.error.HTTPError as e:
                    if e.code == 401 and not fresh:
                        fresh = True
                        continue
                    if e.code in (401, 403):
                        raise Refused("IGDB refused the token Twitch gave for these keys.") from e
                    if e.code == 429 and attempt < 4:
                        self.sleep(1 + attempt)
                        continue
                    raise
        raise urllib.error.URLError("IGDB kept asking to slow down")

    # -- games --------------------------------------------------------------------------

    def by_slugs(self, slugs: list[str]) -> dict[str, dict]:
        """IGDB's games for these slugs (Wikidata's P5794): {slug: game}. Unknown slugs are left out."""
        slugs = sorted({s for s in slugs if s and SLUG_RE.match(s)})
        out: dict[str, dict] = {}
        for i in range(0, len(slugs), SLUGS_PER_REQUEST):
            batch = slugs[i:i + SLUGS_PER_REQUEST]
            listed = ",".join(f'"{s}"' for s in batch)
            for g in self.query("games", f"fields {FIELDS}; where slug = ({listed}); limit {PAGE};"):
                if g.get("slug"):
                    out[g["slug"]] = g
        return out

    def by_ids(self, ids: list[int]) -> dict[int, dict]:
        ids = sorted({int(i) for i in ids})
        out: dict[int, dict] = {}
        for i in range(0, len(ids), PAGE):
            listed = ",".join(map(str, ids[i:i + PAGE]))
            for g in self.query("games", f"fields {FIELDS}; where id = ({listed}); limit {PAGE};"):
                out[g["id"]] = g
        return out

    def platform_list(self, data: Path, platform: int, stop=None) -> list[dict]:
        """Every IGDB game on one platform, with its other names: read once a month, kept in the data
        folder. Raises when a page fails; a list read part way is not kept."""
        path = Path(data) / "igdb" / f"platform-{platform}.json"
        try:
            kept = json.loads(path.read_text())
            if kept.get("at", 0) > self.clock() - LIST_DAYS * 86400:
                return kept["games"]
        except (OSError, ValueError, KeyError):
            pass
        games: list[dict] = []
        while True:
            if stop is not None and stop.is_set():
                raise Stopped()
            page = self.query("games", f"fields {LIST_FIELDS}; where platforms = ({platform}); "
                                       f"sort id asc; limit {PAGE}; offset {len(games)};")
            games += [{"id": g["id"], "names": [g.get("name") or ""] +
                       [a.get("name") or "" for a in g.get("alternative_names") or []],
                       "platforms": g.get("platforms") or []} for g in page]
            if len(page) < PAGE:
                break
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_text(json.dumps({"at": self.clock(), "games": games}))
        tmp.replace(path)
        return games


class Stopped(Exception):
    pass


# -- names (romart's rules) -----------------------------------------------------------------

ARTICLE = re.compile(r"^(.*), (The|A|An|Les|La|Le|Die|Der|Das)$", re.I)
ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}
STOP = {"of", "the", "and", "in", "to", "a", "an", "vs", "de", "no", "on", "for"}


def title_of(name: str) -> str:
    """A library name as IGDB would write it: tags gone, "Title, The" turned round, " - " as ": ".
    'Addams Family, The - Pugsley's Hunt (USA)' -> "The Addams Family: Pugsley's Hunt"."""
    stem = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", name).strip()
    stem = re.sub(r"\s+v\d+\.\d+$", "", stem)  # TOSEC "v1.003"
    parts = [p.strip() for p in stem.split(" - ")]
    parts = [(lambda m: f"{m.group(2)} {m.group(1)}" if m else p)(ARTICLE.match(p)) for p in parts]
    return ": ".join(p for p in parts if p)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " and ").replace("'", "")
    s = re.sub(r"\bbros\b", "brothers", s)
    s = re.sub(r"\b(the|a|an)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def similar(a: str, b: str) -> float:
    """Ratio on normalized names, also with the spaces taken out ('Duck Tales' is 'DuckTales')."""
    return max(difflib.SequenceMatcher(None, a, b).ratio(),
               difflib.SequenceMatcher(None, a.replace(" ", ""), b.replace(" ", "")).ratio())


def numbers(normed: str) -> set[str]:
    """Sequel numbers in a normalized name: {'2'} for 'mega man ii' and 'mega man 2'."""
    out = {str(int(d)) for d in re.findall(r"\d+", normed)}
    return out | {str(ROMAN[t]) for t in normed.split() if t in ROMAN and t != "i"}


FUZZ = 0.9  # two spellings of one long word ("colour", "color"): baseball/basketball is 0.89
OWNER = re.compile(r"^(?:\S+\s+){0,2}\S+['’]s\s+(.+)$")  # "Disney's The Lion King", "Steven Gerrard's ..."


def _significant(w: str) -> bool:
    return w not in STOP and w not in ROMAN and not w.isdigit()


def align(t: str, n: str) -> tuple[list[str], list[str], int, bool]:
    """Pair each word of normalized title `t` with a word of its own in IGDB's `n`: the same
    word, its plural, two or three words run together on either side ("duck tales",
    "ducktales"), or a long word spelled a little differently. Small words and numbers are
    left out (``numbers`` compares those). Returns the words of `t` with no partner, the
    significant words `n` adds, how many significant words `t` has, and whether they sit in
    `n` in the same order, side by side."""
    tw, nw = t.split(), n.split()
    used = [False] * len(nw)
    missing: list[str] = []
    spans: list[tuple[int, int]] = []
    units = 0
    i = 0
    while i < len(tw):
        hit = None
        for k in (3, 2):
            if i + k <= len(tw):
                joined = "".join(tw[i:i + k])
                hit = next(((j, j) for j, c in enumerate(nw) if not used[j] and c == joined), None)
                if hit:
                    i += k
                    break
        if not hit:
            w = tw[i]
            i += 1
            if not _significant(w):
                continue
            hit = next(((j, j) for j, c in enumerate(nw)
                        if not used[j] and (c == w or c == w + "s" or w == c + "s")), None)
            for k in (2, 3):
                if hit:
                    break
                hit = next(((j, j + k - 1) for j in range(len(nw) - k + 1)
                            if not any(used[j:j + k]) and "".join(nw[j:j + k]) == w), None)
            if not hit and len(w) >= 5:
                hit = next(((j, j) for j, c in enumerate(nw) if not used[j] and len(c) >= 5
                            and _close(w, c)), None)
            if not hit:
                missing.append(w)
                units += 1
                continue
        units += 1
        for x in range(hit[0], hit[1] + 1):
            used[x] = True
        spans.append(hit)
    rank, r = [], 0
    for c in nw:
        rank.append(r)
        r += _significant(c)
    run = all(rank[b[0]] == rank[a[1]] + 1 for a, b in zip(spans, spans[1:]))
    added = [c for c, u in zip(nw, used) if not u and _significant(c)]
    return missing, added, units, run


def canon(normed: str) -> str:
    """A normalized name with its spaces gone and Roman numbers as digits: 'bulls eye' is 'bullseye'."""
    return "".join(str(ROMAN[w]) if w in ROMAN and w != "i" else w for w in normed.split())


def _close(w: str, c: str) -> bool:
    """Two spellings of one long word: difflib's ratio at least FUZZ. Its bound from the lengths
    alone comes first: a title's words meet most of a platform list's, and few are near in length."""
    return 2 * min(len(w), len(c)) >= FUZZ * (len(w) + len(c)) and _ratio_close(w, c)


@functools.lru_cache(maxsize=1 << 16)
def _ratio_close(w: str, c: str) -> bool:
    m = difflib.SequenceMatcher(None, w, c)
    return m.quick_ratio() >= FUZZ and m.ratio() >= FUZZ


def name_score(t: str, n: str) -> float:
    """How well IGDB's normalized name `n` fits the normalized title `t`. A one-word title
    must be IGDB's name exactly: library names of computer games are often short folder
    names (CHUCKIE, Bstone) or generic type-in titles (Bingo, Defender), and a near one-word
    name is nearly always another game. A longer title must have every word in IGDB's name,
    none swapped for another (Yellow for Blue, baseball for basketball), with the same sequel
    numbers. IGDB may add up to two words only to a title of three words or more that it
    keeps in order and together ("Adventures of Tintin: Prisoners of the Sun"): added to two
    words it is another game too often (Grand Prix, TT Grand Prix)."""
    return _fit(_form(t), _form(n))


def _form(normed: str) -> tuple[str, str, set[str], str, list[str]]:
    """A normalized name as _fit reads it: itself, its canon form, its sequel numbers, its letters
    run together, and its short significant words less a last letter. A short word can only be
    paired with the same word, its plural or words run together (align), so a name whose
    letters lack one fails without the work of pairing every word."""
    short = [w[:-1] for w in normed.split() if 1 < len(w) < 5 and _significant(w)]
    return normed, canon(normed), numbers(normed), normed.replace(" ", ""), short


def _fit(title: tuple, name: tuple, gate: bool = False) -> float | None:
    """name_score, for two of _form's tuples. With `gate`, None for a name that fails the rules,
    without the costly ratio that says by how much: most of a platform list fails them, and the
    ratio was most of the work. Such a name scores 0.7 at most, under MIN_SCORE however IGDB's
    platforms lift it, so it could neither be taken nor tie with one that is."""
    t, tc, tn, _flat, short = title
    n, nc, nn, flat, _short = name
    if len(tc) < 2:
        return None if gate else 0.0  # a letter: the library's A to Z folders, not a game
    if tc == nc:
        return 1.0
    if tn != nn:
        return None if gate else similar(t, n) - 0.3
    if gate and any(w not in flat for w in short):
        return None
    missing, added, units, run = align(t, n)
    if missing or units < 2:
        return None if gate else similar(t, n) - 0.3
    s = similar(t, n)
    if not added:
        return s
    if run and units >= 3 and len(added) <= 2:
        return max(s, 0.84)
    return None if gate else s - 0.3


class Prepared(list):
    """A platform list with each game's names normalized once (``prepare``), for ``best``."""


def _names(names) -> list[tuple]:
    return [_form(norm(n)) for n in names]


def prepare(games: list[dict]) -> Prepared:
    """Each platform list entry (``{id, names, platforms}``) as ``best`` reads it: its names, the
    parts before a colon and after an owner ("Disney's"), normalized, and its platforms. A
    library's thousands of titles are each held against the same list."""
    out = Prepared()
    for g in games:
        names = [n for n in g.get("names") or [] if n]
        out.append((g["id"], set(g.get("platforms") or []), _names(names),
                    # 'Adventure Island II' is IGDB's 'Adventure Island II: Aliens in Paradise',
                    _names(n.split(":")[0] for n in names if ":" in n),
                    # and 'The Lion King' its "Disney's The Lion King".
                    _names(m.group(1) for n in names for m in [OWNER.match(n)] if m)))
    return out


def _title(title: str, platforms: tuple[int, ...]) -> tuple:
    t = norm(title)
    # An owner on a computer only for a title of three words or more: its library names are
    # often generic type-in titles, and "Grand Prix" is not "Nigel Mansell's Grand Prix".
    owners = not (platforms and platforms[0] in COMPUTERS) or sum(map(_significant, t.split())) >= 3
    return _form(t), ":" not in title, owners


def _score(tt: tuple, game: tuple, platforms: tuple[int, ...], gate: bool = False) -> float | None:
    t, colons, owners = tt
    _id, on, full, colon, owner = game
    if not t[0] or not full:
        return None if gate else 0.0
    fits = [_fit(t, n, gate) for n in full]
    shorter = (colon if colons else []) + (owner if owners else [])
    fits += [f - 0.04 for f in (_fit(t, n, gate) for n in shorter) if f is not None]
    fits = [f for f in fits if f is not None]
    if not fits:
        return None
    best = max(fits)
    if platforms and platforms[0] in on:
        best += 0.03
    elif not on & set(platforms):
        best -= 0.2
    return best


def score(title: str, game: dict, platforms: tuple[int, ...]) -> float:
    """How well a platform list entry (``{names, platforms}``) fits a library title."""
    return _score(_title(title, platforms), prepare([{"id": None, **game}])[0], platforms)


def best(title: str, games: list[dict] | Prepared, platforms: tuple[int, ...]) -> tuple[int | None, float]:
    """The IGDB id that fits the title best, and its score; None under MIN_SCORE, or when another
    game fits as well ("Lands of Lore" is both "Lands of Lore: The Throne of Chaos" and
    "Lands of Lore: Guardians of Destiny"). `games` is a platform list, or ``prepare``'s form of
    one when many titles are held against it. Names that fail name_score's rules are passed
    over, so a title with no match may say 0.0 where some name came near."""
    games = games if isinstance(games, Prepared) else prepare(games)
    tt = _title(title, platforms)
    top, top_score, second = None, 0.0, 0.0
    for g in games:
        s = _score(tt, g, platforms, gate=True)
        if s is None:
            continue
        gid = g[0]
        if s > top_score:
            if gid != top:
                second = top_score
            top, top_score = gid, s
        elif s > second and gid != top:
            second = s
    # An exact name twice on a console is the same game listed twice (After Burner); on a
    # computer it is two type-ins that share a name (The Boss).
    tied = second >= top_score - TIE and (top_score < 1.0 or bool(platforms) and platforms[0] in COMPUTERS)
    if top_score < MIN_SCORE or tied:
        return None, round(top_score, 3)
    return top, round(top_score, 3)


# -- matching library games -----------------------------------------------------------------

def forget_old_names(store) -> int:
    """Drop the name matches made under older rules, so they are made again. Returns how many."""
    if store.setting("igdb_rules") == RULES:
        return 0
    gone = store.run("DELETE FROM igdb WHERE how = 'name'")
    store.set_setting("igdb_rules", RULES)
    return gone


def slug_of(facts_json: str | None) -> str:
    """The IGDB slug a Wikidata item names (P5794), from ``items.facts``."""
    try:
        return (json.loads(facts_json or "{}").get("identifiers") or {}).get("P5794") or ""
    except ValueError:
        return ""


def due(row: dict | None, item_at: float | None, now: float) -> bool:
    """Whether a library game should be matched (again): never tried, or no match found a month ago,
    or before its Wikidata item was last read (it may name an IGDB id now)."""
    if not row:
        return True
    if row["game"] is not None:
        return False
    return row["tried_at"] < now - AGAIN_DAYS * 86400 or (item_at or 0) > row["tried_at"]


STALE_SQL = """SELECT g.key, g.library, g.system, g.name, m.qid, i.fetched_at AS item_at, ig.game, ig.data,
                      ig.via, json_extract(ig.data, '$.slug') AS slug, json_extract(ig.data, '$.name') AS igdb_name,
                      json_extract(i.facts, '$.identifiers.P5794') AS item_slug
               FROM igdb ig JOIN games g ON g.key = ig.key
               LEFT JOIN matches m ON m.key = g.key LEFT JOIN items i ON i.qid = m.qid
               WHERE ig.how = 'wikidata' AND ig.game IS NOT NULL"""


def stale_matches(store, libraries: set[str] | None = None) -> list[dict]:
    """The matches made by a Wikidata item's IGDB id that the game's item no longer names: the game is
    matched to another item since (or to none: a wrong match fixed), or its item was given another
    IGDB id. The id the match came through is kept with it (``igdb.via``), so IGDB renaming the
    game's slug isn't taken for a change; a match from before that was kept goes by the matched
    game's slug. A game whose new item isn't read yet waits. Only `libraries`' games, when named.
    Each row has what ``match`` reads (key, system, name, qid, item_at) and the match it had (game,
    data, igdb_name)."""
    out = []
    for r in store.all(STALE_SQL):
        if libraries is not None and r["library"] not in libraries:
            continue
        if r["qid"] and not r["item_at"]:
            continue
        if (r["item_slug"] or "") != (r["via"] or r["slug"] or ""):
            out.append(r)
    return out


def match(store, client: Client, data: Path, games: list[dict], stop=None, progress=None) -> dict:
    """Find the IGDB game for each of `games` (rows with key, system, name, facts, item_at) and keep
    it in the ``igdb`` table: by Wikidata's IGDB id first, then by name on the system's platforms.
    Returns counts. Raises what the client raises (``Refused``, a failure that passes); what was
    found before that is kept."""
    now = time.time()
    report = {"games": len(games), "wikidata": 0, "name": 0, "none": 0}
    slugs = {g["key"]: slug_of(g.get("facts")) for g in games}
    found = client.by_slugs([s for s in slugs.values() if s]) if any(slugs.values()) else {}
    rest = []
    for g in games:
        hit = found.get(slugs[g["key"]])
        if hit:
            _keep(store, g["key"], hit, "wikidata", 1.0, now, slugs[g["key"]])
            report["wikidata"] += 1
        else:
            rest.append(g)
    by_system: dict[str, list[dict]] = {}
    for g in rest:
        by_system.setdefault(g["system"], []).append(g)
    for n, (system, group) in enumerate(sorted(by_system.items()), 1):
        platforms = PLATFORMS.get(system)
        if not platforms:
            for g in group:
                _keep(store, g["key"], None, "name", 0.0, now)
                report["none"] += 1
            continue
        if progress:
            progress(f"Looking for {len(group)} games on IGDB ({system}, {n} of {len(by_system)} systems)")
        listed: list[dict] = []
        for p in platforms:
            listed += client.platform_list(data, p, stop)
        listed = prepare(listed)
        picks: dict[str, tuple[int | None, float]] = {}
        for g in group:
            if stop is not None and stop.is_set():
                raise Stopped()
            picks[g["key"]] = best(title_of(g["name"]), listed, platforms)
        full = client.by_ids([i for i, _s in picks.values() if i])
        for g in group:
            gid, s = picks[g["key"]]
            hit = full.get(gid) if gid else None
            _keep(store, g["key"], hit, "name", s, now)
            report["name" if hit else "none"] += 1
    return report


def refresh(store, client: Client, stop=None) -> int:
    """Read the matched games again with today's ``FIELDS``, keeping each match: once after
    ``FIELDS`` asks for more than the kept games have. Returns how many were read."""
    rows = store.all("SELECT key, game FROM igdb WHERE game IS NOT NULL")
    ids = sorted({r["game"] for r in rows})
    got: dict[int, dict] = {}
    for i in range(0, len(ids), PAGE):
        if stop is not None and stop.is_set():
            raise Stopped()
        got.update(client.by_ids(ids[i:i + PAGE]))
    store.many("UPDATE igdb SET data = ? WHERE key = ?",
               [(json.dumps(got[r["game"]]), r["key"]) for r in rows if r["game"] in got])
    return len(got)


def _keep(store, key: str, game: dict | None, how: str, score_: float, now: float, via: str | None = None) -> None:
    store.run("INSERT OR REPLACE INTO igdb(key, game, how, via, score, data, tried_at) VALUES(?,?,?,?,?,?,?)",
              (key, game["id"] if game else None, how, via, score_, json.dumps(game or {}), now))


# -- what a game brings ---------------------------------------------------------------------

def cover_url(image_id: str) -> str:
    return f"{IMAGES}/t_cover_big_2x/{image_id}.jpg"


def shot_urls(image_id: str) -> list[str]:
    """A screenshot as uploaded, then one IGDB has resized without cropping."""
    return [f"{IMAGES}/t_original/{image_id}.jpg", f"{IMAGES}/t_1080p/{image_id}.jpg"]


def kind_of(data: bytes) -> str:
    """'.png' or '.jpg' for a picture a handheld can show; '' for anything else (GIF, WebP)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    return ""


def facts(game: dict) -> dict:
    """What IGDB says of a game, for a gamelist that has none of it: summary, developer, publisher,
    genre and first release (YYYY-MM-DD, only when IGDB knows the day)."""
    comps = game.get("involved_companies") or []
    named = lambda flag: ", ".join(dict.fromkeys(  # noqa: E731
        c["company"]["name"] for c in comps if c.get(flag) and (c.get("company") or {}).get("name")))
    out = {"summary": (game.get("summary") or "").strip(), "developer": named("developer"),
           "publisher": named("publisher"),
           "genre": ", ".join(g["name"] for g in game.get("genres") or [] if g.get("name")), "released": ""}
    first = game.get("first_release_date")
    if isinstance(first, (int, float)) and any(
            r.get("date") == first and r.get("date_format") == DAY for r in game.get("release_dates") or []):
        out["released"] = first_day(game)
    return out


def first_day(game: dict) -> str:
    """IGDB's first release as YYYY-MM-DD, however roughly IGDB knows it ('1987-12-31' for 1987);
    '' when it has none."""
    first = game.get("first_release_date")
    return time.strftime("%Y-%m-%d", time.gmtime(first)) if isinstance(first, (int, float)) else ""
