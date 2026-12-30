"""Knulli handhelds: what is on them, and sending games to them.

Everything happens over SSH with a key this program makes for itself (the
Devices page shows its public half and the line that installs it). No
password is stored. A device is reached only when you ask for something:

- probe: is it on, which Knulli version, how much room is left;
- scan: list ``/userdata/roms/<system>/``, and the ``roms`` folder of any
  other card the device has mounted under ``/media`` (a second SD card),
  so the library can show which games are on which device;
- send: stream the game, its box art and screenshot to the device with
  ``tar`` over SSH, add it to the device's ``gamelist.xml``, and ask
  EmulationStation to reload its game lists (its local web server, port
  1234, answers ``/reloadgames`` and shows ``/notify`` messages).

Knulli's documentation: SSH is enabled under System Settings > Services,
the user is ``root``, ROMs live in ``/userdata/roms/<system>`` and root's
home is ``/userdata/system``.
"""

from __future__ import annotations

import base64
import collections
import ipaddress
import json
import os
import re
import secrets
import shlex
import subprocess
import tarfile
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath

from . import library, systems

CONNECT_TIMEOUT = 8
# One send is several ssh commands (look, copy, edit the games list, reload).
# They share one connection, kept open this long after the last use: routers
# running the common intrusion rules ("ET SCAN Potential SSH Scan") block a
# computer that opens about five SSH connections in two minutes.
SHARE_SECONDS = 300


class DeviceError(RuntimeError):
    pass


class Cancelled(DeviceError):
    """The send was stopped on purpose; the partial copy is gone."""


PART = ".liner-notes-part"  # where a send unpacks on a device, in the game's system folder
WHOLE = ".liner-notes-whole"  # the last, empty file of a send


class Offline(DeviceError):
    pass


def safe_rel(path: str) -> str:
    """A relative path that cannot leave the folder it is joined to."""
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise DeviceError(f"unsafe path: {path!r}")
    if any(c in path for c in "\0\n\r"):
        raise DeviceError("unsafe characters in path")
    return path


HOST_RE = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9._%:-]{0,252})")
USER_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,31}")


# Other cards a handheld has mounted (a second SD card, a USB stick) sit under /media; Knulli's
# EmulationStation lists the games in the ``roms`` folder at the top of each beside its own.
MEDIA = "/media"


def card_root(path: str) -> str:
    """The ``roms`` folder at the top of a card mounted under /media, checked: a scan read it
    from the device and a removal runs ``rm`` under it."""
    p = PurePosixPath(path)
    if (len(p.parts) != 4 or p.parts[1] != MEDIA.strip("/") or p.parts[3].lower() != "roms"
            or any(part in (".", "..") for part in p.parts)
            or any(c in path for c in "\0\n\r\t")):
        raise DeviceError(f"not a card's ROM folder: {path!r}")
    return str(p)


LABEL_FILE = ".liner-notes-card"  # storage.LABEL: the file naming a card Liner Notes filled


def _disk(line: str, roms: str) -> dict | None:
    """One card from a probe's ``D`` line, or None for anything else. ``main`` is the card
    the device's ROM folder is on; its path is its mount under /media, or the ROM folder
    itself when it is on none of them."""
    bits = line.split("\t", 6)
    if len(bits) != 7 or bits[0] != "D" or bits[1] not in ("main", "card"):
        return None
    _, kind, path, size, used, avail, label = bits
    if not (size.isdigit() and used.isdigit() and avail.isdigit()) or int(size) == 0:
        return None
    if path != roms:
        try:
            path = str(card_root(path + "/roms"))[:-len("/roms")]
        except DeviceError:
            return None
    card = None
    if label.strip():
        from . import storage  # storage imports this module
        try:
            card = storage.read_label(label)
        except ValueError:
            card = None
    return {"path": path, "main": kind == "main", "size": int(size) * 1024, "used": int(used) * 1024,
            "free": int(avail) * 1024, "card": card}


def check_target(device: dict) -> tuple[str, str, int]:
    """The host, user and port of a device, or DeviceError. Both names come
    from the web page and end up on ssh's command line, so they must not be
    able to look like options."""
    host = str(device.get("host") or "").strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    host = host.replace("%25", "%")  # a zone id as written in a URL
    user = str(device.get("user") or "root").strip()
    addr, _, zone = host.partition("%")
    try:
        ipaddress.ip_address(addr)
        is_ip = re.fullmatch(r"[A-Za-z0-9_.-]*", zone) is not None and not zone.startswith("-")
    except ValueError:
        is_ip = False
    if not is_ip and not HOST_RE.fullmatch(host):
        raise DeviceError("the address should be a host name or an IP address")
    if not USER_RE.fullmatch(user):
        raise DeviceError("the user should be a plain account name, such as root")
    try:
        port = int(device.get("port") or 22)
    except (TypeError, ValueError):
        port = 0
    if not 0 < port < 65536:
        raise DeviceError("the SSH port should be between 1 and 65535")
    return host, user, port


