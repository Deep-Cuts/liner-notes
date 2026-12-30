"""Fill a memory card for a device: every library game that suits it, written as one tar stream.

A Knulli handheld with two card slots keeps its games on the second card, whose top folder is
what the device calls ``/userdata``: ``roms/<system>/`` with each folder's ``gamelist.xml`` and
box art, and ``bios/``. Copying a hundred gigabytes over a handheld's Wi-Fi takes most of a day,
so the card is filled in a computer instead::

    docker exec liner-notes python3 -m linernotes card 1 | tar -x -C /run/media/you/CARD

The games are those ``Service.device_plan`` keeps for the device: what plays fine or awkwardly by
its profile, nothing that won't work. Each lands where a send would put it, under the same name,
with the same gamelist entry and pictures. The library's BIOS folder goes in ``bios/``.
"""

from __future__ import annotations

import tarfile
import time
import zipfile
import zlib

from . import storage

gamelist = storage.gamelist  # kept for callers of the older name


def _info(name: str, size: int = 0, kind=tarfile.REGTYPE) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size, info.type, info.mtime, info.mode = size, kind, int(time.time()), 0o755 if kind == tarfile.DIRTYPE else 0o644
    return info


class _Whole:
    """A file read as exactly `size` bytes. One that breaks off is filled up with zeros, since its
    size is already in the stream: what follows it stays readable."""

    def __init__(self, fh, size: int):
        self.fh, self.left, self.error = fh, size, None

    def read(self, n: int) -> bytes:
        n, b = min(n, self.left), b""
        if self.error is None:
            try:
                b = self.fh.read(n)
                if len(b) < n:
                    self.error = OSError("the file got shorter while it was read")
            except (OSError, zipfile.BadZipFile, zlib.error) as e:
                self.error = e
        self.left -= n
        return b.ljust(n, b"\0")


def write(svc, device_id: int, out, skip: tuple[str, ...] = (), log=None, files: bool = True) -> dict:
    """Write the card for `device_id` to the binary stream `out` as a tar. Returns what was written.
    A game whose files can't be read is skipped and said in `log`; the rest go on. Without `files`,
    only the gamelists and the BIOS folder: for a card whose games are already on it."""
    log = log or (lambda _m: None)
    m = storage.build(svc, device_id, skip, log)
    for key in m.failed:
        log(f"skipped {key}: its files can't be read")
    failed = list(m.failed)
    total = 0
    made: set[str] = set()
    by_game: dict[str, list[str]] = {}
    for path, e in m.files.items():
        by_game.setdefault(e.key, []).append(path)
    # Every file goes in whole: a picture hard-linked in the library (a scraper's, shared by
    # clones) has no hard link to unpack as on the card's exFAT.
    with tarfile.open(fileobj=out, mode="w|", format=tarfile.GNU_FORMAT) as tar:
        def folder(path: str) -> None:
            parts = path.split("/")
            for i in range(1, len(parts) + 1):
                p = "/".join(parts[:i])
                if p not in made:
                    made.add(p)
                    tar.addfile(_info(p, kind=tarfile.DIRTYPE))

        def put(path: str) -> None:
            nonlocal total
            e = m.files[path]
            folder(path.rsplit("/", 1)[0])
            with e.open() as fh:
                whole = _Whole(fh, e.size)
                tar.addfile(_info(path, e.size), whole)
            if whole.error:
                raise OSError(str(whole.error))
            total += e.size
        for path in by_game.pop("", []):
            if m.files[path].kind == "bios":
                try:
                    put(path)
                except OSError as e:
                    failed.append(path)
                    log(f"broke off in {path}: {e}")
        written = 0
        for n, (key, g) in enumerate(m.games.items(), 1):
            try:
                folder(g["main"].rsplit("/", 1)[0])
                for path in g["paths"] if files else []:
                    put(path)
            except (OSError, zipfile.BadZipFile) as e:
                # The stream can't take back what it wrote; a half game is better named than hidden.
                failed.append(key)
                log(f"broke off in {key}: {e}")
                continue
            written += 1
            if n % 200 == 0:
                log(f"{n:,} of {len(m.games):,} games, {total / 1e9:.1f} GB")
        for path, e in m.files.items():
            if e.kind == "list":
                put(path)
    return {"games": written, "failed": failed, "bytes": total, "folders": len(m.folders)}
