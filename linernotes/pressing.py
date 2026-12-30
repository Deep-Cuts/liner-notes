"""The monthly pressing: what the sources say, read once and merged by every install.

docs/design/shared-data.md, sections 2 to 4. A pressing is a folder (a GitHub release, once
published) of

    index.json                 the table of contents: format, tag, sources, every file's sha256
    shared.jsonl.gz            labels, studios, machines and their articles, year articles, what
                               MAME and Wikipedia say games need, the hidden gems
    <system>.jsonl.gz          the system's catalogue and credits, dump lists, rdb names and
                               picture-name index
    <system>.articles.jsonl.gz the system's Wikipedia articles
    <system>.frames.tar        Picture Disc's frames for the system's titles, as
                               <system>/<sha1>/<take>.png (their index lines are the
                               data file's ``frames`` rows)

A data file is gzip JSON lines: the first line a header (``{"pressing": 1, "tag": ..., "system":
..., "part": ...}``), every line after it one row naming its table in ``t``, with the store's
column names. Columns the store keeps as JSON text (aliases, facts, sections) are plain JSON in the
pack, and ``places`` a list. The writer and the reader are both here, so the build and the install
share one definition (``TABLES``).

The pressing is a source, never an override. Merging a file writes only the tables a first-hand
read writes, newer wins (a row's own ``fetched_at``, an article's ``revid``, the catalogue's read
time in the index), and every merge of a system's file ends in ``corrections.apply``, as
``history.refresh_catalog`` does. The joins (dumps to the catalogue, names for search) are never
in a pressing: the merge makes them as a names pass does (``_join``). It never writes matches,
corrections, stamp or need overrides, not_interested, opened, requests, devices, cards, art, igdb,
or any setting but ``pressing``, the source states a first-hand read keeps (MAME's, Wikipedia's
needs', the gems') and the versions ``names.settle`` keeps.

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
import io
import json
import os
import random
import re
import shutil
import subprocess
import tarfile
import time
import urllib.error
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

from . import __version__, adult, art, boxart, clones, corrections, dumps, frames, gems, history, library, machines, names
from . import needs, systems, welcome
from .wiki import wikidata, wikipedia

FORMAT = 1  # the newest file format this version reads and writes
INDEX = "index.json"
SHARED = "shared"
PARTS = ("data", "articles", "shared", "frames", "tosec")  # "frames" is a tar of PNGs, not JSON lines
MAX_LINE = 8 * 1024 * 1024  # a longer line refuses the file: no article comes near it
SETTING = "pressing"  # {"tag", "files": {name: sha256}, "merged_at"}
WITHDRAWN = ("kind", "system", "key", "day", "ref")  # what the index says of a withdrawal: never its why
SOURCES = {
    "wikidata": {"licence": "CC0-1.0", "url": "https://www.wikidata.org",
                 "catalog_reading": wikidata.CATALOG_READING, "identifiers_read": wikidata.IDENTIFIERS_READ},
    "wikipedia": {"licence": "CC-BY-SA-4.0", "url": "https://en.wikipedia.org"},
    # The dump lists come through libretro-database's metadat copy, the names from its rdb files.
    "libretro-database": {"licence": "CC-BY-SA-4.0", "url": names.SOURCE["url"],
                          "names_reading": names.READING, "dumps_reading": dumps.READING,
                          "dumps_linking": dumps.LINKING},
    "libretro-thumbnails": {"licence": "names only", "url": "https://github.com/libretro-thumbnails"},
    "no-intro": {"licence": "No-Intro's terms", "url": "https://datomatic.no-intro.org/terms.html"},
    "redump": {"licence": "public domain (Redump's statement)", "url": "https://redump.info/about"},
    "retool": {"licence": "BSD-3-Clause", "url": clones.SOURCE["url"]},
    "mame": {"licence": "GPL-2.0-or-later (facts only)", "url": "https://www.mamedev.org",
             "reading": needs.MAME_READING},
}
TOSEC = "tosec"  # a tosec file's read_at, and its source: TOSEC's lists of the computers' files (tosec.py)
# The sources a file's read_at may name beside wikidata and wikipedia: a system's dump lists and its
# rdb names; and in shared, MAME's machine list, Wikipedia's input-device categories, the gem search.
DUMPS, NAMES, PICTURES, MAME, WIKI_NEEDS, GEMS = "dumps", "names", "pictures", "mame", "wikipedia-needs", "gems"
FRAMES = "frames"  # a data file's read_at for its frames rows: they replace the takes a pressing gave before
PNG_MAX = 4 * 1024 * 1024  # a frame larger than this is not one (Picture Disc's are 1 to 13 KB)
# A frames tar is streamed to disk under this cap, never held whole (names.stream), on the build's
# side and an install's: the computers' frames come to about 330 MB (Picture Disc's design, section
# 14), and GitHub takes up to 2 GB a release asset. An install's is held to the size the index gives.
FRAMES_MAX = 1024 * 1024 * 1024
YEARS = (1900, 2100)  # a year outside these is not one
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_TAG = re.compile(r"\d{4}-\d{2}(\.\d+)?")
_WORD = re.compile(r"[a-z_]{0,24}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SHA1 = re.compile(r"[0-9a-f]{40}")
_SHA1_PREFIX = re.compile(r"[0-9a-f]{16}")
_CRC = re.compile(r"[0-9a-f]{8}")


class Refused(Exception):
    """A pressing or a file of one that is not merged at all, with why."""


class Unread(Refused):
    """What came is no pressing's index at all: half a file, a sign-in page, a folder not mounted."""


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


def _key(v):
    return v if isinstance(v, str) and 0 < len(v) <= 500 else BAD


def _sha1(v):
    return v if isinstance(v, str) and _SHA1.fullmatch(v) else BAD


def _sha1_prefix(v):
    return v if isinstance(v, str) and _SHA1_PREFIX.fullmatch(v) else BAD


def _crc(v):
    return None if v is None else (v if isinstance(v, str) and _CRC.fullmatch(v) else BAD)


def _size(v):
    return None if v is None else _count(v)


def _month(v):
    return None if v is None else (v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 12 else BAD)


def _grp(v):
    """A clone group as the lists give it: never one a correction made (corrections.APART)."""
    return v if _key(v) is not BAD and not v.startswith(corrections.APART) else BAD


def _dump_source(v):
    return v if v in dumps.SOURCE_NAMES else BAD


def _files(v):
    if not isinstance(v, dict) or not all(isinstance(k, str) and isinstance(x, str) for k, x in v.items()):
        return BAD
    return v


def _png(v):
    """A picture's name in a repository's folder: no folders in it."""
    return v if _key(v) is not BAD and v.endswith(".png") and "/" not in v and "\\" not in v else BAD


def _png_or_empty(v):
    return "" if v == "" else _png(v)


def _art_kind(v):
    return v if v in art.KINDS else BAD


def _need_source(v):
    return v if v in ("mame", "wikipedia") else BAD


def _need(v):
    return v if isinstance(v, str) and v in needs.NEEDS else BAD


def _level(v):
    return v if v in (needs.REQUIRED, needs.OPTIONAL) else BAD


def _cell(v):
    """A frames index cell: text with no tab or line break in it, as index.tsv holds it."""
    return v if isinstance(v, str) and len(v) <= 200 and not any(c in v for c in "\t\r\n") else BAD


def _list_name(v):
    return v if _cell(v) is not BAD and _WORD.fullmatch(v.replace("-", "_")) else BAD


def _take(v):
    return v if isinstance(v, str) and frames._TAKE.fullmatch(v) else BAD


def _frame_kind(v):
    return v if v in frames.KINDS else BAD


def _rank(v):
    return v if _count(v) is not BAD and v >= 1 else BAD


def _grp_or_empty(v):
    """A frame's title: '' for a dump no list this pressing reads gives a title (a computer's)."""
    return "" if v == "" else (v if _grp(v) is not BAD and _cell(v) is not BAD else BAD)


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
    # A system's dump lists as read (dumps.read, mame.keep): each dump with the clone group its lists
    # give it, the games (one a group, as the lists and the rdb gave them, before any correction),
    # the games each compilation carries, and the files read. Never the joins (titles.qid, work_qid,
    # how; catalog.dumped): an install makes those itself (dumps.link).
    "dumps": {"system": (_system, BAD), "sha1": (_sha1, BAD), "name": (_text, BAD), "crc32": (_crc, None),
              "size": (_size, None), "serial": (_text, ""), "region": (_text, ""), "langs": (_text, ""),
              "flags": (_text, ""), "source": (_dump_source, BAD), "grp": (_grp, BAD)},
    "titles": {"system": (_system, BAD), "grp": (_grp, BAD), "name": (_text, BAD), "sort_name": (_text, ""),
               "year": (_year, None), "month": (_month, None), "developer": (_text, ""), "publisher": (_text, ""),
               "genre": (_text, ""), "kind": (_word, "")},
    "title_parts": {"system": (_system, BAD), "grp": (_grp, BAD), "name": (_key, BAD)},
    "dump_state": {"system": (_system, BAD), "files": (_files, {})},
    # libretro-database's names for the system (names.collapse of its rdb): what search finds where
    # no dump lists are read, and the chips, fan translations and years the lists lack where they are.
    "known_names": {"system": (_system, BAD), "key": (_key, BAD), "title": (_key, BAD), "year": (_year, None),
                    "developer": (_text, ""), "publisher": (_text, ""), "genre": (_text, ""), "langs": (_text, ""),
                    "fan_langs": (_text, ""), "chip": (_text, ""), "size": (_size, None)},
    # Which picture names the system's libretro-thumbnails repositories have (boxart.indexed): each
    # repository read, then its names, a link given as the file it leads to.
    "art_repos": {"system": (_system, BAD), "repo": (_key, BAD)},
    "art_names": {"system": (_system, BAD), "repo": (_key, BAD), "kind": (_art_kind, BAD), "name": (_png, BAD),
                  "target": (_png_or_empty, "")},
    # shared: what MAME's machine list and Wikipedia's categories say games need, and the hidden gems.
    "needs_found": {"source": (_need_source, BAD), "subject": (_key, BAD), "need": (_need, BAD),
                    "level": (_level, BAD)},
    "gems": {"title": (_key, BAD), "snippet": (_text, ""), "fetched": (_time, None), "why": (_text_or_none, None),
             "why_rev": (_revid, None)},
    # Picture Disc's takes for the system's titles: each its index line as the frames release gave it
    # (frames.COLUMNS), with the title's clone group and that release's tag (frames.EXTRA). The
    # pictures are in <system>.frames.tar.
    "frames": {"system": (_system, BAD), "sha1": (_sha1, BAD), "list": (_list_name, ""), "kind": (_frame_kind, BAD),
               "rank": (_rank, BAD), "take": (_take, BAD), "width": (_count, 0), "height": (_count, 0),
               "bytes": (_rank, BAD), "frame": (_count, 0), "recipe": (_cell, ""), "by": (_cell, ""),
               "day": (_day, ""), "grp": (_grp_or_empty, ""), "tag": (_cell, "")},
    # TOSEC's lists of a computer's files (tosec.py): a file's sha1 cut to its first 16 hex digits
    # (tosec.PREFIX), TOSEC's name for it and the list's category ("games", "compilations").
    "tosec": {"sha1": (_sha1_prefix, BAD), "name": (_text, BAD), "category": (_text, BAD)},
}
# The tables only a system's file carries, each of that system, and those only shared carries.
SYSTEM_TABLES = ("catalog", "dumps", "titles", "title_parts", "dump_state", "known_names", "art_repos", "art_names",
                 "frames")
SHARED_TABLES = ("needs_found", "gems")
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
    page = _parsoid(wikipedia.mend(lead)) + "".join(
        f"<h{s['level']}>{html.escape(s['title'], quote=False)}</h{s['level']}>" + _parsoid(wikipedia.mend(s["html"]))
        for s in sections)
    return wikipedia.reduce(page)


# -- writing ------------------------------------------------------------------------------------

def file_name(system: str | None, part: str) -> str:
    if part == "shared":
        return f"{SHARED}.jsonl.gz"
    if part == "frames":
        return f"{system}.frames.tar"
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

    def raw(self, table: str, line: bytes) -> None:
        """A row as a text file of masters carries it, written as it is (``pack``)."""
        self._gz.write(line + b"\n")
        self.rows[table] = self.rows.get(table, 0) + 1

    def close(self) -> dict:
        self._gz.close()
        self._raw.close()
        data = self.path.read_bytes()
        return {"name": self.name, "system": self.system, "part": self.part, "format": FORMAT,
                "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "rows": self.rows,
                "read_at": self.read_at}


def sources_said(sources: dict | None) -> dict:
    """What an index says of its sources: SOURCES, with what this build read added (MAME's
    release), and the sources a build carries only when it read them (Picture Disc's frames)."""
    said = {k: {**v, **((sources or {}).get(k) or {})} for k, v in SOURCES.items()}
    said.update({k: v for k, v in (sources or {}).items() if k not in SOURCES and isinstance(v, dict)})
    return said


