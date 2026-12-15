"""Writing into the library: pictures and history for games whose gamelist.xml has none.

The library is laid out the way a handheld reads it, and a game sent to a device
(or written to a card) takes its name, description, credits and pictures from its
gamelist entry. So Liner Notes fills the gaps in the library itself:

- **History.** An empty description gets the lead of the game's Wikipedia
  article as plain text, with a line crediting it (CC BY-SA 4.0). An empty
  developer, publisher or genre gets Wikidata's, and an empty release date gets
  the first day Wikidata knows on the system's platforms (only a date known to
  the day: a front end would show a year alone as 1 January, and so would
  Discover's "On this day"). Where Wikidata has nothing, IGDB's summary, credits,
  genres and first release (again only when known to the day) stand in, when
  IGDB is set up (igdb.py). Release dates written from IGDB before it was asked
  how well it knows them are taken out again (``drop_rough_days``).
- **Pictures.** A game with no box gets IGDB's, else the one fetched from
  libretro-thumbnails; a game with no screenshots gets libretro's snap first (a
  capture at the console's own size), then IGDB's screenshots up to three in all,
  then libretro's title screen if there is room. They go in the system folder's
  ``images/`` as ``<game>-boxart`` and ``<game>-screenshot``, ``-screenshot2``
  and so on, the names front ends and Liner Notes look for, never over a file
  that is there.

Nothing the library has is replaced: a field is written only when it is empty,
and a picture tag only when it is missing or names a file that isn't there. The
one exception is text Liner Notes wrote itself for a match that has since changed
(a wrong match fixed, by the matcher or by a pin): while the gamelist still says
exactly what was written, it is replaced with what the game's match gives now, or
taken out when that gives nothing. Text changed since is the owner's and stays. The
gamelist is written whole to a temporary file and renamed into place (keeping
its permissions), so a reader never sees half of one; one that can't be read as
XML is left alone. ``LOCK`` keeps this and anything else that edits a gamelist (a plugin) from
writing one at the same time.

Each game is written once for what is known of it. The ``written`` table keeps
what that was (``sig``: when its Wikidata item was read, its article's revision,
its IGDB match, the pictures fetched for it); a game is looked at again only
when one of those changes, so a game nobody knows anything about costs nothing.
It also keeps what was written (``wrote``: each text field's words and the
Wikidata item or IGDB game they came from), the provenance a changed match is
checked against. Writes from before ``wrote`` was kept left no record: of those
only descriptions are known to be Liner Notes' own, when they are word for word
the credited article's lead or the IGDB summary (``adopt``); credits, genres and
dates written then can't be told from a scraper's and are left alone.
Only libraries Liner Notes may write to, and only while the setting
``write_library`` is on (it is unless the owner turns it off).
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import gems, igdb, library, systems

LOCK = threading.Lock()
SHOTS = 3  # screenshots a game gets at most
LEAD_MAX = 2400  # characters of the article's lead written into a description
CHUNK = 100  # games written into a gamelist at a time
COVER_TAGS = ("thumbnail", "boxart", "cover")  # Knulli and Batocera read thumbnail; ES-DE cover
CREDIT = "From the Wikipedia article “{title}”, CC BY-SA 4.0."
IGDB_CREDIT = "From IGDB."
LOST = "?"  # the item an old description was written for, known only not to be the game's now
# The gamelist's text tags Liner Notes writes, and the games column each is read into.
TEXT_TAGS = {"desc": "description", "developer": "developer", "publisher": "publisher",
             "genre": "genre", "releasedate": "released"}


def on(store) -> bool:
    return store.setting("write_library", True) is not False


def writable(path: Path) -> bool:
    return Path(path).is_dir() and os.access(path, os.W_OK)


# -- what to write --------------------------------------------------------------------------

TODO_SQL = """SELECT g.key, g.library, g.folder, g.system, g.path, g.name, g.description, g.developer,
                     g.publisher, g.released, g.genre, g.cover, g.screenshots,
                     m.qid, i.fetched_at AS item_at, i.enwiki, a.revid,
                     ig.game AS igdb_game, ig.tried_at AS igdb_at, w.sig, w.wrote, m.key AS matched
              FROM games g LEFT JOIN matches m ON m.key = g.key
              LEFT JOIN items i ON i.qid = m.qid
              LEFT JOIN articles a ON a.title = i.enwiki AND a.lead != ''
              LEFT JOIN igdb ig ON ig.key = g.key
              LEFT JOIN written w ON w.key = g.key
              WHERE g.hidden = 0 AND (g.description = '' OR g.developer = '' OR g.publisher = ''
                    OR g.released = '' OR g.genre = '' OR g.cover = '' OR g.screenshots IN ('', '[]')
                    OR w.wrote != '{}')"""


def lacks_pictures(g: dict) -> bool:
    return not g["cover"] or g["screenshots"] in ("", "[]")


def fetched(store) -> dict[str, dict[str, str]]:
    """The pictures fetched from libretro-thumbnails for library games: {key: {kind: file}}."""
    out: dict[str, dict[str, str]] = {}
    for r in store.all("SELECT key, kind, file FROM art WHERE file IS NOT NULL AND key NOT LIKE 'item:%'"):
        out.setdefault(r["key"], {})[r["kind"]] = r["file"]
    return out


def sig(g: dict, art: dict[str, str], igdb_on: bool) -> str:
    """What a write of this game has to go on. The same again: nothing new to write."""
    pictures = None
    if lacks_pictures(g):
        pictures = [sorted(art.items()), (g["igdb_game"] if g["igdb_at"] else "?") if igdb_on else "-"]
    return json.dumps([g["item_at"], g["revid"], pictures])


def wrote(g: dict) -> dict:
    """What Liner Notes wrote into a game's gamelist entry: {tag: {"text", and "qid" or "igdb"}}."""
    try:
        out = json.loads(g.get("wrote") or "{}")
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


