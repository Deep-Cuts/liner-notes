"""Check Liner Notes' shared list of corrections, corrections/<system>.tsv.

    python3 scripts/check_corrections.py            # the form of every file: what make check runs
    python3 scripts/check_corrections.py --online   # and that every ID it names exists

Offline, each file is read as an install reads it (corrections.check_file): its name, its header,
and every line's form, kind, system, and that no two lines share a kind and subject or contradict.

Online (CI, when corrections/** changes), it also asks Wikidata for every item a line names, 50 a
request with a descriptive User-Agent, and fails on one that is missing or was merged into another;
and reads every dump a line names against libretro-database's No-Intro and Redump DATs (metadat/),
the lists each install reads its dumps from. A not_on whose item Wikidata files under the system's
own platform is reported for a look, not failed: Wikidata may have been edited since.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from linernotes import corrections, dumps, systems  # noqa: E402

AGENT = ("LinerNotes-corrections-check/1.0 (+https://github.com/NathanielInman/liner-notes; "
         "checks the IDs of its shared list of corrections)")
WIKIDATA = "https://www.wikidata.org/w/api.php"
BATCH = 50  # wbgetentities takes at most 50 ids a request


def get(url: str, data: bytes | None = None) -> bytes:
    headers = {"User-Agent": AGENT}
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def items(qids: list[str]) -> dict[str, dict]:
    """{qid asked for: its entity} from Wikidata; a missing item maps to {"missing": ""}."""
    out = {}
    for i in range(0, len(qids), BATCH):
        part = qids[i:i + BATCH]
        body = urllib.parse.urlencode({"action": "wbgetentities", "ids": "|".join(part), "props": "claims",
                                       "format": "json", "formatversion": "2"}).encode()
        got = json.loads(get(WIKIDATA, body)).get("entities") or {}
        for q in part:
            e = got.get(q)
            if e is None:  # asked for a merged item: it comes back under the one it was merged into
                e = next((v for v in got.values() if (v.get("redirects") or {}).get("from") == q), {"missing": ""})
            out[q] = e
    return out


def platforms(entity: dict) -> set[str]:
    out = set()
    for st in (entity.get("claims") or {}).get("P400") or []:
        v = ((st.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        if isinstance(v, dict) and v.get("id"):
            out.add(v["id"])
    return out


def dump_shas(system: str, listing: dict[str, str], cache: dict) -> set[str] | None:
    """Every sha1 the system's No-Intro and Redump DATs list, or None for a system whose dumps don't
    come from them (MAME's)."""
    if not dumps.listed(system):
        return None
    if system not in cache:
        shas = set()
        for path in dumps.files(system, listing):
            text = get(dumps.RAW.format(path=urllib.parse.quote(path))).decode("utf-8", "replace")
            shas |= {d["sha1"] for d in dumps.parse(text, path.split("/", 1)[0])}
        cache[system] = shas
    return cache[system]


def online(rows: list[dict]) -> tuple[list[str], list[str]]:
    """(problems, things to look at) with every ID the lines name."""
    problems, look = [], []
    qids = sorted({x for c in rows for x in (c["subject"], c["value"]) if corrections.QID_RE.fullmatch(x)},
                  key=lambda q: int(q[1:]))
    found = items(qids) if qids else {}
    for q in qids:
        e = found[q]
        if "missing" in e:
            problems.append(f"{q}: no such Wikidata item")
        elif e.get("id") != q:
            problems.append(f"{q}: merged into {e.get('id')} on Wikidata; name that one")
    for c in rows:
        e = found.get(c["subject"]) or {}
        first = systems.get(c["system"]).platforms[0]
        if c["kind"] == "not_on" and "missing" not in e and first in platforms(e):
            look.append(f"{c['system']} {c['subject']}: Wikidata files it under the {systems.display(c['system'])} "
                        f"({first}) itself, so a not_on belongs on Wikidata")
    shas = [c for c in rows if any(corrections.SHA1_RE.fullmatch(x) for x in (c["subject"], c["value"]))]
    if shas:
        listing = {}
        for folder in dumps.FOLDERS:
            for e in json.loads(get(dumps.LISTING.format(folder=folder))):
                if isinstance(e, dict) and e.get("type") == "file":
                    listing[f"{folder}/{e['name']}"] = e.get("sha", "")
        cache: dict[str, set[str]] = {}
        for c in shas:
            known = dump_shas(c["system"], listing, cache)
            for x in (c["subject"], c["value"]):
                if not corrections.SHA1_RE.fullmatch(x):
                    continue
                if known is None:
                    look.append(f"{c['system']} {x}: MAME's dumps are not checked here")
                elif x[5:] not in known:
                    problems.append(f"{c['system']} {x}: no No-Intro or Redump dump of the "
                                    f"{systems.display(c['system'])} has this sha1")
    return problems, look


def main(argv: list[str]) -> int:
    paths = [Path(a) for a in argv if not a.startswith("--")] or sorted((ROOT / "corrections").glob("*"))
    problems, rows = [], []
    for p in paths:
        problems += corrections.check_file(p)
        if p.suffix == ".tsv" and systems.get(p.stem):
            rows += corrections.read_list(p.read_text(encoding="utf-8"), p.stem)[0]
    look = []
    if "--online" in argv and not problems:
        more, look = online(rows)
        problems += more
    for line in look:
        print("look:", line)
    for line in problems:
        print("error:", line)
    print(f"{len(rows)} correction(s) in {len(paths)} file(s): "
          f"{'ok' if not problems else f'{len(problems)} problem(s)'}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