def write_index(folder: Path, tag: str, files: list[dict], built: float | None = None,
                withdrawn: list[dict] | None = None, sources: dict | None = None, said: dict | None = None,
                scope: dict | None = None) -> dict:
    """index.json for the files written: the pressing's table of contents, its sources as
    ``sources_said`` gives them, or exactly `said` (what masters' state.json kept)."""
    built = time.time() if built is None else built
    said = sources_said(sources) if said is None else said
    index = {"pressing": FORMAT, "tag": tag,
             "built": datetime.datetime.fromtimestamp(built, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "app": f"liner-notes@{_commit()}", "min_app": __version__, "sources": said,
             "files": files, "withdrawn": [{k: w[k] for k in WITHDRAWN if k in w} for w in withdrawn or []]}
    if scope:  # what the pressing leaves out, by _left: an install keeps its own rows of those
        index["withheld"] = {sid: " ".join(sorted(map(_left, {*scope["qids"].get(sid, ()), *scope["grps"].get(sid, ())})))
                             for sid in sorted({*scope["qids"], *scope["grps"]}) if scope["qids"].get(sid) or scope["grps"].get(sid)}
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


def _art_base_key(png_name: str) -> str:
    stem = png_name[:-4] if png_name.lower().endswith(".png") else png_name
    disp = names.display(stem)
    return names.name_key(disp) if disp else ""


def _tosec_title_key(name: str, category: str) -> str:
    from . import tosec
    title = tosec.parse(name, category)["name"] if name else ""
    return names.name_key(title) if title else ""


def _adult_scope_for_system(sid: str, cat_rows: list[dict], item_rows: list[dict], dump_rows: list[dict],
                            title_rows: list[dict], known_rows: list[dict], adult_label_qids: set[str],
                            seed_shas: set[str], seed_title_keys=()) -> dict:
    """Compute adult identifiers to withhold from an outward pressing for one system."""
    qids: set[str] = set()
    shas: set[str] = {h.lower() for h in seed_shas if h}
    grps: set[str] = set()
    title_keys: set[str] = {k for k in seed_title_keys if k}

    for r in item_rows:
        facts = r.get("facts")
        facts_json = json.dumps(facts) if isinstance(facts, dict) else (facts or "")
        if adult._item_has_adult_genre(facts_json, adult_label_qids):
            qids.add(r["qid"])
    for r in dump_rows:
        sh = (r.get("sha1") or "").lower()
        if sh in shas or adult.TAG_RE.search(r.get("name") or ""):
            if sh:
                shas.add(sh)
            if r.get("grp"):
                grps.add(r["grp"])
    for r in title_rows:
        if adult._is_adult_genre(r.get("genre")) and r.get("grp"):
            grps.add(r["grp"])
    for r in known_rows:
        if adult._is_adult_genre(r.get("genre")):
            k = names.name_key(r.get("title") or "")
            if k:
                title_keys.add(k)

    def _cat_names(row: dict) -> list[str]:
        aliases = row.get("aliases")
        if isinstance(aliases, str):
            aliases = _loads(aliases, [])
        return [nm for nm in [row.get("label")] + list(aliases or ()) if nm]

    for r in title_rows:
        if r.get("grp") in grps:
            k = names.name_key(r.get("name") or "")
            if k:
                title_keys.add(k)
    for r in cat_rows:
        if r.get("qid") in qids:
            for nm in _cat_names(r):
                k = names.name_key(nm)
                if k:
                    title_keys.add(k)

    for r in cat_rows:
        if r["qid"] in qids:
            continue
        cnames = _cat_names(r)
        if any(names.name_key(nm) in title_keys for nm in cnames):
            qids.add(r["qid"])
            for nm in cnames:
                k = names.name_key(nm)
                if k:
                    title_keys.add(k)
    for r in title_rows:
        grp = r.get("grp")
        if grp and grp not in grps:
            k = names.name_key(r.get("name") or "")
            if k and k in title_keys:
                grps.add(grp)

    for r in dump_rows:
        sh = (r.get("sha1") or "").lower()
        grp = r.get("grp") or ""
        if grp in grps or (sh and sh in shas):
            if sh:
                shas.add(sh)
            if grp:
                grps.add(grp)

    mame = set(grps) if sid in dumps.FROM_MAME else set()
    adult_ew: set[str] = set()
    safe_ew: set[str] = set()
    for r in cat_rows:
        ew = r.get("enwiki")
        if ew:
            (adult_ew if r["qid"] in qids else safe_ew).add(ew)
    for r in item_rows:
        ew = r.get("enwiki")
        if ew:
            (adult_ew if r["qid"] in qids else safe_ew).add(ew)

    return {
        "qids": qids,
        "grps": grps,
        "shas": shas,
        "sha_prefixes": {h[:16] for h in shas},
        "title_keys": title_keys,
        "adult_enwiki": adult_ew - safe_ew,
        "safe_enwiki": safe_ew,
        "mame": mame,
    }


def _pack_adult_scope(root: Path) -> dict:
    """Scan a masters tree to build the adult metadata filter for ``pack``."""
    seed_shas: dict[str, set[str]] = {}
    adult_dir = root / "adult"
    if adult_dir.is_dir():
        for p in sorted(adult_dir.glob("*.tsv")):
            if not p.is_file() or p.name.startswith("."):
                continue
            for sid, sh, _d in adult.parse_adult_tsv(p.read_text(encoding="utf-8"), frames._OURS):
                seed_shas.setdefault(sid, set()).add(sh.lower())

    adult_label_qids: set[str] = set()
    all_safe_ew: set[str] = set()
    all_adult_ew: set[str] = set()
    tree = text_tree(root)
    for sid, part, paths in tree:
        if part != "shared":
            continue
        for p in paths:
            for row, _line in text_rows(p):
                t = row.get("t")
                if t == "labels" and row.get("label"):
                    if " ".join(row["label"].lower().split()) in adult.ADULT_LABELS:
                        adult_label_qids.add(row["qid"])
                elif t in ("machines", "studios") and row.get("enwiki"):
                    all_safe_ew.add(row["enwiki"])

    tosec_keys: dict[str, set[str]] = {}
    for sid, part, paths in tree:
        if part != "tosec" or not sid:
            continue
        prefs = {h[:16] for h in seed_shas.get(sid, ())}
        keys = tosec_keys.setdefault(sid, set())
        for p in paths:
            for row, _line in text_rows(p):
                if row.get("t") != "tosec":
                    continue
                sh = (row.get("sha1") or "").lower()
                nm = row.get("name") or ""
                cat = row.get("category") or ""
                if sh in prefs or "adult" in cat.lower() or adult.TAG_RE.search(nm):
                    k = _tosec_title_key(nm, cat)
                    if k:
                        keys.add(k)

    qids: dict[str, set[str]] = {}
    grps: dict[str, set[str]] = {}
    shas: dict[str, set[str]] = {s: set(v) for s, v in seed_shas.items()}
    sha_prefixes: dict[str, set[str]] = {s: {h[:16] for h in v} for s, v in seed_shas.items()}
    title_keys: dict[str, set[str]] = {s: set(v) for s, v in tosec_keys.items()}
    raw_articles: dict[str, set[str]] = {}
    mame: set[str] = set()

    for sid, part, paths in tree:
        if part != "data" or not sid:
            continue
        cat_rows, item_rows, dump_rows, title_rows, known_rows = [], [], [], [], []
        for p in paths:
            for row, _line in text_rows(p):
                t = row.get("t")
                if t == "catalog":
                    cat_rows.append(row)
                elif t == "items":
                    item_rows.append(row)
                elif t == "dumps":
                    dump_rows.append(row)
                elif t == "titles":
                    title_rows.append(row)
                elif t == "known_names":
                    known_rows.append(row)
        got = _adult_scope_for_system(
            sid, cat_rows, item_rows, dump_rows, title_rows, known_rows,
            adult_label_qids, seed_shas.get(sid, set()), tosec_keys.get(sid, ()),
        )
        qids[sid] = got["qids"]
        grps[sid] = got["grps"]
        shas[sid] = got["shas"]
        sha_prefixes[sid] = got["sha_prefixes"]
        title_keys[sid] = got["title_keys"]
        raw_articles[sid] = got["adult_enwiki"]
        all_adult_ew |= got["adult_enwiki"]
        all_safe_ew |= got["safe_enwiki"]
        mame |= got["mame"]

    shared_articles = all_adult_ew - all_safe_ew
    articles = {sid: ew - all_safe_ew for sid, ew in raw_articles.items()}
    return {
        "qids": qids, "grps": grps, "shas": shas, "sha_prefixes": sha_prefixes,
        "title_keys": title_keys, "articles": articles, "shared_articles": shared_articles,
        "mame": mame,
    }


def _export_adult_scope(store, system_ids: list[str], shared_ids: list[str], frames_from: Path | None) -> dict:
    """Build the adult metadata filter for an outward ``export(..., text=False)`` run."""
    seed_shas: dict[str, set[str]] = {}
    if frames_from is not None:
        for sid, sh in adult._frames_entries(Path(frames_from)):
            seed_shas.setdefault(sid, set()).add(sh.lower())
    adult_label_qids = {
        r["qid"] for r in store.all("SELECT qid, label FROM labels WHERE label IS NOT NULL")
        if " ".join(r["label"].lower().split()) in adult.ADULT_LABELS
    }
    all_safe_ew: set[str] = set()
    all_adult_ew: set[str] = set()
    for r in _in(store, "SELECT enwiki FROM machines WHERE enwiki IS NOT NULL AND system IN ({})", shared_ids):
        all_safe_ew.add(r["enwiki"])
    for r in store.all("SELECT enwiki FROM studios WHERE enwiki IS NOT NULL"):
        all_safe_ew.add(r["enwiki"])

    qids: dict[str, set[str]] = {}
    grps: dict[str, set[str]] = {}
    shas: dict[str, set[str]] = {s: set(v) for s, v in seed_shas.items()}
    sha_prefixes: dict[str, set[str]] = {s: {h[:16] for h in v} for s, v in seed_shas.items()}
    title_keys: dict[str, set[str]] = {}
    raw_articles: dict[str, set[str]] = {}
    mame: set[str] = set()

    for sid in system_ids:
        cat_rows = store.all("SELECT qid, label, aliases, enwiki FROM catalog WHERE system = ?", (sid,))
        cat_qids = [r["qid"] for r in cat_rows]
        item_rows = _in(store, "SELECT qid, enwiki, facts FROM items WHERE label IS NOT NULL AND qid IN ({})", cat_qids)
        held = store.all("SELECT d.sha1, d.name, d.grp, t.grp AS title_grp FROM dumps d "
                         "LEFT JOIN titles t ON t.id = d.title WHERE d.system = ?", (sid,))
        dump_rows = [{"sha1": d["sha1"], "name": d["name"], "grp": d["grp"] or d["title_grp"]} for d in held]
        held_grps = {d["grp"] for d in dump_rows if d["grp"]}
        title_rows = [r for r in store.all("SELECT grp, name, genre FROM titles WHERE system = ?", (sid,))
                      if r["grp"] in held_grps]
        known_rows = store.all("SELECT title, genre FROM known_names WHERE system = ? AND source = 'libretro'", (sid,))
        got = _adult_scope_for_system(
            sid, cat_rows, item_rows, dump_rows, title_rows, known_rows,
            adult_label_qids, seed_shas.get(sid, set()),
        )
        qids[sid] = got["qids"]
        grps[sid] = got["grps"]
        shas[sid] = got["shas"]
        sha_prefixes[sid] = got["sha_prefixes"]
        title_keys[sid] = got["title_keys"]
        raw_articles[sid] = got["adult_enwiki"]
        all_adult_ew |= got["adult_enwiki"]
        all_safe_ew |= got["safe_enwiki"]
        mame |= got["mame"]

    shared_articles = all_adult_ew - all_safe_ew
    articles = {sid: ew - all_safe_ew for sid, ew in raw_articles.items()}
    return {
        "qids": qids, "grps": grps, "shas": shas, "sha_prefixes": sha_prefixes,
        "title_keys": title_keys, "articles": articles, "shared_articles": shared_articles,
        "mame": mame,
    }


def _skip_adult_row(table: str, row: dict, system: str | None, scope: dict | None) -> bool:
    """Return True when a row belongs to an adult game withheld from an outward pressing."""
    if not scope:
        return False
    if table in ("catalog", "items"):
        return row.get("qid") in scope["qids"].get(system, ())
    if table == "labels":
        return any(row.get("qid") in qids for qids in scope["qids"].values())
    if table == "dumps":
        return (row.get("grp") in scope["grps"].get(system, ())
                or (row.get("sha1") or "").lower() in scope["shas"].get(system, ()))
    if table in ("titles", "title_parts"):
        return row.get("grp") in scope["grps"].get(system, ())
    if table == "known_names":
        return (adult._is_adult_genre(row.get("genre"))
                or names.name_key(row.get("title") or "") in scope["title_keys"].get(system, ()))
    if table == "art_names":
        return (bool(adult.TAG_RE.search(row.get("name") or "") or adult.TAG_RE.search(row.get("target") or ""))
                or _art_base_key(row.get("name") or "") in scope["title_keys"].get(system, ()))
    if table == "articles":
        blocked = scope["articles"].get(system, ()) if system else scope["shared_articles"]
        return row.get("title") in blocked
    if table == "tosec":
        nm = row.get("name") or ""
        cat = row.get("category") or ""
        return ("adult" in cat.lower()
                or bool(adult.TAG_RE.search(nm))
                or (row.get("sha1") or "").lower() in scope["sha_prefixes"].get(system, ())
                or _tosec_title_key(nm, cat) in scope["title_keys"].get(system, ()))
    if table == "gems":
        return row.get("title") in scope["shared_articles"]
    if table == "needs_found":
        src = row.get("source")
        subj = row.get("subject")
        return ((src == "wikipedia" and subj in scope["shared_articles"])
                or (src == "mame" and subj in scope["mame"]))
    return False


def export(store, folder: Path, system_ids: list[str], tag: str | None = None,
           withdrawn: list[dict] | None = None, sources: dict | None = None,
           frames_from: Path | None = None, frames_read: float | None = None, text: bool = False,
           retool_licence: str | None = None, shared_systems: list[str] | None = None,
           refuse=None, slices: dict[str, float] | None = None) -> dict:
    """Write a pressing of `system_ids` from what `store` holds, as the sources gave it (before any
    correction). The build (pressbuild.py) reads the sources into a store of its own, then writes
    it out here with the rows `withdrawn` names left out of that store, the list in the index, and
    `sources` adding what it read (commits, MAME's release). With `frames_from`, a frames folder as
    frames.py reads it holding the takes chosen for each title (pressbuild.read_frames), each
    system's takes go in as `frames` rows of its data file, read at `frames_read`, and its pictures
    in `<system>.frames.tar`. Returns the index.

    With `text`, `folder` is a masters tree and the same rows go into its data/ as sorted text
    (TextWriter), each system's files and shared.jsonl replaced, and what the rows can't carry into
    data/state.json (``write_state``, with `retool_licence` and `slices` when given): returns the
    state. `shared_systems` names extra systems already in the tree whose machines, engineers, years
    and referenced labels/studios stay in shared.jsonl during a partial export. `refuse`, when given,
    is called by TextWriter as ``refuse(table, row, system)`` and skips rows that return truthy.
    Frames are never exported as text: masters' frames/ is Picture Disc's."""
    folder = Path(folder)
    if text and frames_from is not None:
        raise ValueError("Frames go into masters through picture-disc publish, not press export --text.")
    out = folder / TEXT if text else folder
    out.mkdir(parents=True, exist_ok=True)

    def writer(sid, part):
        return TextWriter(out, sid, part, refuse=refuse) if text else Writer(out, tag, sid, part)

    now = time.time()
    tag = tag or datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m")
    shared_ids = sorted(set(system_ids) | set(shared_systems or ()))
    scope = None if text else _export_adult_scope(store, system_ids, shared_ids, frames_from)
    files, named, titles_shared, years = [], set(), set(), set()
    for sid in system_ids:
        if not systems.get(sid):
            raise ValueError(f"Not a system Liner Notes knows: {sid}")
        state = store.one("SELECT fetched_at FROM catalog_state WHERE system = ?", (sid,))
        cat = store.all("SELECT * FROM catalog WHERE system = ? ORDER BY qid", (sid,))
        qids = [r["qid"] for r in cat]
        items = _in(store, "SELECT * FROM items WHERE label IS NOT NULL AND qid IN ({}) ORDER BY qid", qids)
        w = writer(sid, "data")
        kept_cat = []
        if state and state["fetched_at"]:
            w.read_at["wikidata"] = state["fetched_at"]
            for r in cat:
                if _skip_adult_row("catalog", r, sid, scope):
                    continue
                kept_cat.append(r)
                w.row("catalog", _source_catalog(r))
                if r["year"]:
                    years.add(r["year"])
        kept_items = []
        for r in items:
            if _skip_adult_row("items", r, sid, scope):
                continue
            kept_items.append(r)
            w.row("items", {"qid": r["qid"], "label": r["label"], "description": r["description"],
                            "enwiki": r["enwiki"], "facts": _loads(r["facts"], {}), "fetched_at": r["fetched_at"]})
            named |= _refs(r["facts"])
        _export_lists(store, w, sid, scope)
        tar = None
        if frames_from is not None and _time(frames_read) is not BAD:
            tar = _export_frames(w, folder, sid, Path(frames_from), frames_read,
                                 extra_adult_shas=scope["shas"].get(sid) if scope else None)
        files.append(w.close())
        wanted = sorted({r["enwiki"] for r in kept_cat if r["enwiki"]} | {r["enwiki"] for r in kept_items if r["enwiki"]})
        w = writer(sid, "articles")
        for r in _in(store, "SELECT * FROM articles WHERE title IN ({}) ORDER BY title", wanted):
            if _skip_adult_row("articles", r, sid, scope):
                continue
            w.row("articles", _article(r))
            w.read_at["wikipedia"] = max(w.read_at.get("wikipedia", 0), r["checked_at"])
        files.append(w.close())
        if tar:
            files.append(tar)
    extra = [s for s in shared_ids if s not in set(system_ids)]
    if extra:
        for r in _in(store, "SELECT DISTINCT year FROM catalog WHERE year IS NOT NULL AND system IN ({})", extra):
            years.add(r["year"])
        for r in _in(store, "SELECT DISTINCT i.facts FROM items i JOIN catalog c ON c.qid = i.qid "
                            "WHERE i.label IS NOT NULL AND c.system IN ({})", extra):
            named |= _refs(r["facts"])
    # shared: the machines and their articles, the engineers', the years', the studios the credits
    # name, and the labels of everything named.
    w = writer(None, "shared")
    for r in _in(store, "SELECT * FROM machines WHERE system IN ({}) ORDER BY system", shared_ids):
        w.row("machines", {"system": r["system"], "qid": r["qid"], "enwiki": r["enwiki"],
                           "facts": _loads(r["facts"], {}), "infobox": _loads(r["infobox"], []),
                           "fetched_at": r["fetched_at"]})
        named |= _refs(r["facts"]) | ({r["qid"]} if r["qid"] else set())
        if r["enwiki"]:
            titles_shared.add(r["enwiki"])
    titles_shared |= {e["title"] for e in machines.ENGINEERS if any(m[0] in shared_ids for m in e["machines"])}
    titles_shared |= {f"{y} in video games" for y in years}
    studios = _in(store, "SELECT * FROM studios WHERE label IS NOT NULL AND qid IN ({}) ORDER BY qid", sorted(named))
    for r in studios:
        w.row("studios", {"qid": r["qid"], "label": r["label"], "enwiki": r["enwiki"],
                          "facts": _loads(r["facts"], {}), "fetched_at": r["fetched_at"]})
        named |= _refs(r["facts"])
    for r in _in(store, "SELECT * FROM labels WHERE qid IN ({}) ORDER BY qid", sorted(named)):
        w.row("labels", {"qid": r["qid"], "label": r["label"], "enwiki": r["enwiki"], "fetched_at": r["fetched_at"]})
    for r in _in(store, "SELECT * FROM articles WHERE title IN ({}) ORDER BY title", sorted(titles_shared)):
        if _skip_adult_row("articles", r, None, scope):
            continue
        w.row("articles", _article(r))
        w.read_at["wikipedia"] = max(w.read_at.get("wikipedia", 0), r["checked_at"])
    mame = _export_shared(store, w, scope)
    files.insert(0, w.close())
    said = {k: dict(v) for k, v in (sources or {}).items()}
    if mame:
        said["mame"] = {**said.get("mame", {}), **mame}
    if text:
        return write_state(folder, files, sources_said(said or None), retool_licence, slices=slices)
    return write_index(folder, tag, files, built=now, withdrawn=withdrawn, sources=said or None, scope=scope)


def _export_frames(w: Writer, folder: Path, sid: str, src: Path, read: float,
                   extra_adult_shas: set[str] | None = None) -> dict | None:
    """The system's takes in the frames folder `src` as `frames` rows of its data file (each read at
    `read`, so an install replaces the takes an older pressing gave even when there are none now),
    and their pictures as `<sid>.frames.tar`, written with no time or owner in it so the same takes
    make the same bytes. Returns the tar's entry for the index, or None with no take."""
    try:
        text = (src / "index.tsv").read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    flags = [e for p in adult._adult_files(src) for e in adult.parse_adult_tsv(p.read_text(encoding="utf-8"), frames._OURS)]
    adult_text = adult.format_adult_tsv(flags) if flags else ""
    return _frames_part(w, folder, sid, text, src, read, adult_text, extra_adult_shas=extra_adult_shas)


def _frames_part(w: Writer, folder: Path, sid: str, text: str, src: Path, read: float, adult_text: str = "",
                 groups: dict[str, str] | None = None, tag: str | None = None,
                 extra_adult_shas: set[str] | None = None) -> dict | None:
    """_export_frames and pack's: the takes of index `text` whose pictures are under `src`
    (frames.path) as `frames` rows of `w` and `<sid>.frames.tar` in `folder`, with the system's lines
    of `adult_text`. `groups` (a dump's sha1 to its title's clone group) and `tag` fill a row's grp
    and tag where its line has none. Adult-flagged dumps' frames and PNGs are left out."""
    w.read_at[FRAMES] = read
    adult_bytes = None
    adult_shas: set[str] = {h.lower() for h in extra_adult_shas or ()}
    if adult_text:
        mine = [(s, sh, d) for s, sh, d in adult.parse_adult_tsv(adult_text, frames._OURS) if s == sid]
        if mine:
            adult_bytes = adult.format_adult_tsv(mine).encode("utf-8")
            adult_shas |= {sh.lower() for _, sh, _ in mine}
    pictures: dict[str, tuple[Path, int]] = {}  # each member's file and size: none is held whole
    for (system, _sha1), takes in sorted(frames.parse(text).items()):
        if system != sid or _sha1.lower() in adult_shas:
            continue
        for t in takes:
            p = frames.path(src, t)
            try:
                size = p.stat().st_size
            except OSError:
                continue  # a take whose picture isn't here doesn't go out
            row = {k: t[k] for k in frames.COLUMNS + frames.EXTRA}
            row.update(bytes=size, frame=int(t["frame"]) if str(t["frame"]).isdigit() else 0)
            if not row["grp"] and groups:
                row["grp"] = groups.get(t["sha1"], "")
            if not row["tag"] and tag:
                row["tag"] = tag
            w.row("frames", row)
            pictures[frames.key(t) + ".png"] = (p, size)
    if not pictures and adult_bytes is None:
        return None
    name = file_name(sid, "frames")
    dest = Path(folder) / name
    with tarfile.open(dest, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        if adult_bytes is not None:
            info = tarfile.TarInfo("adult.tsv")
            info.size, info.mode, info.mtime = len(adult_bytes), 0o644, 0
            tar.addfile(info, io.BytesIO(adult_bytes))
        for member in sorted(pictures):
            p, size = pictures[member]
            info = tarfile.TarInfo(member)
            info.size, info.mode, info.mtime = size, 0o644, 0
            with open(p, "rb") as f:
                tar.addfile(info, f)
    return {"name": name, "system": sid, "part": "frames", "format": FORMAT,
            "sha256": sha256_of(dest), "bytes": dest.stat().st_size, "rows": {"frames": len(pictures)},
            "read_at": {FRAMES: read}}


def _read(state) -> float | None:
    """A source state's read time, when it is one (a reading reset to read again is 0: not one)."""
    at = state.get("at") if isinstance(state, dict) else state
    return at if _time(at) is not BAD else None


def _export_lists(store, w: Writer, sid: str, scope: dict | None = None) -> None:
    """The system's dump lists and rdb names as the sources gave them: every dump in the group its
    lists give it (dumps.grp), each group's game with what corrections replaced (titles.fixed) put
    back, and no game a correction made (corrections.APART) or join."""
    state = store.one("SELECT fetched_at, files FROM dump_state WHERE system = ?", (sid,))
    if state and _read(state["fetched_at"]):
        w.read_at[DUMPS] = state["fetched_at"]
        w.row("dump_state", {"system": sid, "files": _loads(state["files"], {})})
        held = store.all("SELECT d.*, t.grp AS title_grp FROM dumps d LEFT JOIN titles t ON t.id = d.title "
                         "WHERE d.system = ? ORDER BY d.sha1", (sid,))
        grps = {d["grp"] or d["title_grp"] for d in held}
        for t in store.all("SELECT * FROM titles WHERE system = ? ORDER BY grp", (sid,)):
            if t["grp"] not in grps:
                continue
            fixed = corrections._json(t["fixed"])
            t = {**t, **{k: fixed[k] for k in corrections.TITLE_COLUMNS if k in fixed}}
            row = {"system": sid, "grp": t["grp"], "name": t["name"], "sort_name": t["sort_name"],
                   "year": t["year"], "month": t["month"], "developer": t["developer"] or "",
                   "publisher": t["publisher"] or "", "genre": t["genre"] or "", "kind": t["kind"] or ""}
            if _skip_adult_row("titles", row, sid, scope):
                continue
            w.row("titles", row)
        for p in store.all("SELECT t.grp, p.name FROM title_parts p JOIN titles t ON t.id = p.title "
                           "WHERE t.system = ? ORDER BY t.grp, p.name", (sid,)):
            if p["grp"] in grps:
                row = {"system": sid, "grp": p["grp"], "name": p["name"]}
                if _skip_adult_row("title_parts", row, sid, scope):
                    continue
                w.row("title_parts", row)
        for d in held:
            row = {"system": sid, "sha1": d["sha1"], "name": d["name"], "crc32": d["crc32"],
                   "size": d["size"], "serial": d["serial"] or "", "region": d["region"] or "",
                   "langs": d["langs"] or "", "flags": d["flags"] or "", "source": d["source"],
                   "grp": d["grp"] or d["title_grp"]}
            if _skip_adult_row("dumps", row, sid, scope):
                continue
            w.row("dumps", row)
    indexed = [r for r in store.all("SELECT repo, read_at FROM art_names_state ORDER BY repo")
               if r["repo"] in boxart.REPOS.get(sid, ()) and _read(r["read_at"])]
    if indexed:
        w.read_at[PICTURES] = min(r["read_at"] for r in indexed)
        for r in indexed:
            w.row("art_repos", {"system": sid, "repo": r["repo"]})
        for r in _in(store, "SELECT * FROM art_names WHERE repo IN ({}) ORDER BY repo, kind, name",
                     [r["repo"] for r in indexed]):
            row = {"system": sid, "repo": r["repo"], "kind": r["kind"], "name": r["name"],
                   "target": r["target"] or ""}
            if _skip_adult_row("art_names", row, sid, scope):
                continue
            w.row("art_names", row)
    state = store.one("SELECT fetched_at FROM known_state WHERE system = ?", (sid,))
    if state and _read(state["fetched_at"]):
        w.read_at[NAMES] = state["fetched_at"]
        for r in store.all("SELECT * FROM known_names WHERE system = ? AND source = 'libretro' ORDER BY key", (sid,)):
            row = {"system": sid, "key": r["key"], "title": r["title"], "year": r["year"],
                   **{f: r[f] or "" for f in ("developer", "publisher", "genre", "langs", "fan_langs",
                                              "chip")}, "size": r["size"]}
            if _skip_adult_row("known_names", row, sid, scope):
                continue
            w.row("known_names", row)


def _export_shared(store, w: Writer, scope: dict | None = None) -> dict:
    """What MAME's list and Wikipedia's categories say games need, and the hidden gems, each with
    its read time. Returns what the index says of MAME's list: its release."""
    mame = {}
    for source, (key, setting) in _NEEDS.items():
        state = store.setting(setting)
        if not _read(state):
            continue
        w.read_at[key] = state["at"]
        if source == "mame" and isinstance(state.get("release"), str):
            mame = {"release": state["release"], "reading": state.get("reading", 1)}
        for r in store.all("SELECT * FROM needs_found WHERE source = ? ORDER BY subject, need", (source,)):
            row = {"source": source, "subject": r["subject"], "need": r["need"], "level": r["level"]}
            if _skip_adult_row("needs_found", row, None, scope):
                continue
            w.row("needs_found", row)
    state = store.setting(gems.STATE)
    if _read(state):
        w.read_at[GEMS] = state["at"]
        for r in store.all("SELECT title, snippet, fetched, why, why_rev FROM gems ORDER BY title"):
            row = dict(r)
            if _skip_adult_row("gems", row, None, scope):
                continue
            w.row("gems", row)
    return mame


def _in(store, sql: str, keys: list[str]) -> list[dict]:
    out = []
    for i in range(0, len(keys), 500):  # SQLite's limit on parameters, with room to spare
        batch = keys[i:i + 500]
        out += store.all(sql.format(",".join("?" * len(batch))), batch)
    return out


# -- the data as text (masters) -------------------------------------------------------------------
# docs/design/masters.md section 3: masters keeps a pressing's data files as the same JSON lines,
# uncompressed, under data/: shared.jsonl, <system>.jsonl, <system>.articles.jsonl. The header has
# no tag (a commit of masters isn't a pressing yet), and the rows are in a fixed order, by table
# (TABLES' order), then by the table's key (ROW_KEY), then by the line itself, each row's fields in
# TABLES' order, so a month's diff is only the rows that changed. An articles file that would near
# GitHub's 100 MB limit is split by the title's first letter (<system>.articles.<a-z or 0>.jsonl).
# data/state.json keeps what the index needs and the rows can't carry: each file's read_at, the
# sources the readings named, Retool's licence for CREDITS.md.

TEXT = "data"
STATE = "state.json"
TEXT_SPLIT = 90_000_000  # an articles file larger than this is split by the title's first letter
TEXT_LIMIT = 100_000_000  # GitHub refuses a larger file
# The tables each part's file carries.
PART_TABLES = {"data": ("catalog", "items", "dumps", "titles", "title_parts", "dump_state", "known_names", "art_repos",
                        "art_names"),
               "articles": ("articles",),
               "shared": ("labels", "studios", "machines", "articles", "needs_found", "gems"),
               "tosec": ("tosec",)}
ROW_KEY = {"catalog": ("qid",), "items": ("qid",), "labels": ("qid",), "studios": ("qid",), "machines": ("system",),
           "articles": ("title",), "dumps": ("sha1",), "titles": ("grp",), "title_parts": ("grp", "name"),
           "dump_state": ("system",), "known_names": ("key",), "art_repos": ("repo",),
           "art_names": ("repo", "kind", "name"), "needs_found": ("source", "subject", "need"), "gems": ("title",),
           "frames": ("sha1", "kind", "rank", "take"), "tosec": ("sha1",)}
_ORDER = {t: n for n, t in enumerate(TABLES)}
_TEXT_NAME = re.compile(r"(?:(shared)|([a-z0-9]+)(\.articles(?:\.([a-z0]))?|\.tosec)?)\.jsonl")


def text_name(system: str | None, part: str, letter: str | None = None) -> str:
    if part == "shared":
        return f"{SHARED}.jsonl"
    if part == "articles":
        return f"{system}.articles.{letter}.jsonl" if letter else f"{system}.articles.jsonl"
    if part == "tosec":
        return f"{system}.tosec.jsonl"
    return f"{system}.jsonl"


def text_file(name: str) -> tuple[str | None, str, str | None] | None:
    """A text file's (system, part, letter) by its name, or None for a name masters doesn't keep."""
    m = _TEXT_NAME.fullmatch(name)
    if not m:
        return None
    if m.group(1):
        return None, "shared", None
    if not systems.get(m.group(2)):
        return None
    if m.group(3) == ".tosec":
        return m.group(2), "tosec", None
    return m.group(2), "articles" if m.group(3) else "data", m.group(4)


def letter(title: str) -> str:
    """The split articles file a title goes in: its first letter, else 0."""
    c = title[:1].lower()
    return c if "a" <= c <= "z" else "0"


def sort_key(table: str, row: dict) -> tuple:
    """Where a row goes in a text file: its table, then its key (numbers before text)."""
    key = []
    for k in ROW_KEY.get(table, ()):
        v = row.get(k)
        key.append((0, v, "") if isinstance(v, (int, float)) and not isinstance(v, bool)
                   else (1, 0, "" if v is None else str(v)))
    return _ORDER.get(table, len(_ORDER)), tuple(key)


def text_line(table: str, row: dict) -> str:
    """A row as a text file carries it: ``t``, then its fields in TABLES' order, then any other."""
    spec = TABLES.get(table, {})
    out = {"t": table, **{k: row[k] for k in spec if k in row}}
    out.update({k: row[k] for k in sorted(row) if k not in out})
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


class TextWriter:
    """One text file of masters' data/, as Writer is one of a pressing: rows are held and written
    in order on ``close``, which returns the file's entry for data/state.json."""

    def __init__(self, folder: Path, system: str | None, part: str, refuse=None):
        self.folder, self.system, self.part = Path(folder), system, part
        self.name = text_name(system, part)
        self.rows: dict[str, int] = {}
        self.read_at: dict[str, float] = {}
        self.refuse = refuse
        self.refused = 0
        self._lines: list[tuple[tuple, str]] = []

    def row(self, table: str, row: dict) -> None:
        if self.refuse is not None and self.refuse(table, row, self.system):
            self.refused += 1
            return
        line = text_line(table, row)
        self._lines.append(((sort_key(table, row), line), line))
        self.rows[table] = self.rows.get(table, 0) + 1

    def close(self) -> dict:
        self._lines.sort(key=lambda x: x[0])
        header = json.dumps({"pressing": FORMAT, "system": self.system, "part": self.part}, separators=(",", ":"))
        size = sum(len(x[1].encode("utf-8")) + 1 for x in self._lines)
        groups: dict[str | None, list[str]] = {None: [x[1] for x in self._lines]}
        if self.part == "articles" and size > TEXT_SPLIT:
            groups = {}
            for _, line in self._lines:
                groups.setdefault(letter(json.loads(line)["title"]), []).append(line)
        for name in old_texts(self.folder, self.system, self.part):
            (self.folder / name).unlink()
        for split, lines in sorted(groups.items(), key=lambda x: x[0] or ""):
            data = "\n".join([header, *lines]).encode("utf-8") + b"\n"
            if len(data) > TEXT_LIMIT:
                raise ValueError(f"{text_name(self.system, self.part, split)} would be {len(data):,} bytes: "
                                 f"more than GitHub takes in a file")
            (self.folder / text_name(self.system, self.part, split)).write_bytes(data)
        return {"name": self.name, "system": self.system, "part": self.part, "rows": self.rows,
                "read_at": self.read_at}


def old_texts(folder: Path, system: str | None, part: str) -> list[str]:
    """The text files of one file of a pressing that are in `folder` now, split or not."""
    if not Path(folder).is_dir():
        return []
    return sorted(p.name for p in Path(folder).iterdir()
                  if p.is_file() and text_file(p.name) and text_file(p.name)[:2] == (system, part))


def text_rows(path: Path):
    """A text file's rows, each as (row, its line): Refused for a file whose header doesn't name it,
    a newer format, a line past MAX_LINE or one that isn't a JSON object naming its table."""
    path = Path(path)
    said = text_file(path.name)
    if said is None:
        raise Refused(f"{path.name}: not a file of masters' data")
    with open(path, "rb") as f:
        try:
            header = json.loads(f.readline(MAX_LINE))
        except ValueError as e:
            raise Refused(f"{path.name}: no header ({e})") from None
        if not isinstance(header, dict) or not isinstance(header.get("pressing"), int):
            raise Refused(f"{path.name}: no header")
        if header["pressing"] > FORMAT:
            raise Refused(f"{path.name} is format {header['pressing']}; this Liner Notes reads {FORMAT}.")
        if (header.get("system"), header.get("part")) != said[:2] or "tag" in header:
            raise Refused(f"{path.name}: its header names another file.")
        n = 1
        for line in f:
            n += 1
            if len(line) > MAX_LINE:
                raise Refused(f"{path.name}:{n}: a line longer than {MAX_LINE} bytes.")
            line = line.rstrip(b"\n")
            try:
                row = json.loads(line)
            except ValueError:
                raise Refused(f"{path.name}:{n}: a line that isn't JSON.") from None
            if not isinstance(row, dict) or not isinstance(row.get("t"), str):
                raise Refused(f"{path.name}:{n}: a line that isn't a row.")
            yield row, line


def read_state(root: Path) -> dict:
    """Masters' data/state.json, or {} when there is none."""
    try:
        state = json.loads((Path(root) / TEXT / STATE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise Refused(f"{TEXT}/{STATE}: {e}") from None
    return state if isinstance(state, dict) else {}


def write_state(root: Path, files: list[dict], said: dict, retool_licence: str | None = None,
                slices: dict[str, float] | None = None) -> dict:
    """data/state.json after a text export: each file's read_at (the files written replace theirs,
    a file no longer here loses its own), the sources as the index will say them (existing sources
    not in `said`, such as tosec, are kept), Retool's licence when given, and slice timestamps when
    given. Any other key is kept. Sorted, so it diffs."""
    root = Path(root)
    state = read_state(root)
    held = state.get("files") if isinstance(state.get("files"), dict) else {}
    held.update({f["name"]: {"read_at": f["read_at"]} for f in files})
    here = {text_name(*text_file(p.name)[:2]) for p in (root / TEXT).iterdir() if text_file(p.name)}
    sources = dict(state.get("sources")) if isinstance(state.get("sources"), dict) else {}
    sources.update(said)
    state.update(pressing=FORMAT, sources=sources, files={k: v for k, v in held.items() if k in here})
    if retool_licence is not None:
        state["retool_licence"] = retool_licence
    if slices is not None:
        held_slices = dict(state.get("slices")) if isinstance(state.get("slices"), dict) else {}
        held_slices.update(slices)
        state["slices"] = held_slices
    (root / TEXT / STATE).write_text(json.dumps(state, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                                     encoding="utf-8")
    return state


def text_tree(root: Path) -> list[tuple[str | None, str, list[Path]]]:
    """The pressing files masters' data/ makes, in a pressing's order (shared, then each system's
    data and articles): (system, part, its text files: one, or a split file's, by letter)."""
    got: dict[tuple, list[Path]] = {}
    folder = Path(root) / TEXT
    for p in sorted(folder.iterdir()) if folder.is_dir() else ():
        said = text_file(p.name)
        if said:
            got.setdefault(said[:2], []).append(p)
    order = sorted(got, key=lambda k: (k[0] is not None, k[0] or "", PARTS.index(k[1])))
    return [(k[0], k[1], got[k]) for k in order]


def pack(root: Path, out: Path, tag: str) -> dict:
    """A pressing from a masters tree (docs/design/masters.md section 5, step 2): refused unless
    masters' check finds nothing wrong; then each text file gzipped into the pressing's file of the
    same name (a split articles file joined again in order), index.json with every file's sha256,
    data/state.json's read times and sources and withdrawn.tsv's list (without its why), CREDITS.md
    and LICENCE.md. Nothing is read but the tree, and the same tree and tag make the same bytes:
    the index's ``built`` is the newest read time the tree holds. Returns the index."""
    import heapq

    from . import masters, pressbuild
    root, out = Path(root), Path(out)
    if not _TAG.fullmatch(tag or ""):
        raise ValueError(f"A pressing's tag is YYYY-MM or YYYY-MM.N, not {tag!r}.")
    problems, _ = masters.check(root)
    if problems:
        raise Refused(f"{root} is not in order ({len(problems)} problems), first: {problems[0]}")
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty")
    out.mkdir(parents=True, exist_ok=True)
    state = read_state(root)
    held = state.get("files") if isinstance(state.get("files"), dict) else {}
    files = []
    shots = masters.frame_systems(root)
    scope = _pack_adult_scope(root)
    tree = text_tree(root)
    tree += [(sid, "data", []) for sid in sorted(set(shots) - {s for s, p, _ in tree if p == "data"})]
    tree.sort(key=lambda k: (k[0] is not None, k[0] or "", PARTS.index(k[1])))
    for system, part, paths in tree:
        w = Writer(out, tag, system, part)
        entry = held.get(text_name(system, part))
        w.read_at = {k: v for k, v in ((entry or {}).get("read_at") or {}).items() if _time(v) is not BAD}
        streams = [text_rows(p) for p in paths]
        rows_ = iter(()) if not streams else streams[0] if len(streams) == 1 else \
            heapq.merge(*streams, key=lambda x: (sort_key(x[0]["t"], x[0]), x[1]))
        groups: dict[str, str] = {}
        for row, line in rows_:
            if _skip_adult_row(row["t"], row, system, scope):
                continue
            w.raw(row["t"], line)
            if row["t"] == "dumps" and isinstance(row.get("sha1"), str):
                groups[row["sha1"]] = str(row.get("grp") or "")
        tar = None
        if part == "data" and system in shots:  # frames rows come last in a data file (TABLES' order)
            text, adult_text, read = shots[system]
            tar = _frames_part(w, out, system, text, root / "frames", read, adult_text, groups, tag,
                               extra_adult_shas=scope["shas"].get(system))
        files.append(w.close())
        if tar:
            files.append(tar)
    built = max((v for f in files for v in f["read_at"].values()), default=0)
    said = state.get("sources") if isinstance(state.get("sources"), dict) else None
    index = write_index(out, tag, files, built=built, said=said,
                        withdrawn=pressbuild.read_withdrawn(root / "withdrawn.tsv", why=True), scope=scope)
    pressbuild.write_credits(out, index, str(state.get("retool_licence") or ""))
    pressbuild.write_licence(out, index)
    return index


def _left(key: str) -> str:
    """How the index names a game the pressing leaves out for being adult, by its Wikidata item or its
    group in the dump lists: enough to know one the install holds."""
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def load_text(store, root: Path, progress=None) -> dict:
    """Seed an empty `store` from a masters tree's data/ directory (docs/design/masters.md section 4),
    skipping TOSEC files and preserving exact timestamps and article HTML so unchanged rows
    round-trip byte-for-byte without re-reducing articles. Returns {state, systems}."""
    root = Path(root)
    names.settle(store)
    dumps.settle(store)
    history.settle_catalogues(store)
    state = read_state(root)
    files_state = state.get("files") if isinstance(state.get("files"), dict) else {}
    sources = state.get("sources") if isinstance(state.get("sources"), dict) else {}
    loaded_systems: set[str] = set()
    for system, part, paths in text_tree(root):
        if part == "tosec":
            continue
        fname = text_name(system, part)
        if progress:
            progress(f"Loading masters data: {fname}")
        raw_read = (files_state.get(fname) or {}).get("read_at") or {}
        read_at = {k: v for k, v in raw_read.items() if _time(v) is not BAD}
        skipped: dict = {}
        by_table: dict[str, list[dict]] = {}
        for p in paths:
            for raw, _line in text_rows(p):
                t = raw.get("t")
                if t not in TABLES:
                    _bump(skipped, "tables", str(t)[:40])
                    continue
                row = check_row(t, raw, skipped)
                if row is None:
                    continue
                if t in ("catalog", "machines") and part != "shared" and row["system"] != system:
                    _bump(skipped, "invalid", t)
                    continue
                if (t in SYSTEM_TABLES and t != "catalog" and (part != "data" or row["system"] != system)) \
                        or (t in SHARED_TABLES and part != "shared"):
                    _bump(skipped, "invalid", t)
                    continue
                if "fetched_at" in row and row["fetched_at"] is None:
                    row["fetched_at"] = read_at.get(SOURCE_OF[t])
                if "checked_at" in row and row["checked_at"] is None:
                    row["checked_at"] = row["fetched_at"]
                if "fetched_at" in row and row["fetched_at"] is None:
                    _bump(skipped, "invalid", t)
                    continue
                by_table.setdefault(t, []).append(row)
        if skipped:
            raise ValueError(f"{TEXT}/{fname}: refused to load unreadable rows or fields ({json.dumps(skipped)})")
        rep = {"written": {}, "kept": {}, "skipped": skipped}
        with store._write_lock, store.connect() as db:
            try:
                if part == "data":
                    cat_rows = by_table.pop("catalog", [])
                    if "wikidata" in read_at:
                        db.executemany(
                            "INSERT OR REPLACE INTO catalog(system, qid, label, aliases, year, enwiki, links, kind, "
                            "released, others, places, dumped, fixed) VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL,'{}')",
                            [(system, r["qid"], r["label"], r["aliases"], r["year"], r["enwiki"], r["links"],
                              r["kind"], r["released"], r["others"], r["places"]) for r in cat_rows])
                        stale = _older(sources, "wikidata", "catalog_reading", wikidata.CATALOG_READING)
                        db.execute("INSERT OR REPLACE INTO catalog_state(system, fetched_at, count, reread) "
                                   "VALUES(?,?,?,?)", (system, read_at["wikidata"], len(cat_rows), int(stale)))
                    if "items" in by_table:
                        _newer(db, "items", by_table["items"])
                    if DUMPS in read_at:
                        dump_grps = {d["grp"] for d in by_table.get("dumps", ())}
                        by_table["titles"] = [t for t in by_table.get("titles", ()) if t["grp"] in dump_grps]
                        by_table["title_parts"] = [p for p in by_table.get("title_parts", ()) if p["grp"] in dump_grps]
                    _lists(db, system, by_table, read_at, sources, rep)
                    _names(db, system, by_table.pop("known_names", []), read_at, sources, rep)
                    _pictures(db, system, by_table.pop("art_repos", []), by_table.pop("art_names", []), read_at, rep)
                elif part == "shared":
                    for t in ("labels", "studios", "machines"):
                        if t in by_table:
                            _newer(db, t, by_table[t])
                    for source in ("mame", "wikipedia"):
                        _needs(db, source, [r for r in by_table.get("needs_found", ()) if r["source"] == source],
                               read_at, sources, rep)
                    by_table.pop("needs_found", None)
                    _gems(db, by_table.pop("gems", []), read_at, rep)
                art_rows = by_table.pop("articles", [])
                if art_rows:
                    db.executemany(
                        "INSERT INTO articles(title, revid, lead, sections, words, fetched_at, checked_at) "
                        "VALUES(?,?,?,?,?,?,?) ON CONFLICT(title) DO UPDATE SET "
                        "revid = excluded.revid, lead = excluded.lead, sections = excluded.sections, "
                        "words = excluded.words, fetched_at = excluded.fetched_at, checked_at = excluded.checked_at "
                        "WHERE COALESCE(articles.revid, 0) < COALESCE(excluded.revid, 0) "
                        "OR (COALESCE(articles.revid, 0) = COALESCE(excluded.revid, 0) "
                        "AND articles.checked_at < excluded.checked_at)",
                        [(r["title"], r["revid"], r["lead"], json.dumps(r["sections"], ensure_ascii=False),
                          r["words"], r["fetched_at"], r["checked_at"]) for r in art_rows])
            except BaseException:
                db.rollback()
                raise
        if rep["skipped"]:
            raise ValueError(f"{TEXT}/{fname}: refused to load skipped rows ({json.dumps(rep['skipped'])})")
        if system is not None:
            loaded_systems.add(system)
    mame_src = sources.get("mame") or {}
    release, reading = mame_src.get("release"), mame_src.get("reading")
    mame_read = ((files_state.get(text_name(None, "shared")) or {}).get("read_at") or {}).get(MAME)
    if isinstance(release, str) and release and _time(mame_read) is not BAD and isinstance(reading, int):
        if all((st := store.one("SELECT files FROM dump_state WHERE system = ?", (sid,)))
               and corrections._json(st["files"]) == {"mame": release} for sid in dumps.FROM_MAME):
            found = store.one("SELECT COUNT(DISTINCT subject) AS n FROM needs_found WHERE source = 'mame'")["n"]
            if found:
                games = {r["system"]: r["n"] for r in store.all(
                    "SELECT system, COUNT(*) AS n FROM titles WHERE system IN (?, ?) AND gone_at IS NULL "
                    "AND grp NOT LIKE 'apart:%' GROUP BY system", dumps.FROM_MAME)}
                store.set_setting(needs.MAME_STATE, {"at": mame_read, "release": release,
                                                     "machines": found, "games": games, "reading": reading})
    return {"state": state, "systems": sorted(loaded_systems)}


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
        raise Unread(f"No pressing here: {e}") from None
    return index_of(index)


def index_of(index) -> dict:
    """An index read already (read_index's checks): Refused, or its files of the newest format
    this version reads, one per system and part."""
    if not isinstance(index, dict) or not isinstance(index.get("pressing"), int) \
            or not isinstance(index.get("files"), list) or not _TAG.fullmatch(str(index.get("tag", ""))):
        raise Unread("Not a pressing's index.")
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
    if not isinstance(index.get("withheld"), dict):
        index["withheld"] = {}
    return index


def sha256_of(path: Path) -> str:
    """A file's sha256, read a block at a time."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(names.BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


def _same(path: Path, entry: dict) -> None:
    """Refused unless the file is the one the index names (its sha256)."""
    try:
        digest = sha256_of(path)
    except OSError as e:
        raise Refused(f"{entry['name']}: {e}") from None
    if digest != entry["sha256"]:
        raise Refused(f"{entry['name']} is not the file the index names (its sha256 differs).")


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def pictures(path: Path, entry: dict, wanted: dict[str, int], write=None) -> tuple[dict, int]:
    """The frames a system's tar holds (after the sha256 check), by frames.key: only those `wanted`
    names, at the size it gives, each a PNG under PNG_MAX. Anything else in the tar (another path,
    a link, a folder) is never read. Returns them and how many members were left out. With
    `write(key, data)`, each is handed to it as it is read and only its size kept, so a tar of
    hundreds of MB is never held whole."""
    path = Path(path)
    _same(path, entry)
    out, left = {}, 0
    try:
        with tarfile.open(path, "r:") as tar:
            for m in tar:
                if m.isfile() and m.name == "adult.tsv" and m.size <= 4 * 1024 * 1024:
                    continue
                k = m.name[:-4] if m.name.endswith(".png") else ""
                if not m.isfile() or wanted.get(k) != m.size or m.size > PNG_MAX:
                    left += not m.isdir()
                    continue
                data = tar.extractfile(m).read()
                if not data.startswith(PNG_SIGNATURE) or len(data) != m.size:
                    left += 1
                    continue
                if write is None:
                    out[k] = data
                else:
                    write(k, data)
                    out[k] = len(data)
    except tarfile.TarError as e:
        raise Refused(f"{entry['name']}: not a tar ({e})") from None
    return out, left


def rows(path: Path, entry: dict, tag: str):
    """The header's checks, then each line of a data file as a dict. Refused: a file that isn't
    the one the index names (its sha256), a header for another file, a newer format, a line past
    MAX_LINE or one that isn't JSON."""
    path = Path(path)
    _same(path, entry)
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
          progress=None, frames_dir: Path | None = None) -> dict:
    """Merge a pressing in `folder`: shared first, then each system's data and articles (only
    `system_ids`' when given), each file in its own transaction. Then, as a names pass does after
    reading the lists (names.refresh), every system whose catalogue, dumps or names moved has its
    games joined to its catalogue again (names.rejoin: dumps.link with the corrections' joins, its
    names for search, names.link), and the library's games are matched again: every one where the
    catalogue moved, the new ones where only the dumps did (pins kept). Ranking again is the
    caller's (Service.rerank). A file already merged (same sha256) is skipped unless `force`.
    Picture Disc's frames go to `frames_dir` (the install's data/frames): without it they are left
    for a merge that has one. Returns {tag, files: [each file's report], systems: [catalogues
    replaced], joined: [systems joined again]}."""
    folder = Path(folder)
    index = read_index(folder)
    names.settle(store)  # the joins below are this version's: no second pass for an older one later
    want = None if system_ids is None else set(system_ids)
    todo = sorted((f for f in index["files"] if f["part"] == "shared" or want is None or f.get("system") in want),
                  key=lambda f: (f["part"] != "shared", str(f.get("system")), PARTS.index(f["part"])))
    reports = []
    for f in todo:
        if progress:
            progress(f"Merging the {index['tag']} pressing: {f['name']}")
        reports.append(merge_entry(store, index, f, folder / f["name"], force=force, frames_dir=frames_dir))
    return settle_merged(store, index, reports, progress, frames_dir)


def merge_entry(store, index: dict, entry: dict, path: Path, force: bool = False, lists_only: bool = False,
                frames_dir: Path | None = None) -> dict:
    """Merge one file of a pressing, whichever part it is (merge_file, merge_frames)."""
    if entry["part"] == "frames":
        return merge_frames(store, index, entry, path, frames_dir, force=force)
    if entry["part"] == "tosec":
        return merge_tosec(store, index, entry, path, None if frames_dir is None else Path(frames_dir).parent / TOSEC,
                           force=force)
    return merge_file(store, index, entry, path, force=force, lists_only=lists_only, frames_dir=frames_dir)


def settle_merged(store, index: dict, reports: list[dict], progress=None, frames_dir: Path | None = None) -> dict:
    """What follows merging some of a pressing's files (their `reports`): each system whose
    catalogue, dumps or names moved joined again, the library's games matched again, MAME's
    reading marked once it all came from the pressing, and the rows the index withdraws taken out.
    Returns {tag, files, systems: [catalogues replaced], joined: [systems joined again]}."""
    joined, moved = settle_owed(store, progress)
    _mame_read(store, index)
    withdraw(store, index, frames_dir)
    return {"tag": index["tag"], "files": reports, "systems": moved, "joined": joined}


def settle_owed(store, progress=None) -> tuple[list[str], list[str]]:
    """Join what a merge left owed: (the systems joined again, those whose catalogue moved)."""
    owed = (store.setting(SETTING) or {}).get("owed") or {}
    joined = [s for s in owed if systems.get(s)]
    moved = [s for s in joined if owed[s]]
    for sid in joined:
        if progress:
            progress(f"Joining {systems.display(sid)}'s games to its catalogue")
        _join(store, sid)
    for sid in joined:
        if sid in moved:
            history.match_system(store, sid)
        elif dumps.trusted(sid):
            history.match_system(store, sid, only_new=True)
    if owed:
        store.set_setting(SETTING, {k: v for k, v in store.setting(SETTING).items() if k != "owed"})
    return joined, moved


def _join(store, sid: str) -> None:
    """Join the system's games to its catalogue as a names pass does once its lists and names are
    read (names.refresh, names.rejoin): its dumps' games (dumps.link, with the corrections' joins),
    then its names for search from them (dumps.search_names, with the rdb's names merged as what
    the lists lack), then those names (names.link). Nothing before its catalogue is read."""
    if not names._catalogued(store, sid):
        return
    if dumps.trusted(sid) and store.one("SELECT 1 AS x FROM dump_state WHERE system = ?", (sid,)):
        dumps.link(store, sid)
    if dumps.kept(store, sid):
        names._keep(store, sid, dumps.search_names(store, sid))
    if store.one("SELECT 1 AS x FROM known_state WHERE system = ?", (sid,)):
        names.link(store, sid)


def _mame_read(store, index: dict) -> None:
    """Mark MAME's list read at the pressing's time, from its release, once what the install holds
    of it all came from that release: what games need (needs_found) and the Arcade's and the Neo
    Geo's games. Then the install asks GitHub once a month whether MAME published a newer one, and
    downloads the list only then (needs.read_mame)."""
    mame = (index.get("sources") or {}).get("mame") or {}
    release, reading = mame.get("release"), mame.get("reading")
    shared = next((f for f in index["files"] if f["part"] == "shared"), None)
    read = ((shared or {}).get("read_at") or {}).get(MAME)
    if not (isinstance(release, str) and release and _time(read) is not BAD and isinstance(reading, int)):
        return
    last = store.setting(needs.MAME_STATE)
    at = last.get("at", 0) if isinstance(last, dict) else 0
    if isinstance(at, (int, float)) and at >= read:
        return
    for sid in dumps.FROM_MAME:
        state = store.one("SELECT files FROM dump_state WHERE system = ?", (sid,))
        if not state or corrections._json(state["files"]) != {"mame": release}:
            return
    found = store.one("SELECT COUNT(DISTINCT subject) AS n FROM needs_found WHERE source = 'mame'")["n"]
    if not found:
        return
    games = {r["system"]: r["n"] for r in store.all(
        "SELECT system, COUNT(*) AS n FROM titles WHERE system IN (?, ?) AND gone_at IS NULL "
        "AND grp NOT LIKE 'apart:%' GROUP BY system", dumps.FROM_MAME)}
    store.set_setting(needs.MAME_STATE, {"at": read, "release": release, "machines": found, "games": games,
                                         "reading": reading})


LISTS = ("dumps", "titles", "title_parts", "dump_state")  # a data file's dump lists, merged alone by lists_only


def merged(store, entry: dict, lists_only: bool = False) -> bool:
    """Whether the file was merged already (its sha256 in the pressing setting); with `lists_only`,
    its dump lists alone count too."""
    done = store.setting(SETTING, {}) or {}
    return (done.get("files") or {}).get(entry["name"]) == entry["sha256"] \
        or (lists_only and (done.get("lists") or {}).get(entry["name"]) == entry["sha256"])


def merge_file(store, index: dict, entry: dict, path: Path, force: bool = False, lists_only: bool = False,
               frames_dir: Path | None = None) -> dict:
    """Merge one file of a pressing in one transaction (docs/design/shared-data.md section 4).
    Refused when the file can't be trusted; returns what it wrote, kept and skipped. With
    `lists_only`, a data file gives its dump lists alone (the Arcade's and the Neo Geo's for an
    install that follows neither: MAME's list brings those to every install), and is noted apart,
    so following the system later merges the rest. A data file's `frames` rows replace the takes
    an older pressing gave the system in `frames_dir` (``_frames``)."""
    name, tag, system = entry["name"], index["tag"], entry.get("system")
    if not force and merged(store, entry, lists_only):
        return {"name": name, "system": system, "already": True}
    read_at = {k: v for k, v in (entry.get("read_at") or {}).items() if _time(v) is not BAD
               and (not lists_only or k == DUMPS)}
    skipped: dict = {}
    by_table: dict[str, list[dict]] = {}
    for raw in rows(path, entry, tag):
        t = raw.get("t")
        if lists_only and t not in LISTS:
            continue
        if t not in TABLES:
            _bump(skipped, "tables", str(t)[:40])
            continue
        row = check_row(t, raw, skipped)
        if row is None:
            continue
        if t in ("catalog", "machines") and entry["part"] != "shared" and row["system"] != system:
            _bump(skipped, "invalid", t)  # a system's file speaks of that system only
            continue
        if (t in SYSTEM_TABLES and t != "catalog" and (entry["part"] != "data" or row["system"] != system)) \
                or (t in SHARED_TABLES and entry["part"] != "shared"):
            _bump(skipped, "invalid", t)  # dumps and names in their system's data file, needs and gems in shared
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
    left = set(str((index.get("withheld") or {}).get(system) or "").split())  # adult, so not in the file
    rep = {"name": name, "system": system, "written": {}, "kept": {}, "skipped": skipped}
    with store._write_lock, store.connect() as db:
        try:
            if entry["part"] == "data" and "wikidata" in read_at:
                rep["catalog"] = _catalog(db, system, by_table.pop("catalog", []), read_at["wikidata"],
                                          index.get("sources") or {}, left)
                if rep["catalog"] is not None:
                    _pressed(db, tag, [("catalog", system, read_at["wikidata"])])
            elif by_table.pop("catalog", None):
                _bump(skipped, "invalid", "catalog")  # no read time: nothing to weigh it by
            for t in ("items", "labels", "studios", "machines"):
                if t in by_table:
                    n = _newer(db, t, by_table[t])
                    rep["written"][t], rep["kept"][t] = n, len(by_table[t]) - n
            _pressed_rows(db, tag, "item", "items", "qid", "fetched_at",
                          [(r["qid"], r["fetched_at"]) for r in by_table.get("items", ())])
            if articles:
                n = _articles(db, articles, now)
                rep["written"]["articles"], rep["kept"]["articles"] = n, len(articles) - n
                _pressed_rows(db, tag, "article", "articles", "title", "COALESCE(revid, 0)",
                              [(r["title"], r["revid"] or 0) for r in articles])
            sources = index.get("sources") or {}
            if entry["part"] == "data":
                _lists(db, system, by_table, read_at, sources, rep, left)
                if rep.get("dumps") is not None:
                    _pressed(db, tag, [("dumps", system, read_at[DUMPS])])
                _names(db, system, by_table.pop("known_names", []), read_at, sources, rep)
                _pictures(db, system, by_table.pop("art_repos", []), by_table.pop("art_names", []), read_at, rep)
                takes = by_table.pop("frames", [])
                if frames_dir is not None and FRAMES in read_at:
                    rep["frames"] = _frames(db, tag, system, takes, frames_dir)
                    pre = system + "/"
                    bare = any(not (Path(frames_dir) / f"{k}.png").is_file() for (k,) in db.execute(
                        "SELECT key FROM pressed WHERE kind = 'frame' AND substr(key, 1, ?) = ?", (len(pre), pre)))
            elif entry["part"] == "shared":
                for source in ("mame", "wikipedia"):
                    _needs(db, source, [r for r in by_table.get("needs_found", ()) if r["source"] == source],
                           read_at, sources, rep)
                by_table.pop("needs_found", None)
                _gems(db, by_table.pop("gems", []), read_at, rep)
            for t, left in by_table.items():
                if t in SYSTEM_TABLES + SHARED_TABLES and left:
                    rep["skipped"].setdefault("invalid", {})
                    rep["skipped"]["invalid"][t] = rep["skipped"]["invalid"].get(t, 0) + len(left)  # no read time
            if system:
                corrections.apply(db, system)
            done = _json_setting(db)
            if done.get("tag") != tag:
                done["tag"] = tag
            done.setdefault("lists" if lists_only else "files", {})[name] = entry["sha256"]
            if rep.get("frames") and bare:  # their pictures may be in a tar merged before, unchanged since: read again
                done["files"].pop(file_name(system, "frames"), None)
            if rep.get("catalog") or rep.get("dumps") is not None or rep.get("names") is not None:
                owed = done.setdefault("owed", {})  # joined by settle_merged, here or after a stop
                owed[system] = bool(rep.get("catalog")) or owed.get(system, False)
            done["merged_at"] = now
            db.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = "
                       "excluded.value", (SETTING, json.dumps(done)))
        except BaseException:
            db.rollback()
            raise
    store.log("pressing", f"Merged {name} from the {tag} pressing: " + _said(rep))
    return rep


def _pressed(db, tag: str, marks: list[tuple]) -> None:
    """Note that these (kind, key, mark) came from the `tag` pressing (the pressed table)."""
    db.executemany("INSERT OR REPLACE INTO pressed(kind, key, tag, mark) VALUES(?,?,?,?)",
                   [(kind, key, tag, mark) for kind, key, mark in marks])


def _pressed_rows(db, tag: str, kind: str, table: str, key: str, mark: str, rows_: list[tuple]) -> None:
    """Note each (key, mark) of the pressing's rows that the store now holds as the pressing gave
    it: one the install read later keeps no mark, and one it read since changes its own."""
    if rows_:
        db.executemany(f"INSERT OR REPLACE INTO pressed(kind, key, tag, mark) SELECT ?, {key}, ?, {mark} "
                       f"FROM {table} WHERE {key} = ? AND {mark} = ?", [(kind, tag, k, m) for k, m in rows_])


def _frames(db, tag: str, system: str, takes: list[dict], folder: Path) -> int:
    """The system's takes as the pressing gives them: every take an older pressing gave (the pressed
    table, kind 'frame', by frames.key, marked with its size) leaves the folder's index, and its
    picture goes unless it is given again; then these join the index, their pictures to come from
    the system's tar (merge_frames). A take put in the folder by hand is never touched. How many."""
    pre = system + "/"
    old = {r[0] for r in db.execute("SELECT key FROM pressed WHERE kind = 'frame' AND substr(key, 1, ?) = ?",
                                    (len(pre), pre))}
    try:
        text = (Path(folder) / "index.tsv").read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    ids = (system + "\t", frames.PICTURE_DISC_IDS.get(system, system) + "\t")
    here = frames.parse("\n".join(x for x in text.splitlines() if x.startswith(ids)))
    own = [t for found in here.values() for t in found  # put here by hand, and still here
           if not t["tag"] and frames.path(folder, t).is_file()]
    mine = {frames.key({**t, "system": system}) for t in own}
    old -= {frames.key(t) for t in own}
    new = {k: t for t in takes if (k := frames.key(t)) not in mine}
    db.execute("DELETE FROM pressed WHERE kind = 'frame' AND substr(key, 1, ?) = ?", (len(pre), pre))
    _pressed(db, tag, [("frame", k, t["bytes"]) for k, t in new.items()])
    if old or new:
        frames.press(folder, old, list(new.values()))
    return len(new)


def merge_frames(store, index: dict, entry: dict, path: Path, folder: Path | None, force: bool = False) -> dict:
    """Merge a system's `<system>.frames.tar`: the pictures of the takes its data file gave (the
    pressed table), each at the size its row gave, into `folder` as <system>/<sha1>/<take>.png.
    Without a folder nothing is merged, and the file stays due. Refused when the file isn't the
    one the index names."""
    name, system = entry["name"], entry.get("system")
    if folder is None or not systems.get(str(system)):
        return {"name": name, "system": system, "already": True}
    if not force and merged(store, entry):
        return {"name": name, "system": system, "already": True}
    pre = system + "/"
    wanted = {r["key"]: int(r["mark"]) for r in store.all(
        "SELECT key, mark FROM pressed WHERE kind = 'frame' AND substr(key, 1, ?) = ?", (len(pre), pre))}
    got, left = pictures(path, entry, wanted, lambda k, data: frames.press(folder, set(), [], {k: data}))
    _merge_adult_tsv(path, folder, system)
    rep = {"name": name, "system": system, "pictures": len(got), "written": {}, "kept": {},
           "skipped": {"invalid": {"frames": left}} if left else {}}
    with store._write_lock, store.connect() as db:
        done = _json_setting(db)
        done["tag"] = index["tag"]
        done.setdefault("files", {})[name] = entry["sha256"]
        done["merged_at"] = time.time()
        db.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = "
                   "excluded.value", (SETTING, json.dumps(done)))
    store.log("pressing", f"Merged {name} from the {index['tag']} pressing: " + _said(rep))
    return rep


def merge_tosec(store, index: dict, entry: dict, path: Path, folder: Path | None, force: bool = False) -> dict:
    """Merge a computer's `<system>.tosec.jsonl.gz`: TOSEC's names for its files, kept whole in
    `folder` (the install's data/tosec) as the pressing gave it, for tosec.refresh to name the
    library's files by, as it does by the lists in the DAT folder. Without a folder nothing is
    merged, and the file stays due. Refused when the file isn't the one the index names or a line
    doesn't read."""
    name, system = entry["name"], entry.get("system")
    if folder is None or not systems.get(str(system)):
        return {"name": name, "system": system, "already": True}
    if not force and merged(store, entry):
        return {"name": name, "system": system, "already": True}
    skipped: dict = {}
    n = sum(1 for r in rows(path, entry, index["tag"]) if r.get("t") == "tosec" and check_row("tosec", r, skipped))
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / (name + ".part")
    shutil.copyfile(path, part)
    os.replace(part, folder / name)
    rep = {"name": name, "system": system, "files": n, "written": {}, "kept": {}, "skipped": skipped}
    with store._write_lock, store.connect() as db:
        done = _json_setting(db)
        done["tag"] = index["tag"]
        done.setdefault("files", {})[name] = entry["sha256"]
        done["merged_at"] = time.time()
        db.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = "
                   "excluded.value", (SETTING, json.dumps(done)))
    store.log("pressing", f"Merged {name} from the {index['tag']} pressing: TOSEC's names for {n:,} files")
    return rep


def _merge_adult_tsv(tar_path: Path, folder: Path, system: str) -> None:
    """Keep a frames tar's adult.tsv as ``folder/adult/<system>.tsv``, in place of an older pressing's;
    ``folder/adult.tsv`` is what was put here by hand."""
    dest = Path(folder) / "adult" / f"{system}.tsv"
    try:
        with tarfile.open(tar_path, "r:") as tar:
            try:
                member = tar.getmember("adult.tsv")
            except KeyError:
                dest.unlink(missing_ok=True)
                return
            if not member.isfile() or member.size > 4 * 1024 * 1024:
                return
            raw = tar.extractfile(member).read().decode("utf-8", "replace")
    except (OSError, tarfile.TarError):
        return
    incoming = [(s, sh, d) for s, sh, d in adult.parse_adult_tsv(raw, frames._OURS) if s == system]
    if not incoming:
        dest.unlink(missing_ok=True)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_text(adult.format_adult_tsv(incoming), encoding="utf-8")
    tmp.replace(dest)


def _mark(store, kind: str, key: str):
    r = store.one("SELECT mark FROM pressed WHERE kind = ? AND key = ?", (kind, key))
    return r["mark"] if r else None


def withdraw(store, index: dict, frames_dir: Path | None = None) -> int:
    """Delete what the index withdraws (a takedown since the row was pressed), where the store
    still holds it as a pressing brought it: an article at the revision pressed, an item read when
    the pressing read it, a catalogue's game or a dump while the system's catalogue or lists are
    the pressing's, and any picture name (the index of names comes only from pressings). A row the
    install read itself since stays: the withdrawal is the pressing's, not Wikipedia's. A frame
    (its dump's sha1, or '<sha1>/<take>' for one take) leaves `frames_dir` where a pressing gave
    it, never where it was put by hand. How many rows went."""
    gone = 0
    for w in index.get("withdrawn") or ():
        if not isinstance(w, dict) or not isinstance(w.get("key"), str) or not w["key"]:
            continue
        kind, key, only = w.get("kind"), w["key"], w.get("system") or ""
        if only and not systems.get(str(only)):
            continue
        if kind == "article":
            mark = _mark(store, "article", key)
            if mark is not None:
                gone += store.run("DELETE FROM articles WHERE title = ? AND COALESCE(revid, 0) = ?", (key, mark))
                store.run("DELETE FROM pressed WHERE kind = 'article' AND key = ?", (key,))
        elif kind == "item":
            mark = _mark(store, "item", key)
            if mark is not None:
                gone += store.run("DELETE FROM items WHERE qid = ? AND fetched_at = ?", (key, mark))
                store.run("DELETE FROM pressed WHERE kind = 'item' AND key = ?", (key,))
            for r in store.all("SELECT system FROM catalog WHERE qid = ?", (key,)):
                state = store.one("SELECT fetched_at FROM catalog_state WHERE system = ?", (r["system"],))
                if (not only or r["system"] == only) and state \
                        and state["fetched_at"] == _mark(store, "catalog", r["system"]):
                    gone += store.run("DELETE FROM catalog WHERE system = ? AND qid = ?", (r["system"], key))
        elif kind == "dump":
            for r in store.all("SELECT DISTINCT system FROM dumps WHERE sha1 = ?", (key.lower(),)):
                state = store.one("SELECT fetched_at FROM dump_state WHERE system = ?", (r["system"],))
                if (not only or r["system"] == only) and state \
                        and state["fetched_at"] == _mark(store, "dumps", r["system"]):
                    gone += store.run("DELETE FROM dumps WHERE system = ? AND sha1 = ?", (r["system"], key.lower()))
        elif kind == "picture" and "/" in key:
            repo, name = key.split("/", 1)
            gone += store.run("DELETE FROM art_names WHERE repo = ? AND (name = ? OR target = ?)", (repo, name, name))
        elif kind == "frame" and frames_dir is not None:
            sha1, _, take = key.lower().partition("/")
            hit = set()
            for r in store.all("SELECT key FROM pressed WHERE kind = 'frame'"):
                s_, sh, tk = (r["key"].split("/") + ["", "", ""])[:3]
                if sh == sha1 and (not take or tk == take) and (not only or s_ == only):
                    hit.add(r["key"])
            if hit:  # less those put there by hand since
                hit -= {frames.key(t) for found in frames.index(frames_dir).values() for t in found if not t["tag"]}
            if hit:
                frames.press(frames_dir, hit, [])
                for k in hit:
                    store.run("DELETE FROM pressed WHERE kind = 'frame' AND key = ?", (k,))
                gone += len(hit)
    if gone:
        store.log("pressing", f"Took out {gone:,} row{'' if gone == 1 else 's'} the {index.get('tag')} pressing "
                  "withdraws.")
    return gone


def _json_setting(db) -> dict:
    r = db.execute("SELECT value FROM settings WHERE key = ?", (SETTING,)).fetchone()
    try:
        v = json.loads(r[0]) if r else {}
    except (TypeError, ValueError):
        v = {}
    return v if isinstance(v, dict) else {}


def _said(rep: dict) -> str:
    parts = [f"{n:,} {t}" for t, n in rep["written"].items() if n]
    if rep.get("pictures") is not None:
        parts.insert(0, f"{rep['pictures']:,} pictures of Picture Disc's takes")
    if rep.get("frames") is not None:
        parts.insert(0, f"{rep['frames']:,} Picture Disc takes")
    if rep.get("names") is not None:
        parts.insert(0, f"{rep['names']:,} names")
    if rep.get("dumps") is not None:
        parts.insert(0, f"{rep['dumps']:,} dumps")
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


def _catalog(db, system: str, rows_: list[dict], read: float, sources: dict, left=()) -> int | None:
    """Replace the system's catalogue when the pressing read it after this install did, as
    history.refresh_catalog does: what the dumps said of each game (dumped) stays, the joins are
    marked to run again, and the catalogue's age is the pressing's read, not now. Returns how many
    games, or None when the install's own read is newer."""
    state = db.execute("SELECT fetched_at FROM catalog_state WHERE system = ?", (system,)).fetchone()
    if state and state[0] and state[0] >= read:
        return None
    dumped = dict(db.execute("SELECT qid, dumped FROM catalog WHERE system = ? AND dumped IS NOT NULL",
                             (system,)).fetchall())
    # The adult games the pressing leaves out stay as this install read them.
    db.executemany("DELETE FROM catalog WHERE system = ? AND qid = ?", [(system, q) for (q,) in db.execute(
        "SELECT qid FROM catalog WHERE system = ?", (system,)).fetchall() if _left(q) not in left])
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


def _older(sources: dict, source: str, field: str, current: int) -> bool:
    """Whether the pressing read `source` by an older reading than this version's (or says none):
    then what it carries is kept, and read again here at the next pass, as a catalogue is."""
    v = (sources.get(source) or {}).get(field)
    return not isinstance(v, int) or isinstance(v, bool) or v < current


def _lists(db, system: str, by_table: dict, read_at: dict, sources: dict, rep: dict, left=()) -> None:
    """A system's dump lists, as dumps.read keeps them (dumps.keep_into: each game keeps its id
    while its group does, a game gone from the lists is marked gone, corrections applied), when the
    pressing read them after this install did. The joins are marked to run again (merge runs
    them); the read time is the pressing's. rep["dumps"] is how many dumps, else None."""
    rows = {t: by_table.pop(t, []) for t in ("dumps", "titles", "title_parts", "dump_state")}
    if DUMPS not in read_at:
        by_table.update({t: r for t, r in rows.items() if r})  # no time to weigh them by: counted
        return
    read = read_at[DUMPS]
    state = db.execute("SELECT fetched_at FROM dump_state WHERE system = ?", (system,)).fetchone()
    if state and state[0] and state[0] >= read:
        rep["kept"]["dumps"] = len(rows["dumps"])
        return
    held: dict[str, list[dict]] = {}
    seen: set[str] = set()
    for d in rows["dumps"]:
        if d["sha1"] not in seen:
            seen.add(d["sha1"])
            held.setdefault(d["grp"], []).append(d)
    parts: dict[str, set[str]] = {}
    for p in rows["title_parts"]:
        parts.setdefault(p["grp"], set()).add(p["name"])
    games, lone = [], 0
    for t in rows["titles"]:
        ds = held.pop(t["grp"], None)
        if not ds:
            lone += 1  # a game with no dumps (or a group given twice): no game the lists hold
            continue
        games.append({**t, "sort_name": t["sort_name"] or library.sort_key(t["name"]), "dumps": ds,
                      "parts": sorted(parts.get(t["grp"], ()))})
    lone += sum(len(ds) for ds in held.values())  # dumps of no game the file gives
    if lone:
        rep["skipped"].setdefault("invalid", {})["dumps"] = lone
    if rows["dumps"] and not games:
        return  # nothing whole to put in place of what the install holds
    games += _adult_games(db, system, {g["grp"] for g in games}, seen, left)
    files = rows["dump_state"][0]["files"] if rows["dump_state"] else {}
    dumps.keep_into(db, system, games, files, read)
    stale = system not in dumps.FROM_MAME and _older(sources, "libretro-database", "dumps_reading", dumps.READING)
    db.execute("UPDATE dump_state SET linked_at = 0" + (", fetched_at = 0" if stale else "") + " WHERE system = ?",
               (system,))
    db.execute("DELETE FROM wiki_failures WHERE kind = ? AND key = ?", (dumps.FAILED, system))
    rep["dumps"] = sum(len(g["dumps"]) for g in games)


def _adult_games(db, system: str, given: set[str], seen: set[str], left=()) -> list[dict]:
    """The install's own games of the lists that the pressing says it leaves out."""
    out = []
    if not left:
        return out
    for t in [dict(r) for r in db.execute(
            "SELECT * FROM titles WHERE system = ? AND gone_at IS NULL", (system,)) if _left(r["grp"]) in left]:
        ds = [dict(d) for d in db.execute("SELECT * FROM dumps WHERE title = ?", (t["id"],)) if d["sha1"] not in seen]
        if t["grp"] in given or t["grp"].startswith(corrections.APART) or not ds:
            continue
        fixed = corrections._json(t["fixed"])
        out.append({**t, **{k: fixed[k] for k in corrections.TITLE_COLUMNS if k in fixed}, "dumps": ds,
                    "parts": sorted(r[0] for r in db.execute("SELECT name FROM title_parts WHERE title = ?", (t["id"],)))})
    return out


def _names(db, system: str, rows_: list[dict], read_at: dict, sources: dict, rep: dict) -> None:
    """A system's names from libretro-database's rdb (names.collapse's rows), as names.refresh keeps
    them (names.keep_into), when the pressing read them after this install did. Where the system's
    dump lists are read, merge makes its names for search from its games after joining them
    (names.rejoin), and these give what the lists lack (dumps.search_names). rep["names"] is how
    many, else None."""
    if NAMES not in read_at:
        if rows_:
            rep["skipped"].setdefault("invalid", {})["known_names"] = len(rows_)
        return
    read = read_at[NAMES]
    state = db.execute("SELECT fetched_at FROM known_state WHERE system = ?", (system,)).fetchone()
    if state and state[0] and state[0] >= read:
        rep["kept"]["names"] = len(rows_)
        return
    by_key: dict[str, dict] = {}
    for r in rows_:
        by_key.setdefault(r["key"], r)
    names.keep_into(db, system, list(by_key.values()), read)
    if _older(sources, "libretro-database", "names_reading", names.READING):
        db.execute("UPDATE known_state SET fetched_at = 0 WHERE system = ?", (system,))
    db.execute("DELETE FROM wiki_failures WHERE kind = ? AND key = ?", (names.FAILED, system))
    rep["names"] = len(by_key)


def _pictures(db, system: str, repos: list[dict], rows_: list[dict], read_at: dict, rep: dict) -> None:
    """The picture-name index of each of the system's repositories the pressing read after this
    install's index of it, in place of it (boxart.indexed). The system's covers are then picked
    again from it at the next pass, with no request (boxart.refresh)."""
    if PICTURES not in read_at:
        if repos or rows_:
            rep["skipped"].setdefault("invalid", {})["art_names"] = len(rows_)
        return
    read = read_at[PICTURES]
    theirs = boxart.REPOS.get(system, ())
    read_here = {r["repo"] for r in repos if r["repo"] in theirs}
    by_repo: dict[str, dict[tuple, str]] = {r: {} for r in read_here}
    bad = 0
    for r in rows_:
        if r["repo"] not in read_here:
            bad += 1
            continue
        by_repo[r["repo"]].setdefault((r["kind"], r["name"]), r["target"] if r["target"] != r["name"] else "")
    if bad:
        rep["skipped"].setdefault("invalid", {})["art_names"] = bad
    written = kept = replaced = 0
    for repo, found in sorted(by_repo.items()):
        state = db.execute("SELECT read_at FROM art_names_state WHERE repo = ?", (repo,)).fetchone()
        if state and state[0] >= read:
            kept += len(found)
            continue
        replaced += 1
        db.execute("DELETE FROM art_names WHERE repo = ?", (repo,))
        db.executemany("INSERT INTO art_names(repo, kind, name, target) VALUES(?,?,?,?)",
                       [(repo, k, n, t) for (k, n), t in found.items()])
        db.execute("INSERT OR REPLACE INTO art_names_state(repo, read_at, count) VALUES(?,?,?)",
                   (repo, read, len(found)))
        written += len(found)
    if replaced:
        db.execute("UPDATE boxart_state SET fetched_at = 0 WHERE system = ?", (system,))
        # New names: the system's pictures libretro lacked under the old ones are looked for again
        # (art.get asks only for those the index has, so this costs no request for the rest).
        db.execute("DELETE FROM art WHERE file IS NULL AND error = '' AND (key IN (SELECT key FROM games "
                   "WHERE system = ?) OR key LIKE ? ESCAPE '\\')",
                   (system, art.item_key(system, "%").replace("_", "\\_")))
        rep["written"]["picture names"] = written
    if kept:
        rep["kept"]["picture names"] = kept


_NEEDS = {"mame": (MAME, needs.MAME_STATE), "wikipedia": (WIKI_NEEDS, needs.WIKI_STATE)}


def _setting(db, key: str) -> dict:
    r = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    try:
        v = json.loads(r[0]) if r else {}
    except (TypeError, ValueError):
        v = {}
    return v if isinstance(v, dict) else {}


def _put_setting(db, key: str, value: dict) -> None:
    db.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (key, json.dumps(value)))


