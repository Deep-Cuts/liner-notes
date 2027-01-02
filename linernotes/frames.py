"""Picture Disc's frames: title screens and gameplay captured from the games themselves.

Picture Disc (https://github.com/Deep-Cuts/picture-disc) runs a game headless
and keeps the frames it picks, keyed by the sha1 of the file it ran. Liner
Notes reads them from ``<data>/frames/``, laid out as an extracted frames
release is::

    frames/index.tsv                    one line per take ("index, format 1")
    frames/<system>/<sha1>/<take>.png

The monthly data pack (docs/design/shared-data.md, section 9) fills this
folder: each system's takes, chosen by title, with two columns past Picture
Disc's own (``EXTRA``: the title's clone group and the frames release's tag).
Whatever is put there by hand (``picture-disc publish --own``) is read the
same way and stays when a pressing's takes come and go (``press``). The index
is read again whenever its size or time changes.

A library game has frames when its file's sha1 is in the index, or that of another file in its folder
or of a copy of it (``of_games``). The sha1 is
the cartridge table's (read_cartridges hashes every file of a system the
index names, once, at the lowest priority; a game page hashes its own file
at once). A take is shown only when its PNG is here.

A game you don't have finds its takes through its title in the dump lists
(``of_title``, ``of_item``, ``of_dump``): its dumps' sha1s, best dump first,
then the sha1s a pressing gave its clone group.

Where they show (Picture Disc's design, section 15): after the library's
own screenshots and before libretro-thumbnails'. A ``title`` take fills
the title screen, ``snap`` takes the gameplay; rank 1 first.

A take you said is wrong (a ``picture`` correction, corrections.pictures) is
left out wherever takes show, and so is every take of a kind you said none of
fits; the next take of its kind, else libretro's picture, takes its place.
``every`` gives them all, for Something wrong? to show them again. Share
fills in Picture Disc's wrong-frame form (``wrong_frame``).
"""

from __future__ import annotations

import contextlib
import os
import re
import threading
import urllib.parse
from pathlib import Path

from . import corrections, dumps, tosec

COLUMNS = ("system", "sha1", "list", "kind", "rank", "take", "width", "height", "bytes", "frame", "recipe",
           "by", "day")
EXTRA = ("grp", "tag")  # what a pressing adds to each line: the title's clone group, the frames release
HEADER = "# Picture Disc index, format 1: " + ", ".join(COLUMNS) + " (a pressing's lines add " + ", ".join(EXTRA) + ")"
KINDS = ("title", "snap")
URL = "https://github.com/Deep-Cuts/picture-disc"
WRONG_FRAME = "https://github.com/Deep-Cuts/pressings/issues/new"  # pressings' wrong-frame issue form
# What the form's reason dropdown says for each of corrections.FRAME_REASONS, word for word: GitHub
# fills a dropdown in only from an option's own label.
FORM_REASONS = {"wrong": "wrong (another game, a compilation's menu, a crack intro)",
                "boot": "boot (the machine's or emulator's own screen)",
                "text": "text (a loader, a listing, an error)",
                "story": "story (a page of story, not play)",
                "blank": "blank or fading",
                "title": "title (gameplay still showing the title)",
                "other": "other"}
