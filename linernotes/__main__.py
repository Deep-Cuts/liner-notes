"""Command line: `python -m linernotes [serve|scan|sync|key|card|games|press]`."""

from __future__ import annotations

import argparse
import json
import sys
import time

from . import __version__, config
from .app import Service


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="linernotes", description="The history behind the games on your shelf.")
    ap.add_argument("--version", action="version", version=f"Liner Notes {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="run the web page (default)")
    sub.add_parser("scan", help="read the library once and exit")
    sync = sub.add_parser("sync", help="gather history from Wikidata and Wikipedia, then exit")
    sync.add_argument("systems", nargs="*", help="system ids (default: every system in the library)")
    sub.add_parser("key", help="print this install's SSH public key for devices")
    card = sub.add_parser("card", help="write a memory card for a device as a tar on standard output "
                                       "(every game that suits it, by its profile)")
    card.add_argument("device", type=int, help="the device's id, as on the Devices page")
    card.add_argument("--skip", default="", help="system ids to leave out, separated by commas")
    card.add_argument("--plan", action="store_true", help="only say what would go on it, as JSON")
    card.add_argument("--lists-only", action="store_true",
                      help="only the gamelists and BIOS, for a card whose games are on it already")
    games = sub.add_parser("games", help="write a system's library game by game, for Picture Disc's batch --by-game "
                                         "(linernotes/captures.py)")
    games.add_argument("system", help="the system's id")
    press = sub.add_parser("press", help="write, check or merge a pressing, the monthly data pack "
                                         "(docs/design/shared-data.md)")
    pa = press.add_subparsers(dest="action", required=True)
    pe = pa.add_parser("export", help="write a pressing from this install's store, as the sources gave it")
    pe.add_argument("--systems", required=True, help="system ids, separated by commas")
    where = pe.add_mutually_exclusive_group(required=True)
    where.add_argument("--out", help="the folder to write it to")
    where.add_argument("--text", metavar="DIR", help="a masters tree: write the rows as sorted text into its data/ "
                                                    "(docs/design/masters.md section 3)")
    pe.add_argument("--tag", help="its tag, YYYY-MM (default: this month)")
    pp = pa.add_parser("pack", help="pack a masters tree into a pressing: gzip its data, index.json, CREDITS.md, "
                                    "LICENCE.md; the same tree makes the same bytes")
    pp.add_argument("folder", help="the masters tree")
    pp.add_argument("out", help="the empty folder to write the pressing to")
    pp.add_argument("--tag", help="its tag, YYYY-MM or YYYY-MM.N (default: this month)")
    pt = pa.add_parser("tosec", help="write TOSEC's lists of the computers' files into a masters tree's data/, as "
                                     "a pressing carries them (tosec.press_lists)")
    pt.add_argument("lists", help="TOSEC's DAT pack as downloaded (a .zip), or a folder of its .dat files")
    pt.add_argument("folder", help="the masters tree")
    pc = pa.add_parser("check", help="read a pressing in a folder through and say what it holds; writes nothing")
    pc.add_argument("folder")
    pb = pa.add_parser("build", help="read the sources and write a pressing, starting from the previous one; "
                                     "never publishes it")
    pb.add_argument("--out", required=True, help="the empty folder to write it to")
    pb.add_argument("--from", dest="previous", help="the previous pressing's folder: only what moved since is read")
    pb.add_argument("--systems", default="", help="system ids, separated by commas (default: every one)")
    pb.add_argument("--tag", help="its tag, YYYY-MM (default: this month)")
    pb.add_argument("--contact", help="the contact Wikimedia sees in the User-Agent "
                                      "(default: LINER_NOTES_CONTACT)")
    pb.add_argument("--withdrawn", help="withdrawn.tsv: the rows to leave out")
    pb.add_argument("--work", help="a folder to keep the build's own store in (default: a temporary one)")
    pb.add_argument("--frames", default="", help="Picture Disc's frames release: its folder, a URL to read it from, "
                                                 "or 'off' (default: the latest release on GitHub)")
    pb.add_argument("--no-shared", action="store_true",
                    help="one leg of the monthly workflow: leave the shared readings (machines, years, studios, "
                         "categories, gems) and the commits to press join")
    _budget(pb)
    pj = pa.add_parser("join", help="write a whole pressing from the legs press build --no-shared wrote, "
                                    "making the shared readings once; never publishes it")
    pj.add_argument("legs", help="a folder of legs, one a folder: <leg>/pressing (the leg's pressing) and "
                                 "<leg>/report.json (its --report)")
    pj.add_argument("--out", required=True, help="the empty folder to write it to")
    pj.add_argument("--from", dest="previous", help="the previous pressing's folder: what no leg read carries over")
    pj.add_argument("--systems", default="", help="system ids, separated by commas (default: every one)")
    pj.add_argument("--tag", help="its tag, YYYY-MM (default: this month)")
    pj.add_argument("--contact", help="the contact Wikimedia sees in the User-Agent (default: LINER_NOTES_CONTACT)")
    pj.add_argument("--withdrawn", help="withdrawn.tsv: the rows to leave out")
    pj.add_argument("--work", help="a folder to keep the join's own store in (default: a temporary one)")
    pj.add_argument("--notes", help="where to write the release notes (Markdown)")
    _budget(pj)
    pw = pa.add_parser("withdrawn", help="check that every line of a withdrawn.tsv parses; reads nothing else")
    pw.add_argument("file")
    pk = pa.add_parser("check-masters", help="check a masters tree (docs/design/masters.md): every file parses "
                                            "and nothing withdrawn.tsv lists is in it; writes nothing")
    pk.add_argument("folder")
    pu = pa.add_parser("update", help="update a masters tree: new games and dumps, and one twelfth of the rest "
                                      "(docs/design/masters.md section 4)")
    pu.add_argument("folder", help="the masters tree")
    pu.add_argument("--systems", default="", help="system ids, separated by commas (default: every one)")
    pu.add_argument("--slice", type=int, help="which slice (0 to 11) to refresh (default: UTC month - 1)")
    pu.add_argument("--contact", help="the contact Wikimedia sees in the User-Agent "
                                      "(default: LINER_NOTES_CONTACT)")
    pu.add_argument("--work", help="a folder to keep the update's own store in (default: a temporary one)")
    _budget(pu)
    pa.add_parser("systems", help="print every system a pressing carries, as a JSON list")
    ps = pa.add_parser("spent", help="print how many requests the legs in a folder sent Wikimedia "
                                     "(<leg>/report.json, from press build --report)")
    ps.add_argument("folder")
    pm = pa.add_parser("merge", help="merge a pressing in a folder into this install's store")
    pm.add_argument("folder")
    pm.add_argument("--systems", default="", help="only these system ids, separated by commas (shared always)")
    pm.add_argument("--force", action="store_true", help="merge files already merged too")
    args = ap.parse_args(argv)

    cfg = config.load()
    if args.cmd == "press":
        return _press(cfg, args)
    if args.cmd == "games":
        from . import captures
        from .store import Store
        sys.stdout.write(captures.text(Store(cfg.db), args.system))
        return 0
    if args.cmd in (None, "serve", "sync", "scan") and not _only_one(cfg):
        print("Another Liner Notes is already running on this data folder. While the server "
              "runs, use Read now and Gather history on its Settings page: two at once would "
              "double the requests to Wikimedia and could undo each other's library scan.",
              file=sys.stderr)
        return 1
    svc = Service(cfg)
    if args.cmd in (None, "serve"):
        from .web.server import serve
        _recover(svc)
        svc.start_schedule()
        serve(svc)
        return 0
    if args.cmd == "scan":
        return _wait(svc, svc.scan_library())
    if args.cmd == "sync":
        return _wait(svc, svc.sync_history(args.systems or None))
    if args.cmd == "key":
        print(svc.keys.public())
        return 0
    if args.cmd == "card":
        return _card(svc, args)
    return 2


def _card(svc: Service, args) -> int:
    from . import card
    skip = tuple(x.strip() for x in args.skip.split(",") if x.strip())
    if args.plan:
        plan = svc.device_plan(args.device, skip)
        plan.pop("games")
        print(json.dumps(plan, indent=2))
        return 0
    if sys.stdout.isatty():
        print("This writes a tar: pipe it into tar -x -C <the card>.", file=sys.stderr)
        return 2
    report = card.write(svc, args.device, sys.stdout.buffer, skip,
                        log=lambda m: print(m, file=sys.stderr, flush=True), files=not args.lists_only)
    print(f"Wrote {report['games']:,} games ({report['bytes'] / 1e9:.1f} GB) in {report['folders']} "
          f"folders" + (f"; {len(report['failed'])} could not be read" if report["failed"] else ""),
          file=sys.stderr)
    return 1 if report["failed"] else 0


def _budget(parser) -> None:
    parser.add_argument("--ceiling", type=int, help="the most requests to send Wikimedia "
                                                    "(default: the build's daily ceiling, 40,000)")
    parser.add_argument("--report", help="write the report here as JSON too, with the requests sent "
                                         "even when the build stops")


def _press(cfg, args) -> int:
    from . import library, pressing, ranking, welcome
    from .store import Store
    if args.action == "check":
        return _press_check(pressing, args.folder)
    if args.action == "systems":
        from . import pressbuild
        print(json.dumps(pressbuild.every_system()))
        return 0
    if args.action == "withdrawn":
        return _press_withdrawn(args.file)
    if args.action == "check-masters":
        return _check_masters(args.folder)
    if args.action == "pack":
        return _press_pack(pressing, args)
    if args.action == "tosec":
        return _press_tosec(pressing, args)
    if args.action == "spent":
        print(_spent(args.folder))
        return 0
    ids = [x.strip() for x in (args.systems or "").split(",") if x.strip()]
    if args.action in ("build", "join"):
        return _press_build(cfg, args, ids)
    if args.action == "update":
        return _press_update(cfg, args, ids)
    if args.action == "export":
        try:
            index = pressing.export(Store(cfg.db), args.text or args.out, ids, args.tag, text=bool(args.text))
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
        if args.text:
            for name, f in sorted(index["files"].items()):
                print(f"{pressing.TEXT}/{name}: {json.dumps(f['read_at'])}", file=sys.stderr)
            return 0
        for f in index["files"]:
            print(f"{f['name']}: {f['bytes']:,} bytes, {json.dumps(f['rows'])}", file=sys.stderr)
        return 0
    if not _only_one(cfg):
        print("Liner Notes is running on this data folder: merge a pressing while it is stopped.", file=sys.stderr)
        return 1
    store = Store(cfg.db)
    welcome.settle(store)  # before there is anything in it: a new install still gets its welcome
    try:
        report = pressing.merge(store, args.folder, ids or None, force=args.force,
                                progress=lambda m: print(m, file=sys.stderr, flush=True), frames_dir=cfg.data / "frames")
    except pressing.Refused as e:
        store.log("pressing", str(e))
        print(e, file=sys.stderr)
        return 1
    if report["systems"] or report["joined"]:
        library.borrow_years(store)
        ranking.rerank(store)
    print(json.dumps(report, indent=2))
    return 0


def _press_build(cfg, args, ids) -> int:
    """press build, and press join: the same build given the legs' pressings to join."""
    from pathlib import Path

    from . import pressbuild
    from .wiki import client as wclient
    client = None
    joining = args.action == "join"
    legs: dict = {}
    started = time.time()
    try:
        client = pressbuild.client(args.contact or cfg.contact or "", ceiling=args.ceiling)
        withdrawn = pressbuild.read_withdrawn(Path(args.withdrawn) if args.withdrawn else None)
        parts = None
        if joining:
            parts, legs = _legs(Path(args.legs))
        report = pressbuild.build(Path(args.out), ids or pressbuild.every_system(), client,
                                  previous=Path(args.previous) if args.previous else None,
                                  work=Path(args.work) if args.work else None, tag=args.tag, withdrawn=withdrawn,
                                  progress=lambda m: print(m, file=sys.stderr, flush=True),
                                  frames=None if joining else pressbuild.frames_source(args.frames),
                                  shared_reads=joining or not args.no_shared, parts=parts)
    except (ValueError, OSError, wclient.ContactMissing, wclient.Unavailable) as e:
        print(e, file=sys.stderr)
        if args.report:  # what a workflow's budget and notes need, even from a build that stopped
            _write_json(args.report, {"error": str(e), "errors": [], "seconds": round(time.time() - started, 1),
                                      "requests": {"wikimedia": getattr(client, "requests", 0)}})
        return 1
    index = report.pop("index")
    for f in index["files"]:
        print(f"{f['name']}: {f['bytes']:,} bytes, {json.dumps(f['rows'])}", file=sys.stderr)
    print(json.dumps(report, indent=2, default=str))
    if args.report:
        _write_json(args.report, report)
    if joining and args.notes:
        Path(args.notes).write_text(pressbuild.release_notes(index, report, legs), encoding="utf-8")
    return 1 if report["errors"] else 0


def _press_update(cfg, args, ids) -> int:
    """press update: update a masters tree in place (new entries and one twelfth of the rest).
    Exits 0 on clean success, 3 when data was written with source errors, and 1 on fatal stop."""
    from pathlib import Path

    from . import boxart, pressbuild, pressing
    from .wiki import client as wclient
    client = None
    started = time.time()
    try:
        client = pressbuild.client(args.contact or cfg.contact or "", ceiling=args.ceiling)
        report = pressbuild.update(Path(args.folder), ids or None, client,
                                   work=Path(args.work) if args.work else None,
                                   slice_=args.slice,
                                   progress=lambda m: print(m, file=sys.stderr, flush=True))
    except (ValueError, OSError, pressing.Refused, boxart.NotNow,
            wclient.ContactMissing, wclient.Unavailable, wclient.Stopped, wclient.WikiError) as e:
        print(e, file=sys.stderr)
        if args.report:
            _write_json(args.report, {"error": str(e), "errors": [], "seconds": round(time.time() - started, 1),
                                      "requests": {"wikimedia": getattr(client, "requests", 0)}})
        return 1
    print(json.dumps(report, indent=2, default=str))
    if args.report:
        _write_json(args.report, report)
    return 3 if report["errors"] else 0


def _legs(folder) -> tuple[list, dict]:
    """The legs in a folder press join reads: each leg's pressing (<leg>/pressing) and its report
    (<leg>/report.json), by the leg's folder name. A leg with no pressing has only its report."""
    if not folder.is_dir():
        raise ValueError(f"{folder}: no folder of legs here")
    parts, legs = [], {}
    for leg in sorted(p for p in folder.iterdir() if p.is_dir()):
        if (leg / "pressing" / "index.json").is_file():
            parts.append(leg / "pressing")
        try:
            got = json.loads((leg / "report.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(got, dict):
            legs[leg.name] = got
    return parts, legs


def _spent(folder) -> int:
    """The Wikimedia requests the legs in `folder` sent, by their reports (0 for no folder)."""
    from pathlib import Path
    if not Path(folder).is_dir():
        return 0
    total = 0
    for report in _legs(Path(folder))[1].values():
        n = (report.get("requests") or {}).get("wikimedia") if isinstance(report.get("requests"), dict) else 0
        total += n if isinstance(n, int) and n > 0 else 0
    return total


def _write_json(path, obj) -> None:
    from pathlib import Path
    Path(path).write_text(json.dumps(obj, indent=2, default=str) + "\n", encoding="utf-8")


def _press_withdrawn(path) -> int:
    from pathlib import Path

    from . import pressbuild
    try:
        rows = pressbuild.read_withdrawn(Path(path))
    except (ValueError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    print(f"{path}: {len(rows)} withdrawals, every line in order")
    return 0


def _press_pack(pressing, args) -> int:
    import datetime
    tag = args.tag or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")
    try:
        index = pressing.pack(args.folder, args.out, tag)
    except (ValueError, OSError, pressing.Refused) as e:
        print(e, file=sys.stderr)
        return 1
    for f in index["files"]:
        print(f"{f['name']}: {f['bytes']:,} bytes, {json.dumps(f['rows'])}", file=sys.stderr)
    return 0


def _check_masters(folder) -> int:
    from . import masters
    problems, held = masters.check(folder)
    for line in problems:
        print(line, file=sys.stderr)
    rows = sum(n for f in held["data"].values() for n in f.values())
    print(f"{folder}: {len(held['data'])} data files ({rows:,} rows), {held['frames']:,} frames, "
          f"{held['verdicts']:,} verdicts, {held['withdrawn']:,} withdrawals"
          + (f"; {len(problems)} problems" if problems else ", every file in order"))
    return 1 if problems else 0


def _press_tosec(pressing, args) -> int:
    """press tosec: each computer's TOSEC lists as masters' data/<system>.tosec.jsonl, and TOSEC
    with its release among data/state.json's sources."""
    from pathlib import Path

    from . import tosec
    root, lists = Path(args.folder), Path(args.lists)
    if not lists.exists() or not (root / pressing.TEXT).parent.is_dir():
        print(f"No TOSEC lists at {lists}, or no masters tree at {root}", file=sys.stderr)
        return 2
    (root / pressing.TEXT).mkdir(exist_ok=True)
    got = tosec.press_lists(lists)
    if not got:
        print(f"No TOSEC lists of the computers in {lists}", file=sys.stderr)
        return 1
    now, files = time.time(), []
    for sid, rows in sorted(got.items()):
        w = pressing.TextWriter(root / pressing.TEXT, sid, "tosec")
        for prefix, name, category in rows:
            w.row("tosec", {"sha1": prefix, "name": name, "category": category})
        w.read_at[pressing.TOSEC] = now
        files.append(w.close())
        print(f"{pressing.TEXT}/{w.name}: {len(rows):,} files", file=sys.stderr)
    said = dict(pressing.read_state(root).get("sources") or {})
    said[pressing.TOSEC] = {"licence": "none stated; credited", "url": tosec.HOME, "release": tosec.version(lists)}
    pressing.write_state(root, files, said)
    return 0


def _press_check(pressing, folder) -> int:
    from pathlib import Path
    try:
        index = pressing.read_index(folder)
        for f in index["files"]:
            seen: dict = {}
            if f["part"] == "frames":
                got, left = pressing.pictures(Path(folder) / f["name"], f, _takes(Path(folder), index, f["system"]),
                                             lambda k, data: None)
                print(f"{f['name']}: {json.dumps({'pictures': len(got), 'left out': left})}")
                continue
            for row in pressing.rows(Path(folder) / f["name"], f, index["tag"]):
                t = row.get("t")
                if t in pressing.TABLES and pressing.check_row(t, row, seen) is not None:
                    seen.setdefault("rows", {})
                    seen["rows"][t] = seen["rows"].get(t, 0) + 1
                elif t not in pressing.TABLES:
                    seen.setdefault("tables", {})
                    seen["tables"][str(t)] = seen["tables"].get(str(t), 0) + 1
            print(f"{f['name']}: {json.dumps(seen)}")
    except pressing.Refused as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def _takes(folder, index, system) -> dict:
    """The takes a system's data file gives, by frames.key, with their size: what its tar holds."""
    from . import frames, pressing
    data = next((f for f in index["files"] if f.get("system") == system and f["part"] == "data"), None)
    if data is None:
        return {}
    return {frames.key(r): r["bytes"] for r in pressing.rows(folder / data["name"], data, index["tag"])
            if r.get("t") == "frames" and pressing.check_row("frames", r, {}) is not None}


_LOCK = None


def _only_one(cfg) -> bool:
    """Hold an exclusive lock on the data folder for the life of the process."""
    global _LOCK
    try:
        import fcntl
    except ImportError:  # not on Windows; there it is on the operator
        return True
    cfg.data.mkdir(parents=True, exist_ok=True)
    _LOCK = open(cfg.data / ".lock", "w")
    try:
        fcntl.flock(_LOCK, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _recover(svc: Service) -> None:
    # A transfer cut off by a restart is tried again when its device is back.
    svc.store.run("UPDATE transfers SET state='waiting', detail='Interrupted by a restart' "
                  "WHERE state IN ('sending', 'queued')")


def _wait(svc: Service, job) -> int:
    import time
    last = paused = ""
    while job.state in ("queued", "running"):
        if job.progress != last:
            last = job.progress
            print(last, file=sys.stderr, flush=True)
        note = _pause_note(job.view())
        if note != paused:
            paused = note
            if note:
                print(note, file=sys.stderr, flush=True)
        time.sleep(0.5)
    if job.state != "done":
        print(f"{job.title}: {job.state}: {job.error}", file=sys.stderr)
        return 1
    print(json.dumps(job.result, indent=2, default=str))
    return 0


def _pause_note(view: dict) -> str:
    """A job's pause in words, with the time in this computer's time zone."""
    import time
    if not view.get("pause"):
        return ""
    until = view.get("pause_until")
    return view["pause"] + (f", back at {time.strftime('%H:%M', time.localtime(until))}" if until else "")


if __name__ == "__main__":
    sys.exit(main())