def packed(game: dict) -> bool:
    """A folder game kept as one .zip in the library (library.PACKED_SYSTEMS): a device gets it
    unpacked, as the folder the game is."""
    return game.get("system") in library.PACKED_SYSTEMS and str(game.get("path", "")).lower().endswith(".zip")


def on_device(game: dict) -> str:
    """The path a library game takes in its folder on a device: a packed game is its folder."""
    path = str(game["path"])
    return path[:-4] if packed(game) else path


def stems(path: str) -> set[str]:
    """The names a game at `path` on a device may file its pictures under: a file's and a folder's."""
    name = PurePosixPath(path)
    return {name.name, name.stem}


class _Zipped:
    """One member of a packed game, sent as a file or folder of the game's folder on the device."""

    def __init__(self, zf, info):
        self.zf, self.info = zf, info

    def tarinfo(self, arcname: str) -> tarfile.TarInfo:
        t = tarfile.TarInfo(arcname)
        t.mtime = int(time.mktime(self.info.date_time + (0, 0, -1)))
        if self.info.is_dir():
            t.type, t.mode = tarfile.DIRTYPE, 0o755
        else:
            t.size, t.mode = self.info.file_size, 0o644
        return t

    def open(self):
        return self.zf.open(self.info)


def _unpacked(src: Path, rel: str) -> tuple[object, list]:
    """The members of a packed game at `src`, as they go under its folder `rel` on a device. A
    member whose name could leave that folder is skipped."""
    import zipfile
    zf = zipfile.ZipFile(src)
    out: list = []
    seen = set()
    for info in zf.infolist():
        name = info.filename.replace("\\", "/").strip("/")
        if not name or info.flag_bits & 0x1:  # nothing, or encrypted
            continue
        try:
            inner = safe_rel(name)
        except DeviceError:
            continue
        # A folder a file sits in goes first, whether the zip lists it or not.
        parts = inner.split("/")
        for i in range(1, len(parts)):
            d = "/".join(parts[:i])
            if d not in seen:
                seen.add(d)
                out.append((_Dir(), f"{rel}/{d}"))
        if info.is_dir():
            if inner not in seen:
                seen.add(inner)
                out.append((_Dir(), f"{rel}/{inner}"))
        elif inner not in seen:
            seen.add(inner)
            out.append((_Zipped(zf, info), f"{rel}/{inner}"))
    return zf, [(_Dir(), rel)] + out


class _Dir:
    """A folder of a packed game: made on the device, nothing read here."""

    def tarinfo(self, arcname: str) -> tarfile.TarInfo:
        t = tarfile.TarInfo(arcname)
        t.type, t.mode, t.mtime = tarfile.DIRTYPE, 0o755, int(time.time())
        return t


def folder_for(device: dict, system_id: str, library_folder: str) -> str:
    """The folder a game from `library_folder` goes to on this device.

    An override for the library folder wins, then one for the system. A
    library folder Knulli itself uses (fbneo, msx2, amigacd32) keeps its
    name; any other goes to the system's usual Knulli folder."""
    overrides = json.loads(device.get("folders") or "{}")
    for k in (library_folder, system_id):
        if k in overrides:
            return safe_rel(overrides[k])
    if library_folder in systems.KNULLI_FOLDERS:
        return safe_rel(library_folder)
    s = systems.get(system_id)
    return safe_rel((s.knulli if s and s.knulli else library_folder))


class Keys:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "ssh"
        self.key = self.dir / "id_ed25519"
        self.known = self.dir / "known_hosts"
        self._lock = threading.Lock()

    def public(self) -> str:
        with self._lock:
            if not self.key.exists():
                self.dir.mkdir(parents=True, exist_ok=True)
                os.chmod(self.dir, 0o700)
                subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "liner-notes",
                                "-f", str(self.key)], check=True, capture_output=True, timeout=30)
            return (self.key.with_suffix(".pub")).read_text().strip()

    def askpass(self) -> Path:
        """A helper ssh runs to read a device's password from its own
        environment, so the password never shows on a command line."""
        path = self.dir / "askpass"
        with self._lock:
            if not path.exists():
                self.dir.mkdir(parents=True, exist_ok=True)
                os.chmod(self.dir, 0o700)
                path.write_text('#!/bin/sh\nprintf \'%s\\n\' "$LINER_NOTES_SSH_PASSWORD"\n')
                os.chmod(path, 0o700)
        return path

    def control_path(self) -> str | None:
        """Where shared connections keep their sockets, or None when the
        data folder's path is too long for a Unix socket."""
        d = self.dir / "cm"
        if len(str(d)) + 42 > 104:
            return None
        if not d.is_dir():
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(d, 0o700)
        return str(d / "%C")

    def forget(self, host: str, port: int) -> None:
        """Drop a device's remembered host key (after it was reinstalled)."""
        if self.known.exists():
            name = host if int(port) == 22 else f"[{host}]:{int(port)}"
            subprocess.run(["ssh-keygen", "-R", name, "-f", str(self.known)],
                           capture_output=True, timeout=10)