_SHA1 = re.compile(r"[0-9a-f]{40}")
_TAKE = re.compile(r"[0-9a-f]{16}")
_SYSTEM = re.compile(r"[a-z0-9_-]+")
# A system Picture Disc names otherwise: Liner Notes' id -> Picture Disc's. A pressing's lines use Liner
# Notes' id; a folder made by hand (``picture-disc publish --own``) keeps Picture Disc's, lines and paths.
PICTURE_DISC_IDS = {
    "zxspectrum": "zx", "atari5200": "a5200", "atari7800": "a7800", "gamegear": "gg",
    "wonderswan": "ws", "wonderswancolor": "wsc", "colecovision": "coleco",
    "mastersystem": "sms", "atari2600": "a2600", "megadrive": "md", "sega32x": "32x",
    "virtualboy": "vb",
    "odyssey2": "videopac", "intellivision": "intv", "supervision": "sv", "dreamcast": "dc", "gamecube": "gc",
}
# Machines Picture Disc captures by themselves that Liner Notes keeps under another: Picture Disc's id ->
# Liner Notes'. A pressing's lines already use Liner Notes' id; a folder made by hand may use these.
PICTURE_DISC_FOLDED = {
    "msx2": "msx", "msx2p": "msx", "msxtr": "msx",
    "aleck64": "arcade", "atomiswave": "arcade", "model2": "arcade", "model3": "arcade",
    "naomi": "arcade", "naomi2": "arcade", "systemsp": "arcade", "triforce": "arcade",
    "n64dd": "n64",
    "bsx": "snes", "sufami": "snes",
    "pcecd": "pcengine", "sgx": "pcengine",
    "cdtv": "amiga",
}
_OURS = {v: k for k, v in PICTURE_DISC_IDS.items()} | PICTURE_DISC_FOLDED

_lock = threading.Lock()
_read: dict[Path, tuple[tuple, dict]] = {}  # index file -> (its size and time, what it said)
_seen: dict[Path, tuple[dict, tuple]] = {}  # index file -> (what it said, (its systems, its groups))


def index(folder: Path) -> dict[tuple[str, str], list[dict]]:
    """(system, sha1) -> its takes, title screens first, then gameplay, each by rank. Empty with no
    index. Lines that don't read as format 1 are skipped."""
    p = Path(folder) / "index.tsv"
    try:
        st = p.stat()
    except OSError:
        return {}
    sig = (st.st_size, st.st_mtime_ns)
    with _lock:
        hit = _read.get(p)
        if hit and hit[0] == sig:
            return hit[1]
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    out = parse(text)
    with _lock:
        _read[p] = (sig, out)
    return out


def parse(text: str) -> dict[tuple[str, str], list[dict]]:
    """An index's text as ``index`` gives it. A line's ``grp`` and ``tag`` are '' unless a pressing
    wrote it."""
    out: dict[tuple[str, str], list[dict]] = {}
    for line in text.splitlines():
        cells = line.split("\t")
        if line.startswith("#") or len(cells) < len(COLUMNS):
            continue
        t = dict(zip(COLUMNS + EXTRA, (c.strip() for c in cells)))
        for k in EXTRA:
            t.setdefault(k, "")
        t["sha1"], t["take"] = t["sha1"].lower(), t["take"].lower()
        if t["kind"] not in KINDS or not t["rank"].isdigit() or not _SYSTEM.fullmatch(t["system"]) \
                or not _SHA1.fullmatch(t["sha1"]) or not _TAKE.fullmatch(t["take"]):
            continue
        t["rank"] = int(t["rank"])
        for k in ("width", "height"):
            t[k] = int(t[k]) if t[k].isdigit() else 0
        out.setdefault((t["system"], t["sha1"]), []).append(t)
    for takes in out.values():
        takes.sort(key=lambda t: (KINDS.index(t["kind"]), t["rank"], t["take"]))
    return out


def key(t: dict) -> str:
    """A take's place in the folder, as a pressing notes it: '<system>/<sha1>/<take>'."""
    return f"{t['system']}/{t['sha1']}/{t['take']}"


def line(t: dict) -> str:
    return "\t".join(str(t.get(k, "")) for k in COLUMNS + EXTRA)


