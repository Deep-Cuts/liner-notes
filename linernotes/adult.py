"""Adult-game classification, hide/blur/show mode, and SQL filter helpers.

The ``adult`` table is derived from Wikidata genres, IGDB themes, explicit
dump/TOSEC tags, Picture Disc's ``adult.tsv`` list, and ``kind='adult'``
corrections (shared, then yours, where ``'0'`` overrides automatic signals
and ``'1'`` marks a game or dump as adult). Rebuild it after scans, syncs,
pressing merges, IGDB updates, or adult correction edits.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path

MODES = ("hide", "blur", "show")
DEFAULT = "hide"
SETTING = "adult_content"
FRAMES_SIG = "adult_frames_sig"
MARK = "adult_mark"

ADULT_LABELS = frozenset({
    "erotic video game",
    "eroge",
    "hentai",
    "adult video game",
    "pornographic video game",
    "strip poker",
    "sex game",
    "adult",
})
TAG_RE = re.compile(r"\((?:adult|erotic|xxx)\)|\[adult\]", re.I)
QID_RE = re.compile(r"Q[1-9]\d{0,11}")
SHA1_RE = re.compile(r"sha1:[0-9a-f]{40}")
_HEX40 = re.compile(r"[0-9a-f]{40}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_GENRE_SPLIT = re.compile(r"[,;/]")

ADULT_HEADER_PREFIX = "# Picture Disc adult, format 1"
ADULT_HEADER = "# Picture Disc adult, format 1: system, sha1, day"

_CHUNK = 400


def mode(store) -> str:
    """The current adult content mode: 'hide', 'blur', or 'show'."""
    val = store.setting(SETTING, DEFAULT)
    return val if val in MODES else DEFAULT


def check_mode(value) -> str:
    """Validate and return an adult content mode string, or raise ValueError."""
    if not isinstance(value, str) or value not in MODES:
        raise ValueError("adult_content takes 'hide', 'blur', or 'show'.")
    return value


def hiding(store) -> bool:
    return mode(store) == "hide"


def blurring(store) -> bool:
    return mode(store) == "blur"


# -- SQL filter clauses ----------------------------------------------------------------

def game_sql(store, alias: str = "g") -> str:
    """SQL clause excluding adult games when mode is 'hide'."""
    if not hiding(store):
        return ""
    return (f" AND NOT EXISTS (SELECT 1 FROM adult a "
            f"WHERE a.kind = 'game' AND a.system = {alias}.system AND a.id = {alias}.key)")


def catalog_sql(store, alias: str = "c") -> str:
    """SQL clause excluding adult catalogue items when mode is 'hide'."""
    if not hiding(store):
        return ""
    return (f" AND NOT EXISTS (SELECT 1 FROM adult a "
            f"WHERE a.kind = 'qid' AND a.system = {alias}.system AND a.id = {alias}.qid)")


def title_sql(store, alias: str = "t") -> str:
    """SQL clause excluding adult dump titles when mode is 'hide'."""
    if not hiding(store):
        return ""
    return (f" AND NOT EXISTS (SELECT 1 FROM adult a "
            f"WHERE a.kind = 'title' AND a.system = {alias}.system AND a.id = CAST({alias}.id AS TEXT))")


def known_sql(store, alias: str = "k") -> str:
    """SQL clause excluding adult known_names rows when mode is 'hide'."""
    if not hiding(store):
        return ""
    return (f" AND NOT ({alias}.qid IS NOT NULL AND EXISTS (SELECT 1 FROM adult a "
            f"WHERE a.kind = 'qid' AND a.system = {alias}.system AND a.id = {alias}.qid))"
            f" AND NOT ({alias}.title_id IS NOT NULL AND EXISTS (SELECT 1 FROM adult a "
            f"WHERE a.kind = 'title' AND a.system = {alias}.system AND a.id = CAST({alias}.title_id AS TEXT)))")


def feature_game_sql(store, alias: str = "g") -> str:
    """SQL clause excluding adult games from unprompted features unless mode is 'show'."""
    if mode(store) == "show":
        return ""
    return (f" AND NOT EXISTS (SELECT 1 FROM adult a "
            f"WHERE a.kind = 'game' AND a.system = {alias}.system AND a.id = {alias}.key)")


def feature_catalog_sql(store, alias: str = "c") -> str:
    """SQL clause excluding adult catalogue items from unprompted features unless mode is 'show'."""
    if mode(store) == "show":
        return ""
    return (f" AND NOT EXISTS (SELECT 1 FROM adult a "
            f"WHERE a.kind = 'qid' AND a.system = {alias}.system AND a.id = {alias}.qid)")


# -- adult.tsv helpers -----------------------------------------------------------------

def parse_adult_tsv(text: str, system_map: dict[str, str] | None = None) -> list[tuple[str, str, str]]:
    """Parse a Picture Disc adult.tsv file into sorted unique (system, sha1, day) tuples."""
    lines = text.splitlines()
    if not lines or not lines[0].strip().startswith(ADULT_HEADER_PREFIX):
        return []
    found: dict[tuple[str, str], str] = {}
    for raw in lines[1:]:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("\t")]
        if len(parts) != 3:
            continue
        sys_id, sha1, day = parts
        if system_map:
            sys_id = system_map.get(sys_id, sys_id)
        sha1 = sha1.lower()
        if not sys_id or not _HEX40.fullmatch(sha1) or not _DAY.fullmatch(day):
            continue
        key = (sys_id, sha1)
        if key not in found or day < found[key]:
            found[key] = day
    return [(s, sh, d) for (s, sh), d in sorted(found.items())]


def format_adult_tsv(entries: list[tuple[str, str, str]]) -> str:
    """Format (system, sha1, day) entries as a sorted Picture Disc adult.tsv file."""
    unique: dict[tuple[str, str], str] = {}
    for sys_id, sha1, day in entries:
        key = (sys_id, sha1.lower())
        if key not in unique or day < unique[key]:
            unique[key] = day
    lines = [ADULT_HEADER] + [f"{s}\t{sh}\t{d}" for (s, sh), d in sorted(unique.items())]
    return "\n".join(lines) + "\n"


def _adult_files(frames_dir: Path | None) -> list[Path]:
    if not frames_dir:
        return []
    root = Path(frames_dir)
    files: list[Path] = []
    single = root / "adult.tsv"
    if single.is_file():
        files.append(single)
    sub = root / "adult"
    if sub.is_dir():
        files.extend(sorted(p for p in sub.glob("*.tsv") if p.is_file() and not p.name.startswith(".")))
    return files


def frames_sig(frames_dir: Path | None) -> list[list]:
    """Lightweight mtime/size signature of adult.tsv files under frames_dir."""
    out: list[list] = []
    for p in _adult_files(frames_dir):
        try:
            st = p.stat()
            out.append([str(p), st.st_size, st.st_mtime_ns])
        except OSError:
            continue
    return out


def _frames_entries(frames_dir: Path) -> set[tuple[str, str]]:
    from . import frames
    out: set[tuple[str, str]] = set()
    for p in _adult_files(frames_dir):
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for sys_id, sha1, _day in parse_adult_tsv(text, frames._OURS):
            out.add((sys_id, sha1))
    return out


# -- classification & rebuild ----------------------------------------------------------

def _is_adult_genre(text: str | None) -> bool:
    if not text:
        return False
    for part in _GENRE_SPLIT.split(str(text)):
        if " ".join(part.lower().split()) in ADULT_LABELS:
            return True
    return False


def _is_adult_igdb(raw: str | None) -> bool:
    if not raw or "themes" not in raw:
        return False
    try:
        data = json.loads(raw)
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False
    for theme in data.get("themes") or ():
        if not isinstance(theme, dict):
            continue
        if theme.get("id") == 42:
            return True
        if "erotic" in str(theme.get("name") or "").lower():
            return True
    return False


def _item_has_adult_genre(raw: str | None, adult_label_qids: set[str]) -> bool:
    if not raw or "P136" not in raw or not adult_label_qids:
        return False
    try:
        doc = json.loads(raw)
    except ValueError:
        return False
    facts = doc.get("facts") if isinstance(doc, dict) else None
    if not isinstance(facts, dict):
        return False
    for entry in facts.get("P136") or ():
        if isinstance(entry, dict) and entry.get("id") in adult_label_qids:
            return True
    return False


_rebuilding = threading.Lock()


def rebuild(store, frames_dir: Path | None = None) -> dict:
    """Rebuild the derived ``adult`` table. One at a time, so each starts from what the last wrote; the
    write lock is held only while the table changes, not for the seconds it takes to work out.

    Without ``frames_dir``, the store's own (``Store.frames``) is read; with neither, the
    ``source='frames'`` rows loaded before are kept.
    """
    frames_dir = frames_dir or store.frames
    frames_entries = _frames_entries(Path(frames_dir)) if frames_dir is not None else None
    sig = frames_sig(frames_dir) if frames_dir is not None else None

    with _rebuilding, store.connect() as db:
        if frames_entries is None:
            frames_entries = {
                (r[0], r[1])
                for r in db.execute("SELECT system, id FROM adult WHERE kind = 'sha1' AND source = 'frames'")
            }

        # Graph links across tables.
        qid_systems: dict[str, set[str]] = {}
        game_system: dict[str, str] = {}
        game_qid: dict[str, str] = {}
        qid_games: dict[tuple[str, str], set[str]] = {}
        game_shas: dict[tuple[str, str], set[str]] = {}
        sha_games: dict[tuple[str, str], set[str]] = {}
        title_info: dict[int, tuple[str, str | None]] = {}
        qid_titles: dict[tuple[str, str], set[int]] = {}
        title_shas: dict[tuple[str, int], set[str]] = {}
        sha_titles: dict[tuple[str, str], set[int]] = {}

        def note_qid(sys_id: str, qid: str) -> None:
            if sys_id and qid:
                qid_systems.setdefault(qid, set()).add(sys_id)

        auto_game: dict[tuple[str, str], str] = {}
        auto_qid: dict[tuple[str, str], str] = {}
        auto_sha1: dict[tuple[str, str], str] = {}
        auto_title: dict[tuple[str, int], str] = {}

        def mark_auto(bucket: dict, key, source: str) -> None:
            bucket.setdefault(key, source)

        # Games: path tags and genre strings.
        from . import dumps
        for key, sys_id, path, genre in db.execute("SELECT key, system, path, genre FROM games"):
            game_system[key] = sys_id
            if sys_id in dumps.FROM_MAME and path:
                msh = dumps.machine_sha(dumps.machine(path))
                game_shas.setdefault((sys_id, key), set()).add(msh)
                sha_games.setdefault((sys_id, msh), set()).add(key)
            if path and TAG_RE.search(path):
                mark_auto(auto_game, (sys_id, key), "dump")
            elif _is_adult_genre(genre):
                mark_auto(auto_game, (sys_id, key), "genre")

        # Catalog systems for qid expansion.
        for sys_id, qid in db.execute("SELECT system, qid FROM catalog"):
            note_qid(sys_id, qid)

        # Matches: game <-> qid.
        for key, qid in db.execute("SELECT key, qid FROM matches WHERE qid IS NOT NULL"):
            sys_id = game_system.get(key)
            if not sys_id:
                continue
            game_qid[key] = qid
            qid_games.setdefault((sys_id, qid), set()).add(key)
            note_qid(sys_id, qid)

        # Titles: title_id <-> qid and genre strings.
        for tid, sys_id, qid, genre in db.execute("SELECT id, system, qid, genre FROM titles"):
            title_info[tid] = (sys_id, qid)
            if qid:
                qid_titles.setdefault((sys_id, qid), set()).add(tid)
                note_qid(sys_id, qid)
            if _is_adult_genre(genre):
                mark_auto(auto_title, (sys_id, tid), "genre")

        # Dumps: sha1 <-> title_id and explicit dump tags.
        for sys_id, sha1, name, tid in db.execute("SELECT system, sha1, name, title FROM dumps"):
            sh = (sha1 or "").lower()
            if not sh:
                continue
            title_shas.setdefault((sys_id, tid), set()).add(sh)
            sha_titles.setdefault((sys_id, sh), set()).add(tid)
            if name and TAG_RE.search(name):
                mark_auto(auto_sha1, (sys_id, sh), "dump")

        # Cartridge hashes: game <-> sha1.
        for key, sha1 in db.execute("SELECT key, sha1 FROM cartridge WHERE sha1 IS NOT NULL AND sha1 != ''"):
            sys_id = game_system.get(key)
            if not sys_id:
                continue
            sh = sha1.lower()
            game_shas.setdefault((sys_id, key), set()).add(sh)
            sha_games.setdefault((sys_id, sh), set()).add(key)

        # Folder file hashes: game <-> sha1.
        for key, sha1 in db.execute("SELECT key, sha1 FROM folder_files WHERE sha1 IS NOT NULL AND sha1 != ''"):
            sys_id = game_system.get(key)
            if not sys_id:
                continue
            sh = sha1.lower()
            game_shas.setdefault((sys_id, key), set()).add(sh)
            sha_games.setdefault((sys_id, sh), set()).add(key)

        # TOSEC file_names: explicit tags or kind containing "adult".
        for sys_id, sha1, kind, listed in db.execute("SELECT system, sha1, kind, listed FROM file_names"):
            sh = (sha1 or "").lower()
            if not sh:
                continue
            if (kind and "adult" in kind.lower()) or (listed and TAG_RE.search(listed)):
                mark_auto(auto_sha1, (sys_id, sh), "dump")

        # known_names genre strings.
        for sys_id, genre, qid, tid in db.execute(
            "SELECT system, genre, qid, title_id FROM known_names WHERE genre IS NOT NULL AND genre != ''"
        ):
            if not _is_adult_genre(genre):
                continue
            if qid:
                note_qid(sys_id, qid)
                mark_auto(auto_qid, (sys_id, qid), "genre")
            if tid is not None:
                mark_auto(auto_title, (sys_id, int(tid)), "genre")

        # Wikidata P136 genres joined through labels.
        adult_label_qids = {
            r[0]
            for r in db.execute("SELECT qid, label FROM labels WHERE label IS NOT NULL")
            if " ".join(r[1].lower().split()) in ADULT_LABELS
        }
        orphan_wikidata_qids: set[str] = set()
        if adult_label_qids:
            for qid, facts in db.execute("SELECT qid, facts FROM items WHERE facts LIKE '%P136%'"):
                if not _item_has_adult_genre(facts, adult_label_qids):
                    continue
                syss = qid_systems.get(qid)
                if syss:
                    for sys_id in syss:
                        mark_auto(auto_qid, (sys_id, qid), "wikidata")
                else:
                    orphan_wikidata_qids.add(qid)

        # IGDB themes (id 42 or name containing "erotic").
        for key, data in db.execute("SELECT key, data FROM igdb WHERE data IS NOT NULL AND data LIKE '%themes%'"):
            sys_id = game_system.get(key)
            if sys_id and _is_adult_igdb(data):
                mark_auto(auto_game, (sys_id, key), "igdb")

        # Picture Disc adult.tsv entries.
        for sys_id, sh in frames_entries:
            mark_auto(auto_sha1, (sys_id, sh), "frames")

        # Corrections (kind = 'adult'): shared first, then yours (respecting aside = 1).
        corr_rows = db.execute(
            "SELECT id, source, system, subject, value, aside, at FROM corrections WHERE kind = 'adult'"
        ).fetchall()
        aside = {(r[2], r[3]) for r in corr_rows if r[1] == "yours" and r[5]}
        force_qid: set[tuple[str, str]] = set()
        suppress_qid: set[tuple[str, str]] = set()
        force_sha1: set[tuple[str, str]] = set()
        suppress_sha1: set[tuple[str, str]] = set()
        winners: dict[tuple[str, str], str] = {}
        for _cid, source, sys_id, subject, value, is_aside, _at in sorted(
            corr_rows, key=lambda r: (r[1] == "yours", r[6], r[0])
        ):
            if is_aside or (source == "shared" and (sys_id, subject) in aside):
                continue
            winners[(sys_id, subject)] = value
        for (sys_id, subject), value in winners.items():
            if QID_RE.fullmatch(subject):
                note_qid(sys_id, subject)
                if value == "1":
                    force_qid.add((sys_id, subject))
                elif value == "0":
                    suppress_qid.add((sys_id, subject))
            elif SHA1_RE.fullmatch(subject):
                sh = subject[5:].lower()
                if value == "1":
                    force_sha1.add((sys_id, sh))
                elif value == "0":
                    suppress_sha1.add((sys_id, sh))

        # Determine suppressed games and titles. A game/title is suppressed when one of its
        # identifiers has an explicit '0' correction and none of its identifiers is forced '1'.
        def game_suppressed(sys_id: str, key: str) -> bool:
            qid = game_qid.get(key)
            shas = game_shas.get((sys_id, key), ())
            if (qid and (sys_id, qid) in force_qid) or any((sys_id, sh) in force_sha1 for sh in shas):
                return False
            if qid and (sys_id, qid) in suppress_qid:
                return True
            return any((sys_id, sh) in suppress_sha1 for sh in shas)

        def title_suppressed(sys_id: str, tid: int) -> bool:
            info = title_info.get(tid)
            qid = info[1] if info else None
            shas = title_shas.get((sys_id, tid), ())
            if (qid and (sys_id, qid) in force_qid) or any((sys_id, sh) in force_sha1 for sh in shas):
                return False
            if qid and (sys_id, qid) in suppress_qid:
                return True
            return any((sys_id, sh) in suppress_sha1 for sh in shas)

        qids: dict[tuple[str, str], str] = {}
        sha1s: dict[tuple[str, str], str] = {}
        titles: dict[tuple[str, int], str] = {}
        games: dict[tuple[str, str], str] = {}

        # Seed forced corrections first so they keep source='correction'.
        for item in force_qid:
            qids[item] = "correction"
        for item in force_sha1:
            sha1s[item] = "correction"

        for item, src in auto_qid.items():
            if item not in suppress_qid:
                qids.setdefault(item, src)
        for item, src in auto_sha1.items():
            if item not in suppress_sha1:
                sha1s.setdefault(item, src)
        for (sys_id, tid), src in auto_title.items():
            if not title_suppressed(sys_id, tid):
                titles.setdefault((sys_id, tid), src)
        for (sys_id, key), src in auto_game.items():
            if not game_suppressed(sys_id, key):
                games.setdefault((sys_id, key), src)

        # Propagate across matches, dumps, titles, cartridge, and folder_files.
        q_queue = list(qids.items())
        s_queue = list(sha1s.items())
        t_queue = list(titles.items())
        g_queue = list(games.items())

        while q_queue or s_queue or t_queue or g_queue:
            while q_queue:
                (sys_id, qid), src = q_queue.pop()
                for key in qid_games.get((sys_id, qid), ()):
                    if (sys_id, key) not in games and not game_suppressed(sys_id, key):
                        games[(sys_id, key)] = src
                        g_queue.append(((sys_id, key), src))
                for tid in qid_titles.get((sys_id, qid), ()):
                    if (sys_id, tid) not in titles and not title_suppressed(sys_id, tid):
                        titles[(sys_id, tid)] = src
                        t_queue.append(((sys_id, tid), src))
            while s_queue:
                (sys_id, sh), src = s_queue.pop()
                for tid in sha_titles.get((sys_id, sh), ()):
                    if (sys_id, tid) not in titles and not title_suppressed(sys_id, tid):
                        titles[(sys_id, tid)] = src
                        t_queue.append(((sys_id, tid), src))
                for key in sha_games.get((sys_id, sh), ()):
                    if (sys_id, key) not in games and not game_suppressed(sys_id, key):
                        games[(sys_id, key)] = src
                        g_queue.append(((sys_id, key), src))
            while t_queue:
                (sys_id, tid), src = t_queue.pop()
                info = title_info.get(tid)
                qid = info[1] if info else None
                if qid and (sys_id, qid) not in qids and (sys_id, qid) not in suppress_qid:
                    qids[(sys_id, qid)] = src
                    q_queue.append(((sys_id, qid), src))
                for sh in title_shas.get((sys_id, tid), ()):
                    if (sys_id, sh) not in sha1s and (sys_id, sh) not in suppress_sha1:
                        sha1s[(sys_id, sh)] = src
                        s_queue.append(((sys_id, sh), src))
            while g_queue:
                (sys_id, key), src = g_queue.pop()
                qid = game_qid.get(key)
                if qid and (sys_id, qid) not in qids and (sys_id, qid) not in suppress_qid:
                    qids[(sys_id, qid)] = src
                    q_queue.append(((sys_id, qid), src))
                for sh in game_shas.get((sys_id, key), ()):
                    if (sys_id, sh) not in sha1s and (sys_id, sh) not in suppress_sha1:
                        sha1s[(sys_id, sh)] = src
                        s_queue.append(((sys_id, sh), src))

        rows = (
            [("qid", sys_id, qid, src) for (sys_id, qid), src in qids.items()]
            + [("qid", "", qid, "wikidata") for qid in orphan_wikidata_qids if qid not in qid_systems]
            + [("sha1", sys_id, sh, src) for (sys_id, sh), src in sha1s.items()]
            + [("title", sys_id, str(tid), src) for (sys_id, tid), src in titles.items()]
            + [("game", sys_id, key, src) for (sys_id, key), src in games.items()]
        )
        said = {FRAMES_SIG: sig} if sig is not None else {}
        there = {tuple(r) for r in db.execute("SELECT kind, system, id, source FROM adult")}
        if there != set(rows):
            said[MARK] = hashlib.sha1(json.dumps(sorted(r[:3] for r in rows)).encode()).hexdigest()
        with store._write_lock:
            if there != set(rows):
                db.execute("DELETE FROM adult")
                db.executemany("INSERT INTO adult(kind, system, id, source) VALUES(?, ?, ?, ?)", rows)
            db.executemany("INSERT INTO settings(key, value) VALUES(?, ?) "
                           "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                           [(k, json.dumps(v)) for k, v in said.items()])
            db.commit()

    return {
        "qid": len(qids) + sum(1 for q in orphan_wikidata_qids if q not in qid_systems),
        "sha1": len(sha1s),
        "title": len(titles),
        "game": len(games),
        "total": count(store),
    }


def touches(store, keys, qids) -> bool:
    """Whether matching these library games to other Wikidata items (`qids`, those before and after)
    can change what is marked: only when one of them is marked, or a correction speaks of one. A
    mark spreads along matches, so between games that have none there is nothing to spread."""
    qids = [q for q in dict.fromkeys(qids) if q]
    if adult_games(store, keys):
        return True
    for i in range(0, len(qids), _CHUNK):
        part = qids[i:i + _CHUNK]
        marks = ",".join("?" * len(part))
        if store.one(f"SELECT 1 AS x FROM adult WHERE kind = 'qid' AND id IN ({marks}) "
                     f"UNION ALL SELECT 1 FROM corrections WHERE kind = 'adult' AND subject IN ({marks}) LIMIT 1",
                     part + part):
            return True
    return False


# -- batch and single lookup helpers ---------------------------------------------------

def adult_games(store, keys) -> set[str]:
    """Return the subset of library game keys marked adult."""
    wanted = list(dict.fromkeys(k for k in keys if k))
    out: set[str] = set()
    for i in range(0, len(wanted), _CHUNK):
        chunk = wanted[i:i + _CHUNK]
        marks = ",".join("?" * len(chunk))
        out.update(
            r["id"] for r in store.all(f"SELECT id FROM adult WHERE kind = 'game' AND id IN ({marks})", chunk)
        )
    return out


def adult_qids(store, system: str, qids) -> set[str]:
    """Return the subset of qids marked adult on ``system``."""
    wanted = list(dict.fromkeys(q for q in qids if q))
    out: set[str] = set()
    if not system:
        return out
    for i in range(0, len(wanted), _CHUNK):
        chunk = wanted[i:i + _CHUNK]
        marks = ",".join("?" * len(chunk))
        out.update(
            r["id"] for r in store.all(
                f"SELECT id FROM adult WHERE kind = 'qid' AND system = ? AND id IN ({marks})",
                [system, *chunk],
            )
        )
    return out


def adult_qid_pairs(store, pairs) -> set[tuple[str, str]]:
    """Return the subset of (system, qid) pairs marked adult."""
    by_sys: dict[str, list[str]] = {}
    for sys_id, qid in pairs:
        if sys_id and qid:
            by_sys.setdefault(sys_id, []).append(qid)
    out: set[tuple[str, str]] = set()
    for sys_id, qids in by_sys.items():
        for qid in adult_qids(store, sys_id, qids):
            out.add((sys_id, qid))
    return out


def adult_titles(store, system: str, title_ids) -> set[int]:
    """Return the subset of titles.id values marked adult on ``system``."""
    wanted = list(dict.fromkeys(str(int(t)) for t in title_ids if t is not None))
    out: set[int] = set()
    if not system:
        return out
    for i in range(0, len(wanted), _CHUNK):
        chunk = wanted[i:i + _CHUNK]
        marks = ",".join("?" * len(chunk))
        out.update(
            int(r["id"]) for r in store.all(
                f"SELECT id FROM adult WHERE kind = 'title' AND system = ? AND id IN ({marks})",
                [system, *chunk],
            )
        )
    return out


def adult_sha1s(store, system: str, sha1s) -> set[str]:
    """Return the subset of sha1 digests (lowercase) marked adult on ``system``."""
    wanted = list(dict.fromkeys(s.lower() for s in sha1s if s))
    out: set[str] = set()
    if not system:
        return out
    for i in range(0, len(wanted), _CHUNK):
        chunk = wanted[i:i + _CHUNK]
        marks = ",".join("?" * len(chunk))
        out.update(
            r["id"] for r in store.all(
                f"SELECT id FROM adult WHERE kind = 'sha1' AND system = ? AND id IN ({marks})",
                [system, *chunk],
            )
        )
    return out


def is_adult_game(store, key: str) -> bool:
    return bool(key and store.one("SELECT 1 AS x FROM adult WHERE kind = 'game' AND id = ? LIMIT 1", (key,)))


def is_adult_item(store, system: str, qid: str) -> bool:
    return bool(
        system and qid
        and store.one("SELECT 1 AS x FROM adult WHERE kind = 'qid' AND system = ? AND id = ? LIMIT 1", (system, qid))
    )


def is_adult_dump(store, system: str, sha1: str) -> bool:
    return bool(
        system and sha1
        and store.one(
            "SELECT 1 AS x FROM adult WHERE kind = 'sha1' AND system = ? AND id = ? LIMIT 1",
            (system, sha1.lower()),
        )
    )


def mark(store) -> str:
    """Which games are marked, as one word: what a cache that hides them compares. How many there
    are says nothing when one is marked and another cleared."""
    return store.setting(MARK, "")


def count(store) -> int:
    """Count distinct adult games across qids, unmatched library games, titles, and bare sha1s."""
    # The library's hashes are read once each, not once per mark: a mark's own lookup there can use no
    # index (lower), and took seconds on a large library.
    r = store.one("""
        SELECT (
            (SELECT COUNT(*) FROM adult WHERE kind = 'qid')
            + (SELECT COUNT(*) FROM adult a WHERE a.kind = 'game'
               AND NOT EXISTS (SELECT 1 FROM matches m WHERE m.key = a.id AND m.qid IS NOT NULL))
            + (SELECT COUNT(*) FROM adult a WHERE a.kind = 'title'
               AND NOT EXISTS (SELECT 1 FROM titles t WHERE t.id = CAST(a.id AS INTEGER) AND t.qid IS NOT NULL)
               AND CAST(a.id AS INTEGER) NOT IN (
                   SELECT d.title FROM cartridge c JOIN games g ON g.key = c.key
                   JOIN dumps d ON d.system = g.system AND d.sha1 = lower(c.sha1)
                   WHERE lower(c.sha1) IN (SELECT da.sha1 FROM adult ta JOIN dumps da
                                           ON da.title = CAST(ta.id AS INTEGER) WHERE ta.kind = 'title')))
            + (SELECT COUNT(*) FROM adult a WHERE a.kind = 'sha1'
               AND NOT EXISTS (SELECT 1 FROM dumps d WHERE d.system = a.system AND d.sha1 = a.id)
               AND a.system || ' ' || a.id NOT IN (
                   SELECT g.system || ' ' || lower(c.sha1) FROM cartridge c JOIN games g ON g.key = c.key
                   WHERE lower(c.sha1) IN (SELECT id FROM adult WHERE kind = 'sha1'))
               AND a.system || ' ' || a.id NOT IN (
                   SELECT g.system || ' ' || lower(f.sha1) FROM folder_files f JOIN games g ON g.key = f.key
                   WHERE lower(f.sha1) IN (SELECT id FROM adult WHERE kind = 'sha1')))
        ) AS n
    """)
    return int(r["n"]) if r else 0
