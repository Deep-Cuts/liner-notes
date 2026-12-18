"""The files inside a Commodore disk or tape image, and the file a loose ``.prg`` or ``.p00`` is.

Reads what a 1541, 1571 or 1581 would list (``.d64``, ``.d71``, ``.d81``) and the tape archives
emulators use (``.t64``), and gives each file by the hash of its bytes as the C64 loads them: the
two-byte load address and the rest. A ``.p00`` is such a file behind a 26-byte header holding its
Commodore name, so one program has one hash however it is kept, and a file copied off a disk can be
told to have come from it (pieces.py).

Nothing trusts the image: a chain that leaves the disk, loops or runs past its end stops there, and
a file cut short that way is left out, as its hash would be of a part of it.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import NamedTuple

IMAGES = {".d64", ".d71", ".d81", ".t64"}  # holds files
LOOSE = re.compile(r"\.(?:prg|[psu]\d\d)$", re.I)  # is one: a program, sequential or user file
P00 = b"C64File\0"
MIN_SIZE = 3  # a load address and something to load
MAX_FILES = 1000  # in one image: a 1581 lists 296

_1541 = [21] * 17 + [19] * 7 + [18] * 6 + [17] * 5  # sectors to a track
# By size, less the error bytes some images end with: (sectors to each track, the directory's first).
_SHAPES = {
    683: (_1541, (18, 1)), 768: (_1541 + [17] * 5, (18, 1)), 802: (_1541 + [17] * 7, (18, 1)),
    1366: (_1541 * 2, (18, 1)), 3200: ([40] * 80, (40, 3)),
}


class File(NamedTuple):
    name: str  # its Commodore name, as ASCII
    size: int
    sha1: str
    load: int  # the address it loads at


def _name(raw: bytes) -> str:
    """A Commodore name (PETSCII, padded with shifted spaces) as plain text."""
    raw = raw.rstrip(b"\xa0\x00")
    return "".join(chr(b) if 32 <= b < 96 else chr(b - 128) if 193 <= b <= 218 else "?" for b in raw).strip()


def _file(name: bytes, body: bytes) -> File:
    return File(_name(name), len(body), hashlib.sha1(body).hexdigest(), int.from_bytes(body[:2], "little"))


def files(data: bytes, ext: str) -> list[File]:
    """The files in an image, in its directory's order; [] for one that isn't what its name says."""
    out = _tape(data) if ext.lower() == ".t64" else _disk(data)
    return [f for f in out if f.size >= MIN_SIZE]


def loose(data: bytes, name: str) -> File | None:
    """The file a loose ``.prg`` or ``.p00`` is, or the one program a ``.t64`` holds; else None."""
    if Path(name).suffix.lower() == ".t64":
        inside = files(data, ".t64")
        return inside[0] if len(inside) == 1 else None
    if not LOOSE.search(name):
        return None
    if data[:8] == P00:
        f = _file(data[8:24], data[26:])
    else:
        f = _file(b"", data)._replace(name=Path(name).stem)
    return f if f.size >= MIN_SIZE else None


def _disk(data: bytes) -> list[File]:
    sectors = len(data) // 256
    shape = _SHAPES.get(sectors) or next(
        (s for n, s in _SHAPES.items() if len(data) == n * 257), None)  # a byte of error each
    if not shape:
        return []
    tracks, start = shape
    first = [0]
    for n in tracks:
        first.append(first[-1] + n)

    def sector(t: int, s: int) -> bytes | None:
        if not 1 <= t <= len(tracks) or s >= tracks[t - 1]:
            return None
        at = (first[t - 1] + s) * 256
        return data[at:at + 256]

    def chain(t: int, s: int):
        """(sector, whether it is the last), following the links; ends early when one is broken."""
        seen = set()
        while (t, s) not in seen and (x := sector(t, s)):
            seen.add((t, s))
            yield x, x[0] == 0
            if x[0] == 0:
                return
            t, s = x[0], x[1]

    out = []
    for d, _ in chain(*start):
        for at in range(0, 256, 32):
            e = d[at:at + 32]
            if e[2] & 0x0F not in (1, 2, 3) or not e[3]:  # SEQ, PRG, USR; not deleted, a record file or a partition
                continue
            body, whole = [], False
            for x, last in chain(e[3], e[4]):
                body.append(x[2:x[1] + 1] if last else x[2:])
                whole = last
            if whole:
                out.append(_file(e[5:21], b"".join(body)))
            if len(out) >= MAX_FILES:
                return out
    return out


def _tape(data: bytes) -> list[File]:
    if data[:3] != b"C64":
        return []
    entries = []
    for i in range(min(int.from_bytes(data[34:36], "little") or 1, MAX_FILES)):
        e = data[64 + i * 32:96 + i * 32]
        if len(e) < 32 or not e[0]:
            continue
        start, end, at = (int.from_bytes(e[a:b], "little") for a, b in ((2, 4), (4, 6), (8, 12)))
        if 64 < at < len(data):
            entries.append((at, start, end, e[16:32]))
    out = []
    ends = sorted(e[0] for e in entries) + [len(data)]
    for at, start, end, name in entries:
        room = next((n for n in ends if n > at), len(data)) - at
        size = (end or 0x10000) - start
        # Many tools write an end address that is wrong (0xC3C6): the room in the file is the truth then.
        body = data[at:at + (size if 0 < size <= room and end != 0xC3C6 else room)]
        out.append(_file(name.rstrip(b" "), start.to_bytes(2, "little") + body))
    return out
