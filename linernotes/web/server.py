"""The HTTP side: a JSON API, the page, and the library's images.

Writes (POST) must send JSON and, when the browser says where the request
came from, come from this same site: a page elsewhere cannot make a
visitor's browser send games to their handheld. Every request must name
this server by an IP address, localhost, or a name in LINER_NOTES_HOSTNAMES,
so a site that points its own name at this computer (DNS rebinding) is
turned away. With LINER_NOTES_PASSWORD set, every request needs it (HTTP
Basic; any user name).
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import signal
import socket
import sys
import threading
import time
import traceback
import urllib.parse
from functools import lru_cache
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .. import config as configmod
from .. import corrections, storage
from ..app import Service
from ..devices import DeviceError
from ..plugins import Upstream
from ..wiki.client import ContactMissing, Unavailable, WikiError

STATIC = Path(__file__).parent / "static"
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
       "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
       "form-action 'self'")
MAX_BODY = 64 * 1024
# A card's file list, posted by the page that reads it: a full card is a hundred thousand files.
CARD_BODY = 48 * 1024 * 1024
# And a file of corrections to import (corrections.import_text caps it far lower).
BIG_BODIES = {"/api/cards/read", "/api/cards/list", "/api/cards/filled", "/api/corrections/import"}
GZIP_FROM = 1400  # bytes: a shorter answer fits one packet as it is


@lru_cache(maxsize=256)
def _read_static(path: Path, _mtime: int, _size: int, squeeze: bool) -> tuple[str, bytes, bytes | None]:
    data = path.read_bytes()
    small = gzip.compress(data, 9, mtime=0) if squeeze else None
    return f'W/"{hashlib.sha1(data).hexdigest()[:20]}"', data, small


def _static_file(path: Path, squeeze: bool) -> tuple[str, bytes, bytes | None]:
    """One of the page's own files: its tag, itself, and itself in gzip when `squeeze`. Read again
    only when it changes on disk."""
    st = path.stat()
    return _read_static(path, st.st_mtime_ns, st.st_size, squeeze)


def _number(text: str | None) -> int:
    """A number from the address, 0 for none or for anything else."""
    return min(int(text), 10**12) if text and text.isdecimal() else 0


def _id(body: dict, name: str = "id") -> int:
    """The number a write names something by, 0 when it doesn't."""
    v = body.get(name, 0)
    if isinstance(v, bool) or not isinstance(v, (int, str)):
        raise ValueError(f"{name} takes a number.")
    return int(v)


