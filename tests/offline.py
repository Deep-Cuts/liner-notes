"""What every test that builds a Service imports before it does.

Tests never use the network, so they pass the same on a desk and on a CI runner whose address
GitHub rate-limits. Every Service a test builds reads an empty file of names (names.refresh would
otherwise download libretro-database), finds no libretro picture (an HTTP 404, as for a game
libretro lacks), no clone list and no dump list for any system (dumps.py), and any other request
to a host that is not this machine fails at once. A test that wants names, dumps or pictures sets
``svc.names_fetch``, ``svc.dumps_fetch``, ``svc.boxart_fetch`` or ``svc.boxart_bytes`` itself.
The schedule never finds MAME's or Wikipedia's input facts due (needs.py), nor GitHub's copy of
the shared list of corrections, nor the monthly pressing (none is published), so it starts no job
a test didn't ask for; a test of that reading deletes ``svc._needs_due``, ``svc._shared_due`` or
``svc._pressing_due``.

A temporary folder is never removed under a Service still writing to it. A job a test started (a
send, a sync, a read) runs on its own thread and may write after the test's last line; removing
the folder then fails with "Directory not empty" on a slow machine, as CI's runners are. So every
Service is remembered, and a TemporaryDirectory's cleanup first closes each Service whose data
folder is inside it (Service.close: stop, and wait until no job is queued or running)."""

import tempfile
import urllib.error
import urllib.parse
import urllib.request
import weakref
from pathlib import Path

from linernotes import corrections, names
from linernotes.app import Service

EMPTY = b"RARCHDB\0" + b"\0" * 8 + b"\xc0"
LOCAL = {"127.0.0.1", "localhost", "::1"}

names.fetch_bytes = lambda url, timeout=None: EMPTY


def _no_shared_list(url, timeout=None):
    """GitHub's listing of the shared list of corrections, empty (corrections.fetch_shared)."""
    if url.startswith("https://api.github.com/"):
        return b"[]"
    return _not_found(url)


corrections.fetch_bytes = _no_shared_list


def _not_found(url, timeout=None):
    raise urllib.error.HTTPError(url, 404, "Not Found (tests are offline)", None, None)


def _no_dumps(url, timeout=None):
    """GitHub's listing of libretro-database's dump lists, with none any system reads."""
    if url.startswith("https://api.github.com/"):
        return b'[{"type": "file", "name": "Offline - Nothing.dat", "sha": "0"}]'
    return _not_found(url)


_urlopen = urllib.request.urlopen


def _local_only(req, *args, **kwargs):
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    if urllib.parse.urlsplit(url).hostname not in LOCAL:
        raise urllib.error.URLError(f"tests are offline: {url}")
    return _urlopen(req, *args, **kwargs)


urllib.request.urlopen = _local_only

_services: "weakref.WeakSet[Service]" = weakref.WeakSet()
_init = Service.__init__
_cleanup = tempfile.TemporaryDirectory.cleanup


def _remembered(self, *args, **kwargs):
    _init(self, *args, **kwargs)
    self.boxart_fetch = self.boxart_bytes = self.clones_fetch = _not_found
    self.dumps_fetch = _no_dumps
    self._needs_due = lambda: False
    self._shared_due = lambda: False  # the shared list of corrections, likewise
    self.pressing_fetch = _not_found  # no pressing is published (pressing.fetch)
    self._pressing_due = lambda: False  # nor asked for: a test of that reading deletes it
    _services.add(self)


def _cleanup_after_services(self):
    root = Path(self.name).resolve()
    busy = []
    for svc in list(_services):
        data = Path(svc.config.data).resolve()
        if data == root or root in data.parents:
            if not svc.close():
                busy += [j["title"] for j in svc.jobs.list() if j["state"] in ("queued", "running")]
            _services.discard(svc)
    _cleanup(self)
    if busy:
        raise AssertionError(f"Jobs still running when the test ended: {', '.join(busy)}")


Service.__init__ = _remembered
tempfile.TemporaryDirectory.cleanup = _cleanup_after_services