def stale(g: dict) -> set[str]:
    """The text tags Liner Notes wrote for a match the game no longer has: from a Wikidata item (or
    its article) that isn't the game's now, or from an IGDB game it has been matched away from. A
    game not matched yet, or matched to an item not read yet, waits: nothing is known yet to put in
    the text's place, and a match being made again must not empty a gamelist in between."""
    out = set()
    for tag, src in wrote(g).items():
        if "igdb" in src:
            moved = bool(g.get("igdb_at")) and g.get("igdb_game") != src["igdb"]
        else:
            moved = bool(g.get("matched")) and g.get("qid") != src.get("qid") \
                and not (g.get("qid") and not g.get("item_at"))
        if moved:
            out.add(tag)
    return out


def todo(store, igdb_on: bool, libraries: set[str] | None = None) -> list[dict]:
    """Library games with a gap that something new may fill, or with text written for a match they
    no longer have, each with its ``sig``."""
    art = fetched(store)
    out = []
    for g in store.all(TODO_SQL):
        if libraries is not None and g["library"] not in libraries:
            continue
        g["art"] = art.get(g["key"], {})
        g["new_sig"] = sig(g, g["art"], igdb_on)
        if g["new_sig"] != g["sig"] or stale(g):
            out.append(g)
    return out


def adopt(store) -> int:
    """Once, for the writes made before ``written.wrote`` was kept: the descriptions that are Liner
    Notes' own word for word, the lead of the article their credit names as Liner Notes writes it,
    or the summary of the game's IGDB match with IGDB's credit. A credited article that isn't the
    game's article now was written for an earlier match, and is marked ``LOST``. Anything else (a
    description edited since, any credit, genre or date) can't be told from a scraper's and is never
    touched. Returns how many were adopted."""
    if store.setting("written_adopted"):
        return 0
    rows = store.all("""SELECT g.key, g.description, m.qid, i.enwiki, ig.game AS igdb_game, ig.data AS igdb_data,
                               w.sig, w.wrote, w.at
                        FROM games g LEFT JOIN matches m ON m.key = g.key
                        LEFT JOIN items i ON i.qid = m.qid
                        LEFT JOIN igdb ig ON ig.key = g.key
                        LEFT JOIN written w ON w.key = g.key
                        WHERE g.description LIKE '%CC BY-SA 4.0.' OR g.description LIKE ?""",
                     ("%" + IGDB_CREDIT,))
    prefix, suffix = CREDIT.split("{title}")
    keep = []
    for r in rows:
        had = wrote(r)
        if "desc" in had:
            continue
        text = r["description"]
        src = None
        last = text.rsplit("\n\n", 1)[-1]
        if last.startswith(prefix) and last.endswith(suffix):
            title = last[len(prefix):-len(suffix)]
            if text == article_text(store, title):
                src = {"qid": r["qid"] if r["enwiki"] == title else LOST}
        elif last == IGDB_CREDIT and r["igdb_game"] is not None:
            try:
                summary = igdb.facts(json.loads(r["igdb_data"] or "{}"))["summary"]
            except ValueError:
                summary = ""
            if summary and text == f"{summary}\n\n{IGDB_CREDIT}":
                src = {"igdb": r["igdb_game"]}
        if src is None:
            continue
        had["desc"] = {"text": text, **src}
        keep.append((r["key"], r["sig"] if r["sig"] is not None else "", json.dumps(had, ensure_ascii=False),
                     r["at"] if r["at"] is not None else time.time()))
    store.many("INSERT OR REPLACE INTO written(key, sig, wrote, at) VALUES(?,?,?,?)", keep)
    store.set_setting("written_adopted", True)
    return len(keep)


