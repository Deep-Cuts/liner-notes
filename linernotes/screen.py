"""What a DOS game's download holds, looked at before it is filed (downloads.pack_into).

A DOS game runs in DOSBox on a device, where a program meant for DOS can harm nothing beyond the
game's own folder. What can do harm is a Windows program in a post dressed up as a game, opened on
a Windows computer. So, file by file:

- A program for another system (Windows, Linux, macOS: read from its header, not its name) is left
  out of the packed game. DOSBox never runs one; GOG's releases bring a Windows DOSBox and an
  uninstaller along. A program a DOS extender carries as Windows' format (WDOSX, HX: a long DOS
  part and no "cannot be run in DOS mode") stays.
- A shortcut, screen saver, script or Windows installer package (.lnk, .scr, .vbs, .msi ...), or a
  .pif that is really a program, refuses the whole download: no DOS game needs one, and they are
  how fake posts start their malware.
- A password-locked zip inside refuses it too: the usual fake post.
- With a virus scanner (ClamAV's clamd, LINER_NOTES_CLAMD), every file it can take is scanned, and
  anything it finds refuses the download.
- A download with no DOS program left is no DOS game, or not the one it says.

A Windows installer (GOG's, Inno Setup) is unpacked with innoextract, which reads it and never
runs it, and the game inside goes through the same.
"""

from __future__ import annotations

import os
import shutil
import socket
import struct
import subprocess
import tempfile
from pathlib import Path

REFUSED_EXT = {".lnk", ".scr", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi", ".msp", ".ps1",
               ".hta", ".cpl", ".jar", ".reg", ".appref-ms", ".application"}
PROGRAM_EXT = {".exe", ".com"}
WINDOWS_STUB = (b"cannot be run in DOS mode", b"must be run under Win", b"requires Microsoft Windows")
SCAN_MAX = 24 * 1024 * 1024  # under clamd's default StreamMaxLength (25 MB); larger files are data
NESTED_EXT = {".7z", ".rar", ".arj", ".lzh", ".lha", ".zoo", ".cab"}


class Refused(ValueError):
    """The download is not filed: why, in words for the request's line. ``delete``: what came is
    not to be kept (a fake post, a virus), as against a scanner that did not answer."""

    def __init__(self, why: str, delete: bool = False):
        super().__init__(why)
        self.delete = delete


def kind(f, size: int | None = None) -> str:
    """What program a file is, from its first bytes (``f`` is a seekable binary file): "dos",
    "windows", "linux", "mac", or "" for none."""
    f.seek(0)
    head = f.read(64)
    if head[:4] == b"\x7fELF":
        return "linux"
    if head[:4] in (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe",
                    b"\xca\xfe\xba\xbe"):
        return "mac"
    if head[:2] not in (b"MZ", b"ZM"):
        return ""
    if len(head) < 0x40:
        return "dos"
    reloc = struct.unpack_from("<H", head, 0x18)[0]
    new = struct.unpack_from("<I", head, 0x3C)[0]
    if reloc < 0x40 or new < 0x40 or (size is not None and new + 4 > size) or new > 64 * 1024 * 1024:
        return "dos"  # a plain DOS program: no new header after its DOS part
    f.seek(new)
    sig = f.read(4)
    if sig[:2] in (b"LE", b"LX"):
        return "dos"  # DOS/4GW and its kin
    if sig == b"PE\0\0" or sig[:2] == b"NE":
        f.seek(0)
        stub = f.read(min(new, 4096))
        if new > 0x400 and not any(s in stub for s in WINDOWS_STUB):
            return "dos"  # a DOS extender's own program, carried in Windows' format
        return "windows"
    return "dos"


def judge(name: str, f, size: int) -> tuple[str, str]:
    """A file's fate: ("keep", ""), ("drop", "windows"|"linux"|"mac") or ("refuse", why).
    ``kind`` "dos" files report as ("keep", "dos")."""
    ext = os.path.splitext(name.lower())[1]
    if ext in REFUSED_EXT:
        return "refuse", f"it holds {name}, a kind of file no DOS game needs and fake posts use"
    k = kind(f, size)
    if ext == ".pif" and k:
        return "refuse", f"it holds {name}, a program disguised as a shortcut"
    if k in ("windows", "linux", "mac"):
        return "drop", k
    if k == "dos" or ext in PROGRAM_EXT:
        return "keep", "dos"  # DOS runs a .exe or .com without the MZ mark as a plain image
    return "keep", ""


# -- ClamAV ---------------------------------------------------------------------------------------

class Scanner:
    """clamd's INSTREAM over TCP, at ``host:port``."""

    def __init__(self, where: str, timeout: float = 120.0):
        host, _, port = where.rpartition(":")
        self.host, self.port, self.timeout = host or where, int(port) if host else 3310, timeout

    def ping(self) -> bool:
        try:
            with socket.create_connection((self.host, self.port), timeout=5) as s:
                s.sendall(b"zPING\0")
                return s.recv(16).rstrip(b"\0") == b"PONG"
        except OSError:
            return False

    def scan(self, f) -> str | None:
        """The name of what clamd finds in the stream, or None. Raises Refused when clamd can't be
        reached: nothing is filed unscanned once a scanner is set up."""
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as s:
                s.sendall(b"zINSTREAM\0")
                while chunk := f.read(1 << 16):
                    s.sendall(struct.pack(">I", len(chunk)) + chunk)
                s.sendall(b"\0\0\0\0")
                reply = b""
                while not reply.endswith(b"\0"):
                    got = s.recv(4096)
                    if not got:
                        break
                    reply += got
        except OSError as e:
            raise Refused(f"the virus scanner ({self.host}:{self.port}) did not answer ({e}); "
                          "request it again once it is back") from e
        text = reply.rstrip(b"\0").decode(errors="replace")
        if text.endswith("FOUND"):
            return text.split(":", 1)[-1].removesuffix("FOUND").strip()
        if text.endswith("OK"):
            return None
        raise Refused(f"the virus scanner could not scan it: {text}")


# -- Windows installers ---------------------------------------------------------------------------

def installer(path: Path) -> bool:
    """Whether innoextract reads the file as an Inno Setup installer (GOG's)."""
    tool = shutil.which("innoextract")
    if not tool:
        return False
    try:
        return subprocess.run([tool, "--silent", "--list", str(path)], capture_output=True,
                              timeout=120).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def unpack_installer(path: Path, dest: Path) -> None:
    """Unpack an Inno Setup installer into ``dest`` without running it."""
    tool = shutil.which("innoextract")
    if not tool:
        raise Refused("it is a Windows installer, and innoextract is not here to unpack it")
    done = subprocess.run([tool, "--silent", "--exclude-temp", "--output-dir", str(dest), str(path)],
                          capture_output=True, timeout=3600)
    if done.returncode != 0:
        raise Refused("it is a Windows installer that would not unpack: "
                      + (done.stderr.decode(errors="replace").strip().splitlines() or ["no reason given"])[-1])


def scratch(near: Path) -> Path:
    """A folder for an installer's files beside the download, on the same disk."""
    return Path(tempfile.mkdtemp(prefix=".liner-unpack-", dir=near))