class Knulli:
    def __init__(self, keys: Keys, runner=subprocess):
        self.keys = keys
        self._sp = runner

    # -- plumbing ------------------------------------------------------------------

    def ssh_args(self, device: dict) -> list[str]:
        host, user, port = check_target(device)
        self.keys.public()
        # -F /dev/null: the operator's own ~/.ssh/config (agent forwarding,
        # ProxyJump, LocalCommand) never applies to a handheld.
        # A password is for cards whose /userdata is exFAT (Knulli's SHARE
        # partition): every file there reads as world-writable, so dropbear
        # never trusts a key kept on it. The key is still offered first.
        auth = (["-o", "BatchMode=no", "-o", "PreferredAuthentications=publickey,password",
                 "-o", "NumberOfPasswordPrompts=1"] if device.get("password")
                else ["-o", "BatchMode=yes"])
        share = self._share()
        return ["ssh", "-F", "/dev/null", "-i", str(self.keys.key), "-o", "IdentitiesOnly=yes",
                *auth, *share, "-o", "StrictHostKeyChecking=accept-new",
                "-o", f'UserKnownHostsFile="{self.keys.known}"',  # quoted: the path may hold spaces
                "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "ClearAllForwardings=yes",
                "-o", "PermitLocalCommand=no",
                "-o", f"ConnectTimeout={CONNECT_TIMEOUT}", "-o", "ServerAliveInterval=15",
                "-o", "ServerAliveCountMax=4", "-o", "LogLevel=ERROR",
                "-l", user, "-p", str(port), "--", host]

    def _share(self) -> list[str]:
        path = self.keys.control_path()
        if not path:
            return []
        return ["-o", "ControlMaster=auto", "-o", f'ControlPath="{path}"',
                "-o", f"ControlPersist={SHARE_SECONDS}"]

    def disconnect(self, device: dict) -> None:
        """Close a device's shared connection, if one is open: after its
        address, password or host key changed, the next command starts afresh."""
        path = self.keys.control_path()
        try:
            host, user, port = check_target(device)
        except DeviceError:
            return
        if not path:
            return
        try:
            self._sp.run(["ssh", "-F", "/dev/null", "-o", f'ControlPath="{path}"', "-O", "exit",
                          "-l", user, "-p", str(port), "--", host],
                         capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass

    def ssh_env(self, device: dict) -> dict:
        """Extra keyword arguments for starting ssh: the environment that
        hands it the device's password, when the device has one."""
        password = str(device.get("password") or "")
        if not password:
            return {}
        return {"env": dict(os.environ, SSH_ASKPASS=str(self.keys.askpass()),
                            SSH_ASKPASS_REQUIRE="force", LINER_NOTES_SSH_PASSWORD=password)}

    def run(self, device: dict, script: str, stdin: bytes | None = None,
            timeout: float = 60) -> str:
        args = self.ssh_args(device) + ["sh", "-c", shlex.quote(script)]
        try:
            p = self._sp.run(args, input=stdin, capture_output=True, timeout=timeout,
                             **self.ssh_env(device))
        except subprocess.TimeoutExpired as e:
            raise Offline("the device did not answer in time") from e
        if p.returncode == 255:
            err = p.stderr.decode("utf-8", "replace").strip()
            raise self._refused(device, err) or Offline(err.splitlines()[-1] if err else "could not connect")
        if p.returncode != 0:
            err = p.stderr.decode("utf-8", "replace").strip()
            raise DeviceError(err.splitlines()[-1] if err else f"exit {p.returncode}")
        return p.stdout.decode("utf-8", "replace")

    @staticmethod
    def _refused(device: dict, err: str) -> DeviceError | None:
        """What ssh says when the device is there but won't let us in: waiting for it helps nothing."""
        if "Permission denied" in err:
            if device.get("password"):
                return DeviceError("the device refused the password: check it on the "
                                   "Devices page (Edit)")
            return DeviceError("the device refused the key: install it (see Setting up a "
                               "device), or, if its card is exFAT, give the device's "
                               "password instead (Edit)")
        if "Host key verification failed" in err or "REMOTE HOST IDENTIFICATION" in err:
            return DeviceError("the device's host key changed; if it was reinstalled, "
                               "use 'Forget host key' and try again")
        return None

    def roms(self, device: dict) -> str:
        path = str(device.get("roms_path") or "/userdata/roms").rstrip("/")
        if not path.startswith("/") or ".." in path.split("/") or any(c in path for c in "\0\n\r"):
            raise DeviceError("the ROM folder must be an absolute path")
        return path

    # -- probe and scan --------------------------------------------------------------------

    def probe(self, device: dict) -> dict:
        """Is it on, which Knulli, and how full each of its cards is: every writable card
        mounted under /media, once each, the one its ROM folder is on marked ``main``. The boot
        partition is read-only, so it is not listed."""
        roms = shlex.quote(self.roms(device))
        out = self.run(device, (
            "cat /usr/share/batocera/batocera.version 2>/dev/null"
            " || (. /etc/os-release 2>/dev/null; echo \"$PRETTY_NAME\");"
            " echo '@@'; uname -n; echo '@@';"
            f" df -Pk {roms} 2>/dev/null | tail -n 1; echo '@@';"
            " src() { df -P \"$1\" 2>/dev/null | awk 'NR==2{print $1}'; };"
            # A card's line: where, its size, used and free in KiB, and its Liner Notes label.
            " disk() { printf 'D\\t%s\\t%s\\t' \"$1\" \"$2\";"
            "  df -Pk \"$2\" 2>/dev/null | awk 'NR==2{printf \"%s\\t%s\\t%s\", $2, $3, $4}'; printf '\\t';"
            f"  [ -f \"$2/{LABEL_FILE}\" ] && head -c 4096 \"$2/{LABEL_FILE}\" | tr '\\t\\n\\r' '   '; echo; }};"
            # Each card once, by the partition it is: Knulli mounts one in several places
            # (/userdata and /media/SHARE, or a second card's roms bound onto /userdata/roms).
            f" m=$(src {roms}); seen=' '; found=;"
            f" for d in {MEDIA}/*; do [ -d \"$d\" ] && [ -w \"$d\" ] || continue;"
            # A mount point sits on another device than /media itself; a plain folder does not.
            f"  [ \"$(stat -c %d \"$d\")\" != \"$(stat -c %d {MEDIA})\" ] || continue;"
            "  s=$(src \"$d\"); case \"$seen\" in *\" $s \"*) continue;; esac; seen=\"$seen$s \";"
            "  if [ -n \"$m\" ] && [ \"$s\" = \"$m\" ]; then found=1; disk main \"$d\"; else disk card \"$d\"; fi;"
            f" done; [ -n \"$found\" ] || disk main {roms}"), timeout=20)
        parts = out.split("@@")
        version = parts[0].strip().splitlines()[0] if parts and parts[0].strip() else ""
        hostname = parts[1].strip() if len(parts) > 1 else ""
        free = None
        if len(parts) > 2:
            cols = parts[2].split()
            if len(cols) >= 4 and cols[3].isdigit():
                free = int(cols[3]) * 1024
        disks = [d for d in (_disk(line, self.roms(device)) for line in
                             (parts[3].splitlines() if len(parts) > 3 else [])) if d]
        return {"version": version, "hostname": hostname, "free": free, "disks": disks}

    def scan(self, device: dict) -> list[dict]:
        """Top-level entries of every system folder on the device: its ROM folder's and those of
        the other cards it has mounted. Each entry's ``root`` is "" for the ROM folder, else the
        other card's ``roms`` folder. One ``stat`` per system folder: a shell loop that starts one
        per game took 116 s for an 18,000-game card. The whole scan of that card took 72 s, so a
        bigger card gets five minutes."""
        roms = shlex.quote(self.roms(device))
        out = self.run(device, (
            f"main={roms}; [ -d \"$main\" ] || exit 3;"
            " list() { printf 'R\\t%s\\n' \"$1\"; cd \"$1\" 2>/dev/null || return 0;"
            "  for d in */; do [ -d \"$d\" ] || continue;"
            "   find \"$d\" -mindepth 1 -maxdepth 1 ! -name '.*' -exec stat -L -c '%F/%s/%n' -- {} + 2>/dev/null;"
            "  done; };"
            " (list \"$main\"); m=$(stat -L -c %d:%i \"$main\");"
            f" for r in {MEDIA}/*/[Rr][Oo][Mm][Ss]; do [ -d \"$r\" ] || continue;"
            # The ROM folder is under /media too (/media/SHARE/roms, or a second card's roms
            # that Knulli binds onto /userdata/roms): the same folder, already listed.
            "  [ \"$(stat -L -c %d:%i \"$r\")\" = \"$m\" ] && continue;"
            "  (list \"$r\"); done"), timeout=300)
        files, root, main = [], None, self.roms(device)
        for line in out.splitlines():
            if line.startswith("R\t"):
                path = line[2:].rstrip("/")
                try:
                    root = "" if path == main else card_root(path)
                except DeviceError:
                    root = None
                continue
            bits = line.split("/", 3)
            if root is None or len(bits) != 4:
                continue
            kind, size, folder, name = bits
            if not folder or not name or name.lower() in library.MEDIA_DIRS or not library.is_rom_name(name):
                continue
            files.append({"folder": folder, "path": name, "dir": kind == "directory", "root": root,
                          "size": int(size) if size.isdigit() else 0})
        return files

    # -- send ------------------------------------------------------------------------------

    def send(self, device: dict, game: dict, root: Path, progress=None, stop=None) -> int:
        """Stream `game` (a games row) to the device. Returns bytes sent."""
        folder = folder_for(device, game["system"], game["folder"])
        rel, stem, members, art, zf = contents(game, root)

        def size(p) -> int:
            if isinstance(p, _Zipped):
                return 0 if p.info.is_dir() else p.info.file_size
            return p.stat().st_size if isinstance(p, Path) and p.is_file() else 0
        total = sum(size(p) for p, _ in members) + sum(p.stat().st_size for p, _ in art)
        dest = f"{self.roms(device)}/{folder}"
        # Unpacked beside the games and moved into place once whole, which the last file sent says it
        # is (tar takes a stream cut between two files for a short one). A copy that breaks off leaves
        # what was there as it was, a DOS game's saves included, and no half game in the list.
        q = shlex.quote(dest)
        part = shlex.quote(f"{dest}/{PART}-{secrets.token_hex(4)}")
        drop = f"rm -rf -- {part}"

        def clean() -> None:
            try:
                self.run(device, drop, timeout=60)
            except DeviceError:
                pass  # the copy there clears it as it ends, else the next send to this folder
        # A DOS game saves into its own files: those that are there stay, as on a card (storage.diff).
        keep = (f" find . -type f ! -path './images/*' -exec test -f {q}/{{}} \\; -exec rm -f {{}} \\;;"
                if game["system"] in library.PACKED_SYSTEMS else "")
        script = (f"set -e; rm -rf -- {q}/{PART}*; trap {shlex.quote('cd /; ' + drop)} EXIT;"
                  f" mkdir -p {q}/images {part}; tar -C {part} -xf -; cd {part}; rm -- {WHOLE};{keep}"
                  # A folder of a file's name there would take the file in, over one of its own.
                  f" d=$(find . -type f -exec test -d {q}/{{}} \\; -print); [ -z \"$d\" ] ||"
                  " { echo \"a folder is in the way of $d\" >&2; exit 1; };"
                  f" find . -type d -exec mkdir -p {q}/{{}} \\;; find . -type f -exec mv -f {{}} {q}/{{}} \\;;"
                  # find doesn't pass on that a move failed: a file still here says so.
                  f" [ -z \"$(find . -type f)\" ]")
        args = self.ssh_args(device) + ["sh", "-c", shlex.quote(script)]
        proc = self._sp.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, **self.ssh_env(device))
        # Read stderr as it comes: a device that complains a lot would
        # otherwise fill the pipe and stall the copy for good.
        errs: list[bytes] = []
        drain = threading.Thread(target=_drain, args=(proc.stderr, errs), daemon=True)
        drain.start()
        # A stalled write cannot see the stop flag; this can.
        done = threading.Event()

        def watch():
            while not done.wait(0.5):
                if stop is not None and stop.is_set():
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    return
        if stop is not None:
            threading.Thread(target=watch, daemon=True).start()
        sent = [0]
        stopped = False
        broke = ""

        class Counter:
            def __init__(self, f):
                self.f = f

            def read(self, n=-1):
                if stop is not None and stop.is_set():
                    raise InterruptedError()
                b = self.f.read(n)
                sent[0] += len(b)
                if progress and total:
                    progress(sent[0], total)
                return b

        try:
            # A hard-linked picture goes as a file: Knulli's exFAT card can't hold a link.
            with tarfile.open(fileobj=proc.stdin, mode="w|", format=tarfile.GNU_FORMAT,
                              dereference=True) as tar:
                for path, arcname in members + [(p, n) for p, n in art]:
                    info = path.tarinfo(arcname) if isinstance(path, (_Zipped, _Dir)) else \
                        tar.gettarinfo(str(path), arcname=arcname)
                    info.uid = info.gid = 0
                    info.uname = info.gname = "root"
                    if info.isfile():
                        with (path.open() if isinstance(path, _Zipped) else open(path, "rb")) as fh:
                            tar.addfile(info, Counter(fh))
                    elif info.isdir():
                        tar.addfile(info)
                tar.addfile(tarfile.TarInfo(WHOLE))
            proc.stdin.close()
        except InterruptedError:
            stopped = True
        except (BrokenPipeError, ConnectionResetError) as e:
            # ssh went away (or the watcher killed it on Stop): its exit code
            # and stderr say why. A local read error is not this.
            stopped = stop is not None and stop.is_set()
            if not stopped:
                # ssh closes its input a moment before it exits; give it time
                # to say why (a lost link is "offline", a full disk is not).
                broke = str(e)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise Offline("the device stopped answering mid-copy") from e
                stopped = stop is not None and stop.is_set()
        except OSError as e:
            # Reading the game failed here: never let a half-written tar
            # end in "done".
            proc.kill()
            proc.wait()
            if stop is not None and stop.is_set():
                stopped = True
            else:
                clean()
                raise DeviceError(f"could not read {e.filename or 'a file'}: {e.strerror or e}") from e
        except BaseException:
            proc.kill()
            proc.wait()
            clean()
            raise
        finally:
            done.set()
            try:
                proc.stdin.close()
            except OSError:
                pass
            if zf is not None:
                zf.close()
        if stopped:
            proc.kill()
            proc.wait()
            clean()
            raise Cancelled("stopped; nothing on the device changed")
        rc = proc.wait()
        drain.join(5)
        if proc.stderr is not None:
            proc.stderr.close()
        err = b"".join(errs).decode("utf-8", "replace").strip()
        if rc == 255:
            raise self._refused(device, err) or Offline(err.splitlines()[-1] if err else "connection lost")
        if rc != 0 or broke:
            # A full disk is the usual cause.
            clean()
            raise DeviceError(err.splitlines()[-1] if err else
                              f"the copy broke off: {broke}" if broke else f"tar exit {rc}")

        entry = gamelist_entry(game, rel, stem, art)
        try:
            self.gamelist(device, folder, add=entry)
        except DeviceError:
            pass  # the game is there; EmulationStation will list it without art
        self.reload(device, f"Liner Notes: {entry['name']} is ready")
        return sent[0]

    def _exists(self, device: dict, path: str) -> bool:
        return self.run(device, f"[ -e {shlex.quote(path)} ] && echo yes || true",
                        timeout=30).strip() == "yes"

    def remove(self, device: dict, game_system: str, library_folder: str, path: str,
               device_folder: str | None = None, parts: list[str] | None = None,
               root: str = "", pictures: bool = True) -> None:
        """Remove a game from the device. `root` is the other card it sits on, when a scan
        found it there (``card_root``), else "" for the device's ROM folder."""
        base = card_root(root) if root else self.roms(device)
        if device_folder:
            folders = [safe_rel(device_folder)]
        else:
            # Sent before devices remembered folders: try today's mapping and
            # the system's usual folder.
            s = systems.get(game_system)
            folders = list(dict.fromkeys([folder_for(device, game_system, library_folder),
                                          safe_rel(s.knulli if s and s.knulli else library_folder)]))
        if len(folders) > 1:
            # Only the folder that holds it: the same file name in the other
            # folder may be a different game sent on its own.
            rel = safe_rel(path)
            for folder in folders:
                if self._exists(device, f"{base}/{folder}/{rel}"):
                    folders = [folder]
                    break
            else:
                folders = folders[:1]
        for folder in folders:
            self._remove_in(device, folder, path, parts, base, pictures)
        self.reload(device, None)

    def _remove_in(self, device: dict, folder: str, path: str, parts: list[str] | None,
                   base: str, pictures: bool = True) -> None:
        rel = safe_rel(path)
        dest = f"{base}/{folder}"
        game, name = shlex.quote(f"{dest}/{rel}"), PurePosixPath(rel)
        extra = " ".join(shlex.quote(f"{dest}/{safe_rel(p)}") for p in (parts or []))
        # A folder game's pictures carry its whole name ("Dr. Quest"), a file's its name without the
        # extension (contents).
        self.run(device, (f"p={shlex.quote(f'{dest}/images/{name.stem}')};"
                          f" [ -d {game} ] && p={shlex.quote(f'{dest}/images/{name.name}')};"
                          f" rm -rf -- {game} {extra} || exit 1;"
                          + (f" (cd {shlex.quote(dest)} && rmdir -p -- {shlex.quote(str(name.parent))}) 2>/dev/null || true;"
                             if "/" in rel else "")
                          + (" rm -f -- \"$p-thumb\".* \"$p-image\".*" if pictures else "")), timeout=60)
        try:
            self.gamelist(device, folder, remove="./" + rel, base=base)
        except DeviceError:
            pass

    def size(self, device: dict, folder: str, path: str) -> int | None:
        """The size of the file or folder game at `path` in a system folder on the device, None when
        there is none."""
        f = shlex.quote(f"{self.roms(device)}/{safe_rel(folder)}/{safe_rel(path)}")
        out = self.run(device, f"[ ! -e {f} ] || find {f} -type f -exec stat -c %s {{}} + |"
                       " awk '{s += $1} END {printf \"%.0f\", s}'", timeout=30).strip()
        return int(out) if out.isdecimal() else None

    def reload(self, device: dict, message: str | None) -> None:
        script = ("(curl -s -m 5 http://127.0.0.1:1234/reloadgames"
                  " || wget -q -T 5 -O /dev/null http://127.0.0.1:1234/reloadgames) >/dev/null 2>&1;")
        if message:
            msg = shlex.quote(message[:200])
            script += (f" (curl -s -m 5 -d {msg} http://127.0.0.1:1234/notify"
                       f" || wget -q -T 5 -O /dev/null --post-data={msg} http://127.0.0.1:1234/notify)"
                       " >/dev/null 2>&1;")
        script += " true"
        try:
            self.run(device, script, timeout=20)
        except DeviceError:
            pass

    def gamelist(self, device: dict, folder: str, add: dict | None = None,
                 remove: str | None = None, base: str | None = None) -> None:
        """Add or remove one entry in the device's gamelist.xml, with Python on
        the device. Existing entries are never changed. `base` is the ROM folder
        it is under, the device's own unless given."""
        target = f"{base or self.roms(device)}/{safe_rel(folder)}/gamelist.xml"
        payload = base64.b64encode(json.dumps({"add": add, "remove": remove}).encode()).decode()
        script = f"python3 -c {shlex.quote(GAMELIST_EDIT)} {shlex.quote(target)} {payload}"
        self.run(device, script, timeout=30)