def to_match(store, games: list[dict]) -> list[dict]:
    """Of `games`, those lacking pictures that IGDB should be asked about now, with their item's facts."""
    now = time.time()
    want = [g for g in games if lacks_pictures(g) and igdb.due(
        {"game": g["igdb_game"], "tried_at": g["igdb_at"]} if g["igdb_at"] else None, g["item_at"], now)]
    if not want:
        return []
    facts = {}
    qids = sorted({g["qid"] for g in want if g["qid"]})
    for i in range(0, len(qids), 500):
        batch = qids[i:i + 500]
        for r in store.all(f"SELECT qid, facts FROM items WHERE qid IN ({','.join('?' * len(batch))})", batch):
            facts[r["qid"]] = r["facts"]
    return [{**g, "facts": facts.get(g["qid"])} for g in want]


# -- history --------------------------------------------------------------------------------

def article_text(store, title: str | None) -> str:
    """An article's lead as a gamelist description: plain paragraphs, cut at a paragraph near
    LEAD_MAX characters, and the credit Wikipedia's licence asks for."""
    if not title:
        return ""
    row = store.one("SELECT lead FROM articles WHERE title = ?", (title,))
    text = gems._plain(row["lead"]) if row else ""
    if not text:
        return ""
    kept: list[str] = []
    for para in text.split("\n"):
        if kept and sum(len(p) + 2 for p in kept) + len(para) > LEAD_MAX:
            break
        kept.append(para)
    body = "\n\n".join(kept)
    if len(body) > LEAD_MAX:
        body = body[:LEAD_MAX].rsplit(" ", 1)[0] + "…"
    return f"{body}\n\n{CREDIT.format(title=title)}"


def wikidata_fields(store, g: dict) -> dict:
    """Developer, publisher, genre and a release day from the game's Wikidata item, as the gamelist
    writes them; only those Wikidata has."""
    if not g.get("qid"):
        return {}
    row = store.one("SELECT facts FROM items WHERE qid = ?", (g["qid"],))
    try:
        raw = (json.loads(row["facts"] or "{}") if row else {}).get("facts", {})
    except ValueError:
        return {}
    ids = {v["id"] for p in ("P178", "P123", "P136") for v in raw.get(p, []) if "id" in v}
    labels = {}
    if ids:
        q = ",".join("?" * len(ids))
        labels = {r["qid"]: r["label"] for r in store.all(f"SELECT qid, label FROM labels WHERE qid IN ({q})",
                                                           sorted(ids)) if r["label"]}

    def named(prop: str) -> str:
        return ", ".join(dict.fromkeys(labels[v["id"]] for v in raw.get(prop, []) if v.get("id") in labels))
    out = {"developer": named("P178"), "publisher": named("P123")}
    genre = named("P136")
    out["genre"] = genre[:1].upper() + genre[1:]
    sysdef = systems.get(g["system"])
    here = set(sysdef.platforms) if sysdef else set()
    days = [v["date"] for v in raw.get("P577", []) if len(v.get("date") or "") == 10]
    on_system = [v["date"] for v in raw.get("P577", []) if len(v.get("date") or "") == 10 and v.get("platform") in here]
    out["released"] = min(on_system or days or [""])
    return {k: v for k, v in out.items() if v}


def es_date(day: str) -> str:
    """'1992-09-01' as EmulationStation writes it; '' for anything not known to the day."""
    return f"{day[:4]}{day[5:7]}{day[8:10]}T000000" if len(day) == 10 and day[4] == day[7] == "-" else ""


# -- pictures -------------------------------------------------------------------------------

