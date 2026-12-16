"""The monthly pressing: what the sources say, read once and merged by every install.

docs/design/shared-data.md, sections 2 to 4. A pressing is a folder (a GitHub release, once
published) of

    index.json                 the table of contents: format, tag, sources, every file's sha256
    shared.jsonl.gz            labels, studios, machines and their articles, year articles
    <system>.jsonl.gz          the system's catalogue and credits
    <system>.articles.jsonl.gz the system's Wikipedia articles

A data file is gzip JSON lines: the first line a header (``{"pressing": 1, "tag": ..., "system":
..., "part": ...}``), every line after it one row naming its table in ``t``, with the store's
column names. Columns the store keeps as JSON text (aliases, facts, sections) are plain JSON in the
pack, and ``places`` a list. The writer and the reader are both here, so the build and the install
share one definition (``TABLES``).

The pressing is a source, never an override. Merging a file writes only the tables a first-hand
read writes, newer wins (a row's own ``fetched_at``, an article's ``revid``, the catalogue's read
time in the index), and every merge of a system's file ends in ``corrections.apply``, as
``history.refresh_catalog`` does. It never writes matches, corrections, stamp or need overrides,
not_interested, opened, requests, devices, cards, art, igdb, or any setting but ``pressing``.

Rows are validated, never trusted: ids and years by form, every value into SQL as a parameter, and
article HTML reduced again through ``wikipedia.reduce`` so a pack can't bring a tag the app
wouldn't keep. A table or field this version doesn't know is skipped and counted; a format newer
than this version knows is refused whole.
"""

from __future__ import annotations

import datetime
import gzip
import hashlib
import html
import json
import re
import subprocess
import time
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

from . import __version__, corrections, history, machines, systems
from .wiki import wikidata, wikipedia