def _needs(db, source: str, rows_: list[dict], read_at: dict, sources: dict, rep: dict) -> None:
    """What one source says games need (needs_found), in place of the install's when the pressing
    read it later, as needs.refresh replaces it; the source's reading state takes the pressing's
    time, so the install doesn't read it again before a month is out. MAME's state names the
    release too, but only once the Arcade's and the Neo Geo's games from it are merged (merge):
    until then the install reads the list itself when it is due."""
    key, setting = _NEEDS[source]
    if key not in read_at:
        if rows_:
            rep["skipped"].setdefault("invalid", {})["needs_found"] = len(rows_)
        return
    read = read_at[key]
    at = _setting(db, setting).get("at", 0)
    if isinstance(at, (int, float)) and at >= read:
        rep["kept"][f"needs ({source})"] = len(rows_)
        return
    db.execute("DELETE FROM needs_found WHERE source = ?", (source,))
    db.executemany("INSERT OR REPLACE INTO needs_found(source, subject, need, level) VALUES(?,?,?,?)",
                   [(source, r["subject"], r["need"], r["level"]) for r in rows_])
    subjects = len({r["subject"] for r in rows_})
    if source == "wikipedia":
        _put_setting(db, setting, {"at": read, "articles": subjects})
    rep["written"][f"needs ({source})"] = len(rows_)