@dataclass
class Fill:
    """What one game's gamelist entry gets: fields (tag -> text) and pictures (paths in the system
    folder, written already)."""
    path: str  # the game, relative to its system folder
    name: str
    fields: dict = field(default_factory=dict)
    cover: str = ""
    shots: list = field(default_factory=list)
    sources: dict = field(default_factory=dict)  # tag -> {"qid": ...} or {"igdb": ...}, what each field came from
    replace: dict = field(default_factory=dict)  # tag -> the text Liner Notes wrote there for an old match
    # What apply did: the text tags it wrote ({tag: text}), and those no longer Liner Notes' own
    # (taken out, or changed in the gamelist since they were written).
    put: dict = field(default_factory=dict)
    let_go: set = field(default_factory=set)

    def empty(self) -> bool:
        return not (self.fields or self.cover or self.shots or self.replace)


def _free(images: Path, stem: str, what: str, ext: str) -> Path:
    """A name in images/ that no picture has, whatever its type: <stem>-<what><ext>, then with 2, 3...
    after <what>, so the pictures of a game number on from those it has."""
    n = 1
    while True:
        base = f"{stem}-{what}{n if n > 1 else ''}"
        if not any((images / (base + e)).exists() for e in library.IMAGE_EXT | {ext}):
            return images / (base + ext)
        n += 1


def _put(images: Path, stem: str, what: str, data: bytes, ext: str) -> str:
    images.mkdir(parents=True, exist_ok=True)
    dest = _free(images, stem, what, ext)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return f"images/{dest.name}"


def _copy(images: Path, stem: str, what: str, src: Path) -> str:
    images.mkdir(parents=True, exist_ok=True)
    dest = _free(images, stem, what, src.suffix.lower())
    tmp = dest.with_name(dest.name + ".part")
    shutil.copyfile(src, tmp)
    os.replace(tmp, dest)
    return f"images/{dest.name}"


class Pictures:
    """Fetches IGDB's pictures, one every IGDB_GAP seconds. `get(url)` returns the bytes (igdb.get)."""

    def __init__(self, get=igdb.get, sleep=time.sleep, clock=time.time, stop=None):
        self.get, self.sleep, self.clock, self.stop = get, sleep, clock, stop
        self._last = 0.0
        self.fetched = 0

    def fetch(self, urls: list[str]) -> tuple[bytes, str] | None:
        """The first of `urls` that gives a picture a handheld shows (bytes, extension), or None.
        A failure that passes is raised: the run stops and tries again later."""
        for url in urls:
            if self.stop is not None and self.stop.is_set():
                raise igdb.Stopped()
            wait = igdb.IMAGE_GAP - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
            self._last = self.clock()
            try:
                data = self.get(url)
            except igdb.TooLarge:
                continue
            except Exception as e:
                if igdb.transient(e):
                    raise
                continue  # 404 and the like: this size isn't there
            ext = igdb.kind_of(data)
            if ext:
                self.fetched += 1
                return data, ext
        return None


def plan(store, g: dict, sdir: Path, art_root: Path, pictures: Pictures | None) -> Fill:
    """What to write for one game, its pictures already saved in `sdir`/images. `pictures` None: no
    IGDB (not set up)."""
    rel = g["path"]
    is_dir = (sdir / rel).is_dir()
    stem = PurePosixPath(rel).name if is_dir else PurePosixPath(rel).stem
    fill = Fill(path=rel, name=g["name"])
    ig = {}
    if pictures is not None and g.get("igdb_game"):
        row = store.one("SELECT data FROM igdb WHERE key = ?", (g["key"],))
        try:
            ig = json.loads(row["data"]) if row else {}
        except ValueError:
            ig = {}
    from_igdb = igdb.facts(ig) if ig else {}
    had = wrote(g)
    for tag in stale(g):
        fill.replace[tag] = had[tag]["text"]
    gap = {tag: not g[col] or tag in fill.replace for tag, col in TEXT_TAGS.items()}
    by_wd, by_igdb = {"qid": g.get("qid")}, {"igdb": g.get("igdb_game")}
    if gap["desc"]:
        text = article_text(store, g.get("enwiki")) if g.get("revid") else ""
        if text:
            fill.fields["desc"], fill.sources["desc"] = text, by_wd
        elif from_igdb.get("summary"):
            fill.fields["desc"], fill.sources["desc"] = f"{from_igdb['summary']}\n\n{IGDB_CREDIT}", by_igdb
    wd = wikidata_fields(store, g)
    for tag in ("developer", "publisher", "genre"):
        if gap[tag] and (wd.get(tag) or from_igdb.get(tag)):
            fill.fields[tag] = wd.get(tag) or from_igdb[tag]
            fill.sources[tag] = by_wd if wd.get(tag) else by_igdb
    if gap["releasedate"]:
        day = es_date(wd.get("released") or "")
        if day:
            fill.fields["releasedate"], fill.sources["releasedate"] = day, by_wd
        elif es_date(from_igdb.get("released") or ""):
            fill.fields["releasedate"] = es_date(from_igdb["released"])
            fill.sources["releasedate"] = by_igdb
    images = sdir / "images"
    art = g.get("art") or {}

    def local(kind: str) -> Path | None:
        p = Path(art_root) / art[kind] if art.get(kind) else None
        return p if p is not None and p.is_file() else None
    if not g["cover"]:
        got = pictures.fetch([igdb.cover_url(ig["cover"]["image_id"])]) \
            if pictures is not None and (ig.get("cover") or {}).get("image_id") else None
        if got:
            fill.cover = _put(images, stem, "boxart", *got)
        elif local("box"):
            fill.cover = _copy(images, stem, "boxart", local("box"))
    if g["screenshots"] in ("", "[]"):
        if local("snap"):
            fill.shots.append(_copy(images, stem, "screenshot", local("snap")))
        if pictures is not None:
            room = SHOTS - (1 if local("title") else 0)  # the title screen keeps the last place
            for s in (ig.get("screenshots") or []):
                if len(fill.shots) >= room:
                    break
                got = pictures.fetch(igdb.shot_urls(s["image_id"])) if s.get("image_id") else None
                if got:
                    fill.shots.append(_put(images, stem, "screenshot", *got))
        if local("title") and len(fill.shots) < SHOTS:
            fill.shots.append(_copy(images, stem, "screenshot", local("title")))
    return fill