FORMAT = 1  # the newest file format this version reads and writes
INDEX = "index.json"
SHARED = "shared"
PARTS = ("data", "articles", "shared")  # "frames" (phase 8) is a tar, not JSON lines
MAX_LINE = 8 * 1024 * 1024  # a longer line refuses the file: no article comes near it
SETTING = "pressing"  # {"tag", "files": {name: sha256}, "merged_at"}
SOURCES = {
    "wikidata": {"licence": "CC0-1.0", "url": "https://www.wikidata.org",
                 "catalog_reading": wikidata.CATALOG_READING, "identifiers_read": wikidata.IDENTIFIERS_READ},
    "wikipedia": {"licence": "CC-BY-SA-4.0", "url": "https://en.wikipedia.org"},
}
YEARS = (1900, 2100)  # a year outside these is not one
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_TAG = re.compile(r"\d{4}-\d{2}(\.\d+)?")
_WORD = re.compile(r"[a-z_]{0,24}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


class Refused(Exception):
    """A pressing or a file of one that is not merged at all, with why."""


# -- what a row may hold -----------------------------------------------------------------------
# Each check returns the value as the store keeps it, or BAD. A bad key refuses the row; any other
# bad field takes its default.

BAD = object()


def _qid(v):
    return v if isinstance(v, str) and corrections.QID_RE.fullmatch(v) else BAD


def _qid_or_none(v):
    return None if v is None else _qid(v)


def _system(v):
    return v if isinstance(v, str) and systems.get(v) else BAD


def _text(v):
    return v if isinstance(v, str) else BAD


def _text_or_none(v):
    return None if v is None else _text(v)


def _word(v):
    return v if isinstance(v, str) and _WORD.fullmatch(v) else BAD


def _count(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else BAD


def _revid(v):
    return None if v is None else (v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else BAD)


def _year(v):
    if v is None:
        return None
    return v if isinstance(v, int) and not isinstance(v, bool) and YEARS[0] <= v <= YEARS[1] else BAD


def _day(v):
    return v if isinstance(v, str) and (v == "" or _DAY.fullmatch(v)) else BAD


def _time(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 4e9 else BAD


def _names(v):
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        return BAD
    return json.dumps(v, ensure_ascii=False)


def _places(v):
    if not isinstance(v, list) or not all(isinstance(x, str) and corrections.QID_RE.fullmatch(x) for x in v):
        return BAD
    return " ".join(v)


def _object(v):
    return json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else BAD


def _infobox(v):
    if not isinstance(v, list) or not all(isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x)
                                          for x in v):
        return BAD
    return json.dumps(v, ensure_ascii=False)


def _sections(v):
    if not isinstance(v, list):
        return BAD
    for s in v:
        if not (isinstance(s, dict) and isinstance(s.get("title"), str) and isinstance(s.get("html"), str)
                and isinstance(s.get("level"), int) and 2 <= s["level"] <= 6):
            return BAD
    return v  # reduced again before it is stored (_again)


# table -> {field: (check, default)}; a default of BAD makes the field the row's key or required.
TABLES = {
    "catalog": {"system": (_system, BAD), "qid": (_qid, BAD), "label": (_text, BAD), "aliases": (_names, "[]"),
                "year": (_year, None), "enwiki": (_text_or_none, None), "links": (_count, 0), "kind": (_word, ""),
                "released": (_day, ""), "others": (_names, "[]"), "places": (_places, "")},
    "items": {"qid": (_qid, BAD), "label": (_text_or_none, None), "description": (_text_or_none, None),
              "enwiki": (_text_or_none, None), "facts": (_object, "{}"), "fetched_at": (_time, None)},
    "labels": {"qid": (_qid, BAD), "label": (_text_or_none, None), "enwiki": (_text_or_none, None),
               "fetched_at": (_time, None)},
    "studios": {"qid": (_qid, BAD), "label": (_text_or_none, None), "enwiki": (_text_or_none, None),
                "facts": (_object, "{}"), "fetched_at": (_time, None)},
    "machines": {"system": (_system, BAD), "qid": (_qid_or_none, None), "enwiki": (_text_or_none, None),
                 "facts": (_object, "{}"), "infobox": (_infobox, "[]"), "fetched_at": (_time, None)},
    "articles": {"title": (_text, BAD), "revid": (_revid, None), "lead": (_text, BAD), "sections": (_sections, BAD),
                 "words": (_count, 0), "fetched_at": (_time, None), "checked_at": (_time, None)},
}
# Which source each table's rows came from: a row with no time of its own takes the file's read_at.
SOURCE_OF = {"catalog": "wikidata", "items": "wikidata", "labels": "wikidata", "studios": "wikidata",
             "machines": "wikidata", "articles": "wikipedia"}


def check_row(table: str, row: dict, skipped: dict) -> dict | None:
    """The row as the store keeps it, or None when its key or a required field is bad. Fields this
    version doesn't know, and bad optional ones, are counted in `skipped`."""
    spec = TABLES[table]
    out = {}
    for k in row:
        if k != "t" and k not in spec:
            _bump(skipped, "fields", f"{table}.{k}")
    for k, (fn, default) in spec.items():
        v = fn(row[k]) if k in row else BAD
        if v is BAD:
            if default is BAD:
                _bump(skipped, "invalid", table)
                return None
            if k in row:
                _bump(skipped, "fields", f"{table}.{k} (bad)")
            v = default
        out[k] = v
    return out


def _bump(d: dict, kind: str, key: str) -> None:
    d.setdefault(kind, {})
    d[kind][key] = d[kind].get(key, 0) + 1


# -- the article HTML, reduced again ---------------------------------------------------------

_TAGNAME = re.compile(r"[a-z][a-z0-9]{0,15}")


class _Parsoid(HTMLParser):
    """Stored article HTML back into the form wikipedia.reduce reads: every attribute gone but a
    link's, a Wikipedia link as Parsoid writes one (rel mw:WikiLink, href ./Title) and a link out
    as mw:ExtLink. Anything else reduce drops or keeps by its own allow-list."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []

    def handle_starttag(self, tag, attrs):
        if not _TAGNAME.fullmatch(tag):
            return
        if tag != "a":
            self.out.append(f"<{tag}>")
            return
        a = {k: v or "" for k, v in attrs}
        if a.get("data-wiki"):
            href = urllib.parse.quote(a["data-wiki"].replace(" ", "_"), safe="!$&'()*+,;=:@/")
            self.out.append(f'<a rel="mw:WikiLink" href="./{html.escape(href)}">')
        elif a.get("href", "").startswith(("http://", "https://")):
            self.out.append(f'<a rel="mw:ExtLink" href="{html.escape(a["href"])}">')
        else:
            self.out.append("<a>")

    def handle_endtag(self, tag):
        if _TAGNAME.fullmatch(tag):
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        self.out.append(html.escape(data, quote=False))


def _parsoid(stored: str) -> str:
    p = _Parsoid()
    p.feed(stored)
    p.close()
    return "".join(p.out)


def again(lead: str, sections: list[dict]) -> dict:
    """An article as a pressing carries it, reduced again by the app's own rules
    (wikipedia.reduce): {lead, sections, words}. A stored article comes back unchanged."""
    page = _parsoid(lead) + "".join(
        f"<h{s['level']}>{html.escape(s['title'], quote=False)}</h{s['level']}>" + _parsoid(s["html"])
        for s in sections)
    return wikipedia.reduce(page)


# -- writing ------------------------------------------------------------------------------------

def file_name(system: str | None, part: str) -> str:
    if part == "shared":
        return f"{SHARED}.jsonl.gz"
    return f"{system}.jsonl.gz" if part == "data" else f"{system}.{part}.jsonl.gz"


class Writer:
    """One data file: the header, then rows, gzip level 9 with no time in it, so the same rows make
    the same bytes. ``close`` returns the file's entry for the index."""

    def __init__(self, folder: Path, tag: str, system: str | None, part: str):
        self.name = file_name(system, part)
        self.path = Path(folder) / self.name
        self.system, self.part = system, part
        self.rows: dict[str, int] = {}
        self.read_at: dict[str, float] = {}
        self._raw = open(self.path, "wb")
        self._gz = gzip.GzipFile(filename="", mode="wb", compresslevel=9, fileobj=self._raw, mtime=0)
        self._line({"pressing": FORMAT, "tag": tag, "system": system, "part": part})

    def _line(self, obj: dict) -> None:
        self._gz.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")

    def row(self, table: str, row: dict) -> None:
        self._line({"t": table, **row})
        self.rows[table] = self.rows.get(table, 0) + 1

    def close(self) -> dict:
        self._gz.close()
        self._raw.close()
        data = self.path.read_bytes()
        return {"name": self.name, "system": self.system, "part": self.part, "format": FORMAT,
                "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "rows": self.rows,
                "read_at": self.read_at}


def write_index(folder: Path, tag: str, files: list[dict], built: float | None = None,
                withdrawn: list[dict] | None = None) -> dict:
    """index.json for the files written: the pressing's table of contents."""
    built = time.time() if built is None else built
    index = {"pressing": FORMAT, "tag": tag,
             "built": datetime.datetime.fromtimestamp(built, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "app": f"liner-notes@{_commit()}", "min_app": __version__, "sources": SOURCES,
             "files": files, "withdrawn": withdrawn or []}
    (Path(folder) / INDEX).write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return index


def _commit() -> str:
    """This checkout's commit, else the version (an install from the Docker image has no git)."""
    try:
        out = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=Path(__file__).parent,
                             capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return __version__


def _source_catalog(r: dict) -> dict:
    """A catalogue row as Wikidata gave it: what corrections replaced (catalog.fixed) put back."""
    fixed = corrections._json(r.get("fixed"))
    r = {**r, **{k: fixed[k] for k in corrections.COLUMNS if k in fixed}}
    return {"system": r["system"], "qid": r["qid"], "label": r["label"], "aliases": corrections._list(r["aliases"]),
            "year": r["year"], "enwiki": r["enwiki"], "links": r["links"] or 0, "kind": r["kind"] or "",
            "released": r["released"] or "", "others": corrections._list(r["others"]),
            "places": (r["places"] or "").split()}


def _loads(raw, default):
    try:
        v = json.loads(raw) if raw else default
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


def _article(r: dict) -> dict:
    return {"title": r["title"], "revid": r["revid"], "lead": r["lead"] or "",
            "sections": _loads(r["sections"], []), "words": r["words"] or 0,
            "fetched_at": r["fetched_at"], "checked_at": r["checked_at"]}


def _refs(raw: str | None) -> set[str]:
    """Every Wikidata id a JSON column names."""
    return set(re.findall(r'"(Q[1-9]\d{0,11})"', raw or ""))


def export(store, folder: Path, system_ids: list[str], tag: str | None = None) -> dict:
    """Write a pressing of `system_ids` from what `store` holds, as the sources gave it (before any
    correction): for tests and a first look. The build (phase 3) reads the sources instead.
    Returns the index."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    now = time.time()
    tag = tag or datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m")
    files, named, titles_shared, years = [], set(), set(), set()
    for sid in system_ids:
        if not systems.get(sid):
            raise ValueError(f"Not a system Liner Notes knows: {sid}")
        state = store.one("SELECT fetched_at FROM catalog_state WHERE system = ?", (sid,))
        cat = store.all("SELECT * FROM catalog WHERE system = ? ORDER BY qid", (sid,))
        qids = [r["qid"] for r in cat]
        items = _in(store, "SELECT * FROM items WHERE label IS NOT NULL AND qid IN ({}) ORDER BY qid", qids)
        w = Writer(folder, tag, sid, "data")
        if state and state["fetched_at"]:
            w.read_at["wikidata"] = state["fetched_at"]
            for r in cat:
                w.row("catalog", _source_catalog(r))
                if r["year"]:
                    years.add(r["year"])
        for r in items:
            w.row("items", {"qid": r["qid"], "label": r["label"], "description": r["description"],
                            "enwiki": r["enwiki"], "facts": _loads(r["facts"], {}), "fetched_at": r["fetched_at"]})
            named |= _refs(r["facts"])
        files.append(w.close())
        wanted = sorted({r["enwiki"] for r in cat if r["enwiki"]} | {r["enwiki"] for r in items if r["enwiki"]})
        w = Writer(folder, tag, sid, "articles")
        for r in _in(store, "SELECT * FROM articles WHERE title IN ({}) ORDER BY title", wanted):
            w.row("articles", _article(r))
            w.read_at["wikipedia"] = max(w.read_at.get("wikipedia", 0), r["checked_at"])
        files.append(w.close())
    # shared: the machines and their articles, the engineers', the years', the studios the credits
    # name, and the labels of everything named.
    w = Writer(folder, tag, None, "shared")
    for r in _in(store, "SELECT * FROM machines WHERE system IN ({}) ORDER BY system", list(system_ids)):
        w.row("machines", {"system": r["system"], "qid": r["qid"], "enwiki": r["enwiki"],
                           "facts": _loads(r["facts"], {}), "infobox": _loads(r["infobox"], []),
                           "fetched_at": r["fetched_at"]})
        named |= _refs(r["facts"]) | ({r["qid"]} if r["qid"] else set())
        if r["enwiki"]:
            titles_shared.add(r["enwiki"])
    titles_shared |= {e["title"] for e in machines.ENGINEERS if any(m[0] in system_ids for m in e["machines"])}
    titles_shared |= {f"{y} in video games" for y in years}
    studios = _in(store, "SELECT * FROM studios WHERE label IS NOT NULL AND qid IN ({}) ORDER BY qid", sorted(named))
    for r in studios:
        w.row("studios", {"qid": r["qid"], "label": r["label"], "enwiki": r["enwiki"],
                          "facts": _loads(r["facts"], {}), "fetched_at": r["fetched_at"]})
        named |= _refs(r["facts"])
    for r in _in(store, "SELECT * FROM labels WHERE qid IN ({}) ORDER BY qid", sorted(named)):
        w.row("labels", {"qid": r["qid"], "label": r["label"], "enwiki": r["enwiki"], "fetched_at": r["fetched_at"]})
    for r in _in(store, "SELECT * FROM articles WHERE title IN ({}) ORDER BY title", sorted(titles_shared)):
        w.row("articles", _article(r))
        w.read_at["wikipedia"] = max(w.read_at.get("wikipedia", 0), r["checked_at"])
    files.insert(0, w.close())
    return write_index(folder, tag, files, built=now)


def _in(store, sql: str, keys: list[str]) -> list[dict]:
    out = []
    for i in range(0, len(keys), 500):  # SQLite's limit on parameters, with room to spare
        batch = keys[i:i + 500]
        out += store.all(sql.format(",".join("?" * len(batch))), batch)
    return out


# -- reading ------------------------------------------------------------------------------------

def _version(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "0")[:3])


def read_index(folder: Path) -> dict:
    """The pressing's index, or Refused: not a pressing, a newer format than this version reads, or
    one that needs a newer Liner Notes. Its files are those of the newest format this version
    reads, one per system and part."""
    try:
        index = json.loads((Path(folder) / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refused(f"No pressing here: {e}") from None
    if not isinstance(index, dict) or not isinstance(index.get("pressing"), int) \
            or not isinstance(index.get("files"), list) or not _TAG.fullmatch(str(index.get("tag", ""))):
        raise Refused("Not a pressing's index.")
    if index["pressing"] > FORMAT:
        raise Refused(f"The {index['tag']} pressing is format {index['pressing']}; this Liner Notes reads "
                      f"format {FORMAT} and older. It needs a newer Liner Notes.")
    if _version(str(index.get("min_app", "0"))) > _version(__version__):
        raise Refused(f"The {index['tag']} pressing needs Liner Notes {index['min_app']} or newer.")
    best: dict[tuple, dict] = {}
    for f in index["files"]:
        if not (isinstance(f, dict) and isinstance(f.get("name"), str) and f.get("part") in PARTS
                and isinstance(f.get("format"), int) and _SHA256.fullmatch(str(f.get("sha256", "")))
                and re.fullmatch(r"[a-z0-9_.-]+", f["name"]) and "/" not in f["name"]):
            continue
        if f["format"] > FORMAT or (f["part"] != "shared" and not systems.get(str(f.get("system")))):
            continue
        key = (f.get("system"), f["part"])
        if key not in best or f["format"] > best[key]["format"]:
            best[key] = f
    index["files"] = list(best.values())
    return index


def rows(path: Path, entry: dict, tag: str):
    """The header's checks, then each line of a data file as a dict. Refused: a file that isn't
    the one the index names (its sha256), a header for another file, a newer format, a line past
    MAX_LINE or one that isn't JSON."""
    path = Path(path)
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
    except OSError as e:
        raise Refused(f"{entry['name']}: {e}") from None
    if digest.hexdigest() != entry["sha256"]:
        raise Refused(f"{entry['name']} is not the file the index names (its sha256 differs).")
    with gzip.open(path, "rb") as f:
        try:
            header = json.loads(f.readline(MAX_LINE))
        except (ValueError, OSError, EOFError) as e:
            raise Refused(f"{entry['name']}: no header ({e})") from None
        if not isinstance(header, dict) or not isinstance(header.get("pressing"), int):
            raise Refused(f"{entry['name']}: no header")
        if header["pressing"] > FORMAT:
            raise Refused(f"{entry['name']} is format {header['pressing']}; this Liner Notes reads {FORMAT}.")
        if (header.get("system"), header.get("part"), header.get("tag")) != (entry.get("system"), entry["part"], tag):
            raise Refused(f"{entry['name']}: its header names another file.")
        while True:
            try:
                line = f.readline(MAX_LINE + 1)
            except (OSError, EOFError) as e:
                raise Refused(f"{entry['name']}: {e}") from None
            if not line:
                return
            if len(line) > MAX_LINE:
                raise Refused(f"{entry['name']}: a line longer than {MAX_LINE} bytes.")
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                raise Refused(f"{entry['name']}: a line that isn't JSON.") from None
            if isinstance(row, dict):
                yield row


# -- merging ------------------------------------------------------------------------------------

def merge(store, folder: Path, system_ids: list[str] | None = None, force: bool = False,
          progress=None) -> dict:
    """Merge a pressing in `folder`: shared first, then each system's data and articles (only
    `system_ids`' when given), each file in its own transaction, then the library's games of every
    system whose catalogue moved are matched again (pins kept). Ranking again is the caller's
    (Service.rerank). A file already merged (same sha256) is skipped unless `force`. Returns
    {tag, files: [each file's report], systems: [catalogues replaced]}."""
    folder = Path(folder)
    index = read_index(folder)
    want = None if system_ids is None else set(system_ids)
    todo = sorted((f for f in index["files"] if f["part"] == "shared" or want is None or f.get("system") in want),
                  key=lambda f: (f["part"] != "shared", str(f.get("system")), f["part"] == "articles"))
    reports, moved = [], []
    for f in todo:
        if progress:
            progress(f"Merging the {index['tag']} pressing: {f['name']}")
        rep = merge_file(store, index, f, folder / f["name"], force=force)
        reports.append(rep)
        if rep.get("catalog"):
            moved.append(f["system"])
    for sid in moved:
        history.match_system(store, sid)
    return {"tag": index["tag"], "files": reports, "systems": moved}


def merge_file(store, index: dict, entry: dict, path: Path, force: bool = False) -> dict:
    """Merge one file of a pressing in one transaction (docs/design/shared-data.md section 4).
    Refused when the file can't be trusted; returns what it wrote, kept and skipped."""
    name, tag, system = entry["name"], index["tag"], entry.get("system")
    done = store.setting(SETTING, {}) or {}
    if not force and (done.get("files") or {}).get(name) == entry["sha256"]:
        return {"name": name, "already": True}
    read_at = {k: v for k, v in (entry.get("read_at") or {}).items() if _time(v) is not BAD}
    skipped: dict = {}
    by_table: dict[str, list[dict]] = {}
    for raw in rows(path, entry, tag):
        t = raw.get("t")
        if t not in TABLES:
            _bump(skipped, "tables", str(t)[:40])
            continue
        row = check_row(t, raw, skipped)
        if row is None:
            continue
        if t in ("catalog", "machines") and entry["part"] != "shared" and row["system"] != system:
            _bump(skipped, "invalid", t)  # a system's file speaks of that system only
            continue
        if "fetched_at" in row and row["fetched_at"] is None:
            row["fetched_at"] = read_at.get(SOURCE_OF[t])
        if "checked_at" in row and row["checked_at"] is None:
            row["checked_at"] = row["fetched_at"]
        if "fetched_at" in row and row["fetched_at"] is None:
            _bump(skipped, "invalid", t)  # no time to weigh it by
            continue
        by_table.setdefault(t, []).append(row)
    articles = _reduced(store, by_table.pop("articles", []), skipped)
    now = time.time()
    rep = {"name": name, "written": {}, "kept": {}, "skipped": skipped}
    with store._write_lock, store.connect() as db:
        try:
            if entry["part"] == "data" and "wikidata" in read_at:
                rep["catalog"] = _catalog(db, system, by_table.pop("catalog", []), read_at["wikidata"],
                                          index.get("sources") or {})
            elif by_table.pop("catalog", None):
                _bump(skipped, "invalid", "catalog")  # no read time: nothing to weigh it by
            for t in ("items", "labels", "studios", "machines"):
                if t in by_table:
                    n = _newer(db, t, by_table[t])
                    rep["written"][t], rep["kept"][t] = n, len(by_table[t]) - n
            if articles:
                n = _articles(db, articles, now)
                rep["written"]["articles"], rep["kept"]["articles"] = n, len(articles) - n
            if system:
                corrections.apply(db, system)
            done = _json_setting(db)
            if done.get("tag") != tag:
                done["tag"] = tag
            done.setdefault("files", {})[name] = entry["sha256"]
            done["merged_at"] = now
            db.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = "
                       "excluded.value", (SETTING, json.dumps(done)))
        except BaseException:
            db.rollback()
            raise
    store.log("pressing", f"Merged {name} from the {tag} pressing: " + _said(rep))
    return rep


def _json_setting(db) -> dict:
    r = db.execute("SELECT value FROM settings WHERE key = ?", (SETTING,)).fetchone()
    try:
        v = json.loads(r[0]) if r else {}
    except (TypeError, ValueError):
        v = {}
    return v if isinstance(v, dict) else {}


def _said(rep: dict) -> str:
    parts = [f"{n:,} {t}" for t, n in rep["written"].items() if n]
    if rep.get("catalog"):
        parts.insert(0, f"a catalogue of {rep['catalog']:,}")
    kept = sum(rep["kept"].values())
    out = ", ".join(parts) or "nothing newer"
    if kept:
        out += f"; kept {kept:,} read here more recently"
    bad = sum(n for kind in rep["skipped"].values() for n in kind.values())
    if bad:
        out += f"; skipped {bad:,} rows or fields it doesn't know"
    return out


def _catalog(db, system: str, rows_: list[dict], read: float, sources: dict) -> int | None:
    """Replace the system's catalogue when the pressing read it after this install did, as
    history.refresh_catalog does: what the dumps said of each game (dumped) stays, the joins are
    marked to run again, and the catalogue's age is the pressing's read, not now. Returns how many
    games, or None when the install's own read is newer."""
    state = db.execute("SELECT fetched_at FROM catalog_state WHERE system = ?", (system,)).fetchone()
    if state and state[0] and state[0] >= read:
        return None
    dumped = dict(db.execute("SELECT qid, dumped FROM catalog WHERE system = ? AND dumped IS NOT NULL",
                             (system,)).fetchall())
    db.execute("DELETE FROM catalog WHERE system = ?", (system,))
    db.executemany(
        "INSERT OR REPLACE INTO catalog(system, qid, label, aliases, year, enwiki, links, kind, released, others, "
        "places, dumped) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        [(system, r["qid"], r["label"], r["aliases"], r["year"], r["enwiki"], r["links"], r["kind"], r["released"],
          r["others"], r["places"], dumped.get(r["qid"])) for r in rows_])
    reading = (sources.get("wikidata") or {}).get("catalog_reading")
    stale = not isinstance(reading, int) or reading < wikidata.CATALOG_READING  # read again for what it lacks
    db.execute("INSERT OR REPLACE INTO catalog_state(system, fetched_at, count, reread) VALUES(?,?,?,?)",
               (system, read, len(rows_), int(stale)))
    db.execute("UPDATE known_state SET linked_at = 0 WHERE system = ?", (system,))
    db.execute("UPDATE dump_state SET linked_at = 0 WHERE system = ?", (system,))
    db.execute("DELETE FROM wiki_failures WHERE kind = 'catalog' AND key = ?", (system,))
    return len(rows_)