# Characters XML 1.0 cannot hold; one in a gamelist breaks the whole file.
XML_UNSAFE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")

# Runs on the device. Keeps a one-time backup, writes atomically.
GAMELIST_EDIT = r"""
import base64, json, os, re, sys, shutil
import xml.etree.ElementTree as ET
bad = re.compile('[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f]')
path, payload = sys.argv[1], json.loads(base64.b64decode(sys.argv[2]))
if os.path.exists(path):
    tree = ET.parse(path); root = tree.getroot()
    bak = path + '.liner-notes.bak'
    if not os.path.exists(bak): shutil.copy2(path, bak)
else:
    root = ET.Element('gameList'); tree = ET.ElementTree(root)
here = os.path.dirname(path) + '/'
def norm(p): return p[2:] if p.startswith('./') else p[len(here):] if p.startswith(here) else p
add, rem = payload.get('add'), payload.get('remove')
if rem:
    for g in list(root.findall('game')):
        if norm(g.findtext('path') or '') == norm(rem): root.remove(g)
if add and not any(norm(g.findtext('path') or '') == norm(add['path']) for g in root.findall('game')):
    g = ET.SubElement(root, 'game')
    for k in ('path','name','desc','image','thumbnail','releasedate','developer','publisher','genre','players'):
        if add.get(k): ET.SubElement(g, k).text = bad.sub('', add[k])
tmp = path + '.tmp'
tree.write(tmp, encoding='utf-8', xml_declaration=True)
os.replace(tmp, path)
"""