# -- the gamelist ---------------------------------------------------------------------------

class Unreadable(Exception):
    """A gamelist.xml that isn't XML: left alone rather than written over."""


def _text(el: ET.Element, tag: str) -> str:
    v = el.findtext(tag)
    return v.strip() if v else ""


def _set(el: ET.Element, tag: str, value: str) -> None:
    sub = el.find(tag)
    if sub is None:
        sub = ET.SubElement(el, tag)
    sub.text = value


def _names_file(sdir: Path, el: ET.Element, tag: str) -> bool:
    rel = library._inside(_text(el, tag))
    return bool(rel) and (sdir / rel).is_file()


def apply(sdir: Path, fills: list[Fill]) -> int:
    """Write `fills` into the system folder's gamelist.xml, filling only what is empty there.
    Returns how many entries changed. Raises ``Unreadable`` for a gamelist that isn't XML."""
    fills = [f for f in fills if not f.empty()]
    if not fills:
        return 0
    gl = sdir / "gamelist.xml"
    with LOCK:
        mode = None
        if gl.is_file():
            try:
                tree = ET.parse(gl)
            except ET.ParseError as e:
                raise Unreadable(f"{gl}: {e}") from e
            root = tree.getroot()
            mode = gl.stat().st_mode & 0o777
        else:
            root = ET.Element("gameList")
            tree = ET.ElementTree(root)
        entries = {}
        for el in root.iter("game"):
            rel = library._inside(_text(el, "path"))
            if rel:
                entries.setdefault(rel, el)
        changed = 0
        for f in fills:
            el = entries.get(f.path)
            if el is None and not (f.fields or f.cover or f.shots):
                f.let_go |= set(f.replace)  # its entry is gone: nothing of Liner Notes' is left to undo
                continue
            if el is None:
                el = ET.SubElement(root, "game")
                _set(el, "path", f"./{f.path}")
                _set(el, "name", f.name)
                entries[f.path] = el
            before = ET.tostring(el)
            for tag, old in f.replace.items():
                now = _text(el, tag)
                if now != old.strip():
                    f.let_go.add(tag)  # changed since: the owner's now (or already empty: filled below)
                elif tag in f.fields:
                    _set(el, tag, f.fields[tag])
                    f.put[tag] = f.fields[tag]
                else:
                    el.remove(el.find(tag))
                    f.let_go.add(tag)
            for tag, value in f.fields.items():
                if not _text(el, tag):
                    _set(el, tag, value)
                    f.put[tag] = value
                    f.let_go.discard(tag)
            cover = f"./{f.cover}" if f.cover else ""
            if cover:
                for tag in COVER_TAGS:
                    if not _names_file(sdir, el, tag):
                        _set(el, tag, cover)
            if f.shots:
                first = f"./{f.shots[0]}"
                # <image> is the big picture of a game view: a screen from the game, not the box.
                shown = library._inside(_text(el, "image"))
                boxes = {library._inside(_text(el, t)) for t in COVER_TAGS} - {None}
                if not _names_file(sdir, el, "image") or shown in boxes:
                    _set(el, "image", first)
                if not _names_file(sdir, el, "screenshot"):
                    _set(el, "screenshot", first)
            elif cover and not _names_file(sdir, el, "image"):
                _set(el, "image", cover)
            if ET.tostring(el) != before:
                changed += 1
        if not changed:
            return 0
        _save(tree, gl, mode)
        return changed