_KEYS = {"items": "qid", "labels": "qid", "studios": "qid", "machines": "system"}


def _newer(db, table: str, rows_: list[dict]) -> int:
    """Write each row whose local copy is missing or was read before the pressing's. Returns how
    many were written."""
    cols = list(TABLES[table])
    key = _KEYS[table]
    sql = (f"INSERT INTO {table}({', '.join(cols)}) VALUES({', '.join('?' * len(cols))}) "
           f"ON CONFLICT({key}) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in cols if c != key)} "
           f"WHERE {table}.fetched_at < excluded.fetched_at")
    before = db.total_changes
    db.executemany(sql, [tuple(r[c] for c in cols) for r in rows_])
    return db.total_changes - before


def _reduced(store, rows_: list[dict], skipped: dict) -> list[dict]:
    """The articles that may be newer than the install's (missing, or a higher revid), each reduced
    again (``again``); the rest are kept back as they are, to bring their check time forward."""
    if not rows_:
        return []
    have = {r["title"]: r["revid"] or 0 for r in _in(store, "SELECT title, revid FROM articles WHERE title IN ({})",
                                                       [r["title"] for r in rows_])}
    out = []
    for r in rows_:
        if r["title"] in have and (r["revid"] or 0) <= have[r["title"]]:
            out.append({**r, "same": True})
            continue
        try:
            doc = again(r["lead"], r["sections"])
        except Exception:  # an article reduce can't read is not stored
            _bump(skipped, "invalid", "articles")
            continue
        out.append({**r, "lead": doc["lead"], "sections": json.dumps(doc["sections"], ensure_ascii=False),
                    "words": doc["words"]})
    return out


