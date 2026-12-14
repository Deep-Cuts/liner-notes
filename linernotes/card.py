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

import io
import os
import tarfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from . import devices

BIOS_FOLDERS = ("bios", "BIOS")


def _info(name: str, size: int = 0, kind=tarfile.REGTYPE) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size, info.type, info.mtime, info.mode = size, kind, int(time.time()), 0o755 if kind == tarfile.DIRTYPE else 0o644
    return info


def gamelist(entries: list[dict]) -> bytes:
    root = ET.Element("gameList")
    for e in entries:
        g = ET.SubElement(root, "game")
        for k in ("path", "name", "desc", "image", "thumbnail", "releasedate", "developer", "publisher",
                  "genre", "players"):
            if e.get(k):
                ET.SubElement(g, k).text = e[k]
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


def write(svc, device_id: int, out, skip: tuple[str, ...] = (), log=None, files: bool = True) -> dict:
    """Write the card for `device_id` to the binary stream `out` as a tar. Returns what was written.
    A game whose files can't be read is skipped and said in `log`; the rest go on. Without `files`,
    only the gamelists and the BIOS folder: for a card whose games are already on it."""
    log = log or (lambda _m: None)
    plan = svc.device_plan(device_id, skip)
    keys = {g["key"]: g for g in plan["games"]}
    rows = {r["key"]: r for r in svc.store.all("SELECT * FROM games WHERE hidden=0") if r["key"] in keys}
    lists: dict[str, list[dict]] = {}
    written, failed, total = 0, [], 0
    made: set[str] = set()
    # dereference: a file hard-linked in the library (a scraper's picture shared by clones) goes in
    # whole each time, since the card's exFAT has no hard links to unpack it as.
    with tarfile.open(fileobj=out, mode="w|", format=tarfile.GNU_FORMAT, dereference=True) as tar:
        def folder(path: str) -> None:
            parts = path.split("/")
            for i in range(1, len(parts) + 1):
                p = "/".join(parts[:i])
                if p not in made:
                    made.add(p)
                    tar.addfile(_info(p, kind=tarfile.DIRTYPE))
        for lib in svc.config.libraries:
            for name in BIOS_FOLDERS:
                src = lib.path / name
                if src.is_dir():
                    folder("bios")
                    for dirpath, dirs, found in os.walk(src):
                        dirs.sort()
                        for f in sorted(found):
                            full = Path(dirpath) / f
                            if full.is_symlink():
                                continue
                            arc = "bios/" + full.relative_to(src).as_posix()
                            folder(arc.rsplit("/", 1)[0])
                            tar.add(str(full), arcname=arc, recursive=False)
                            total += full.stat().st_size
                    break
        for n, g in enumerate(plan["games"], 1):
            row = rows.get(g["key"])
            lib = svc.config.library(row["library"]) if row else None
            if not row or not lib:
                continue
            base = f"roms/{g['folder']}"
            try:
                rel, stem, members, art, zf = devices.contents(row, lib.path)
            except devices.DeviceError as e:
                failed.append(g["key"])
                log(f"skipped {g['key']}: {e}")
                continue
            try:
                folder(f"{base}/images" if art else base)
                for path, arc in (members + art) if files else []:
                    arcname = f"{base}/{arc}"
                    if isinstance(path, (devices._Zipped, devices._Dir)):
                        info = path.tarinfo(arcname)
                        info.mtime = int(time.time())
                        if info.isfile():
                            with path.open() as fh:
                                tar.addfile(info, fh)
                        else:
                            tar.addfile(info)
                        total += info.size
                    elif path.is_dir():
                        folder(arcname)
                    else:
                        tar.add(str(path), arcname=arcname, recursive=False)
                        total += path.stat().st_size
            except OSError as e:
                # The stream can't take back what it wrote; a half game is better named than hidden.
                failed.append(g["key"])
                log(f"broke off in {g['key']}: {e}")
                continue
            finally:
                if zf is not None:
                    zf.close()
            lists.setdefault(g["folder"], []).append(devices.gamelist_entry(row, rel, stem, art))
            written += 1
            if n % 200 == 0:
                log(f"{n:,} of {len(plan['games']):,} games, {total / 1e9:.1f} GB")
        for f, entries in sorted(lists.items()):
            data = gamelist(entries)
            tar.addfile(_info(f"roms/{f}/gamelist.xml", len(data)), io.BytesIO(data))
    return {"games": written, "failed": failed, "bytes": total, "folders": len(lists)}