def _save(tree: ET.ElementTree, gl: Path, mode: int | None) -> None:
    """Write a gamelist whole: to a temporary file, given the old one's mode, renamed into place."""
    ET.indent(tree, space="\t")
    tmp = gl.with_name(gl.name + ".part")
    try:
        with open(tmp, "wb") as f:
            f.write(b'<?xml version="1.0"?>\n')  # as scrapers write it
            tree.write(f, encoding="utf-8", xml_declaration=False)
            f.write(b"\n")
        if mode is not None and stat.S_IMODE(tmp.stat().st_mode) != mode:
            try:
                os.chmod(tmp, mode)
            except PermissionError:
                # A ZFS dataset with aclmode=restricted (TrueNAS) refuses chmod: there the
                # folder's inherited ACL, not the mode, decides who may read the new file.
                pass
        os.replace(tmp, gl)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def drop_rough_days(store, roots: dict[str, Path]) -> int:
    """Take out of the gamelists the release dates written from IGDB before Liner Notes asked how
    well IGDB knows them: a release known only to the year is dated 31 December, which a front end
    shows as that day. A date goes only while it is still IGDB's, IGDB now says it isn't a day, and
    Wikidata doesn't give the same day. Needs the matches read with ``release_dates``
    (igdb.refresh). Returns how many dates were taken out; their folders are read again."""
    rows = store.all("""SELECT g.key, g.library, g.folder, g.system, g.path, g.released, m.qid, i.data
                        FROM games g JOIN igdb i ON i.key = g.key LEFT JOIN matches m ON m.key = g.key
                        WHERE i.game IS NOT NULL AND g.released != ''""")
    groups: dict[tuple[str, str], dict[str, str]] = {}
    for r in rows:
        if r["library"] not in roots:
            continue
        try:
            data = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        rough = igdb.first_day(data)
        if ("release_dates" not in data or not rough or r["released"] != rough
                or igdb.facts(data)["released"] == rough or wikidata_fields(store, dict(r)).get("released") == rough):
            continue
        groups.setdefault((r["library"], r["folder"]), {})[r["path"]] = es_date(rough)
    dropped = 0
    for (lib, folder), dates in sorted(groups.items()):
        n = _drop_dates(roots[lib] / folder, dates)
        if n:
            dropped += n
            library.save(store, lib, roots[lib], folders=[folder])
    return dropped


def _drop_dates(sdir: Path, dates: dict[str, str]) -> int:
    """Remove ``releasedate`` from the entries of `dates` ({game path: date}) that still say that date."""
    gl = sdir / "gamelist.xml"
    if not gl.is_file():
        return 0
    with LOCK:
        try:
            tree = ET.parse(gl)
        except ET.ParseError:
            return 0
        dropped = 0
        for el in tree.getroot().iter("game"):
            rel = library._inside(_text(el, "path"))
            sub = el.find("releasedate")
            if rel in dates and sub is not None and (sub.text or "").strip() == dates[rel]:
                el.remove(sub)
                dropped += 1
        if dropped:
            _save(tree, gl, gl.stat().st_mode & 0o777)
        return dropped


def remember(store, done: list[tuple[dict, Fill]]) -> None:
    """Each game written (or found to have nothing to write), with the fill `apply` took: its sig, and
    the text it holds that Liner Notes wrote and where that came from."""
    now = time.time()
    rows = []
    for g, f in done:
        had = wrote(g)
        for tag in f.let_go:
            had.pop(tag, None)
        for tag, text in f.put.items():
            had[tag] = {"text": text, **f.sources.get(tag, {"qid": g.get("qid")})}
        rows.append((g["key"], g["new_sig"], json.dumps(had, ensure_ascii=False), now))
    store.many("INSERT OR REPLACE INTO written(key, sig, wrote, at) VALUES(?,?,?,?)", rows)