def contents(game: dict, root: Path) -> tuple[str, str, list, list, object]:
    """What sending `game` (a games row) from the library at `root` writes, relative to its system
    folder on a device: (its path there, the name its pictures are filed under, the game's files,
    its pictures, and the archive the files are read from when it is unpacked on the way, or None).
    Close that archive when done."""
    rel = safe_rel(game["path"])
    src = (root / game["folder"] / rel)
    try:
        src.resolve().relative_to(root.resolve())
    except ValueError as e:
        raise DeviceError("the game is outside its library") from e
    if not src.exists():
        raise DeviceError("the game's file is missing from the library")
    stem = src.name if src.is_dir() else src.stem
    zf = None
    if packed(game) and src.is_file():
        rel = on_device(game)
        try:
            zf, members = _unpacked(src, rel)
        except (OSError, ValueError, zipfile.BadZipFile, NotImplementedError) as e:
            raise DeviceError(f"the game's archive cannot be read: {e}") from e
    else:
        members = _members(root / game["folder"], rel)
    art: list[tuple[Path, str]] = []
    shots = json.loads(game.get("screenshots") or "[]")
    if game.get("cover") or shots:  # with no box, its first screen: a front end's list wants a picture
        p = root / (game.get("cover") or shots[0])
        art.append((p, f"images/{stem}-thumb{p.suffix.lower()}"))
    if shots:
        p = root / shots[0]
        art.append((p, f"images/{stem}-image{p.suffix.lower()}"))
    art = [(p, n) for p, n in art if p.is_file() and _within(root, p)]
    return rel, stem, members, art, zf