def press(folder: Path, drop: set[str], add: list[dict], pictures: dict[str, bytes] | None = None) -> None:
    """Change the folder as a pressing says: the takes ``drop`` names (``key``) leave the index and
    their pictures go, then ``add``'s lines join it (each replacing a line of the same take), and
    ``pictures`` (by ``key``) are written. Every other line, a take put here by hand, stays. The
    index is written whole and moved into place, so a page never reads half of it."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "index.tsv"
    new = {key(t): t for t in add}
    for k in drop - set(new):
        (folder / f"{k}.png").unlink(missing_ok=True)
        with contextlib.suppress(OSError):  # its folder, once empty
            (folder / k).parent.rmdir()
    for k, data in (pictures or {}).items():
        dest = folder / f"{k}.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    if not drop and not add:
        return  # pictures alone: the index, megabytes of it, isn't read for each
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    kept, gone = [], drop | set(new)
    for raw in text.splitlines():
        cells = raw.split("\t")
        if raw.startswith("#") or not raw.strip():
            continue
        if len(cells) >= 6 and f"{cells[0].strip()}/{cells[1].strip().lower()}/{cells[5].strip().lower()}" \
                in gone:
            continue
        kept.append(raw)
    rows = [line(t) for t in new.values()]

    def order(raw: str):
        c = raw.split("\t") + [""] * 6
        return (c[0], c[1].lower(), KINDS.index(c[3]) if c[3] in KINDS else 9,
                int(c[4]) if c[4].isdigit() else 0, c[5].lower())
    tmp = p.with_name("index.tsv.part")
    tmp.write_text("\n".join([HEADER] + sorted(kept + rows, key=order)) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def _derived(folder: Path) -> tuple[frozenset[str], dict[tuple[str, str], list[str]]]:
    """What the index says, by Liner Notes' system ids: the systems it has takes for, and the sha1s
    a pressing gave each title's clone group, (system, grp) -> sha1s. Worked out once per reading."""
    idx = index(folder)
    p = Path(folder) / "index.tsv"
    with _lock:
        hit = _seen.get(p)
        if hit and hit[0] is idx:
            return hit[1]
    have: set[str] = set()
    groups: dict[tuple[str, str], list[str]] = {}
    for (s, sha1), found in idx.items():
        s = _OURS.get(s, s)
        have.add(s)
        for g in {t["grp"] for t in found if t["grp"]}:
            groups.setdefault((s, g), []).append(sha1)
    out = (frozenset(have), groups)  # every caller gets these same ones
    with _lock:
        _seen[p] = (idx, out)
    return out


def systems(folder: Path) -> frozenset[str]:
    """The systems the index has takes for, by Liner Notes' ids (a hand-made folder's ``zx`` is the
    ``zxspectrum``)."""
    return _derived(folder)[0]


def path(folder: Path, t: dict) -> Path:
    return Path(folder) / t["system"] / t["sha1"] / f"{t['take']}.png"


def takes(folder: Path, system: str, sha1: str | None, wrong: dict | None = None) -> list[dict]:
    """A file's takes whose picture is here, in ``index`` order, less those `wrong` names
    (corrections.pictures; None leaves them all in). `system` is Liner Notes' id; lines under
    Picture Disc's own id for it count too."""
    if not sha1:
        return []
    idx = index(folder)
    found = idx.get((system, sha1.lower()), [])
    for ours, theirs in [(v, k) for k, v in PICTURE_DISC_IDS.items()] + list(PICTURE_DISC_FOLDED.items()):
        if theirs == system:
            found = found + idx.get((ours, sha1.lower()), [])
    return keep([t for t in found if path(folder, t).is_file()], system, wrong)


def keep(found: list[dict], system: str, wrong: dict | None) -> list[dict]:
    """A dump's takes less those your picture corrections say are wrong (``wrong``, as
    corrections.pictures gives it): the take itself, or every take of its kind."""
    marks = (wrong or {}).get((system, found[0]["sha1"])) if found else None
    return [t for t in found if t["take"] not in marks and t["kind"] not in marks] if marks else found


