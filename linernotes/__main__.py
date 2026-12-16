"""Command line: `python -m linernotes [serve|scan|sync|key|card|press]`."""

from __future__ import annotations

import argparse
import json
import sys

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
    press = sub.add_parser("press", help="write, check or merge a pressing, the monthly data pack "
                                         "(docs/design/shared-data.md)")
    pa = press.add_subparsers(dest="action", required=True)
    pe = pa.add_parser("export", help="write a pressing from this install's store, as the sources gave it")
    pe.add_argument("--systems", required=True, help="system ids, separated by commas")
    pe.add_argument("--out", required=True, help="the folder to write it to")
    pe.add_argument("--tag", help="its tag, YYYY-MM (default: this month)")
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
    pm = pa.add_parser("merge", help="merge a pressing in a folder into this install's store")
    pm.add_argument("folder")
    pm.add_argument("--systems", default="", help="only these system ids, separated by commas (shared always)")
    pm.add_argument("--force", action="store_true", help="merge files already merged too")
    args = ap.parse_args(argv)

    cfg = config.load()
    if args.cmd == "press":
        return _press(cfg, args)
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


def _press(cfg, args) -> int:
    from . import library, pressing, ranking
    from .store import Store
    if args.action == "check":
        return _press_check(pressing, args.folder)
    ids = [x.strip() for x in (args.systems or "").split(",") if x.strip()]
    if args.action == "build":
        return _press_build(cfg, args, ids)
    if args.action == "export":
        try:
            index = pressing.export(Store(cfg.db), args.out, ids, args.tag)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
        for f in index["files"]:
            print(f"{f['name']}: {f['bytes']:,} bytes, {json.dumps(f['rows'])}", file=sys.stderr)
        return 0
    if not _only_one(cfg):
        print("Liner Notes is running on this data folder: merge a pressing while it is stopped.", file=sys.stderr)
        return 1
    store = Store(cfg.db)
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
    from pathlib import Path

    from . import pressbuild
    from .wiki import client as wclient
    try:
        client = pressbuild.client(args.contact or cfg.contact or "")
        withdrawn = pressbuild.read_withdrawn(Path(args.withdrawn) if args.withdrawn else None)
        report = pressbuild.build(Path(args.out), ids or pressbuild.every_system(), client,
                                  previous=Path(args.previous) if args.previous else None,
                                  work=Path(args.work) if args.work else None, tag=args.tag, withdrawn=withdrawn,
                                  progress=lambda m: print(m, file=sys.stderr, flush=True),
                                  frames=pressbuild.frames_source(args.frames))
    except (ValueError, OSError, wclient.ContactMissing, wclient.Unavailable) as e:
        print(e, file=sys.stderr)
        return 1
    index = report.pop("index")
    for f in index["files"]:
        print(f"{f['name']}: {f['bytes']:,} bytes, {json.dumps(f['rows'])}", file=sys.stderr)
    print(json.dumps(report, indent=2, default=str))
    return 1 if report["errors"] else 0


def _press_check(pressing, folder) -> int:
    from pathlib import Path
    try:
        index = pressing.read_index(folder)
        for f in index["files"]:
            seen: dict = {}
            if f["part"] == "frames":
                got, left = pressing.pictures(Path(folder) / f["name"], f, _takes(Path(folder), index, f["system"]))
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