def _gems(db, rows_: list[dict], read_at: dict, rep: dict) -> None:
    """The hidden-gem search's hits in place of the install's when the pressing searched later, as
    gems.refresh replaces them: each gem the install has keeps when it was warmed and shown, and
    its sentence of why unless the pressing's comes from a newer revision."""
    if GEMS not in read_at:
        if rows_:
            rep["skipped"].setdefault("invalid", {})["gems"] = len(rows_)
        return
    read = read_at[GEMS]
    at = _setting(db, gems.STATE).get("at", 0)
    if isinstance(at, (int, float)) and at >= read:
        rep["kept"]["gems"] = len(rows_)
        return
    by_title = {r["title"]: r for r in rows_}
    db.executemany(
        "INSERT INTO gems(title, snippet, fetched, why, why_rev) VALUES(?,?,?,?,?) ON CONFLICT(title) DO UPDATE SET "
        "snippet = excluded.snippet, fetched = excluded.fetched, "
        "why = CASE WHEN gems.why IS NULL OR COALESCE(excluded.why_rev, 0) > COALESCE(gems.why_rev, 0) "
        "THEN excluded.why ELSE gems.why END, "
        "why_rev = CASE WHEN gems.why IS NULL OR COALESCE(excluded.why_rev, 0) > COALESCE(gems.why_rev, 0) "
        "THEN excluded.why_rev ELSE gems.why_rev END",
        [(t, r["snippet"], r["fetched"] or read, r["why"], r["why_rev"]) for t, r in by_title.items()])
    gone = [r[0] for r in db.execute("SELECT title FROM gems").fetchall() if r[0] not in by_title]
    db.executemany("DELETE FROM gems WHERE title = ?", [(t,) for t in gone])
    _put_setting(db, gems.STATE, {"at": read, "count": len(by_title)})
    rep["written"]["gems"] = len(by_title)