def gamelist_entry(game: dict, rel: str, stem: str, art: list) -> dict:
    """The game's entry in its folder's gamelist.xml, as EmulationStation reads it."""
    entry = {
        "path": "./" + rel, "name": game.get("name") or stem,
        "desc": game.get("description") or "", "developer": game.get("developer") or "",
        "publisher": game.get("publisher") or "", "genre": game.get("genre") or "",
        "players": game.get("players") or "",
        "releasedate": _es_date(game.get("released") or ""),
    }
    for _p, n in art:
        entry["thumbnail" if "-thumb" in n else "image"] = "./" + n
    return {k: XML_UNSAFE.sub("", v) for k, v in entry.items()}


def _es_date(released: str) -> str:
    parts = released.split("-")
    if not parts or not parts[0].isdigit():
        return ""
    y = parts[0]
    m = parts[1] if len(parts) > 1 else "01"
    d = parts[2] if len(parts) > 2 else "01"
    return f"{y}{m}{d}T000000"


def _within(root: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _drain(stream, out: list[bytes], limit: int = 1 << 20) -> None:
    """Read `stream` to its end, keeping the last `limit` bytes."""
    if stream is None:
        return
    kept = 0
    for chunk in iter(lambda: stream.read(65536), b""):
        out.append(chunk)
        kept += len(chunk)
        while kept > limit and len(out) > 1:
            kept -= len(out.pop(0))


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    total = 0
    for dirpath, _d, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total


def _members(sdir: Path, rel: str) -> list[tuple[Path, str]]:
    """What to send for the game at `rel` in system folder `sdir`: the file
    with the discs or tracks it points at, or a folder and everything in it."""
    src = sdir / rel
    if src.is_file():
        return [(src, rel)] + [(sdir / r, r) for r in library.referenced(sdir, rel)]
    out = [(src, rel)]
    for dirpath, dirs, files in os.walk(src):
        dirs.sort()
        for d in dirs:
            full = Path(dirpath) / d
            out.append((full, f"{rel}/{full.relative_to(src).as_posix()}"))
        for f in sorted(files):
            full = Path(dirpath) / f
            if full.is_symlink():
                continue
            out.append((full, f"{rel}/{full.relative_to(src).as_posix()}"))
    return out


def link_files(store, device_id: int) -> None:
    """Tie a device's files to library games: the game at that path in its system, else one whose path
    ends in that name. Where several fit (MAME's sets share a folder on a device), the one its folder
    there and its size say."""
    device = store.one("SELECT * FROM devices WHERE id=?", (device_id,)) or {}
    exact, loose = {}, {}
    folders: dict[tuple[str, str], str] = {}
    shelves = collections.Counter()  # (folder there, first folder of the path) -> the games in it
    for g in store.all("SELECT key, system, folder, path, size FROM games"):
        where = (g["system"], g["folder"])
        if where not in folders:
            folders[where] = folder_for(device, *where)
        fit = (g["key"], folders[where], g["size"], g["path"])
        for path in {g["path"], on_device(g)}:  # a packed game is unpacked there
            exact.setdefault((g["system"], path), []).append(fit)
        shelves[folders[where], g["path"].split("/", 1)[0]] += "/" in g["path"]
        loose.setdefault((g["system"], g["path"].rsplit("/", 1)[-1]), []).append(fit)
    updates = []
    for r in store.all("SELECT rowid AS id, system, path, folder, size FROM device_files WHERE device_id=?",
                       (device_id,)):
        # Else another set's, of the same name. An index's size here counts its discs too, so it can't say.
        fits = [f for f in exact.get((r["system"], r["path"]), ()) if f[1] == r["folder"] or f[2] == r["size"]
                or PurePosixPath(r["path"]).suffix.lower() in library.INDEX_EXT]
        # A name alone, from a subfolder here, may be a file of the owner's, and its size doesn't say (every
        # .d64 is 174,848 bytes): only a folder that holds one game is that game.
        fits = fits or [f for f in loose.get((r["system"], r["path"]), ())
                        if f[3] == f"{r['path']}/{r['path']}" and shelves[f[1], r["path"]] == 1]
        key = max(fits, key=lambda f: (f[1] == r["folder"], f[2] == r["size"]))[0] if fits else None
        updates.append((key, r["id"]))
    store.many("UPDATE device_files SET game_key=? WHERE rowid=?", updates)