def _articles(db, rows_: list[dict], now: float) -> int:
    """Write each article whose revision is newer than the install's; an article it has at the
    same revision takes the pressing's check time when that is later. The copy's fetched_at is
    now, so what reads new articles (techniques.index) reads these too; checked_at is the
    pressing's read, so the age of the check stays true. Returns how many were written."""
    written = 0
    for r in rows_:
        if r.get("same"):
            db.execute("UPDATE articles SET checked_at = ? WHERE title = ? AND COALESCE(revid, 0) = ? "
                       "AND checked_at < ?", (r["checked_at"], r["title"], r["revid"] or 0, r["checked_at"]))
            continue
        cur = db.execute(
            "INSERT INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(title) DO UPDATE SET revid = excluded.revid, lead = excluded.lead, "
            "sections = excluded.sections, words = excluded.words, fetched_at = excluded.fetched_at, "
            "checked_at = excluded.checked_at WHERE COALESCE(articles.revid, 0) < COALESCE(excluded.revid, 0)",
            (r["title"], r["revid"], r["lead"], r["sections"], r["words"], now, r["checked_at"]))
        if cur.rowcount:
            written += 1
            db.execute("DELETE FROM wiki_failures WHERE kind = 'article' AND key = ?", (r["title"],))
    return written