def of_title(store, folder: Path, system: str, title_id: int, every: bool = False) -> list[dict]:
    """The takes of a game the dump lists know (a ``titles`` row), whether or not you have it: those of
    its best dump that has any here (dumps._best: sold first, then World, USA, Europe, the fewest
    tags), found by its dumps' sha1s, then by the sha1s a pressing gave its clone group (``grp``),
    for a dump this install's lists don't hold. Less those you said are wrong, unless `every`: a
    dump whose takes you turned down is still the one picked, so its pictures give way to
    libretro's, not to another dump's."""
    if system not in systems(folder):
        return []
    t = store.one("SELECT grp FROM titles WHERE id = ?", (title_id,))
    if not t:
        return []
    ds = store.all("SELECT sha1, name, region, flags FROM dumps WHERE title = ? AND system = ?", (title_id, system))
    order = [d["sha1"] for d in sorted(ds, key=lambda d: (dumps._best({"flags": d["flags"] or "",
                                                                        "region": d["region"] or "",
                                                                        "name": d["name"]}), d["sha1"]))]
    order += sorted(set(_derived(folder)[1].get((system, t["grp"]), [])) - set(order))
    for sha1 in order:
        found = takes(folder, system, sha1)
        if found:
            return found if every else keep(found, system, corrections.pictures(store))
    return []


def of_item(store, folder: Path, system: str, qid: str, every: bool = False) -> list[dict]:
    """The takes of a Wikidata game on a system, through the dump lists' games joined to it (the sold
    one first)."""
    if system not in systems(folder):
        return []
    for t in store.all("SELECT id FROM titles WHERE system = ? AND qid = ? AND gone_at IS NULL "
                       "ORDER BY kind != '', id", (system, qid)):
        found = of_title(store, folder, system, t["id"], every=True)
        if found:
            return found if every else keep(found, system, corrections.pictures(store))
    return []


def of_dump(store, folder: Path, system: str, sha1: str, every: bool = False) -> list[dict]:
    """The takes of the game one of whose dumps has this sha1 (a dump-only game's page or card)."""
    if system not in systems(folder):
        return []
    d = store.one("SELECT title FROM dumps WHERE system = ? AND sha1 = ?", (system, (sha1 or "").lower()))
    if d:
        return of_title(store, folder, system, d["title"], every)
    return takes(folder, system, sha1, None if every else corrections.pictures(store))


def sha1_of(store, key: str) -> str | None:
    """The sha1 whose takes a library game's file shows: its own, as the cartridge table holds it while
    the file is as the library last read it, or for a later disk of a game its first one's (tosec.py)."""
    r = store.one(f"SELECT {tosec.face_sql('g.system', 'c.sha1')} AS sha1 FROM games g JOIN cartridge c ON c.key = g.key AND c.size = g.size "
                  "AND c.mtime = g.mtime WHERE g.key = ?", (key,))
    return r["sha1"] if r else None


def of_game(store, folder: Path, key: str, every: bool = False) -> list[dict]:
    """A library game's takes (``of_games``). Less those you said are wrong, unless `every`."""
    return of_games(store, folder, [key], every).get(key, [])


def of_games(store, folder: Path, keys: list[str], every: bool = False) -> dict[str, list[dict]]:
    """{key: its takes} for the library games of `keys` that have any: all of one dump, so a title
    screen goes with play of the same file. That is the game's own file (``sha1_of``) when it has both;
    else the first with both among the other files of its folder (``folder_files``) and its copies
    (copies.py), best first; else its own with either, else the first of those with any. Files as
    already read: none while unread. Less those you said are wrong, unless `every`: the dump picked
    stays the one picked, as in ``of_title``."""
    idx = index(folder)
    if not idx or not keys:
        return {}  # no frames here: not even a query
    files: dict[str, tuple[str, list[str]]] = {}
    known = "JOIN cartridge c ON c.key = {0}.key AND c.size = {0}.size AND c.mtime = {0}.mtime"
    for at in range(0, len(keys), 400):
        batch = keys[at:at + 400]
        marks = ",".join("?" * len(batch))
        for r in store.all(f"""
                SELECT g.key, g.system, 0 AS far, 0 AS place, {tosec.face_sql('g.system', 'c.sha1')} AS sha1
                  FROM games g {known.format('g')} WHERE g.key IN ({marks})
                UNION ALL SELECT g.key, g.system, 1, f.place, {tosec.face_sql('g.system', 'f.sha1')}
                  FROM games g JOIN folder_files f ON f.key = g.key WHERE g.key IN ({marks})
                UNION ALL SELECT m.key, g.system, 2 + o.rank, 0, {tosec.face_sql('g.system', 'c.sha1')}
                  FROM copies m JOIN copies o ON o.grp = m.grp AND o.key != m.key JOIN games g ON g.key = o.key
                  {known.format('g')} WHERE m.key IN ({marks})
                UNION ALL SELECT m.key, g.system, 2 + o.rank, 1 + f.place, {tosec.face_sql('g.system', 'f.sha1')}
                  FROM copies m JOIN copies o ON o.grp = m.grp AND o.key != m.key JOIN games g ON g.key = o.key
                  JOIN folder_files f ON f.key = g.key WHERE m.key IN ({marks})
                ORDER BY 3, 4""", batch * 4):
            if r["sha1"]:
                files.setdefault(r["key"], (r["system"], []))[1].append(r["sha1"].lower())
    wrong = None if every else corrections.pictures(store)
    out = {}
    for key, (system, shas) in files.items():
        some = None
        for sha1 in dict.fromkeys(shas):
            found = takes(folder, system, sha1)
            if len({t["kind"] for t in found}) == len(KINDS):
                some = found
                break
            some = some or found
        if some and (some := keep(some, system, wrong)):
            out[key] = some
    return out


