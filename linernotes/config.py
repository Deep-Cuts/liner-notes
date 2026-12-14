"""Settings from the environment and an optional config.json.

Environment variables win over the file. Everything the web page can change
(contact, Discord webhook, schedule) lives in the database instead, so the
file only holds what the operator decides once: where the library and the
data are, and where to listen.

    LINER_NOTES_DATA       data directory (database, SSH key)    ./data
    LINER_NOTES_LIBRARY    library folder; several with ':'      ./library
    LINER_NOTES_HOST       address to listen on                  127.0.0.1
    LINER_NOTES_PORT       port                                  8460
    LINER_NOTES_PASSWORD   if set, the page asks for it (HTTP Basic, any user name)
    LINER_NOTES_DATS       folder of No-Intro DAT files (optional)
    LINER_NOTES_CONTACT    contact for the Wikimedia User-Agent (optional;
                           can also be set on the Settings page)
    LINER_NOTES_HOSTNAMES  names the page is reached by besides an IP
                           address or localhost, comma separated (needed
                           behind a reverse proxy or with a .local name)
    LINER_NOTES_OPEN       set to 1 to listen beyond this computer without
                           a password (anyone on the network can then send
                           games to and delete games from your devices)

Requests (optional; on only when all four of the first are set):

    LINER_NOTES_PROWLARR          Prowlarr's address, one SABnzbd can reach too
                                  (its download links point back at it)
    LINER_NOTES_PROWLARR_KEY      Prowlarr's API key
    LINER_NOTES_SABNZBD           SABnzbd's address
    LINER_NOTES_SABNZBD_KEY       SABnzbd's API key
    LINER_NOTES_DOWNLOADS         the folder SABnzbd puts each finished request
                                  in (its category's folder), as seen from here
    LINER_NOTES_SABNZBD_DOWNLOADS the same folder as SABnzbd names it, when
                                  the two differ (containers)
    LINER_NOTES_SABNZBD_CATEGORY  SABnzbd category for requests (liner-notes)
    LINER_NOTES_CLAMD             ClamAV's clamd as host:port (optional): every
                                  file of a fetched DOS game is scanned first,
                                  and nothing is filed while it can't be reached

Requested games are filed into the first library, which must then be
writable. Keys are read only from here, never from the web page.

Pictures from IGDB (optional; can also be given during setup or on Settings,
where the page saves them but never shows the secret again):

    LINER_NOTES_IGDB_ID           a Twitch developer app's client id
    LINER_NOTES_IGDB_SECRET       and its client secret
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Library:
    name: str
    path: Path


@dataclass
class Config:
    data: Path
    libraries: list[Library] = field(default_factory=list)
    host: str = "127.0.0.1"
    port: int = 8460
    password: str = ""
    dats: Path | None = None
    contact: str = ""
    hostnames: list[str] = field(default_factory=list)
    open: bool = False
    prowlarr: str = ""
    prowlarr_key: str = ""
    sabnzbd: str = ""
    sabnzbd_key: str = ""
    sab_category: str = "liner-notes"
    downloads: Path | None = None
    sab_downloads: str = ""
    clamd: str = ""
    igdb_id: str = ""
    igdb_secret: str = ""

    @property
    def requests(self) -> bool:
        return bool(self.prowlarr and self.prowlarr_key and self.sabnzbd and self.sabnzbd_key
                    and self.downloads)

    @property
    def db(self) -> Path:
        return self.data / "liner-notes.sqlite"

    def library(self, name: str) -> Library | None:
        return next((l for l in self.libraries if l.name == name), None)


def load(env=os.environ) -> Config:
    data = Path(env.get("LINER_NOTES_DATA") or "data").resolve()
    file: dict = {}
    cfg_path = data / "config.json"
    if cfg_path.is_file():
        file = json.loads(cfg_path.read_text())
    libs: list[Library] = []
    if env.get("LINER_NOTES_LIBRARY"):
        for i, p in enumerate(env["LINER_NOTES_LIBRARY"].split(":")):
            if p:
                libs.append(Library("library" if i == 0 else f"library{i + 1}", Path(p).resolve()))
    else:
        for i, l in enumerate(file.get("libraries") or []):
            if isinstance(l, str):
                l = {"path": l}
            libs.append(Library(l.get("name") or ("library" if i == 0 else f"library{i + 1}"),
                                Path(l["path"]).resolve()))
    if not libs:
        libs = [Library("library", Path("library").resolve())]
    names = [l.name for l in libs]
    if len(set(names)) != len(names) or any("/" in n for n in names):
        raise ValueError("library names must be unique and contain no '/'")
    dats = env.get("LINER_NOTES_DATS") or file.get("dats")
    dl = env.get("LINER_NOTES_DOWNLOADS") or file.get("downloads")

    def opt(name: str, key: str, default: str = "") -> str:
        return str(env.get(name) or file.get(key) or default).strip()
    cfg = Config(
        data=data,
        libraries=libs,
        host=env.get("LINER_NOTES_HOST") or file.get("host") or "127.0.0.1",
        port=int(env.get("LINER_NOTES_PORT") or file.get("port") or 8460),
        password=env.get("LINER_NOTES_PASSWORD") or file.get("password") or "",
        dats=Path(dats).resolve() if dats else None,
        contact=env.get("LINER_NOTES_CONTACT") or file.get("contact") or "",
        hostnames=_names(env.get("LINER_NOTES_HOSTNAMES") or file.get("hostnames") or []),
        open=str(env.get("LINER_NOTES_OPEN") or file.get("open") or "").lower() in ("1", "true", "yes"),
        prowlarr=opt("LINER_NOTES_PROWLARR", "prowlarr"),
        prowlarr_key=opt("LINER_NOTES_PROWLARR_KEY", "prowlarr_key"),
        sabnzbd=opt("LINER_NOTES_SABNZBD", "sabnzbd"),
        sabnzbd_key=opt("LINER_NOTES_SABNZBD_KEY", "sabnzbd_key"),
        sab_category=opt("LINER_NOTES_SABNZBD_CATEGORY", "sabnzbd_category", "liner-notes"),
        downloads=Path(dl).resolve() if dl else None,
        sab_downloads=opt("LINER_NOTES_SABNZBD_DOWNLOADS", "sabnzbd_downloads"),
        clamd=opt("LINER_NOTES_CLAMD", "clamd"),
        igdb_id=opt("LINER_NOTES_IGDB_ID", "igdb_id"),
        igdb_secret=opt("LINER_NOTES_IGDB_SECRET", "igdb_secret"),
    )
    check_downloads(cfg)
    return cfg


def check_downloads(cfg: "Config") -> None:
    """The downloads folder is emptied job by job, so it must never be, hold,
    or sit inside a library."""
    if not cfg.downloads:
        return
    from .downloads import overlaps
    for lib in cfg.libraries:
        if overlaps(cfg.downloads, lib.path):
            raise ValueError(f"LINER_NOTES_DOWNLOADS ({cfg.downloads}) overlaps the library "
                             f"{lib.path}: point it at SABnzbd's own folder for these downloads.")


def _names(value) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    return [str(v).strip().lower().rstrip(".") for v in value if str(v).strip()]


def is_loopback(host: str) -> bool:
    return host in ("127.0.0.1", "::1", "localhost") or host.startswith("127.")