# -- fetching -----------------------------------------------------------------------------------
# docs/design/shared-data.md sections 4 and 6. Once a month, on a day this install picks between
# the 3rd and the 6th (the build runs on the 2nd), the names job reads the newest pressing's index,
# then downloads, checks and merges only the files this install wants whose sha256 it hasn't
# merged: shared, each followed system's data then its articles, and the Arcade's and the Neo
# Geo's dump lists, which MAME's list would otherwise bring. Nothing published (a 404) is quiet and
# asked again next month; any other trouble is logged once and waits as names._failure waits.
# Meanwhile, and whenever no pressing is there, the install reads every source itself as before.

URL = "https://github.com/Deep-Cuts/pressings/releases/latest/download/index.json"
_LATEST = "/releases/latest/download/"
ENV = "LINER_NOTES_PRESSINGS"  # off; a mirror's URL; a folder holding a pressing (config.pressings)
FETCH = "pressing_fetch"  # {"at": the index last read, "day", "hour": this install's turn, "tag", "built", "files"}
FAILED = "pressing"  # the wiki_failures kind
FRESH_DAYS = 45  # a pressing this young still brings a system followed since it was read
_FILE = re.compile(r"[a-z0-9_-][a-z0-9_.-]*\.(jsonl\.gz|frames\.tar)")