def shots(found: list[dict]) -> list[str]:
    """/media's names for a game's takes, gameplay first (by rank), then the title screen: as a
    spotlight or a gem's wall shows screens."""
    return [f"pd-{t['take']}" for t in sorted(found, key=lambda t: t["kind"] != "snap")]


def view(t: dict) -> dict:
    """A take as a page gets it."""
    return {"take": t["take"], "kind": t["kind"], "rank": t["rank"], "list": t["list"],
            "width": t["width"], "height": t["height"]}


def fix(store, system: str, found: list[dict]) -> dict | None:
    """What Something wrong?'s "A picture is wrong" shows for a page's takes (`found`, every one of
    them, of one dump): the dump's sha1, each take with the reason you said it is wrong ('' when you
    didn't), the kinds you said none of fits, and your picture correction of the dump. None with no
    takes."""
    if not found:
        return None
    sha1 = found[0]["sha1"]
    marks = corrections.pictures(store).get((system, sha1), {})
    return {"sha1": sha1, "takes": [{**view(t), "wrong": marks.get(t["take"], "")} for t in found],
            "none": {k: marks[k] for k in KINDS if k in marks},
            "correction": corrections.of_picture(store, system, sha1)}


def wrong_frame(system: str, sha1: str, kind: str, take: str, reason: str, name: str = "", words: str = "",
                version: str = "") -> dict:
    """The wrong-frame issue form on Deep-Cuts/pressings, filled in by its field ids, for one take
    (or '*', no take of its kind fits): {kind, take, reason, title, words, url}. The system is
    Liner Notes' id, as masters' verdicts name it. It names the game only by
    `name` (the dump lists' name for it) and the dump by its sha1, never a file's name or path."""
    lead = {("title", "*"): "None of its title screens is right.", ("snap", "*"): "None of its gameplay pictures is right."}
    said = [lead.get((kind, take)) or ("This title screen is wrong." if kind == "title" else "This gameplay picture is wrong."),
            " ".join(str(words or "").split()), f"Seen in Liner Notes {version}." if version else "Seen in Liner Notes."]
    title = f"Wrong frame: {name}" if name else f"Wrong frame: a {system} dump"
    text = "\n\n".join(x for x in said if x)
    query = {"template": "wrong-frame.yml", "title": title[:200], "system": system,
             "sha1": sha1, "take": take, "reason": FORM_REASONS.get(reason, FORM_REASONS["other"]), "words": text}
    return {"kind": kind, "take": take, "reason": reason, "title": title[:200], "words": text,
            "url": f"{WRONG_FRAME}?{urllib.parse.urlencode(query, quote_via=urllib.parse.quote)}"}