class Handler(BaseHTTPRequestHandler):
    service: Service = None  # set by serve()
    server_version = "LinerNotes"
    sys_version = ""

    # -- plumbing -----------------------------------------------------------------------

    def log_message(self, fmt, *args):  # quiet: the container log is for problems
        if os.environ.get("LINER_NOTES_ACCESS_LOG"):
            super().log_message(fmt, *args)

    _answered = False  # whether an answer has begun

    def _headers(self, status: int, ctype: str, length: int, extra: dict | None = None):
        self._answered = True
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _json(self, obj, status: int = 200):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode()
        extra = {"Cache-Control": "no-store"}
        if len(body) >= GZIP_FROM and self._takes_gzip():  # quickly: a year of games is a megabyte
            body = gzip.compress(body, 1, mtime=0)
            extra |= {"Content-Encoding": "gzip", "Vary": "Accept-Encoding"}
        self._headers(status, "application/json; charset=utf-8", len(body), extra)
        self.wfile.write(body)

    def _takes_gzip(self) -> bool:
        for part in (self.headers.get("Accept-Encoding") or "").lower().split(","):
            name, _, q = part.partition(";")
            if name.strip() == "gzip":
                return not re.fullmatch(r"\s*q\s*=\s*0(\.0*)?\s*", q)
        return False

    def _error(self, status: int, message: str):
        self._json({"error": message}, status)

    def _authorised(self) -> bool:
        pw = self.service.config.password
        if not pw:
            return True
        who = self.client_address[0]
        if _FAILURES.blocked(who):
            body = b"Too many wrong passwords; wait a minute"
            self._headers(429, "text/plain", len(body), {"Retry-After": "60"})
            self.wfile.write(body)
            return False
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                _user, _, given = base64.b64decode(h[6:]).decode().partition(":")
            except (ValueError, UnicodeDecodeError):
                given = ""
            if hmac.compare_digest(given.encode(), pw.encode()):
                return True
            _FAILURES.add(who)
        body = b"Password required"
        self._headers(401, "text/plain", len(body),
                      {"WWW-Authenticate": 'Basic realm="Liner Notes", charset="UTF-8"'})
        self.wfile.write(body)
        return False

    def _same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin:
            o = urllib.parse.urlparse(origin)
            if o.netloc != host:
                return False
        site = self.headers.get("Sec-Fetch-Site")
        if site and site not in ("same-origin", "none"):
            return False
        return True

    def _body(self, limit: int = MAX_BODY) -> dict:
        raw_n = (self.headers.get("Content-Length") or "").strip()
        if not raw_n.isdecimal():
            raise ValueError("a write needs a Content-Length")
        n = int(raw_n)
        if n > limit:
            raise ValueError("request too large")
        raw = self.rfile.read(n) if n else b"{}"
        data = json.loads(raw.decode() or "{}")
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data

    # -- dispatch -----------------------------------------------------------------------

    def _known_host(self) -> bool:
        cfg = self.service.config
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            name = host[1:host.find("]")] if "]" in host else ""
        else:
            name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        name = name.rstrip(".")
        # Checked with or without a password: a rebound name would otherwise
        # let a web page guess the password as fast as it likes.
        ok = bool(name) and (
            name == "localhost" or name.endswith(".localhost") or name in cfg.hostnames)
        if not ok and name:
            try:
                ipaddress.ip_address(name.split("%", 1)[0])
                ok = True
            except ValueError:
                ok = False
        if not ok:
            body = (f"Liner Notes does not answer to the name {name or '(none)'!r}. If that is how "
                    "you reach it, add it to LINER_NOTES_HOSTNAMES.").encode()
            self._headers(421, "text/plain; charset=utf-8", len(body))
            self.wfile.write(body)
        return ok

    def do_GET(self):
        if not self._known_host():
            return
        if self.path == "/health":
            return self._json({"ok": True})  # for container health checks, no password
        if not self._authorised():
            return
        url = urllib.parse.urlparse(self.path)
        if url.path.startswith(("/api/", "/media")) and not self._from_page(url.path):
            return self._error(403, "Only Liner Notes' own page can use this. If you are on it, reload it: it was opened before an update.")
        self._active(url.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
        try:
            self.route_get(url.path, q)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self._fail(e)

    def do_POST(self):
        if not self._known_host() or not self._authorised():
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        if ctype != "application/json" or not self._same_origin():
            return self._error(403, "Writes must come from this page.")
        url = urllib.parse.urlparse(self.path)
        self._active(url.path)
        try:
            body = self._body(CARD_BODY if url.path in BIG_BODIES else MAX_BODY)
            self.route_post(url.path, body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self._fail(e)

    def _from_page(self, path: str) -> bool:
        """Whether a read comes from this page (or from no browser at all): another site's <img> or
        <script> must not start a Wikidata search under the operator's contact. A browser says where
        a read comes from only to https and to its own computer. To http://<LAN address> it doesn't,
        and there the header the page puts on each of its calls tells them apart: another site's page
        can't add one. What the page links to, and a plugin's files, are loaded without it."""
        site = self.headers.get("Sec-Fetch-Site")
        if site:
            return site in ("same-origin", "none")
        return (not path.startswith("/api/") or "X-Poll" in self.headers
                or not self.headers.get("User-Agent", "").startswith("Mozilla/")
                or path == "/api/corrections/export"
                or (path.startswith("/api/plugins/") and path.endswith((".js", ".css", ".svg", ".png"))))

    def _active(self, path: str) -> None:
        """A person is using the page: background reads slow down for a while.
        What the page fetches on its own (timers, a refresh after a job
        ends) says ``X-Poll: 1`` and doesn't count, or an open tab would
        keep the sync slow for good."""
        if path.startswith("/api/") and self.headers.get("X-Poll", "0") == "0":
            self.service.touch()

    def _fail(self, e: Exception):
        if self._answered:  # cut short is told from whole by its length; more words would fill it up
            traceback.print_exc()
            return
        if isinstance(e, KeyError):
            return self._error(404, "Not found.")
        if isinstance(e, ContactMissing):
            return self._error(409, str(e))
        if isinstance(e, Unavailable):
            return self._error(503, str(e))
        if isinstance(e, Upstream):
            return self._error(502, str(e))
        if isinstance(e, (ValueError, OverflowError, DeviceError, WikiError)):  # overflow: SQLite's largest number
            return self._error(400, str(e))
        traceback.print_exc()
        return self._error(500, "Something went wrong; the server log has the details.")

    # -- GET ------------------------------------------------------------------------------

    def _plugin(self, method: str, path: str, args: dict) -> bool:
        """/api/plugins/<name>/<path>: a plugin's route or page file (plugins.py). False when the
        path is not a plugin's."""
        m = re.fullmatch(r"/api/plugins/([a-z][a-z0-9_]{0,31})/([a-z0-9][a-zA-Z0-9._/-]{0,79})", path)
        if not m:
            return False
        answer = self.service.plugins.handle(method, m.group(1), m.group(2), args)
        if answer[0] == "file":
            self._headers(200, answer[2], len(answer[1]), {"Cache-Control": "no-cache"})
            self.wfile.write(answer[1])
        else:
            self._json(answer[1])
        return True

    def route_get(self, path: str, q: dict):
        s = self.service
        if path.startswith("/api/plugins/"):
            if self._plugin("GET", path, q):
                return
            return self._error(404, "No such API.")
        if path == "/health":
            return self._json({"ok": True})
        if path == "/api/home":
            return self._json(s.home())
        if path == "/api/gems":
            # Discover's Hidden gems: ready ones only, from the database and the picture folders.
            return self._json(s.gems())
        if path == "/api/bands":
            # Discover's story bands: the database only, each subject's games as cards.
            return self._json(s.bands(stale=True))
        if path == "/api/badges":
            return self._json(s.badges())
        if path == "/api/follow":
            return self._json({**s.follow_choices(), **s.mode()})
        if path == "/api/systems":
            return self._json(s.systems_list())
        if path == "/api/year_review":
            y = q.get("year", "")
            return self._json(s.year_review(_number(y))) if y.isdecimal() else self._error(400, "Which year?")
        if path == "/api/fit":
            return self._json(s.fit(q.get("key", "")))
        if path == "/api/covers":
            return self._json(s.covers(q.get("key", "")))
        if path == "/api/behind":
            return self._json(s.behind(q.get("key", "")))
        if path == "/api/person":
            return self._json(s.person(q.get("q", "")))
        if path == "/api/machines":
            # The Systems page's stories: the database only.
            return self._json(s.machines_view())
        if path == "/api/machine":
            m = s.machine(q.get("system", ""))
            return self._json(m) if m is not None else self._error(404, "No such system.")
        if path == "/api/games":
            return self._json(s.games(
                system=q.get("system", ""), q=q.get("q", "")[:120],
                decade=_number(q.get("decade")) or None,
                notes=q.get("notes") == "1", sort=q.get("sort", ""),
                offset=_number(q.get("offset")), limit=_number(q.get("limit") or "120"),
                shots=q.get("shots") == "1", credits=q.get("credits") == "1",
                matched=q.get("matched") == "1", letter=q.get("letter", ""),
                letters=q.get("letters") == "1", device=q.get("device", "")[:12],
                stamp=q.get("stamp", "")[:12], tier=_number(q.get("tier")),
                collection=q.get("collection", "")[:200],
                year=_number(q.get("year")), to=_number(q.get("to"))))
        if path == "/api/best_known":
            return self._json(s.best_known(q.get("system", ""), _number(q.get("n")) or 18))
        if path == "/api/timeline":
            return self._json(s.timeline())
        if path == "/api/year":
            return self._json(s.year(_number(q.get("year")), _number(q.get("to")) or None, _number(q.get("best"))))
        if path == "/api/game":
            g = s.game(q.get("key", ""))
            return self._json(g) if g else self._error(404, "No such game.")
        if path == "/api/item":
            # A game you don't have; {"owned": key} when the library has it on that system.
            # Only the page itself says open=1, and only then is its history read from Wikimedia.
            g = s.item(q.get("system", ""), q.get("qid", ""), open_=q.get("open") == "1")
            return self._json(g) if g else self._error(404, "No such game in that system's catalogue.")
        if path == "/api/dump_item":
            # A game only the dump lists know, by any of its dumps' sha1 (dumps.REF_RE); {"item": qid}
            # once it joined a Wikidata game, {"owned": key} when a library file is one of its dumps.
            g = s.dump_item(q.get("system", ""), q.get("ref", "")[:44])
            return self._json(g) if g else self._error(404, "No such game in that system's dump lists.")
        if path == "/api/cartridge":
            return self._json(s.cartridge(q.get("key", "")))
        if path == "/api/old_credits":
            # Games whose gamelist may hold credits Liner Notes wrote for an earlier wrong match.
            return self._json(s.old_credits())
        if path == "/api/candidates":
            return self._json(s.candidates(q.get("key", ""), q.get("q", "")[:120]))
        if path == "/api/corrections/export":
            # Every correction of yours, as a file in the shared list's format (corrections.export).
            body = s.export_corrections().encode()
            self._headers(200, "text/tab-separated-values; charset=utf-8", len(body),
                          {"Cache-Control": "no-store",
                           "Content-Disposition": f'attachment; filename="{corrections.EXPORT_NAME}"'})
            return self.wfile.write(body)
        if path == "/api/corrections/share":
            # The draft Share opens in the user's own browser (corrections.share): nothing is sent from here.
            return self._json(s.share_correction(q.get("id", "")))
        if path == "/api/corrections/system":
            # A system page's corrections: with limit=0 how many, else a page of them (corrections.of_system).
            return self._json(s.system_corrections(q.get("system", "")[:40], q.get("who", "")[:10], q.get("q", "")[:120],
                                                   _number(q.get("offset")), _number(q.get("limit", "50"))))
        if path == "/api/corrections/same":
            # The games a dump-only game may be the same as, for its Something wrong? (Service.same_game).
            return self._json(s.same_game(q.get("system", "")[:40], q.get("ref", "")[:44], q.get("q", "")[:120]))
        if path == "/api/new_item":
            # A Wikidata item drafted for QuickStatements: nothing is asked of Wikimedia.
            return self._json(s.new_item(q.get("key", ""), q.get("system", "")[:40], q.get("title", "")[:200]))
        if path == "/api/settings":
            return self._json(s.settings())
        if path == "/api/welcome":
            return self._json(s.welcome())
        if path == "/api/reading":
            return self._json(s.reading())
        if path == "/api/jobs":
            return self._json(s.jobs.list())
        if path == "/api/events":
            return self._json(s.store.events(150))
        if path == "/api/devices":
            return self._json(s.devices())
        if path == "/api/devices/key":
            return self._json({"key": s.keys.public()})
        if path == "/api/devices/models":
            return self._json(s.device_models())
        if path == "/api/devices/plan":
            skip = tuple(x for x in q.get("skip", "").split(",") if x)
            return self._json(s.device_plan(_number(q.get("id")), skip))
        if path == "/api/storage":
            return self._json(s.storage())
        if path == "/api/card":
            return self._json(s.card(q.get("id", "")))
        if path == "/api/cards/file":
            return self._card_file(s.card_source(q.get("id", ""), q.get("path", "")))
        if path == "/api/transfers":
            return self._json(s.transfers())
        if path == "/api/requests":
            return self._json(s.requests())
        if path == "/api/requests/item":
            return self._json(s.item_request(q.get("system", ""), q.get("qid", ""), q.get("ref", "")[:44]))
        if path == "/api/requests/systems":
            return self._json(s.requestable_systems())
        if path == "/api/known":
            return self._json(s.known(q.get("q", "")[:120], _number(q.get("offset"))))
        if path == "/api/dump_only":
            return self._json(s.dump_only(q.get("system", ""), q.get("q", "")[:120],
                                          _number(q.get("offset")), _number(q.get("limit", "60"))))
        if path == "/api/missing":
            return self._json(s.missing(q.get("system", ""), q.get("q", "")[:120],
                                        _number(q.get("offset")), q.get("sort", "mixed"),
                                        stamp=q.get("stamp", "")[:12], nodump=q.get("nodump") == "1"))
        if path == "/api/igdb_hint":
            # Which games of the "No known dump" group IGDB lists on their system (igdb_hint.py).
            return self._json(s.igdb_hint([x for x in q.get("games", "")[:4000].split(",") if x]))
        if path == "/media":
            return self._image(s.media(q.get("key", ""), q.get("i", "cover")), bool(q.get("v")))
        if path == "/media/box":
            # A cover for a game you don't have, from libretro-thumbnails (boxart.py).
            return self._image(s.boxart_image(q.get("system", ""), q.get("qid", ""), q.get("region", "")), bool(q.get("v")))
        if path == "/media/item":
            # A box, title screen or snap for a game you don't have (an item page), or one of Picture
            # Disc's takes for it ("pd-<take>"), a dump-only game's by its page key (ref).
            i = q.get("i", "")
            if i.startswith("pd-"):
                return self._image(s.item_frame(q.get("system", ""), q.get("qid", ""), q.get("ref", ""), i[3:]),
                                   bool(q.get("v")))
            return self._image(s.item_picture(q.get("system", ""), q.get("qid", ""), i), bool(q.get("v")))
        return self._static(path)

    def _image(self, p, versioned: bool = False):
        if not p:
            return self._error(404, "No image.")
        st = p.stat()
        etag = f'"{int(st.st_mtime)}-{st.st_size}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            return
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if not ctype.startswith("image/"):
            return self._error(404, "No image.")
        # A URL with the art tag (v) names one version of the picture, so it can be kept for good.
        cache = "private, max-age=31536000, immutable" if versioned else "private, max-age=86400"
        self._headers(200, ctype, st.st_size, {"ETag": etag, "Cache-Control": cache})
        with open(p, "rb") as f:
            while chunk := f.read(65536):
                self.wfile.write(chunk)

    def _card_file(self, entry):
        """One file for a browser filling a card, streamed from the library as it is read."""
        try:
            fh = entry.open()
        except storage.Changed:
            return self._error(409, "That file changed since the card was read. Read the card again.")
        with fh:
            self._headers(200, "application/octet-stream", entry.size, {"Cache-Control": "no-store"})
            left = entry.size
            while left > 0:
                chunk = fh.read(min(1 << 20, left))
                if not chunk:
                    raise OSError("the file got shorter while it was read")
                self.wfile.write(chunk)
                left -= len(chunk)

    def _static(self, path: str):
        if path in ("", "/") or not path.startswith("/static/"):
            # The page routes itself (#/game/...); every other path gets the page.
            if path.startswith("/api/"):
                return self._error(404, "No such API.")
            path = "/static/index.html"
        name = path[len("/static/"):]
        if not re.fullmatch(r"((fonts|badges)/)?[a-z0-9][a-z0-9._-]*\.(html|css|js|svg|png|woff2|ico|webmanifest)", name):
            return self._error(404, "Not found.")
        p = STATIC / name
        if not p.is_file():
            return self._error(404, "Not found.")
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if p.suffix == ".webmanifest":
            ctype = "application/manifest+json"
        elif p.suffix == ".woff2":
            ctype = "font/woff2"  # older Pythons' mimetypes don't know it
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        # A font file never changes under its name; a badge seldom does; the page and its
        # script are revalidated.
        cache = "public, max-age=31536000, immutable" if p.suffix == ".woff2" else \
            "public, max-age=86400" if name.startswith("badges/") else "no-cache"
        etag, data, small = _static_file(p, "charset=" in ctype or ctype.startswith("image/svg"))
        extra = {"Cache-Control": cache, "ETag": etag}
        if small is not None:
            extra["Vary"] = "Accept-Encoding"
        if etag in (self.headers.get("If-None-Match") or ""):  # the copy the browser has is this one
            self.send_response(304)
            for k, v in extra.items():
                self.send_header(k, v)
            self.end_headers()
            return
        if small is not None and self._takes_gzip():
            data = small
            extra["Content-Encoding"] = "gzip"
        self._headers(200, ctype, len(data), extra)
        self.wfile.write(data)

    # -- POST ----------------------------------------------------------------------------

    def route_post(self, path: str, b: dict):
        s = self.service
        if path.startswith("/api/plugins/"):
            if self._plugin("POST", path, b):
                return
            return self._error(404, "No such API.")
        if path == "/api/settings":
            return self._json(s.update_settings(b))
        if path == "/api/scan":
            return self._json(s.scan_library().view())
        if path == "/api/sync":
            systems_ = b.get("systems") or None
            return self._json(s.sync_history(systems_, force=bool(b.get("force"))).view())
        if path == "/api/refresh":
            text = {k: b[k] if isinstance(b.get(k), str) else None for k in ("scope", "system", "key", "qid")}
            return self._json(s.refresh(text["scope"] or "", text["system"], text["key"], text["qid"]))
        if path == "/api/pressing":  # Leave for now: this month's pressing is merged all the same
            s.start_pressing()
            return self._json({"ok": True})
        if path == "/api/reading/stop":
            return self._json(s.stop_background())
        if path == "/api/reading/resume":
            return self._json(s.resume_background())
        if path == "/api/pictures/forget":
            return self._json(s.forget_pictures())
        if path == "/api/jobs/cancel":
            return self._json({"ok": s.jobs.cancel(_id(b))})
        if path == "/api/pin":
            return self._json(s.pin(str(b.get("key", "")), b.get("qid")))
        if path == "/api/stamp":
            return self._json(s.set_stamp(str(b.get("key", "")), b.get("stamp")))
        if path == "/api/cards":
            return self._json(s.save_card(b, b.get("card") or None))
        if path == "/api/cards/forget":
            s.forget_card(str(b.get("id") or ""))
            return self._json({"ok": True})
        if path == "/api/cards/read":
            return self._json(s.read_card(str(b.get("id") or ""), b))
        if path == "/api/cards/list":
            return self._json(s.card_list(str(b.get("id") or ""), str(b.get("path") or ""), str(b.get("text") or "")))
        if path == "/api/cards/filled":
            return self._json(s.card_filled(str(b.get("id") or ""), b))
        if path == "/api/needs":
            return self._json(s.set_need(str(b.get("key", "")), str(b.get("need", "")), b.get("level")))
        if path == "/api/devices":
            return self._json(s.save_device(b, _id(b) if b.get("id") else None))
        if path == "/api/devices/delete":
            s.delete_device(_id(b))
            return self._json({"ok": True})
        if path == "/api/devices/probe":
            return self._json(s.probe_device(_id(b)).view())
        if path == "/api/devices/scan":
            return self._json(s.scan_device(_id(b)).view())
        if path == "/api/devices/forget-host-key":
            d = s.store.one("SELECT host, port FROM devices WHERE id=?", (_id(b),))
            if not d:
                raise KeyError(_id(b))
            s.knulli.disconnect(s._device(_id(b)))
            s.keys.forget(d["host"], d["port"])
            return self._json({"ok": True})
        if path == "/api/send":
            return self._json(s.send(str(b.get("key", "")), _id(b, "device")))
        if path == "/api/remove":
            return self._json(s.remove_from_device(str(b.get("key", "")), _id(b, "device")).view())
        if path == "/api/transfers/cancel":
            s.cancel_transfer(_id(b))
            return self._json({"ok": True})
        if path == "/api/requests":
            return self._json(s.want(b))
        if path == "/api/old_credits":
            return self._json(s.settle_old_credits(b))
        if path == "/api/not-interested":
            return self._json(s.not_interested(str(b.get("qid", "") or ""), bool(b.get("on", True)),
                                               str(b.get("system", "") or ""), str(b.get("ref", "") or "")[:44]))
        if path == "/api/corrections/import":
            # A file Export wrote, read into your corrections; with `preview` only counted.
            return self._json(s.import_corrections(b))
        if path == "/api/corrections":
            # Save a correction of yours, with `undo` take one back, or with `aside` set the shared
            # list's aside (corrections.py).
            return self._json(s.correct(b))
        if path == "/api/follow":
            return self._json(s.follow_system(str(b.get("system", "")), bool(b.get("on", True))))
        if path == "/api/gems/seen":
            return self._json(s.gem_seen(str(b.get("title", ""))))
        if path == "/api/requests/cancel":
            s.cancel_request(_id(b))
            return self._json({"ok": True})
        if path == "/api/transfers/retry":
            s.retry_waiting()
            return self._json({"ok": True})
        return self._error(404, "No such API.")


class _Failures:
    """Wrong passwords per address: ten in a minute locks that address out for a minute."""

    def __init__(self, limit: int = 10, window: float = 60.0):
        self.limit, self.window = limit, window
        self._lock = threading.Lock()
        self._seen: dict[str, list[float]] = {}

    def _recent(self, who: str, now: float) -> list[float]:
        times = [t for t in self._seen.get(who, ()) if now - t < self.window]
        if times:
            self._seen[who] = times
        else:
            self._seen.pop(who, None)  # never keep an entry per visitor
        return times

    def add(self, who: str) -> None:
        with self._lock:
            now = time.monotonic()
            self._seen[who] = self._recent(who, now) + [now]
            if len(self._seen) > 10_000:
                # Forget stale addresses first, so a flood of new ones cannot
                # wipe the count of the one that is guessing.
                for k in list(self._seen):
                    self._recent(k, now)
                while len(self._seen) > 10_000:
                    oldest = min(self._seen, key=lambda k: self._seen[k][-1])
                    del self._seen[oldest]

    def blocked(self, who: str) -> bool:
        with self._lock:
            return len(self._recent(who, time.monotonic())) >= self.limit


_FAILURES = _Failures()
WEAK_PASSWORDS = {"change me", "changeme", "password", "liner notes", "linernotes", "admin", "linux"}


def check_exposure(cfg) -> None:
    """Refuse setups where anyone who can reach the page could use the devices."""
    if cfg.password and (len(cfg.password) < 10 or cfg.password.strip().lower() in WEAK_PASSWORDS):
        raise SystemExit("LINER_NOTES_PASSWORD is too easy to guess: use at least 10 characters.")
    if cfg.password or cfg.open:
        return
    if not configmod.is_loopback(cfg.host):
        raise SystemExit(
            f"Liner Notes would listen on {cfg.host}, where anyone on the network could send games "
            "to and delete games from your devices. Set LINER_NOTES_PASSWORD, or set "
            "LINER_NOTES_OPEN=1 if the network is yours alone.")
    if cfg.hostnames:
        raise SystemExit(
            "LINER_NOTES_HOSTNAMES is set, so the page is meant to be reached through another "
            "name (a reverse proxy, say), and whoever reaches that could use your devices. Set "
            "LINER_NOTES_PASSWORD, or LINER_NOTES_OPEN=1 if only you can reach it.")


# How long a thread holds the GIL before another may take it (Python's default is 5 ms). A page
# makes hundreds of database calls, each one letting the GIL go; beside a background job that
# keeps a core busy (matching a library's names on IGDB), each call waited out the job's 5 ms
# and Discover took 40 s. At 0.5 ms the same page is a few times slower than alone, not 60.
SWITCH_INTERVAL = 0.0005


class _Server(ThreadingHTTPServer):
    def __init__(self, address, handler):
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, handler)


def _terminated(*_) -> None:
    raise KeyboardInterrupt


def serve(service: Service) -> None:
    cfg = service.config
    check_exposure(cfg)
    sys.setswitchinterval(SWITCH_INTERVAL)
    Handler.service = service
    httpd = _Server((cfg.host, cfg.port), Handler)
    print(f"Liner Notes on http://{f'[{cfg.host}]' if ':' in cfg.host else cfg.host}:{cfg.port}", flush=True)
    try:
        signal.signal(signal.SIGTERM, _terminated)  # docker stop: end as Ctrl-C does
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        service.close(5)  # Docker waits ten seconds