def source(value: str | None) -> str | Path | None:
    """Where pressings come from: None when switched off ('off'), the index's URL (GitHub's latest
    release by default, or a mirror's), or a folder holding one, for an install with no internet."""
    v = str(value or "").strip()
    if v.lower() in ("off", "no", "false", "0", "none"):
        return None
    if not v:
        return URL
    if re.match(r"https?://", v, re.I):
        return v if v.endswith(".json") else v.rstrip("/") + "/" + INDEX
    return Path(v).expanduser().resolve()


def file_url(index_url: str, tag: str, name: str) -> str:
    """A file of the pressing the index at `index_url` names: GitHub's latest release is read from
    its tag, so a release published mid-download can't mix two months; a mirror's sit beside its
    index."""
    if _LATEST in index_url:
        return index_url.split(_LATEST)[0] + f"/releases/download/{urllib.parse.quote(tag)}/{name}"
    return urllib.parse.urljoin(index_url, name)


def _fetch_state(store) -> dict:
    st = store.setting(FETCH, {})
    return st if isinstance(st, dict) else {}


def next_check(state: dict) -> float:
    """When the index is next read: at once if it never was, else this install's day and hour of
    the month after the last reading (of the same month, when that came before the turn)."""
    at = state.get("at")
    if not isinstance(at, (int, float)) or at <= 0 or state.get("refused_by", __version__) != __version__:
        return 0.0
    day, hour = state.get("day"), state.get("hour")
    day = day if isinstance(day, int) and 3 <= day <= 6 else 4
    hour = hour if isinstance(hour, int) and 0 <= hour <= 23 else 0
    t = datetime.datetime.fromtimestamp(at, datetime.timezone.utc)
    turn = datetime.datetime(t.year, t.month, day, hour, tzinfo=datetime.timezone.utc)
    if turn <= t:
        turn = datetime.datetime(t.year + t.month // 12, t.month % 12 + 1, day, hour, tzinfo=datetime.timezone.utc)
    return turn.timestamp()


def wanted(index: dict, followed: list[str]) -> list[tuple[dict, bool]]:
    """The files of the pressing this install merges, in order, each with whether its dump lists
    alone are wanted: shared, then each followed system's data, articles and frames in the order
    given (history.system_order), then the Arcade's and the Neo Geo's lists where neither is
    followed."""
    by = {(f.get("system"), f["part"]): f for f in index["files"] if _FILE.fullmatch(f["name"])}
    out = [(by[(None, "shared")], False)] if (None, "shared") in by else []
    for sid in followed:
        out += [(by[(sid, part)], False) for part in ("data", "articles", "frames", "tosec") if (sid, part) in by]
    out += [(by[(sid, "data")], True) for sid in dumps.FROM_MAME if sid not in followed and (sid, "data") in by]
    return out


def due(store, value: str | None, followed: list[str], now: float | None = None) -> bool:
    """Whether the pressing's index is due a reading: switched on, no failure waited out, and this
    install's monthly turn come, or a system followed since the last reading that the pressing read
    then has files for that aren't merged, while that pressing is under FRESH_DAYS old."""
    if source(value) is None or names._failed(store, "", FAILED):
        return False
    now = time.time() if now is None else now
    st = _fetch_state(store)
    if now >= next_check(st) or (store.setting(SETTING) or {}).get("owed"):  # files merged and not joined yet
        return True
    built = st.get("built")
    if not isinstance(built, (int, float)) or now - built > FRESH_DAYS * 86400:
        return False
    files = st.get("files") if isinstance(st.get("files"), dict) else {}
    return any(isinstance(f, list) and len(f) == 3 and f[0] in followed
               and not merged(store, {"name": name, "sha256": f[2]}) for name, f in files.items())


def _built(index: dict) -> float:
    try:
        return datetime.datetime.fromisoformat(str(index.get("built")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _checked(store, now: float, index: dict | None = None) -> None:
    """Note the index read now (and what it named), so it is read again at the next turn; this
    install's day and hour are picked the first time."""
    st = _fetch_state(store)
    if not isinstance(st.get("day"), int):
        st["day"], st["hour"] = random.randint(3, 6), random.randint(0, 23)
    st["at"] = now
    st.pop("refused_by", None)
    if index is not None:
        st["tag"], st["built"] = index["tag"], _built(index)
        st["files"] = {f["name"]: [f.get("system"), f["part"], f["sha256"]] for f in index["files"]}
    store.set_setting(FETCH, st)
    store.run("DELETE FROM wiki_failures WHERE kind = ? AND key = ''", (FAILED,))


def _failed_once(store, e: BaseException) -> None:
    """A failure waits as names._failure waits (ten minutes doubling for trouble that passes; a
    day, a week, a month for a refusal), and is said in the events log the first time only."""
    first = not store.one("SELECT 1 AS x FROM wiki_failures WHERE kind = ? AND key = ''", (FAILED,))
    names._failure(store, "", e if isinstance(e, Exception) else Exception(str(e)), FAILED)
    if first:
        store.log("pressing", f"Could not read the monthly pressing: {e}. Liner Notes reads the sources "
                  "itself meanwhile and asks for the pressing again later. Said once until it is read.")


def merging(entry: dict, order: list[str]) -> str:
    """The jobs line while a file merges: "Merging this month's pressing: NES, 3 of 12", counted by
    system, `order` being the systems of the files still to merge."""
    sid = entry.get("system")
    if not sid:
        return "Merging this month's pressing: what every system shares"
    s = systems.get(sid)
    name = welcome.tile_name(s) if s else sid
    return f"Merging this month's pressing: {name}, {order.index(sid) + 1} of {len(order)}"


def cap(entry: dict) -> int:
    """The most bytes a file of the pressing is downloaded to: the size its index entry gives,
    under FRAMES_MAX for a frames tar and names.MAX_BYTES for the rest."""
    most = FRAMES_MAX if entry.get("part") == "frames" else names.MAX_BYTES
    n = entry.get("bytes")
    return min(most, n) if isinstance(n, int) and not isinstance(n, bool) and n > 0 else most


def fetch(store, value: str | None, followed: list[str], folder: Path, fetch_bytes=None, gate=None,
          progress=None, now: float | None = None, frames_dir: Path | None = None, stop=None) -> dict | None:
    """Read the pressing's index from `value`'s source (``source``), then download, check and merge
    each wanted file (``wanted``) whose sha256 isn't merged yet, one at a time through the gate,
    each merged as soon as it arrives (a folder's are merged where they are). What was merged is
    joined and matched again (settle_merged); ranking again is the caller's. A file is streamed
    into `folder` (names.saver: hashed as it comes, never held whole, under ``cap``) and removed
    once merged. Picture Disc's frames go to `frames_dir`.

    None when switched off. {"published": False} when nothing is published (a 404 on the index):
    quiet, asked again next month. {"error": ...} after any other failure, logged once and waited
    out (_failed_once); what merged before it stays. A closed gate (boxart.NotNow) is raised, as
    everywhere: the next pass asks again. Otherwise the merge's report."""
    src = source(value)
    if src is None:
        return None
    now = time.time() if now is None else now
    gate = gate or boxart.GATE
    fetch_bytes = fetch_bytes or names.fetch_bytes
    save = names.saver(fetch_bytes)
    folder = Path(folder)
    remote = not isinstance(src, Path)
    try:
        if not remote:
            base = src
            index = read_index(src)
        else:
            try:
                data = gate.get(fetch_bytes, src)
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                _checked(store, now)  # nothing published yet: today's reading goes on, and next month asks again
                return {"published": False}
            folder.mkdir(parents=True, exist_ok=True)
            for old in [*folder.glob("*.jsonl.gz"), *folder.glob("*.frames.tar"), *folder.glob("*.part")]:
                old.unlink()  # a download a stop left behind
            (folder / INDEX).write_bytes(data)
            base = folder
            index = read_index(folder)
    except boxart.NotNow:
        raise
    except Unread as e:
        _failed_once(store, e)
        return {"error": str(e)}
    except Refused as e:  # a newer format, or one that needs a newer Liner Notes: asked again next month
        store.log("pressing", f"{e} Liner Notes reads the sources itself until it is updated.")
        _checked(store, now)
        store.set_setting(FETCH, {**_fetch_state(store), "refused_by": __version__})
        return {"error": str(e)}
    except Exception as e:
        _failed_once(store, e)
        return {"error": str(e)}
    names.settle(store)
    todo = [(f, lists) for f, lists in wanted(index, followed) if not merged(store, f, lists)]
    reports: list[dict] = []
    order = list(dict.fromkeys(f.get("system") for f, _ in todo if f.get("system")))
    refused: Refused | None = None
    try:
        for f, lists in todo:
            if stop is not None and stop.is_set():
                return {"stopped": True, "files": reports}  # still due: the next pass merges the rest and joins them all
            if progress:
                progress(merging(f, order))
            path = base / f["name"]
            try:
                if remote:
                    digest = gate.get(lambda url, f=f, path=path: save(url, path, cap(f)),
                                      file_url(src, index["tag"], f["name"]))
                    if digest != f["sha256"]:
                        raise Refused(f"{f['name']} is not the file the index names (its sha256 differs).")
                reports.append(merge_entry(store, index, f, path, lists_only=lists, frames_dir=frames_dir))
            except Refused as e:  # this file alone: the others are whole
                refused = refused or e
            finally:
                if remote:
                    path.unlink(missing_ok=True)
    except boxart.NotNow:
        settle_merged(store, index, reports, progress, frames_dir)
        raise
    except Exception as e:
        settle_merged(store, index, reports, progress, frames_dir)
        _failed_once(store, e)
        return {"error": str(e)}
    out = settle_merged(store, index, reports, progress, frames_dir)
    if refused is not None:
        _failed_once(store, refused)
        return {**out, "error": str(refused)}
    _checked(store, now, index)
    done = [r for r in reports if not r.get("already")]
    if done:
        store.log("pressing", f"The {index['tag']} pressing: merged {len(done)} file{'' if len(done) == 1 else 's'} "
                  f"for {len(followed)} system{'' if len(followed) == 1 else 's'}.")
    return out


# -- what the page says of it -------------------------------------------------------------------
# Setup's Pace and contact screens say what this month's pressing brings before anything is read
# (peek, plan), and Settings and a game page say where their words came from (month, credits).

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
HOME = "https://github.com/Deep-Cuts/pressings"
TAKEDOWN = HOME + "/blob/main/TAKEDOWN.md"
# Each source a pressing carries, as Settings credits it: name, link, what it gives, its licence
# and the licence's link. The licences are those of CREDITS.md and SOURCES; IGDB is never in one.
CREDITS = (
    ("Wikidata", "https://www.wikidata.org", "games, release dates, platforms, credits and studios",
     "CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
    ("Wikipedia", "https://en.wikipedia.org", "the articles, each signed with its revision",
     "CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/"),
    ("libretro-database", names.SOURCE["url"], "game names, years and makers, and its copy of the dump lists",
     "CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/"),
    ("No-Intro", "https://no-intro.org", "the cartridge and disk dump lists",
     "No-Intro's terms", "https://datomatic.no-intro.org/terms.html"),
    ("Redump", "https://redump.info", "the disc dump lists",
     "public domain", "https://redump.info/about"),
    ("Retool", clones.SOURCE["url"], "which dumps are the same game",
     "BSD 3-Clause", clones.SOURCE["url"] + "/blob/main/LICENSE"),
    ("MAME", "https://www.mamedev.org", "facts about arcade machines, never its code",
     "GPL-2.0 or later", "https://github.com/mamedev/mame/blob/master/COPYING"),
    ("libretro-thumbnails", "https://github.com/libretro-thumbnails", "the names of its pictures, never the pictures",
     "names only", "https://github.com/libretro-thumbnails"),
)


def month(tag: str | None) -> str | None:
    """A pressing's tag as a person says it: '2026-12' (or '2026-12.1') is 'December 2026'."""
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:\.\d+)?", str(tag or ""))
    if not m or not 1 <= int(m[2]) <= 12:
        return None
    return f"{MONTHS[int(m[2]) - 1]} {m[1]}"


def article_month(store, title: str, revid) -> str | None:
    """The month of the pressing an article came from, while the store holds it at the revision
    that pressing gave (the pressed table): a first-hand read since is the install's own."""
    r = store.one("SELECT tag, mark FROM pressed WHERE kind = 'article' AND key = ?", (title,))
    return month(r["tag"]) if r and revid is not None and r["mark"] == revid else None


def in_use(store) -> dict:
    """The pressing last merged: its tag, month and when ({} when none ever was)."""
    st = store.setting(SETTING, {})
    if not isinstance(st, dict) or not month(st.get("tag")):
        return {}
    return {"tag": st["tag"], "month": month(st["tag"]), "merged_at": st.get("merged_at")}


def peek(value: str | None, fetch_bytes, gate=None) -> dict | None:
    """The pressing's index alone, read for setup's screens and nothing merged: None when switched
    off or nothing is published (a 404). Raises on any other trouble, for the page to fall back to
    today's estimate."""
    src = source(value)
    if src is None:
        return None
    if isinstance(src, Path):
        return read_index(src)
    try:
        data = (gate or boxart.GATE).get(fetch_bytes, src)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    try:
        return index_of(json.loads(data.decode("utf-8")))
    except (UnicodeDecodeError, ValueError) as e:
        raise Refused(f"Not a pressing's index: {e}") from None


# A system's files merge in seconds on a home server (3.5 to 3.7 s for the NES and the SNES on the
# desktop, measured in phase 1; a NAS is slower), and download at about 2 MB a second at the least.
MERGE_SECONDS = 8
DOWNLOAD_RATE = 2_000_000


def plan(store, index: dict, followed: list[str]) -> dict:
    """What this pressing brings an install that follows `followed`: the files still to merge,
    their size, and which of the systems it covers (with a data file), for setup's screens."""
    todo = [f for f, lists in wanted(index, followed) if not merged(store, f, lists)]
    covered = [s for s in followed if any(f.get("system") == s and f["part"] == "data" for f in index["files"])]
    size = sum(f["bytes"] for f in todo if isinstance(f.get("bytes"), int) and f["bytes"] > 0)
    systems_ = {f.get("system") for f in todo if f.get("system")}
    by = {s: sum(f["bytes"] for f in todo if f.get("system") == s and isinstance(f.get("bytes"), int) and f["bytes"] > 0)
          for s in covered}
    return {"tag": index["tag"], "month": month(index["tag"]), "bytes": size, "files": len(todo),
            "covered": covered, "missing": [s for s in followed if s not in covered],
            "systems": [{"id": s, "short": welcome.tile_name(systems.get(s)), "abbr": systems.SHORT.get(s, s.upper()),
                         "bytes": by[s]} for s in covered],
            "seconds": round(len(systems_) * MERGE_SECONDS + size / DOWNLOAD_RATE)}
