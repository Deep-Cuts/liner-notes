"""Masters: the private repository a pressing is made from (docs/design/masters.md).

``check`` is masters' own check (its ``check.yml``, on every push, and the first step of a
pressing): every file it keeps parses and nothing its takedown log lists is in it. Offline, and it
writes nothing. It reads

    withdrawn.tsv                      the takedown log: kind, system, key, day, ref, why
    data/state.json                    each file's read_at, the sources, Retool's licence
    data/<file>.jsonl                  a pressing's data files as sorted text (pressing.text_rows)
    frames/<system>.tsv                the frames manifest: Picture Disc's index format 1 and the
                                       PNG's sha256, sorted by sha1, kind (title first), rank, take
    frames/<system>/<sha1>/<take>.png  each frame the manifest lists, of its size and sha256
    verdicts/<system>.tsv              the owner's review marks, Picture Disc's verdict format 1

and says what is wrong: a file masters doesn't keep, a line that doesn't parse, rows out of order
or in the wrong file, a PNG the manifest doesn't list or one that differs from its line, a
withdrawn row, frame or dump still present. Names starting with a dot (.gitkeep) are passed over.

A frame withdrawn by a DOS program (``program:<crc32>:<size>``) is Picture Disc's to keep out, since
nothing here says which programs start a dump. Frames and verdicts are named by Liner Notes' system
ids, as Picture Disc's ``publish`` writes them (its ``zx`` is ``zxspectrum`` here).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import adult, frames, pressbuild, pressing, systems

MANIFEST = frames.COLUMNS + ("sha256",)
MANIFEST_HEADER = "# Picture Disc index, format 1: " + ", ".join(MANIFEST)
VERDICT_COLUMNS = ("system", "sha1", "kind", "take", "verdict", "reason", "ref", "day")
VERDICTS = ("ok", "best", "bad", "none")
ROTATE_HEADER = "# Picture Disc rotate, format 1: system, sha1, degrees, day"
ROTATE_DEGREES = ("90", "180", "270")
SAY = 20  # problems told a file; the rest are counted
_TAKE = re.compile(r"[0-9a-f]{16}")
_WORD = re.compile(r"[a-z0-9_-]{0,32}")


class _Problems:
    def __init__(self):
        self.lines: list[str] = []
        self._told: dict[str, int] = {}

    def add(self, where: str, what: str) -> None:
        n = self._told.get(where, 0) + 1
        self._told[where] = n
        if n <= SAY:
            self.lines.append(f"{where}: {what}")

    def done(self) -> list[str]:
        more = [f"{w}: and {n - SAY:,} more" for w, n in sorted(self._told.items()) if n > SAY]
        return self.lines + more


def check(root: Path) -> tuple[list[str], dict]:
    """What is wrong with the masters tree at `root` (nothing for a good one), and what it holds."""
    root = Path(root)
    bad = _Problems()
    held = {"data": {}, "frames": 0, "verdicts": 0, "withdrawn": 0}
    withdrawn: list[dict] = []
    if not (root / "withdrawn.tsv").is_file():
        bad.add("withdrawn.tsv", "missing")
    else:
        try:
            withdrawn = pressbuild.read_withdrawn(root / "withdrawn.tsv", why=True)
        except (ValueError, OSError) as e:
            bad.add("withdrawn.tsv", str(e))
        held["withdrawn"] = len(withdrawn)
    gone = _Gone(withdrawn)
    _check_data(root / pressing.TEXT, bad, held, gone)
    adults = _check_adult(root / "adult", bad, held)
    _check_frames(root / "frames", bad, held, gone, adults)
    _check_verdicts(root / "verdicts", bad, held)
    _check_rotate(root / "rotate", bad, held)
    return bad.done(), held


def frame_systems(root: Path) -> dict[str, tuple[str, str, float]]:
    """{system: (its manifest as an index's text, its adult lines, the newest day a take was made
    or an adult flag was set, as a time)} for each system masters has frames or adult flags of, as
    press pack carries them (pressing._frames_part): the manifest's lines without their sha256,
    which check has compared with each PNG already. Nothing depends on the files' own times, so a
    checkout packs the same."""
    import datetime
    root = Path(root)
    out = {}
    for p in _entries(root / "frames"):
        if not (p.is_file() and p.suffix == ".tsv" and systems.get(p.stem)):
            continue
        lines = []
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#") and line.count("\t") == len(MANIFEST) - 1:
                lines.append("\t".join(line.split("\t")[:len(frames.COLUMNS)]))
        if not lines:
            continue
        a = root / "adult" / f"{p.stem}.tsv"
        adult_text = a.read_text(encoding="utf-8") if a.is_file() else ""
        days = [d for x in lines if pressing._DAY.fullmatch(d := x.split("\t")[frames.COLUMNS.index("day")])]
        if adult_text:
            days += [d for s, _sh, d in adult.parse_adult_tsv(adult_text, frames._OURS)
                     if s == p.stem and pressing._DAY.fullmatch(d)]
        newest = datetime.datetime.strptime(max(days), "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp() \
            if days else 0.0
        out[p.stem] = ("\n".join(lines) + "\n", adult_text, newest)
    for p in _entries(root / "adult"):
        if not (p.is_file() and p.suffix == ".tsv" and systems.get(p.stem)) or p.stem in out:
            continue
        adult_text = p.read_text(encoding="utf-8")
        mine = [(s, sh, d) for s, sh, d in adult.parse_adult_tsv(adult_text, frames._OURS) if s == p.stem]
        if not mine:
            continue
        days = [d for _s, _sh, d in mine if pressing._DAY.fullmatch(d)]
        newest = datetime.datetime.strptime(max(days), "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp() \
            if days else 0.0
        out[p.stem] = ("", adult_text, newest)
    return out


def _entries(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if not p.name.startswith("."))


class _Gone:
    """What the takedown log keeps out, by what a row or a frame is checked against."""

    def __init__(self, withdrawn: list[dict]):
        self.articles: set[str] = set()
        self.items: set[str] = set()
        self.catalog: dict[str, set] = {}  # qid -> the systems it is out of ('' for every one)
        self.dumps: dict[str, set] = {}
        self.pictures: set[tuple[str, str]] = set()
        self.frames: dict[str, set] = {}  # sha1 or sha1/take -> systems
        for w in withdrawn:
            kind, key, system = w["kind"], w["key"], w["system"]
            if kind == "article":
                self.articles.add(key)
            elif kind == "item":
                self.items.add(key)
                self.catalog.setdefault(key, set()).add(system)
            elif kind == "dump":
                self.dumps.setdefault(key.lower(), set()).add(system)
            elif kind == "picture" and "/" in key:
                self.pictures.add(tuple(key.split("/", 1)))
            elif kind == "frame":
                self.frames.setdefault(key.lower(), set()).add(system)

    @staticmethod
    def _in(systems_: set | None, system: str | None) -> bool:
        return bool(systems_) and ("" in systems_ or system in systems_)

    def row(self, table: str, row: dict, system: str | None) -> str | None:
        """Why the row is withdrawn, or None."""
        if table in ("articles", "gems") and row.get("title") in self.articles:
            return f"the article {row['title']!r}"
        if table == "items" and row.get("qid") in self.items:
            return f"the item {row['qid']}"
        if table == "catalog" and self._in(self.catalog.get(row.get("qid")), system):
            return f"the item {row['qid']}"
        if table == "dumps" and self._in(self.dumps.get(str(row.get("sha1", "")).lower()), system):
            return f"the dump {row['sha1']}"
        if table == "art_names" and ({(row.get("repo"), row.get("name")), (row.get("repo"), row.get("target"))}
                                     & self.pictures):
            return f"the picture {row['repo']}/{row['name']}"
        return None

    def frame(self, system: str, sha1: str, take: str) -> bool:
        return self._in(self.frames.get(sha1), system) or self._in(self.frames.get(f"{sha1}/{take}"), system)


def _check_data(folder: Path, bad: _Problems, held: dict, gone: _Gone) -> None:
    for p in _entries(folder):
        where = f"{pressing.TEXT}/{p.name}"
        if p.name == pressing.STATE:
            _check_state(p, where, bad)
            continue
        said = pressing.text_file(p.name) if p.is_file() else None
        if said is None:
            bad.add(where, "not a file masters keeps")
            continue
        system, part, split = said
        if split and (folder / pressing.text_name(system, part)).exists():
            bad.add(where, f"split, and {pressing.text_name(system, part)} is here too")
        allowed = pressing.PART_TABLES[part]
        last, rows = None, {}
        try:
            for n, (raw, line) in enumerate(pressing.text_rows(p), 2):
                t = raw["t"]
                if t not in allowed:
                    bad.add(where, f"line {n}: a {t} row, which a {part} file doesn't carry")
                    continue
                skipped: dict = {}
                row = pressing.check_row(t, raw, skipped)
                if row is None or skipped:
                    bad.add(where, f"line {n}: a {t} row that doesn't read ({json.dumps(skipped)})")
                    continue
                if system and "system" in row and row["system"] != system:
                    bad.add(where, f"line {n}: a {t} row of {row['system']}")
                if split and pressing.letter(raw["title"]) != split:
                    bad.add(where, f"line {n}: {raw['title']!r} belongs in another letter's file")
                at = (pressing.sort_key(t, raw), line.decode("utf-8", "replace"))
                if last is not None and at <= last:
                    bad.add(where, f"line {n}: out of order (by table, then key)")
                last = at
                why = gone.row(t, raw, system)
                if why:
                    bad.add(where, f"line {n}: {why} is withdrawn")
                rows[t] = rows.get(t, 0) + 1
        except pressing.Refused as e:
            bad.add(where, str(e))
        held["data"][p.name] = rows


def _check_state(p: Path, where: str, bad: _Problems) -> None:
    try:
        state = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        bad.add(where, f"not JSON ({e})")
        return
    if not isinstance(state, dict) or not isinstance(state.get("files", {}), dict) \
            or not isinstance(state.get("sources", {}), dict):
        bad.add(where, "not masters' state (an object, with files and sources objects)")
        return
    for name, entry in state.get("files", {}).items():
        said = pressing.text_file(name)
        if said is None or said[2] or not isinstance(entry, dict) or not isinstance(entry.get("read_at", {}), dict):
            bad.add(where, f"files: {name!r} is not a file's entry")
    if "slices" in state:
        slices = state["slices"]
        valid = {str(i) for i in range(12)}
        if not isinstance(slices, dict):
            bad.add(where, "slices: expected an object mapping slice '0'..'11' to a timestamp")
        else:
            for k, v in slices.items():
                if k not in valid or pressing._time(v) is pressing.BAD:
                    bad.add(where, f"slices: {k!r} is not a valid slice entry")


def _check_frames(folder: Path, bad: _Problems, held: dict, gone: _Gone,
                  adults: set[tuple[str, str]] | None = None) -> None:
    listed: set[Path] = set()
    for p in _entries(folder):
        where = f"frames/{p.name}"
        if p.is_dir():
            if not systems.get(p.name):
                bad.add(where, "not a system's folder (by Liner Notes' id)")
            continue
        if p.suffix != ".tsv" or not systems.get(p.stem):
            bad.add(where, "not a file masters keeps")
            continue
        system, last = p.stem, None
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip() or line.startswith("#"):
                continue
            t = dict(zip(MANIFEST, line.split("\t")))
            if line.count("\t") != len(MANIFEST) - 1 or not _take_ok(t, system):
                bad.add(where, f"line {n}: not a manifest line")
                continue
            at = (t["sha1"], frames.KINDS.index(t["kind"]), int(t["rank"]), t["take"])
            if last is not None and at <= last:
                bad.add(where, f"line {n}: out of order (by sha1, kind, rank, take)")
            last = at
            png = folder / system / t["sha1"] / f"{t['take']}.png"
            listed.add(png)
            held["frames"] += 1
            if gone.frame(system, t["sha1"], t["take"]):
                bad.add(where, f"line {n}: the frame {t['sha1']}/{t['take']} is withdrawn")
            if adults and (system, t["sha1"].lower()) in adults:
                bad.add(where, f"line {n}: the frame {t['sha1']}/{t['take']} is adult (adult PNGs must not be published)")
            try:
                data = png.read_bytes()
            except OSError:
                bad.add(where, f"line {n}: no {png.relative_to(folder.parent)}")
                continue
            if len(data) != int(t["bytes"]) or hashlib.sha256(data).hexdigest() != t["sha256"] \
                    or not data.startswith(pressing.PNG_SIGNATURE):
                bad.add(where, f"line {n}: {png.relative_to(folder.parent)} is not the PNG its line names")
    for png in sorted(folder.glob("*/**/*")) if folder.is_dir() else ():
        if png.is_dir() or png in listed or any(x.startswith(".") for x in png.relative_to(folder).parts):
            continue
        rel = png.relative_to(folder)
        bad.add(f"frames/{rel.parts[0]}", f"{rel} is in no manifest line")
        if len(rel.parts) == 3 and gone.frame(rel.parts[0], rel.parts[1], rel.stem):
            bad.add(f"frames/{rel.parts[0]}", f"{rel} is withdrawn")
        if adults and len(rel.parts) == 3 and (rel.parts[0], rel.parts[1].lower()) in adults:
            bad.add(f"frames/{rel.parts[0]}", f"{rel} is adult (adult PNGs must not be published)")


def _take_ok(t: dict, system: str) -> bool:
    return (t["system"] == system and pressing._SHA1.fullmatch(t["sha1"]) is not None
            and t["kind"] in frames.KINDS and t["rank"].isdigit() and int(t["rank"]) > 0
            and _TAKE.fullmatch(t["take"]) is not None and t["width"].isdigit() and t["height"].isdigit()
            and t["bytes"].isdigit() and int(t["bytes"]) <= pressing.PNG_MAX
            and (t["frame"] == "" or t["frame"].isdigit()) and "\t" not in t["recipe"]
            and pressing._DAY.fullmatch(t["day"]) is not None and pressing._SHA256.fullmatch(t["sha256"]) is not None)


def _check_verdicts(folder: Path, bad: _Problems, held: dict) -> None:
    for p in _entries(folder):
        where = f"verdicts/{p.name}"
        if not p.is_file() or p.suffix != ".tsv" or not systems.get(p.stem):
            bad.add(where, "not a file masters keeps")
            continue
        last, marks = None, {}
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip() or line.startswith("#"):
                continue
            cells = line.split("\t")
            v = dict(zip(VERDICT_COLUMNS, cells + [""] * (len(VERDICT_COLUMNS) - len(cells))))
            if len(cells) > len(VERDICT_COLUMNS) or v["system"] != p.stem \
                    or not pressing._SHA1.fullmatch(v["sha1"]) or v["kind"] not in frames.KINDS \
                    or v["verdict"] not in VERDICTS or not _WORD.fullmatch(v["reason"]) \
                    or (v["take"] == "*") != (v["verdict"] == "none") \
                    or not (v["take"] == "*" or _TAKE.fullmatch(v["take"])) \
                    or not (v["day"] == "" or pressing._DAY.fullmatch(v["day"])):
                bad.add(where, f"line {n}: not a verdict line")
                continue
            at = (v["system"], v["sha1"], v["kind"], v["take"])
            if at in marks:
                bad.add(where, f"line {n}: a second line on {v['sha1']} {v['kind']} {v['take']}")
            elif last is not None and at < last:
                bad.add(where, f"line {n}: out of order (by sha1, kind, take)")
            last, marks[at] = at, v["verdict"]
            held["verdicts"] += 1


def _check_adult(folder: Path, bad: _Problems, held: dict) -> set[tuple[str, str]]:
    count = 0
    adults: set[tuple[str, str]] = set()
    for p in _entries(folder):
        where = f"adult/{p.name}"
        if not p.is_file() or p.suffix != ".tsv" or not systems.get(p.stem):
            bad.add(where, "not a file masters keeps")
            continue
        lines = p.read_text(encoding="utf-8").splitlines()
        if not lines or lines[0] != adult.ADULT_HEADER:
            bad.add(where, f"line 1: not exactly {adult.ADULT_HEADER!r}")
            continue
        last = None
        for n, line in enumerate(lines[1:], 2):
            if not line.strip() or line.startswith("#"):
                continue
            cells = line.split("\t")
            if len(cells) != 3:
                bad.add(where, f"line {n}: expected 3 fields (system, sha1, day)")
                continue
            sys_id, sha1, day = cells
            if sys_id != p.stem or not pressing._SHA1.fullmatch(sha1) or not pressing._DAY.fullmatch(day):
                bad.add(where, f"line {n}: not an adult line")
                continue
            adults.add((sys_id, sha1.lower()))
            at = (sys_id, sha1)
            if last is not None and at <= last:
                bad.add(where, f"line {n}: out of order or duplicate (by system, sha1)")
                continue
            last = at
            count += 1
    if count:
        held["adult"] = count
    return adults


def _check_rotate(folder: Path, bad: _Problems, held: dict) -> None:
    count = 0
    for p in _entries(folder):
        where = f"rotate/{p.name}"
        if not p.is_file() or p.suffix != ".tsv" or not systems.get(p.stem):
            bad.add(where, "not a file masters keeps")
            continue
        lines = p.read_text(encoding="utf-8").splitlines()
        if not lines or lines[0] != ROTATE_HEADER:
            bad.add(where, f"line 1: not exactly {ROTATE_HEADER!r}")
            continue
        last = None
        for n, line in enumerate(lines[1:], 2):
            if not line.strip() or line.startswith("#"):
                continue
            cells = line.split("\t")
            if len(cells) != 4:
                bad.add(where, f"line {n}: expected 4 fields (system, sha1, degrees, day)")
                continue
            sys_id, sha1, degrees, day = cells
            if sys_id != p.stem or not pressing._SHA1.fullmatch(sha1) or degrees not in ROTATE_DEGREES \
                    or not pressing._DAY.fullmatch(day):
                bad.add(where, f"line {n}: not a rotate line")
                continue
            at = (sys_id, sha1)
            if last is not None and at <= last:
                bad.add(where, f"line {n}: out of order or duplicate (by system, sha1)")
                continue
            last = at
            count += 1
    if count:
        held["rotate"] = count
