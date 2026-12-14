"""Command line: `python -m linernotes [serve|scan|sync|key|card]`."""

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
    args = ap.parse_args(argv)

    cfg = config.load()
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
